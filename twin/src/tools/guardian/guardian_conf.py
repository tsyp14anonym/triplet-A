"""The Guardian link's settings, read from twin/twin.conf: [kafka], [guardian_mcp], [guardian_feed], [guardian_ranges].

Nothing about the Guardian's broker, topics, credentials, its MCP address or which readings it receives is written anywhere else.
Paths are relative to twin.conf. Two environment variables override a secret or an address without editing the file:
CITY_KAFKA_BOOTSTRAP and CITY_KAFKA_PASSWORD (or CITY_KAFKA_PASSWORD_FILE).
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from pathlib import Path

FEED_KEYS = {"interval_s", "origin_lat", "origin_lon", "key_seed", "device_type_separator"}


class ConfError(ValueError):
    pass


def _list(text: str) -> list[str]:
    return [part.strip() for part in str(text or "").replace("\n", ",").split(",") if part.strip()]


def _bool(text: str) -> bool:
    return str(text).strip().lower() in ("1", "yes", "true", "on")


@dataclass
class KafkaConf:
    enabled: str                      # yes | no | auto (auto: on with the real layers, off with --mock)
    bootstrap: str
    security_protocol: str
    sasl_mechanism: str
    username: str
    password: str
    ingest_topic: str
    confirmation_topic: str
    group_id: str
    guardian_public_key: Path | None
    require_verdict_signature: bool
    client: dict = field(default_factory=dict)   # librdkafka properties from [kafka_client], applied to producer and consumer

    def active(self, layers: str) -> bool:
        return self.enabled == "yes" or (self.enabled == "auto" and layers == "real")

    def librdkafka(self) -> dict:
        conf = {"bootstrap.servers": self.bootstrap, "security.protocol": self.security_protocol}
        if self.security_protocol.upper().startswith("SASL"):
            conf.update({"sasl.mechanism": self.sasl_mechanism, "sasl.username": self.username, "sasl.password": self.password})
        conf.update(self.client)
        return conf


@dataclass
class McpConf:
    enabled: str
    listen: list[str]                 # addresses; the word 'docker' stands for the Docker bridge's address
    port: int
    sse_path: str
    http_path: str

    def active(self, layers: str) -> bool:
        return self.enabled == "yes" or (self.enabled == "auto" and layers == "real")


@dataclass
class FeedConf:
    interval_s: float
    origin_lat: float
    origin_lon: float
    key_seed: Path
    metrics: dict[str, list[str]]     # family -> metrics sent; the first is the device's own id, the others are '<sensor>.<metric>'
    ranges: dict[str, tuple[float, float]]


@dataclass
class GuardianConf:
    kafka: KafkaConf
    mcp: McpConf
    feed: FeedConf


def read(parser: configparser.ConfigParser, base: Path) -> GuardianConf:
    def section(name: str) -> configparser.SectionProxy:
        if not parser.has_section(name):
            raise ConfError(f"[{name}] is missing from twin.conf")
        return parser[name]

    k = section("kafka")
    password = os.environ.get("CITY_KAFKA_PASSWORD", "")
    password_file = os.environ.get("CITY_KAFKA_PASSWORD_FILE") or k.get("password_file", "").strip()
    if not password and password_file:
        path = (base / password_file).resolve() if not Path(password_file).is_absolute() else Path(password_file)
        if path.is_file():
            password = path.read_text(encoding="utf-8").strip()
    key = k.get("guardian_public_key", "").strip()
    client = {name: value.strip() for name, value in parser.items("kafka_client")} if parser.has_section("kafka_client") else {}
    kafka = KafkaConf(
        enabled=k.get("enabled", "auto").strip().lower(), bootstrap=os.environ.get("CITY_KAFKA_BOOTSTRAP") or k.get("bootstrap", "").strip(),
        security_protocol=k.get("security_protocol", "SASL_PLAINTEXT").strip(), sasl_mechanism=k.get("sasl_mechanism", "PLAIN").strip(),
        username=k.get("username", "twin").strip(), password=password, ingest_topic=k.get("ingest_topic", "telemetry-ingest").strip(),
        confirmation_topic=k.get("confirmation_topic", "telemetry-confirmation").strip(), group_id=k.get("group_id", "twin-processor").strip(),
        guardian_public_key=((base / key).resolve() if key and not Path(key).is_absolute() else (Path(key) if key else None)),
        require_verdict_signature=_bool(k.get("require_verdict_signature", "yes")), client=client)

    m = section("guardian_mcp")
    mcp = McpConf(enabled=m.get("enabled", "auto").strip().lower(), listen=_list(m.get("listen", "127.0.0.1")), port=int(m.get("port", "8002")),
                  sse_path=m.get("sse_path", "/sse").strip(), http_path=m.get("http_path", "/mcp").strip())

    f = section("guardian_feed")
    metrics = {family: _list(value) for family, value in f.items() if family not in FEED_KEYS and _list(value)}
    ranges = {}
    if parser.has_section("guardian_ranges"):
        for metric, value in parser.items("guardian_ranges"):
            low_high = _list(value)
            if len(low_high) != 2:
                raise ConfError(f"[guardian_ranges] {metric} must be 'min, max'")
            ranges[metric] = (float(low_high[0]), float(low_high[1]))
    missing = sorted({metric for names in metrics.values() for metric in names} - set(ranges))
    if missing:
        raise ConfError("[guardian_ranges] has no range for: " + ", ".join(missing) + " (the Guardian's static check needs min and max for every metric it receives)")
    feed = FeedConf(interval_s=float(f.get("interval_s", "1.0")), origin_lat=float(f.get("origin_lat", "36.8065")), origin_lon=float(f.get("origin_lon", "10.1815")),
                    key_seed=(base / f.get("key_seed", "keys/guardian-device-seed.bin").strip()).resolve(), metrics=metrics, ranges=ranges)
    return GuardianConf(kafka=kafka, mcp=mcp, feed=feed)


def problems(conf: GuardianConf, layers: str, vault_active: bool = False) -> list[str]:
    """What stops the Guardian link. With Vault active the broker user, password and authority come from Vault, not from [kafka]."""
    found = []
    if conf.kafka.active(layers):
        if not conf.kafka.bootstrap:
            found.append("[kafka] bootstrap is empty")
        if conf.kafka.security_protocol.upper().startswith("SASL") and not conf.kafka.password and not vault_active:
            found.append("[kafka] no password: set password_file (or CITY_KAFKA_PASSWORD / CITY_KAFKA_PASSWORD_FILE)")
        if conf.kafka.require_verdict_signature and (conf.kafka.guardian_public_key is None or not conf.kafka.guardian_public_key.is_file()):
            found.append(f"[kafka] guardian_public_key not found ({conf.kafka.guardian_public_key}): without it the Guardian's verdicts cannot be believed")
    if conf.feed.interval_s <= 0:
        found.append("[guardian_feed] interval_s must be positive")
    if not conf.feed.metrics:
        found.append("[guardian_feed] lists no family")
    return found
