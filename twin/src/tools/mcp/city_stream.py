"""Data streams: the city's live data pushed to Kafka by itself, at a chosen number of readings per second.

A *stream* is one data tool (city_status, read_city, read_all, read_sector ...) called again and again at `rate_hz` and each answer published as one JSON
message on a Kafka topic (its address), so the other layers just consume the topic: nobody has to call the tool. Streams are an addition to the tools,
which keep working as before.

    * the gateway starts the configured streams as soon as the city answers (twin.conf [streams], [stream:*]);
    * start_stream / stop_stream / list_streams (MCP tools, and the MCP terminal) add, remove and show streams while the city runs;
    * any live data tool takes publish_to=<topic> (and rate_hz) to start a stream of that very call.

Every message: {"source", "tool", "timestamp", "stream", "seq", "rate_hz", "arguments", "data"}, keyed by the tool and the id or sector it was asked about
(read_sensor:AIR-F.1); one topic per tool by default, so consumers filter by key.
The hub owns no simulation data and only uses the standard library; confluent_kafka is imported when the first message goes out.
"""
from __future__ import annotations

import collections
import configparser
import copy
import datetime
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
SOURCE = "city_ground_zero"
DEFAULT_PREFIX = "twin.stream."
DEFAULT_RATE_HZ = 1.0
MIN_RATE_HZ = 0.05
MAX_RATE_HZ = 50.0
MAX_STREAMS = 64
TOPIC_RE = re.compile(r"^[A-Za-z0-9._-]{1,249}$")
STATUS_FRESH_S = 6.0
STATUS_EVERY_S = 1.0
# Tools that need an id: one stream is started per item the city lists, when the tool is asked for without arguments in the configuration.
FAN_OUT = {"read_sector": ("list_sectors", "sectors", ("sector", "id"), "sector"),
           "read_parking_lot": ("list_parking_lots", "lots", ("id",), "id")}


class StreamError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def status_file() -> str:
    return os.path.join(os.environ.get("TMPDIR", "/tmp"), "city_ground_zero_streams.json")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clean_topic_part(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(text)).strip(".") or "x"


# ------------------------------------------------------------------------------------------------- configuration

@dataclass
class StreamConf:
    enabled: str = "auto"                     # yes | no | auto (auto: on when the Kafka link is on, i.e. with the real layers)
    topic_prefix: str = DEFAULT_PREFIX
    default_rate_hz: float = DEFAULT_RATE_HZ
    max_rate_hz: float = MAX_RATE_HZ
    auto: list[dict] = field(default_factory=list)       # {"tool", "arguments", "topic", "rate_hz"}
    reserved: set[str] = field(default_factory=set)      # topics streams may never write (the Guardian's signed-reading contract)
    kafka: dict = field(default_factory=dict)            # librdkafka properties
    kafka_problem: str = ""
    bootstrap: str = ""
    config_path: str = ""                                 # twin.conf this was read from (Vault and [encryption] are read from it too)
    layers: str = ""

    def active(self, layers: str) -> bool:
        return self.enabled == "yes" or (self.enabled == "auto" and layers == "real")


def _split(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").replace("\n", ",").split(",") if part.strip()]


def parse_auto(entry: str) -> dict:
    """'read_city@5>city.board' -> tool read_city, 5 readings per second, topic city.board (rate and topic are optional)."""
    match = re.fullmatch(r"([a-z_]+)(?:@([0-9.]+))?(?:>(\S+))?", entry.strip())
    if not match:
        raise StreamError("bad_value", f"[streams] auto: '{entry}' is not tool[@rate][>topic]")
    spec: dict = {"tool": match.group(1), "arguments": {}}
    if match.group(2):
        spec["rate_hz"] = float(match.group(2))
    if match.group(3):
        spec["topic"] = match.group(3)
    return spec


def load_conf(path: str | Path | None = None, layers: str = "") -> StreamConf:
    """Read twin.conf [streams], [stream:<name>] and the [kafka] broker settings. A missing file or section gives the defaults (streams off the broker)."""
    path = Path(path or os.environ.get("CITY_TWIN_CONF") or HERE.parents[1] / "twin.conf")
    conf = StreamConf()
    conf.config_path, conf.layers = str(path), layers
    if not path.is_file():
        conf.kafka_problem = f"{path} not found"
        return conf
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding="utf-8")
    if parser.has_section("streams"):
        s = parser["streams"]
        conf.enabled = s.get("enabled", "auto").strip().lower()
        conf.topic_prefix = s.get("topic_prefix", DEFAULT_PREFIX).strip()
        conf.default_rate_hz = float(s.get("default_rate_hz", DEFAULT_RATE_HZ))
        conf.max_rate_hz = float(s.get("max_rate_hz", MAX_RATE_HZ))
        conf.auto = [parse_auto(entry) for entry in _split(s.get("auto", ""))]
    for section in parser.sections():
        if section.startswith("stream:"):
            s = parser[section]
            spec = {"tool": s.get("tool", "").strip(), "arguments": json.loads(s.get("arguments", "{}") or "{}"), "name": section.split(":", 1)[1].strip()}
            if s.get("topic", "").strip():
                spec["topic"] = s["topic"].strip()
            if s.get("rate_hz", "").strip():
                spec["rate_hz"] = float(s["rate_hz"])
            conf.auto.append(spec)
    if parser.has_section("kafka"):
        k = parser["kafka"]
        conf.reserved = {k.get("ingest_topic", "telemetry-ingest").strip(), k.get("confirmation_topic", "telemetry-confirmation").strip()}
        conf.bootstrap = os.environ.get("CITY_KAFKA_BOOTSTRAP") or k.get("bootstrap", "").strip()
        protocol = k.get("security_protocol", "SASL_PLAINTEXT").strip()
        conf.kafka = {"bootstrap.servers": conf.bootstrap, "security.protocol": protocol}
        if protocol.upper().startswith("SASL"):
            password = os.environ.get("CITY_KAFKA_PASSWORD", "")
            password_file = os.environ.get("CITY_KAFKA_PASSWORD_FILE") or k.get("password_file", "").strip()
            if not password and password_file:
                file = Path(password_file) if Path(password_file).is_absolute() else (path.parent / password_file).resolve()
                if file.is_file():
                    password = file.read_text(encoding="utf-8").strip()
            if not password:
                conf.kafka_problem = f"no Kafka password (twin.conf [kafka] password_file {password_file or '-'} not found)"
            conf.kafka.update({"sasl.mechanism": k.get("sasl_mechanism", "PLAIN").strip(), "sasl.username": k.get("username", "twin").strip(), "sasl.password": password})
        if parser.has_section("kafka_client"):
            conf.kafka.update({name: value.strip() for name, value in parser.items("kafka_client")})
    else:
        conf.kafka_problem = "twin.conf has no [kafka] section"
    return conf


# ------------------------------------------------------------------------------------------------- sinks

class Sink:
    """Where messages go. publish() queues one message and later calls done(None) or done(error text); it raises StreamError when it cannot even queue."""

    def publish(self, topic: str, key: str, value: bytes, done: Callable[[str | None], None]) -> None:
        raise NotImplementedError

    def poll(self) -> None:
        pass

    def flush(self, timeout: float = 5.0) -> None:
        pass

    def describe(self) -> dict:
        return {"kind": "none"}


def sink_security(conf: "StreamConf") -> Any:
    """Vault and JWE for the streams (src/tools/vault): the broker user and authority from Vault, each message encrypted for [encryption] streams."""
    vault_dir = HERE.parent / "vault"
    if str(vault_dir) not in sys.path:
        sys.path.insert(0, str(vault_dir))
    import twin_vault
    return twin_vault.KafkaSecurity.from_conf(conf.config_path, conf.layers)


class KafkaSink(Sink):
    def __init__(self, properties: dict, problem: str = "", security: Any = None) -> None:
        self.properties = properties
        self.problem = problem
        self.security = security          # twin_vault.KafkaSecurity, or None: twin.conf [kafka] as is, messages in clear
        self._producer: Any = None
        self._lock = threading.Lock()
        self._seen: list = [0, ()]
        self.last_error = ""
        self.encrypted = 0

    def _get(self) -> Any:
        with self._lock:
            if self._producer is None:
                if not self.properties.get("bootstrap.servers"):
                    raise StreamError("no_broker", "no Kafka broker configured (twin.conf [kafka] bootstrap)")
                try:
                    from confluent_kafka import Producer
                except ImportError as error:
                    raise StreamError("no_kafka_client", f"the Kafka client library is missing ({error}); run ./run_control_room.sh --setup") from error
                properties = self.properties
                if self.security is not None:
                    import twin_vault
                    try:
                        properties = self.security.properties(self.properties)
                    except twin_vault.NotReady as error:
                        raise StreamError("vault_not_ready", str(error)) from error
                    if self.security.secrets is not None:
                        self._seen = [self.security.secrets.generation, self.security.connection()]
                self._producer = Producer({**properties, "client.id": "city-ground-zero-streams", "acks": "1", "linger.ms": "20", "compression.type": "lz4",
                                           "message.timeout.ms": "10000", "message.max.bytes": "8388608", "error_cb": self._error})
            return self._producer

    def _error(self, error: Any) -> None:
        self.last_error = str(error)

    def _rotated(self) -> None:
        """After a Vault rotation: a new password goes to the running producer; a new address or authority makes it again."""
        secrets = self.security.secrets if self.security is not None else None
        if secrets is None or self._producer is None or secrets.generation == self._seen[0]:
            return
        self._seen[0] = secrets.generation
        if self.security.connection() != self._seen[1]:
            with self._lock:
                self._producer.flush(5)
                self._producer = None
        else:
            self.security.refresh_credentials(self._producer)

    def publish(self, topic: str, key: str, value: bytes, done: Callable[[str | None], None]) -> None:
        vault = self.security is not None and self.security.vault_active
        if not vault and self.problem and not self.properties.get("sasl.password") and self.properties.get("security.protocol", "").upper().startswith("SASL"):
            raise StreamError("no_credentials", self.problem)
        self._rotated()
        recipient = self.security.recipient("streams") if self.security is not None else ""
        if recipient:
            import twin_vault
            try:
                value = self.security.seal(recipient, value).encode("ascii")     # never in clear when encryption is on
                self.encrypted += 1
            except twin_vault.NotReady as error:
                raise StreamError("not_encrypted", f"not sent: {error}") from error
        producer = self._get()
        callback = lambda error, _message: done(str(error) if error is not None else None)
        for attempt in (0, 1):
            try:
                producer.produce(topic, key=key, value=value, on_delivery=callback)
                break
            except BufferError:
                producer.poll(0.2)
                if attempt:
                    raise StreamError("queue_full", "the Kafka send queue is full (the broker is not taking messages)")
            except Exception as error:      # for example a message above the size limit
                raise StreamError("produce_failed", str(error)[:160]) from error
        producer.poll(0)

    def poll(self) -> None:
        if self._producer is not None:
            self._producer.poll(0)

    def flush(self, timeout: float = 5.0) -> None:
        if self._producer is not None:
            self._producer.flush(timeout)

    def describe(self) -> dict:
        described = {"kind": "kafka", "bootstrap": self.properties.get("bootstrap.servers", ""), "problem": self.problem or self.last_error}
        if self.security is not None:
            described.update(vault=self.security.vault_active, encrypted_for=self.security.recipient("streams") or "clear", encrypted=self.encrypted)
        return described


# ------------------------------------------------------------------------------------------------- streams

class Stream:
    def __init__(self, name: str, tool: str, arguments: dict, topic: str, rate_hz: float, duration_s: float, auto: bool) -> None:
        self.name = name
        self.tool = tool
        self.arguments = arguments
        self.topic = topic
        self.rate_hz = rate_hz
        self.duration_s = duration_s
        self.auto = auto
        self.started = time.monotonic()
        self.started_at = _now()
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.seq = 0
        self.sent = self.delivered = self.failed = 0
        self.last_error = ""
        self.last_sent = ""
        self.stamps: collections.deque = collections.deque(maxlen=1024)
        self.running = True

    def achieved_hz(self, now: float) -> float:
        recent = [t for t in self.stamps if now - t <= 5.0]
        span = recent[-1] - recent[0] if len(recent) > 1 else 0.0
        return round((len(recent) - 1) / span, 2) if span > 0 else 0.0

    def describe(self, now: float | None = None, owner: str = "") -> dict:
        now = now if now is not None else time.monotonic()
        row = {"name": self.name, "tool": self.tool, "arguments": self.arguments, "topic": self.topic, "rate_hz": self.rate_hz, "achieved_hz": self.achieved_hz(now),
               "running": self.running, "auto_started": self.auto, "sent": self.sent, "delivered": self.delivered, "failed": self.failed, "last_error": self.last_error,
               "last_sent": self.last_sent, "started_at": self.started_at, "uptime_s": round(now - self.started, 1)}
        if owner:
            row["owner"] = owner
        return row


class StreamHub:
    def __init__(self, sink: Sink, conf: StreamConf, owner: str = "", publish_status: bool = False, emit: Callable[..., Any] | None = None) -> None:
        self.sink = sink
        self.conf = conf
        self.owner = owner                       # "gateway" or "terminal"
        self.publish_status = publish_status
        self.emit = emit or (lambda *args, **kwargs: None)
        self.streams: dict[str, Stream] = {}
        self.server: Any = None                  # the Server whose tools and city connection streams copy
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self._told: dict[str, str] = {}
        self._status_thread: threading.Thread | None = None

    # ---- wiring

    def bind(self, server: Any) -> None:
        if self.server is None:
            self.server = server
        if self.publish_status and self._status_thread is None:
            self._status_thread = threading.Thread(target=self._write_status, name="stream-status", daemon=True)
            self._status_thread.start()

    # ---- topic addresses

    def topic_for(self, tool: str, arguments: dict, topic: str | None) -> str:
        if topic and topic != "auto":
            def fill(match: re.Match) -> str:
                key = match.group(1)
                return clean_topic_part(tool if key == "tool" else arguments.get(key, "") if key in arguments else "")
            topic = re.sub(r"\{([a-z_]+)\}", fill, topic)
            if not TOPIC_RE.match(topic) or topic in (".", ".."):
                raise StreamError("bad_topic", f"'{topic}' is not a Kafka topic name (letters, digits, '.', '_' and '-', at most 249 characters)")
            if topic in self.conf.reserved:
                raise StreamError("reserved_topic", f"'{topic}' belongs to the Guardian's signed-reading contract; streams cannot write to it")
            return topic
        return (self.conf.topic_prefix + clean_topic_part(tool))[:249]            # one topic per tool; the message key says which id or sector

    # ---- life cycle

    def start(self, tool: str, arguments: dict | None = None, topic: str | None = None, rate_hz: float | None = None, duration_s: float = 0.0,
              name: str | None = None, auto: bool = False) -> dict:
        arguments = dict(arguments or {})
        server = self.server
        if server is None:
            raise StreamError("not_ready", "the stream hub is not attached to a server")
        if tool not in server.tools or tool not in server.SUBSCRIBABLE:
            raise StreamError("bad_tool", f"'{tool}' cannot be streamed (live data tools: {', '.join(server.SUBSCRIBABLE)})")
        rate = float(rate_hz if rate_hz is not None else self.conf.default_rate_hz)
        if not MIN_RATE_HZ <= rate <= self.conf.max_rate_hz:
            raise StreamError("bad_rate", f"rate_hz must be between {MIN_RATE_HZ:g} and {self.conf.max_rate_hz:g} readings per second (got {rate:g})")
        problem = server.validate_arguments(tool, arguments)
        if problem:
            raise StreamError("invalid_arguments", f"{tool}: {problem}")
        address = self.topic_for(tool, arguments, topic)
        with self.lock:
            for existing in self.streams.values():
                if existing.running and existing.tool == tool and existing.arguments == arguments and existing.topic == address:
                    existing.rate_hz = rate                      # the same stream again: only its rate changes
                    if duration_s:
                        existing.duration_s = duration_s
                    return {**existing.describe(), "already_running": True}
            if sum(1 for s in self.streams.values() if s.running) >= MAX_STREAMS:
                raise StreamError("too_many_streams", f"at most {MAX_STREAMS} streams run at once; stop_stream one first")
            base = clean_topic_part(name) if name else clean_topic_part(tool + "".join("." + str(arguments[k]) for k in ("id", "sector", "family") if k in arguments))
            label, number = base, 1
            while label in self.streams and self.streams[label].running:
                number += 1
                label = f"{base}-{number}"
            stream = Stream(label, tool, arguments, address, rate, float(duration_s or 0.0), auto)
            self.streams[label] = stream
            clone = copy.copy(server)                            # its own city connection: streams never queue behind each other or behind a tool call
            clone.sim = type(server.sim)(server.sim.host, server.sim.port, server.sim.timeout)
            stream.thread = threading.Thread(target=self._run, args=(stream, clone), name=f"stream-{label}", daemon=True)
            stream.thread.start()
            return stream.describe()

    def stop(self, name: str = "", wait: float = 2.0) -> dict:
        with self.lock:
            if name in ("", "all"):
                chosen = [s for s in self.streams.values() if s.running]
            elif name in self.streams and self.streams[name].running:
                chosen = [self.streams[name]]
            else:
                external = self.external().get(name)
                if external is not None:
                    raise StreamError("managed_elsewhere", f"'{name}' runs in the {external.get('owner', 'gateway')} process: change [streams] in twin.conf (or stop it from a session on that process)")
                raise StreamError("unknown_stream", f"no running stream called '{name}' (see list_streams)")
            for stream in chosen:
                stream.stop.set()
        for stream in chosen:
            if stream.thread is not None:
                stream.thread.join(wait)
        return {"stopped": [s.name for s in chosen], "count": len(chosen)}

    def shutdown(self) -> None:
        self.closed.set()
        self.stop("all")
        self.sink.flush(3.0)

    def list(self) -> dict:
        now = time.monotonic()
        with self.lock:
            rows = [s.describe(now, self.owner) for s in self.streams.values()]
        mine = {row["name"] for row in rows}
        rows += [row for name, row in self.external().items() if name not in mine]
        return {"streams": rows, "count": len(rows), "running": sum(1 for row in rows if row["running"]), "owner": self.owner, "broker": self.sink.describe(),
                "topic_prefix": self.conf.topic_prefix, "max_rate_hz": self.conf.max_rate_hz}

    # ---- the stream's worker

    def _record(self, stream: Stream, text: str) -> None:
        stream.last_error = text
        if self._told.get(stream.name) != text:                  # one line per distinct problem, not one per failed reading
            self._told[stream.name] = text
            self.emit("twin", "", "link", f"Stream {stream.name} -> {stream.topic}: {text}")

    def _delivered(self, stream: Stream, error: str | None) -> None:
        if error is None:
            stream.delivered += 1
            if self._told.pop(stream.name, None) is not None:
                stream.last_error = ""
        else:
            stream.failed += 1
            self._record(stream, f"the broker did not take it ({error[:140]}). Topics and permissions: deploy/streams.md")

    def _run(self, stream: Stream, server: Any) -> None:
        handler = server.tools[stream.tool].handler
        next_at = time.monotonic()
        failures = 0
        while not stream.stop.is_set() and not self.closed.is_set():
            began = time.monotonic()
            if stream.duration_s and began - stream.started >= stream.duration_s:
                break
            try:
                data = handler(server, dict(stream.arguments))
                body = {"source": SOURCE, "tool": stream.tool, "timestamp": _now(), "stream": stream.name, "seq": stream.seq + 1, "rate_hz": stream.rate_hz,
                        "arguments": stream.arguments, "data": data}
                key = stream.tool + "".join(":" + str(stream.arguments[k]) for k in ("id", "sector") if k in stream.arguments)
                self.sink.publish(stream.topic, key, json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), lambda error, s=stream: self._delivered(s, error))
                stream.seq += 1
                stream.sent += 1
                stream.stamps.append(time.monotonic())
                stream.last_sent = body["timestamp"]
                failures = 0
            except StreamError as error:
                failures += 1
                self._record(stream, error.message)
            except Exception as error:                           # the city is not answering (yet): keep trying, do not die
                failures += 1
                self._record(stream, f"the city's data is not available ({str(getattr(error, 'message', error))[:120]})")
            self.sink.poll()
            if failures:
                stream.stop.wait(min(2.0, 0.25 * failures))
                next_at = time.monotonic()
                continue
            period = 1.0 / stream.rate_hz
            next_at += period
            now = time.monotonic()
            if next_at < now:                                    # a reading that took longer than its slot: skip the lost slots, never burst
                next_at = now
            stream.stop.wait(max(0.0, next_at - now))
        stream.running = False
        try:
            server.sim.close()
        except Exception:
            pass

    # ---- configured streams

    def autostart(self, specs: list[dict] | None = None) -> dict:
        """Start every configured stream (twin.conf [streams] auto and [stream:*]). Tools that need an id fan out over what the city lists."""
        started, failed = [], []
        for spec in specs if specs is not None else self.conf.auto:
            tool = spec.get("tool", "")
            try:
                if tool in FAN_OUT and not spec.get("arguments"):
                    listing, rows_key, id_keys, argument = FAN_OUT[tool]
                    rows = self.server.tools[listing].handler(self.server, {}).get(rows_key, [])
                    for row in rows:
                        item = next((row[k] for k in id_keys if k in row), None)
                        if item:
                            started.append(self.start(tool, {argument: item}, spec.get("topic"), spec.get("rate_hz"), auto=True)["name"])
                    continue
                started.append(self.start(tool, spec.get("arguments") or {}, spec.get("topic"), spec.get("rate_hz"), name=spec.get("name"), auto=True)["name"])
            except Exception as error:
                failed.append({"tool": tool, "error": str(getattr(error, "message", error))})
        return {"started": started, "failed": failed}

    # ---- sharing the list between processes (the gateway owns the configured streams, the MCP terminal shows them)

    def _write_status(self) -> None:
        while not self.closed.wait(STATUS_EVERY_S):
            try:
                with self.lock:
                    now = time.monotonic()
                    rows = [s.describe(now, self.owner) for s in self.streams.values() if s.running]
                path = status_file()
                with open(path + ".tmp", "w", encoding="utf-8") as handle:
                    json.dump({"owner": self.owner, "pid": os.getpid(), "written": time.time(), "broker": self.sink.describe(), "streams": rows}, handle)
                os.replace(path + ".tmp", path)
            except OSError:
                pass

    def external(self) -> dict[str, dict]:
        if self.publish_status:
            return {}
        try:
            with open(status_file(), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        if time.time() - float(data.get("written", 0)) > STATUS_FRESH_S:
            return {}
        return {row["name"]: row for row in data.get("streams", [])}


_PROCESS_HUB: StreamHub | None = None
_PROCESS_LOCK = threading.Lock()


def process_hub(server: Any, layers: str = "") -> StreamHub:
    """The one hub of a plain MCP server process (the terminal's); the gateway builds its own and passes it in."""
    global _PROCESS_HUB
    with _PROCESS_LOCK:
        if _PROCESS_HUB is None:
            conf = load_conf(layers=layers)
            _PROCESS_HUB = StreamHub(KafkaSink(conf.kafka, conf.kafka_problem, security=sink_security(conf)), conf, owner="terminal")
        _PROCESS_HUB.bind(server)
        return _PROCESS_HUB
