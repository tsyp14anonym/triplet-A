"""The twin's secrets from HashiCorp Vault, as its Vault Agent renders them on this machine.

The Vault Agent (twin/deploy/vault/agent.hcl, started by run_control_room.sh) logs in with the twin's AppRole, reads every path the
`twin-app` policy grants and writes each one as JSON (`{"data": {...}, "metadata": {...}}`, Vault's own answer) under [vault] secrets_dir:

    comm/twin/guardian/private.json   the twin's key towards the Guardian: opens what the Guardian encrypts for the twin
    comm/twin/brain/private.json      the twin's key towards the Brain
    comm/guardian/twin/public.json    the Guardian's key for the twin: what the twin sends the Guardian is encrypted with it
    comm/brain/twin/public.json       the Brain's key for the twin
    broker/kafka/twin.json            the twin's broker user (SASL)
    broker/kafka/ca.json              the broker's certificate authority (TLS)

The agent re-reads Vault every 30 s, so a rotation shows up here as a changed file; VaultSecrets notices it within `poll_s` and tells
whoever subscribed (the Kafka links swap credentials and keys without a restart). The rotator can also call the twin's trigger endpoint
(RotationTrigger), which restarts the agent so it reads Vault at once.

Key rotation follows the Guardian's rules (guardian_layer/utils/vault_keys.py, vault/scripts/rotate_keys.py): a public key carries a
`fingerprint` (sha256 of the PEM text) that must match; a peer's new public key is used only after `adopt_after_s` (its owner's agent must
first have rendered the matching private key); the twin's own previous private keys are kept for `grace_s` so messages encrypted with the old
key still open. Only field names are ever logged, never a value.
"""
from __future__ import annotations

import configparser
import hashlib
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import twin_jwe

PEERS = ("guardian", "brain")
USERNAME_FIELDS = ("username", "user", "sasl_username", "sasl.username", "kafka_username", "principal")
PASSWORD_FIELDS = ("password", "pass", "sasl_password", "sasl.password", "kafka_password", "secret")
MECHANISM_FIELDS = ("mechanism", "sasl_mechanism", "sasl.mechanism")
BOOTSTRAP_FIELDS = ("bootstrap", "bootstrap_servers", "bootstrap.servers", "brokers", "servers")
PROTOCOL_FIELDS = ("security_protocol", "security.protocol", "protocol")
CA_FIELDS = ("ca", "ca_cert", "ca_pem", "ca_certificate", "certificate", "cert", "pem", "value")


def _list(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").replace("\n", ",").split(",") if part.strip()]


@dataclass
class VaultConf:
    enabled: str = "auto"              # yes | no | auto (auto: with the real layers, when an address and the AppRole files are there)
    address: str = ""
    ca_cert: Path | None = None        # Vault's own TLS authority, when it is a private one
    role_id_file: Path | None = None
    secret_id_file: Path | None = None
    secrets_dir: Path = Path(".runtime/vault/secrets")
    agent_image: str = "hashicorp/vault:1.17"
    agent_name: str = "twin-vault-agent"
    trigger_listen: list[str] = field(default_factory=lambda: ["127.0.0.1"])
    trigger_port: int = 8743
    trigger_path: str = "/rotation"
    poll_s: float = 2.0
    adopt_after_s: float = 60.0
    grace_s: float = 3600.0

    def configured(self) -> bool:
        return bool(self.address and self.role_id_file and self.role_id_file.is_file() and self.secret_id_file and self.secret_id_file.is_file())

    def active(self, layers: str) -> bool:
        return self.enabled == "yes" or (self.enabled == "auto" and layers == "real" and self.configured())


@dataclass
class EncryptionConf:
    enabled: str = "auto"              # yes | no | auto (auto: whenever Vault is active)
    telemetry: str = "guardian"        # who telemetry-ingest is encrypted for
    streams: str = "brain"             # who the twin.stream.* topics are encrypted for ('none': sent in clear)
    alg: str = ""                      # empty: ECDH-ES+A256KW for X25519/EC keys, RSA-OAEP-256 for RSA keys
    enc: str = "A256GCM"

    def active(self, vault_active: bool) -> bool:
        return self.enabled == "yes" or (self.enabled == "auto" and vault_active)


def _path(base: Path, text: str) -> Path | None:
    text = str(text or "").strip()
    if not text:
        return None
    return Path(text) if Path(text).is_absolute() else (base / text).resolve()


def load_conf(parser: configparser.ConfigParser, base: Path) -> tuple[VaultConf, EncryptionConf]:
    """[vault] and [encryption] of twin.conf (paths relative to `base`, twin.conf's folder). VAULT_ADDR overrides the address."""
    vault = VaultConf(secrets_dir=(base / ".runtime/vault/secrets").resolve(), role_id_file=(base / "keys/vault/twin-app.role_id").resolve(),
                      secret_id_file=(base / "keys/vault/twin-app.secret_id").resolve())
    if parser.has_section("vault"):
        v = parser["vault"]
        vault.enabled = v.get("enabled", "auto").strip().lower()
        vault.address = v.get("address", "").strip()
        vault.ca_cert = _path(base, v.get("ca_cert", ""))
        vault.role_id_file = _path(base, v.get("role_id_file", "")) or vault.role_id_file
        vault.secret_id_file = _path(base, v.get("secret_id_file", "")) or vault.secret_id_file
        vault.secrets_dir = _path(base, v.get("secrets_dir", "")) or vault.secrets_dir
        vault.agent_image = v.get("agent_image", vault.agent_image).strip()
        vault.agent_name = v.get("agent_name", vault.agent_name).strip()
        vault.trigger_listen = _list(v.get("trigger_listen", "127.0.0.1")) or ["127.0.0.1"]
        vault.trigger_port = int(v.get("trigger_port", str(vault.trigger_port)))
        vault.trigger_path = v.get("trigger_path", vault.trigger_path).strip() or "/rotation"
        vault.poll_s = float(v.get("poll_s", str(vault.poll_s)))
        vault.adopt_after_s = float(v.get("adopt_after_s", str(vault.adopt_after_s)))
        vault.grace_s = float(v.get("grace_s", str(vault.grace_s)))
    vault.address = os.environ.get("VAULT_ADDR") or vault.address
    encryption = EncryptionConf()
    if parser.has_section("encryption"):
        e = parser["encryption"]
        encryption.enabled = e.get("enabled", "auto").strip().lower()
        encryption.telemetry = e.get("telemetry", "guardian").strip().lower()
        encryption.streams = e.get("streams", "brain").strip().lower()
        encryption.alg = "" if e.get("alg", "auto").strip().lower() in ("", "auto") else e.get("alg").strip()
        encryption.enc = e.get("enc", "A256GCM").strip()
    return vault, encryption


def read_conf(config_path: str | Path | None = None) -> tuple[VaultConf, EncryptionConf]:
    path = Path(config_path or os.environ.get("CITY_TWIN_CONF") or Path(__file__).resolve().parents[3] / "twin.conf")
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding="utf-8")
    return load_conf(parser, path.parent)


# ------------------------------------------------------------------------------------------------- the rendered files

def _data(raw: Any) -> dict:
    """Vault's answer as the agent writes it ({"data": {...}, "metadata": {...}}), a bare KV map, or a PEM file's text."""
    if isinstance(raw, dict):
        inner = raw.get("data")
        if isinstance(inner, dict):
            return inner.get("data") if isinstance(inner.get("data"), dict) else inner
        return raw
    return {}


def _first(data: dict, names: tuple[str, ...]) -> str:
    lowered = {str(key).lower(): value for key, value in data.items()}
    for name in names:
        value = lowered.get(name)
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()
    return ""


@dataclass
class _Key:
    kid: str
    key: Any
    pem: str
    seen: float


class VaultSecrets:
    """What the agent rendered, re-read when a file changes. Thread safe; subscribers are called (outside the lock) after a change."""

    def __init__(self, conf: VaultConf, clock: Callable[[], float] = time.monotonic) -> None:
        self.conf = conf
        self.root = Path(conf.secrets_dir)
        self.clock = clock
        self.generation = 0
        self.problems: dict[str, str] = {}
        self._lock = threading.RLock()
        self._stamps: dict[str, tuple[int, int]] = {}
        self._data: dict[str, dict] = {}
        self._public: dict[str, list[_Key]] = {}        # peer -> keys, newest last
        self._private: dict[str, list[_Key]] = {}       # peer -> keys, newest last (older ones kept for grace_s)
        self._subscribers: list[Callable[["VaultSecrets"], None]] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- files

    def _file(self, relative: str) -> Path:
        for suffix in (".json", ".pem", ""):
            candidate = self.root / f"{relative}{suffix}"
            if candidate.is_file():
                return candidate
        return self.root / f"{relative}.json"

    def _load(self, relative: str) -> tuple[bool, dict]:
        """(changed, data) for one rendered secret."""
        path = self._file(relative)
        try:
            stat = path.stat()
        except OSError:
            if relative in self._data:
                self._data.pop(relative, None)
                self._stamps.pop(relative, None)
                return True, {}
            return False, {}
        stamp = (stat.st_mtime_ns, stat.st_size)
        if self._stamps.get(relative) == stamp:
            return False, self._data.get(relative, {})
        text = path.read_text(encoding="utf-8").strip()
        try:
            data = _data(json.loads(text)) if text.startswith("{") else {"value": text}
        except json.JSONDecodeError as error:
            self.problems[relative] = f"not JSON ({error.msg})"
            return False, self._data.get(relative, {})
        self._stamps[relative] = stamp
        self._data[relative] = data
        self.problems.pop(relative, None)
        return True, data

    def refresh(self) -> bool:
        """Re-reads what changed on disk; True (and the subscribers told) when anything did."""
        changed = False
        with self._lock:
            now = self.clock()
            for peer in PEERS:
                fresh, data = self._load(f"comm/{peer}/twin/public")
                if fresh and data:
                    changed |= self._take_public(peer, data, now)
                fresh, data = self._load(f"comm/twin/{peer}/private")
                if fresh and data:
                    changed |= self._take_private(peer, data, now)
            for name in ("broker/kafka/twin", "broker/kafka/ca"):
                fresh, _ = self._load(name)
                changed |= fresh
            if changed:
                self.generation += 1
            subscribers = list(self._subscribers)
        if changed:
            for subscriber in subscribers:
                try:
                    subscriber(self)
                except Exception:       # one subscriber's failure must not stop the others
                    pass
        return changed

    def _take_public(self, peer: str, data: dict, now: float) -> bool:
        pem = _first(data, ("public_key", "key", "pem", "value"))
        name = f"comm/{peer}/twin/public"
        if not pem:
            self.problems[name] = f"no public key field (fields: {', '.join(sorted(data)) or 'none'})"
            return False
        fingerprint = str(data.get("fingerprint") or "")
        exact = next((str(data[name]) for name in ("public_key", "key", "pem", "value") if isinstance(data.get(name), str) and data[name].strip()), pem)
        if fingerprint and hashlib.sha256(exact.encode()).hexdigest() != fingerprint:      # over the PEM text exactly as stored (rotate_keys.py)
            self.problems[name] = "the public key does not match its fingerprint: refused"
            return False
        try:
            key = twin_jwe.load_public_key(pem)
        except (ValueError, twin_jwe.JweError) as error:
            self.problems[name] = f"unreadable public key ({type(error).__name__})"
            return False
        keys = self._public.setdefault(peer, [])
        if keys and keys[-1].pem == pem:
            return False
        keys.append(_Key(str(data.get("kid") or ""), key, pem, now))
        del keys[:-2]
        return True

    def _take_private(self, peer: str, data: dict, now: float) -> bool:
        pem = _first(data, ("private_key", "key", "pem", "value"))
        name = f"comm/twin/{peer}/private"
        if not pem:
            self.problems[name] = f"no private key field (fields: {', '.join(sorted(data)) or 'none'})"
            return False
        try:
            key = twin_jwe.load_private_key(pem)
        except (ValueError, twin_jwe.JweError) as error:
            self.problems[name] = f"unreadable private key ({type(error).__name__})"
            return False
        keys = self._private.setdefault(peer, [])
        if any(entry.pem == pem for entry in keys):
            return False
        keys.append(_Key(str(data.get("kid") or ""), key, pem, now))
        return True

    # ---- what the twin uses

    def encryption_key(self, peer: str) -> tuple[str, Any] | None:
        """(kid, public key) to encrypt for `peer` now: the newest key once it has been out for adopt_after_s, the one before until then."""
        with self._lock:
            keys = self._public.get(peer) or []
            if not keys:
                return None
            newest = keys[-1]
            if len(keys) > 1 and self.clock() - newest.seen < self.conf.adopt_after_s:
                return keys[-2].kid, keys[-2].key
            return newest.kid, newest.key

    def decryption_keys(self, peer: str) -> list[tuple[str, Any]]:
        """[(kid, private key)] that may open what `peer` encrypted for the twin: the current key and those retired less than grace_s ago."""
        with self._lock:
            keys = self._private.get(peer) or []
            now = self.clock()
            kept = [entry for index, entry in enumerate(keys) if index == len(keys) - 1 or now - keys[index + 1].seen <= self.conf.grace_s]
            self._private[peer] = kept
            return [(entry.kid, entry.key) for entry in reversed(kept)]

    def kafka(self) -> dict:
        """The broker user from broker/kafka/twin: {username, password, mechanism?, bootstrap?, protocol?} (the fields present)."""
        with self._lock:
            data = self._data.get("broker/kafka/twin") or {}
            found = {"username": _first(data, USERNAME_FIELDS), "password": _first(data, PASSWORD_FIELDS), "mechanism": _first(data, MECHANISM_FIELDS).upper(),
                     "bootstrap": _first(data, BOOTSTRAP_FIELDS), "protocol": _first(data, PROTOCOL_FIELDS).upper()}
            if data and not (found["username"] and found["password"]):
                self.problems["broker/kafka/twin"] = f"no user name or password field (fields: {', '.join(sorted(data))})"
            return {name: value for name, value in found.items() if value}

    def kafka_ca_pem(self) -> str:
        """The broker's certificate authority (PEM) from broker/kafka/ca: a named field, or any field holding a certificate."""
        with self._lock:
            data = self._data.get("broker/kafka/ca") or {}
            pem = _first(data, CA_FIELDS)
            if "BEGIN CERTIFICATE" not in pem:
                pem = next((str(value) for value in data.values() if isinstance(value, str) and "BEGIN CERTIFICATE" in value), "")
            if data and not pem:
                self.problems["broker/kafka/ca"] = f"no certificate field (fields: {', '.join(sorted(data))})"
            return pem.strip() + "\n" if pem else ""

    def ready(self) -> bool:
        return bool(self._data.get("broker/kafka/twin")) or any(self._public.values())

    def status(self) -> dict:
        with self._lock:
            return {"secrets_dir": str(self.root), "generation": self.generation, "rendered": sorted(self._data),
                    "encrypt_for": {peer: (keys[-1].kid or "(no kid)") for peer, keys in self._public.items() if keys},
                    "decrypt_from": {peer: len(keys) for peer, keys in self._private.items() if keys}, "problems": dict(self.problems)}

    # ---- watching

    def subscribe(self, callback: Callable[["VaultSecrets"], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)

    def start(self) -> "VaultSecrets":
        self.refresh()
        if self._thread is None:
            self._thread = threading.Thread(target=self._watch, name="vault-secrets", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _watch(self) -> None:
        while not self._stop.wait(self.conf.poll_s):
            try:
                self.refresh()
            except Exception as error:
                self.problems["watch"] = str(error)[:120]


_shared: dict[str, VaultSecrets] = {}
_shared_lock = threading.Lock()


def shared(conf: VaultConf) -> VaultSecrets:
    """One watcher per secrets folder in a process (the Guardian link and the streams share it)."""
    with _shared_lock:
        key = str(Path(conf.secrets_dir).resolve())
        if key not in _shared:
            _shared[key] = VaultSecrets(conf).start()
        return _shared[key]


# ------------------------------------------------------------------------------------------------- the rotator's trigger

class RotationTrigger:
    """The endpoint the key rotator calls after a rotation (POST {"rotation": true} to TWIN_ROTATION_URL, guardian vault/scripts/rotate_keys.py).

    It restarts the twin's Vault Agent, which reads every secret again at once instead of at its next 30 s poll, then re-reads the files; the
    agent's own polling and the file watch keep working without it. Answers 202 with the secrets' state (names and key ids, never a value).
    """

    def __init__(self, conf: VaultConf, secrets: VaultSecrets, emit: Callable[..., Any] | None = None, restart: Callable[[], str] | None = None) -> None:
        self.conf = conf
        self.secrets = secrets
        self.emit = emit or (lambda *args, **kwargs: None)
        self.restart = restart or self._restart_agent
        self.servers: list[ThreadingHTTPServer] = []
        self.triggered = 0

    def _restart_agent(self) -> str:
        try:
            done = subprocess.run(["docker", "restart", "-t", "2", self.conf.agent_name], capture_output=True, text=True, timeout=30)
            return "agent restarted" if done.returncode == 0 else f"agent not restarted ({done.stderr.strip()[:120]})"
        except (OSError, subprocess.SubprocessError) as error:
            return f"agent not restarted ({error})"

    def handle(self) -> dict:
        self.triggered += 1
        agent = self.restart()
        deadline = time.monotonic() + 15.0
        changed = self.secrets.refresh()
        while not changed and time.monotonic() < deadline:
            time.sleep(1.0)
            changed = self.secrets.refresh()
        self.emit("vault", "twin", "rotation", f"Key rotation signalled: {agent}; secrets {'re-read' if changed else 'unchanged so far (the agent keeps polling)'}",
                  payload=self.secrets.status())
        return {"accepted": True, "agent": agent, "changed": changed, "secrets": self.secrets.status()}

    def start(self, addresses: list[str] | None = None) -> list[str]:
        trigger = self
        path = self.conf.trigger_path

        class Handler(BaseHTTPRequestHandler):
            def _reply(self, code: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:  # noqa: N802
                if self.path.split("?")[0] != path:
                    self._reply(404, {"error": "not found"})
                    return
                length = min(int(self.headers.get("Content-Length") or 0), 4096)
                self.rfile.read(length)
                self._reply(202, trigger.handle())

            def do_GET(self) -> None:  # noqa: N802
                if self.path.split("?")[0] != path:
                    self._reply(404, {"error": "not found"})
                    return
                self._reply(200, {"secrets": trigger.secrets.status(), "triggered": trigger.triggered})

            def log_message(self, *args: Any) -> None:
                pass

        bound = []
        for address in addresses or self.conf.trigger_listen:
            try:
                server = ThreadingHTTPServer((address, self.conf.trigger_port), Handler)
            except OSError as error:
                self.emit("vault", "twin", "link", f"Rotation trigger cannot listen on {address}:{self.conf.trigger_port} ({error})")
                continue
            threading.Thread(target=server.serve_forever, name=f"rotation-trigger-{address}", daemon=True).start()
            self.servers.append(server)
            bound.append(f"http://{address}:{self.conf.trigger_port}{path}")
        return bound

    def stop(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()


# ------------------------------------------------------------------------------------------------- what the Kafka links use

class NotReady(RuntimeError):
    """A secret the twin needs to send is not there yet (the agent has not rendered it): nothing is sent until it is."""


class KafkaSecurity:
    """The broker credentials, the broker's authority and the JWE keys for one Kafka client, from Vault when it is active.

    properties(base) gives the librdkafka settings: with Vault, SASL_SSL with the user from broker/kafka/twin and the authority from
    broker/kafka/ca (both re-read after a rotation); without it, `base` unchanged (twin.conf [kafka], as before).
    seal(peer, text) is what goes on the wire: a compact JWE for `peer` when encryption is on (never the clear text if the key is missing:
    NotReady), the text itself when it is off. open(peer, raw) opens a JWE from `peer` (anything else passes through).
    """

    def __init__(self, vault: VaultConf, encryption: EncryptionConf, layers: str, secrets: VaultSecrets | None = None) -> None:
        self.vault = vault
        self.encryption = encryption
        self.vault_active = vault.active(layers)
        self.encrypting = encryption.active(self.vault_active)
        self.secrets = secrets if secrets is not None else (shared(vault) if self.vault_active or self.encrypting else None)

    @classmethod
    def from_conf(cls, config_path: str | Path | None, layers: str) -> "KafkaSecurity":
        vault, encryption = read_conf(config_path)
        return cls(vault, encryption, layers)

    def recipient(self, kind: str) -> str:
        """Who `kind` ('telemetry' or 'streams') is encrypted for, or '' when it goes in clear."""
        peer = self.encryption.telemetry if kind == "telemetry" else self.encryption.streams
        return peer if self.encrypting and peer not in ("", "none", "no", "off") else ""

    def properties(self, base: dict) -> dict:
        if not self.vault_active or self.secrets is None:
            return dict(base)
        found = self.secrets.kafka()
        if not (found.get("username") and found.get("password")):
            raise NotReady("the broker user from Vault (secret/broker/kafka/twin) is not rendered yet")
        conf = dict(base)
        if found.get("bootstrap"):
            conf["bootstrap.servers"] = found["bootstrap"]
        conf["security.protocol"] = found.get("protocol") or "SASL_SSL"
        conf["sasl.mechanism"] = found.get("mechanism") or base.get("sasl.mechanism") or "PLAIN"
        conf["sasl.username"], conf["sasl.password"] = found["username"], found["password"]
        ca = self.secrets.kafka_ca_pem()
        if conf["security.protocol"].endswith("SSL"):
            if not ca:
                raise NotReady("the broker's certificate authority from Vault (secret/broker/kafka/ca) is not rendered yet")
            conf.pop("ssl.ca.location", None)
            conf["ssl.ca.pem"] = ca
        return conf

    def connection(self) -> tuple:
        """What a client cannot change while it runs (address, protocol, authority): when it changes the client is made again."""
        if not self.vault_active or self.secrets is None:
            return ()
        found = self.secrets.kafka()
        return (found.get("bootstrap", ""), found.get("protocol", ""), found.get("mechanism", ""), self.secrets.kafka_ca_pem())

    def refresh_credentials(self, client: Any) -> bool:
        """Gives a running producer or consumer the rotated broker password (librdkafka set_sasl_credentials)."""
        if not self.vault_active or self.secrets is None or client is None:
            return False
        found = self.secrets.kafka()
        if found.get("username") and found.get("password") and hasattr(client, "set_sasl_credentials"):
            client.set_sasl_credentials(found["username"], found["password"])
            return True
        return False

    def seal(self, peer: str, text: str | bytes) -> str | bytes:
        if not peer:
            return text
        if self.secrets is None:
            raise NotReady("encryption is on but Vault is not")
        entry = self.secrets.encryption_key(peer)
        if entry is None:
            raise NotReady(f"no public key for the {peer} from Vault yet (secret/comm/{peer}/twin/public)")
        kid, key = entry
        return twin_jwe.encrypt(text, key, kid=kid, alg=self.encryption.alg, enc=self.encryption.enc)

    def open(self, peer: str, raw: bytes | str) -> bytes:
        data = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw or b"")
        if not twin_jwe.looks_like_jwe(data):
            return data
        if self.secrets is None:
            raise twin_jwe.JweError("an encrypted message but no Vault keys")
        return twin_jwe.decrypt(data, self.secrets.decryption_keys(peer))

    def describe(self) -> dict:
        return {"vault": self.vault_active, "encryption": self.encrypting, "telemetry_for": self.recipient("telemetry") or "clear",
                "streams_for": self.recipient("streams") or "clear", **({"secrets": self.secrets.status()} if self.secrets else {})}
