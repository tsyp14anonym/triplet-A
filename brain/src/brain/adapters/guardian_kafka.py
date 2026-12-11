"""GuardianPort over Kafka: the Guardian's signed verdicts on `telemetry-confirmation` (docs/GUARDIAN-KAFKA.md).

Three things differ from REST, and each is handled here:

- **Push, not ask.** Verdicts arrive whenever the Guardian finishes a batch. They are kept per device, and `get_verdict` waits for the one that
  covers the reading until the deadline, then raises `GuardianUnavailable` (the Brain's degraded mode).
- **A verdict covers a batch, not a reading.** Its `reading_id` is `r-{device_id}-{last seq in the batch}`. The first unexpired verdict whose
  last seq is at or above the reading's seq is the batch that held it. It is returned with `reading_ref` rewritten to the reading that was asked
  about (the gate matches evidence by that id); the Guardian's own id stays on it as `guardian_reading_id`.
- **Trust.** Nothing unsigned or badly signed is stored. The signature is the Guardian's: Ed25519 over the JSON *string* of the sorted body (their
  body is dumped to text and the text is dumped again), reproduced exactly in `signed_bytes`. Verdicts may also come as JWE (`decrypt_jwe`).

The broker client is behind `VerdictTransport`, so tests feed the adapter bytes and `aiokafka` (optional: `uv sync --extra kafka`) is only
imported when a real broker is used.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import os
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, x25519
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.concatkdf import ConcatKDFHash
from cryptography.hazmat.primitives.keywrap import InvalidUnwrap, aes_key_unwrap
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from brain.config import KafkaConfig, secret
from brain.contracts import ReadingRef, TimelineEvent, TrustVerdict, VerdictStatus
from brain.ports import GuardianDown, GuardianUnavailable

log = logging.getLogger("brain.guardian_kafka")

SIGNED = ("device_id", "expires_at", "issued_at", "reading_id", "reasons", "state", "trust", "verdict_id")
RETRY_S = 5.0
WATCH_S = 5.0  # how often a connected consumer looks for a rotated password or CA file
STATUS = {"TRUSTED": VerdictStatus.TRUSTED, "UNTRUSTED": VerdictStatus.UNTRUSTED}


class Confirmation(BaseModel):
    """One `telemetry-confirmation` message (the Guardian's schema doc, section 2)."""

    model_config = ConfigDict(extra="ignore")

    verdict_id: str
    reading_id: str
    device_id: str = Field(min_length=1)
    state: Literal["TRUSTED", "UNTRUSTED"]
    trusted: bool
    trust: float = Field(ge=0.0, le=1.0)
    reasons: list[str]
    issued_at: AwareDatetime
    expires_at: AwareDatetime
    sig: str


def signed_bytes(message: dict[str, Any]) -> bytes:
    """What the Guardian signs (`Orchestrator.publish_confirmation`): the body as text with sorted keys and default separators, dumped again as a JSON string."""
    text = json.dumps({k: message[k] for k in SIGNED}, sort_keys=True)
    return json.dumps(text, sort_keys=True, separators=(",", ":")).encode()


def load_public_key(spec: str) -> Ed25519PublicKey:
    """The Guardian's Ed25519 public key from a file or inline text, as PEM or base64 of the raw 32 bytes."""
    text = (Path(spec).read_text() if os.path.exists(spec) else spec).strip()
    if text.startswith("-----BEGIN"):
        key = serialization.load_pem_public_key(text.encode())
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError("the Guardian's key must be Ed25519")
        return key
    return Ed25519PublicKey.from_public_bytes(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))


def parse_confirmation(raw: bytes | str, public_key: Ed25519PublicKey, jwe_key: Any = None) -> Confirmation:
    """Decrypt if needed, validate, and verify the signature. Raises ValueError with the reason when the message is not to be believed."""
    text = raw.decode() if isinstance(raw, bytes) else raw
    if not text.lstrip().startswith("{"):
        # A key, or a function giving the keys as they are now (current first), so a rotation needs no restart.
        keys = jwe_key() if callable(jwe_key) else [jwe_key] if jwe_key is not None else []
        if not keys:
            raise ValueError("encrypted verdict but no jwe_private_key_file is set")
        text = _decrypt_with_any(text.strip(), keys).decode()
    try:
        message = json.loads(text)
        confirmation = Confirmation.model_validate(message)
        public_key.verify(base64.b64decode(confirmation.sig, validate=True), signed_bytes(message))
    except (ValidationError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise ValueError(f"not a verdict: {error}") from error
    except (InvalidSignature, binascii.Error):
        raise ValueError("signature does not match the Guardian's key") from None
    if confirmation.trusted != (confirmation.state == "TRUSTED"):
        raise ValueError("trusted and state disagree")
    return confirmation


def _decrypt_with_any(compact: str, keys: list[Any]) -> bytes:
    for key in keys[:-1]:
        with contextlib.suppress(ValueError):
            return decrypt_jwe(compact, key)
    return decrypt_jwe(compact, keys[-1])


def _b64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def decrypt_jwe(compact: str, key: Any) -> bytes:
    """RFC 7516 compact JWE as the Guardian writes it (jobs/jwe.py): A256GCM content, key wrapped by RSA-OAEP(-256) or ECDH-ES+A256KW (X25519 or EC)."""
    try:
        protected, encrypted_key, iv, ciphertext, tag = compact.split(".")
        header = json.loads(_b64u(protected))
        alg, enc = header["alg"], header["enc"]
        if enc != "A256GCM":
            raise ValueError(f"unsupported enc {enc!r}")
        if alg in ("RSA-OAEP", "RSA-OAEP-256"):
            # JWE "RSA-OAEP" is defined with SHA-1 (RFC 7518); it wraps a key and signs nothing.
            digest = hashes.SHA256() if alg == "RSA-OAEP-256" else hashes.SHA1()  # nosec B303
            cek = key.decrypt(_b64u(encrypted_key), padding.OAEP(mgf=padding.MGF1(digest), algorithm=digest, label=None))
        elif alg == "ECDH-ES+A256KW":
            epk = header["epk"]
            if epk["kty"] == "OKP":
                shared = key.exchange(x25519.X25519PublicKey.from_public_bytes(_b64u(epk["x"])))
            else:
                numbers = ec.EllipticCurvePublicNumbers(int.from_bytes(_b64u(epk["x"]), "big"), int.from_bytes(_b64u(epk["y"]), "big"),
                                                        {"P-256": ec.SECP256R1(), "P-384": ec.SECP384R1(), "P-521": ec.SECP521R1()}[epk["crv"]])
                shared = key.exchange(ec.ECDH(), numbers.public_key())
            other = b"".join(len(p).to_bytes(4, "big") + p for p in (alg.encode(), _b64u(header["apu"]) if "apu" in header else b"", _b64u(header["apv"]) if "apv" in header else b"")) + (256).to_bytes(4, "big")
            cek = aes_key_unwrap(ConcatKDFHash(hashes.SHA256(), 32, other).derive(shared), _b64u(encrypted_key))
        else:
            raise ValueError(f"unsupported alg {alg!r}")
        return AESGCM(cek).decrypt(_b64u(iv), _b64u(ciphertext) + _b64u(tag), protected.encode())
    except (InvalidTag, InvalidUnwrap, KeyError, TypeError, AttributeError, binascii.Error) as error:
        raise ValueError(f"cannot decrypt the verdict: {type(error).__name__}") from error


def _read(path: str | Path) -> str:
    """A secret file's text; "" when it is not there."""
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def load_jwe_private_keys(path: str) -> list[Any]:
    """The key in `path` and, beside it, the one it replaced (`x.prev.pem`): senders keep using the old one for a while after a rotation."""
    current = Path(path)
    texts = (_read(current), _read(current.with_suffix(".prev" + current.suffix)))
    return [serialization.load_pem_private_key(text.encode(), password=None) for text in texts if text]


class VerdictTransport(Protocol):
    async def __aenter__(self) -> VerdictTransport: ...
    async def __aexit__(self, *exc: object) -> None: ...
    def messages(self) -> AsyncIterator[bytes]: ...


def _client_options(config: KafkaConfig) -> dict[str, Any]:
    options: dict[str, Any] = {"bootstrap_servers": config.bootstrap, "security_protocol": config.security_protocol}
    if config.security_protocol.startswith("SASL"):
        password = _read(config.password_file) if config.password_file else secret(config.password_env or "")
        options |= {"sasl_mechanism": "PLAIN", "sasl_plain_username": secret(config.username_env or ""), "sasl_plain_password": password}
    if config.security_protocol.endswith("SSL"):
        from brain.adapters.tls import client_context

        options["ssl_context"] = client_context(config.tls)
    return options


def _aiokafka() -> Any:
    try:
        import aiokafka
    except ImportError as error:
        raise RuntimeError("the kafka adapter needs the optional package: uv sync --extra kafka") from error
    return aiokafka


def check_kafka(config: KafkaConfig) -> None:
    """Stop at start-up, with the reason, when a broker could never be reached: no client library, or SASL without the user's name or password."""
    try:
        _aiokafka()
    except RuntimeError as error:
        raise SystemExit(f"error: {error}") from error
    if config.security_protocol.startswith("SASL"):
        names = (config.username_env,) if config.password_file else (config.username_env, config.password_env)
        missing = [name for name in names if not (name and secret(name))]
        if missing:
            raise SystemExit(f"error: kafka {config.security_protocol} needs the environment variable(s) {', '.join(str(name) for name in missing)} (guardian/twin.kafka.username_env, password_env)")
        if config.password_file and not _read(config.password_file):
            raise SystemExit(f"error: kafka password_file {config.password_file} is missing or empty (is the Vault Agent running? deploy/brain-vault)")


class AioKafkaTransport:
    """The real consumer (`aiokafka`). It starts at the end of the topic: an older verdict has expired anyway."""

    def __init__(self, config: KafkaConfig, topic: str | None = None, **options: Any) -> None:
        self._config, self._topic, self._options = config, topic or config.confirmation_topic, options
        self._consumer: Any = None
        self._watcher: asyncio.Task[None] | None = None
        self._rotated = False

    async def __aenter__(self) -> AioKafkaTransport:
        files = [f for f in (self._config.password_file, self._config.tls.ca if self._config.tls else None) if f]
        before = [_read(f) for f in files]
        self._rotated = False
        self._consumer = _aiokafka().AIOKafkaConsumer(self._topic, group_id=self._config.group_id, auto_offset_reset="latest", **self._options, **_client_options(self._config))
        try:
            await self._consumer.start()
        except BaseException:
            await self._consumer.stop()  # `__aexit__` does not run when `__aenter__` fails: an unclosed consumer per retry otherwise
            self._consumer = None
            raise
        if files:
            self._watcher = asyncio.create_task(self._watch(files, before))
        return self

    async def _watch(self, files: list[str], before: list[str]) -> None:
        """A consumer keeps the password and CA it started with, so stop it when they change: its owner then connects again."""
        while [_read(f) for f in files] == before:
            await asyncio.sleep(WATCH_S)
        self._rotated = True
        await self._consumer.stop()

    async def __aexit__(self, *exc: object) -> None:
        if self._watcher is not None:
            if not self._rotated:  # one that is stopping the consumer is left to finish
                self._watcher.cancel()
            await asyncio.gather(self._watcher, return_exceptions=True)
            self._watcher = None
        if self._consumer is not None:
            await self._consumer.stop()
            self._consumer = None

    async def messages(self) -> AsyncIterator[bytes]:
        async for message in self._consumer:
            if message.value is not None:
                yield message.value
        if self._rotated:
            raise ConnectionError("the Kafka password or CA changed")


def _last_seq(reading_id: str, device_id: str) -> int | None:
    """`r-{device_id}-{seq}` gives the seq. `r-{device_id}-unknown` gives None: it says how the device is, not up to where."""
    tail = reading_id.removeprefix(f"r-{device_id}-")
    return int(tail) if tail.isdecimal() else None


class KafkaGuardianAdapter:
    def __init__(self, public_key: Ed25519PublicKey, transport: Callable[[], VerdictTransport], *, jwe_key: Any = None, keep: int = 64, standing_trust_s: float | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._key, self._open, self._jwe_key, self._keep, self._now, self._standing_s = public_key, transport, jwe_key, keep, clock, standing_trust_s
        self._verdicts: dict[str, deque[tuple[Confirmation, int | None]]] = {}
        self._arrived = asyncio.Condition()
        self._missed: set[str] = set()  # sensors whose last wait ended with nothing: not waited for again until a verdict for them arrives
        self._task: asyncio.Task[None] | None = None
        self.dropped = 0  # messages that were not believed
        self.emit: Callable[..., Any] | None = None  # the timeline's, set by the live run
        self._said: set[str] = set()  # the reasons already on the timeline

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _consume(self) -> None:
        wait = 1.0
        while True:
            try:
                async with self._open() as transport:
                    wait = 1.0
                    async for raw in transport.messages():
                        await self.feed(raw)
                return  # the stream ended
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - a broker that is down is Guardian-unavailable, not a crash: try again, less often each time
                log.warning("verdict stream lost (%s: %s); reconnecting in %ss", type(error).__name__, error, wait)
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30.0)

    async def feed(self, raw: bytes | str) -> bool:
        """Believe one message or drop it (counted, logged). True when it was kept."""
        try:
            verdict = parse_confirmation(raw, self._key, self._jwe_key)
        except ValueError as error:
            self.dropped += 1
            log.warning("verdict dropped: %s", error)
            reason = str(error).split(":")[0]  # the kind only: the rest of the message quotes a stranger's text
            if self.emit is not None and reason not in self._said:
                self._said.add(reason)
                self.emit("brain.verdict.rejected", None, {"reason": reason})
            return False
        if verdict.expires_at <= self._now():
            self.dropped += 1
            return False
        async with self._arrived:
            self._verdicts.setdefault(verdict.device_id, deque(maxlen=self._keep)).append((verdict, _last_seq(verdict.reading_id, verdict.device_id)))
            self._missed.discard(verdict.device_id)
            self._arrived.notify_all()
        return True

    def _find(self, device_id: str, seq: int) -> tuple[Confirmation, bool] | None:
        """The first unexpired verdict that covers `seq`: the batch the reading was in. Failing that, with `standing_trust_s` set, the newest recent one (standing)."""
        now = self._now()
        held = [(v, last) for v, last in self._verdicts.get(device_id, ()) if v.expires_at > now]
        if covering := next((v for v, last in held if last is None or last >= seq), None):
            return covering, False
        if self._standing_s and held and (now - held[-1][0].issued_at).total_seconds() <= self._standing_s:
            return held[-1][0], True
        return None

    async def get_verdict(self, reading: dict[str, Any], deadline_s: float) -> TrustVerdict:
        if self._task is None:
            self._task = asyncio.create_task(self._consume())
        sensor, seq = reading["sensor_id"], reading["sequence_no"]
        # Readings are handled one at a time, so a wait that cannot succeed holds up every other one.
        if self._standing_s:
            # Such a Guardian judges a sensor in batches, minutes apart: nothing is on its way, except for a call, judged as it arrives.
            silent = reading.get("type") != "emergency_call"
            await asyncio.sleep(0)  # what has arrived is read before looking
        else:  # until the first verdict ever (minutes after a start) one wait covers all sensors; after that, one per silent sensor
            silent = sensor in self._missed or (bool(self._missed) and not self._verdicts)
        end = time.monotonic() + (0.0 if silent else deadline_s)
        async with self._arrived:
            while (hit := self._find(sensor, seq)) is None:
                if self._task.done():
                    raise GuardianDown("the verdict stream has ended")
                left = end - time.monotonic()
                if left <= 0:
                    self._missed.add(sensor)
                    raise GuardianUnavailable(f"no verdict for {sensor}#{seq} within {deadline_s}s")
                try:
                    await asyncio.wait_for(self._arrived.wait(), left)
                except TimeoutError:
                    pass
        found, standing = hit
        return TrustVerdict(
            verdict_id=found.verdict_id, reading_ref=ReadingRef(sensor_id=sensor, sequence_no=seq), status=STATUS[found.state], confidence=found.trust,
            reasons=[*found.reasons, *(["standing_verdict"] if standing else [])], issued_at=found.issued_at, expires_at=found.expires_at, guardian_reading_id=found.reading_id, guardian_state=found.state,
            **({"standing": True} if standing else {}),
        )

    async def is_quarantined(self, device_id: str) -> bool:
        """The Guardian has no quarantine topic: a device is quarantined while its newest unexpired verdict is UNTRUSTED."""
        now = self._now()
        recent = [v for v, _ in self._verdicts.get(device_id, ()) if v.expires_at > now]
        return bool(recent) and recent[-1].state == "UNTRUSTED"


class KafkaEventSink:
    """A `TimelineSink` that also publishes each event (CloudEvents JSON, keyed by subject) to `brain.events`. Failures are logged, never raised: the log file stays the record.
    shortcut: the producer keeps the password it started with; watch the file here too if events publishing is turned on with rotating passwords."""

    def __init__(self, config: KafkaConfig, producer: Any = None) -> None:
        self._config, self._producer, self._queue = config, producer, None
        self._task: asyncio.Task[None] | None = None

    def write(self, event: TimelineEvent) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (a synchronous caller): nothing to publish on
        if self._task is None:
            self._queue = asyncio.Queue(maxsize=10_000)
            self._task = loop.create_task(self._publish())
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            log.warning("brain.events backlog full; event %s not published", event.id)

    async def _publish(self) -> None:
        while True:  # a broker that is down is tried again; events wait in the (bounded) queue meanwhile
            producer = None
            try:
                producer = self._producer or _aiokafka().AIOKafkaProducer(**_client_options(self._config))
                await producer.start()
                while True:
                    event = await self._queue.get()
                    try:
                        await producer.send(self._config.events_topic, event.model_dump_json().encode(), key=(event.subject or event.type).encode())
                    except Exception as error:  # noqa: BLE001 - publishing is best effort
                        log.warning("brain.events publish failed: %s: %s", type(error).__name__, error)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - the broker may be away: try again
                log.warning("brain.events unavailable (%s: %s); trying again in %ss", type(error).__name__, error, RETRY_S)
            finally:
                if producer is not None:
                    with contextlib.suppress(Exception):
                        await asyncio.shield(producer.stop())
            await asyncio.sleep(RETRY_S)

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
