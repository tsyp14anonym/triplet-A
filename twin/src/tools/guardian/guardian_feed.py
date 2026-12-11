"""What the twin tells the Guardian, in the Guardian's own contract.

The Guardian (guardian/INTERFACE and docs) wants one small signed JSON per reading on the Kafka topic `telemetry-ingest`:

    {"device_id", "device_type", "reading_id", "value", "unit", "ts", "seq", "status", "location", "device_metadata", "sig"}

`sig` is an Ed25519 signature, base64, over the other fields written as JSON with sorted keys and compact separators. The twin's
sensors report several metrics each (an air monitor: AQI, PM2.5, ...), the Guardian judges one number per device, so each metric
the twin sends is a device of its own: the first metric of a family keeps the sensor's id (AIR-F.1), the others are '<sensor>.<metric>'
(AIR-F.1.pm2_5). Each device signs with its own key, derived from one secret seed (keys/guardian-device-seed.bin); the Guardian asks the
twin for the public half through the MCP tool get_device_key.

The Guardian also drives containment (isolate, quarantine, reinstate) and the twin keeps that state here: a contained device keeps
reporting, marked with its status, and the Guardian drops what a contained device says.
"""
from __future__ import annotations

import base64
import collections
import datetime
import json
import math
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import guardian_conf

METERS_PER_DEGREE = 111_320.0
STATUSES = ("ok", "isolated", "quarantined")
BUFFER = 400


def canonical(body: dict) -> bytes:
    """The bytes the Guardian verifies a reading against (guardian_layer/.../signature.py: Ed25519SignatureVerifier._canonical)."""
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode()


def verdict_bytes(message: dict) -> bytes:
    """The bytes the Guardian signs a verdict over (orchestrator.publish_confirmation): the body's text dumped again as a JSON string."""
    body = {key: message[key] for key in ("device_id", "expires_at", "issued_at", "reading_id", "reasons", "state", "trust", "verdict_id")}
    return json.dumps(json.dumps(body, sort_keys=True), sort_keys=True, separators=(",", ":")).encode()


def load_public_key(path: Path) -> Ed25519PublicKey:
    """An Ed25519 public key from a PEM public key, a PEM private key (its public half) or base64 raw / DER bytes."""
    text = path.read_text(encoding="utf-8").strip()
    if text.startswith("-----BEGIN"):
        data = text.encode()
        if "PRIVATE" in text.splitlines()[0]:
            private = serialization.load_pem_private_key(data, password=None)
            if not isinstance(private, Ed25519PrivateKey):
                raise ValueError(f"{path} is not an Ed25519 key")
            return private.public_key()
        key = serialization.load_pem_public_key(data)
    else:
        raw = base64.b64decode(text, validate=True)
        key = Ed25519PublicKey.from_public_bytes(raw) if len(raw) == 32 else serialization.load_der_public_key(raw)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError(f"{path} is not an Ed25519 key")
    return key


class DeviceKeys:
    """One Ed25519 key pair per device, derived (HKDF-SHA256) from a secret seed that is created on first use."""

    def __init__(self, seed_file: Path) -> None:
        self.seed_file = seed_file
        self._cache: dict[str, Ed25519PrivateKey] = {}
        self._lock = threading.Lock()
        self._seed = self._load()

    def _load(self) -> bytes:
        if self.seed_file.is_file() and self.seed_file.stat().st_size >= 32:
            return self.seed_file.read_bytes()[:32]
        self.seed_file.parent.mkdir(parents=True, exist_ok=True)
        seed = os.urandom(32)
        descriptor = os.open(self.seed_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(seed)
        return seed

    def private(self, device_id: str) -> Ed25519PrivateKey:
        with self._lock:
            key = self._cache.get(device_id)
            if key is None:
                material = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"city-ground-zero/guardian-device/" + device_id.encode()).derive(self._seed)
                key = self._cache[device_id] = Ed25519PrivateKey.from_private_bytes(material)
            return key

    def public_b64(self, device_id: str) -> str:
        raw = self.private(device_id).public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return base64.b64encode(raw).decode("ascii")

    def sign(self, device_id: str, body: dict) -> str:
        return base64.b64encode(self.private(device_id).sign(canonical(body))).decode("ascii")


@dataclass
class Device:
    id: str
    sensor: str
    family: str
    metric: str
    zone: str
    device_type: str
    unit: str
    lat: float
    lon: float
    min_val: float
    max_val: float
    value: float | None = None
    seq: int = 0
    ts: str = ""
    status: str = "ok"
    verdict: dict = field(default_factory=dict)

    def spec(self) -> dict:
        """What list_devices answers (the Guardian's device metadata: guardian_layer/.../synchronizer.py DEVICE_FIELDS plus status)."""
        return {"device_id": self.id, "zone_id": self.zone, "device_type": self.device_type, "unit": self.unit, "lat": self.lat, "lon": self.lon,
                "min_val": self.min_val, "max_val": self.max_val, "status": self.status, "actuator_state": {}}

    def metadata(self) -> dict:
        return {"device_type": self.device_type, "unit": self.unit, "lat": self.lat, "lon": self.lon, "min_val": self.min_val, "max_val": self.max_val, "zone_id": self.zone}


class Feed:
    """The registry of Guardian devices, built from the city's live readings, with their signed messages and containment state."""

    def __init__(self, conf: guardian_conf.FeedConf) -> None:
        self.conf = conf
        self.keys = DeviceKeys(conf.key_seed)
        self.devices: dict[str, Device] = {}
        self.recent: collections.OrderedDict[str, dict] = collections.OrderedDict()
        self.rolled_back: set[str] = set()
        self._seq_base = int(time.time())
        self.lock = threading.RLock()
        self.calls: set[str] = set()                    # call-<request id> devices raised so far: their keys are answered too

    # ---- the city's readings -> signed messages

    def position(self, location: dict) -> tuple[float, float]:
        """Ground metres (x east, z south) to latitude and longitude around the configured origin."""
        lat = self.conf.origin_lat - float(location.get("z", 0.0)) / METERS_PER_DEGREE
        lon = self.conf.origin_lon + float(location.get("x", 0.0)) / (METERS_PER_DEGREE * math.cos(math.radians(self.conf.origin_lat)))
        return round(lat, 6), round(lon, 6)

    def update(self, rows: list[dict]) -> list[tuple[Device, dict]]:
        """One snapshot of read_all: the signed message of every configured metric that has a value."""
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        out: list[tuple[Device, dict]] = []
        with self.lock:
            for row in rows:
                metrics = self.conf.metrics.get(str(row.get("family", "")))
                readings = row.get("readings") or {}
                if not metrics or not readings:
                    continue
                for index, metric in enumerate(metrics):
                    entry = readings.get(metric)
                    value = entry.get("value") if isinstance(entry, dict) else None
                    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                        continue
                    device_id = str(row["id"]) if index == 0 else f"{row['id']}.{metric}"
                    device = self.devices.get(device_id)
                    if device is None:
                        lat, lon = self.position(row.get("location") or {})
                        low, high = self.conf.ranges[metric]
                        device = self.devices[device_id] = Device(id=device_id, sensor=str(row["id"]), family=str(row["family"]), metric=metric, zone=str(row.get("sector", "")),
                                                                  device_type=f"{row['family']}_{metric}", unit=str(entry.get("unit", "")), lat=lat, lon=lon, min_val=low, max_val=high)
                    device.seq = device.seq + 1 if device.seq else self._seq_base
                    device.value, device.ts = float(value), stamp
                    body = {"device_id": device.id, "device_type": device.device_type, "reading_id": f"r-{device.id}-{device.seq}", "value": float(value), "unit": device.unit,
                            "ts": stamp, "seq": device.seq, "status": device.status, "location": {"lat": device.lat, "lon": device.lon}, "device_metadata": device.metadata()}
                    body["sig"] = self.keys.sign(device.id, body)
                    self.recent[body["reading_id"]] = body
                    if len(self.recent) > BUFFER:
                        self.recent.popitem(last=False)
                    out.append((device, body))
        return out

    # ---- what the Guardian asks (MCP tools)

    def list_devices(self, zone: str | None = None) -> list[dict]:
        with self.lock:
            return [device.spec() for device in self.devices.values() if not zone or device.zone == zone]

    def city_state(self) -> dict:
        with self.lock:
            zones: dict[str, dict] = {}
            for device in self.devices.values():
                zone = zones.setdefault(device.zone, {"name": device.zone, "active_dispatches": 0, "devices": []})
                zone["devices"].append({"device_id": device.id, "type": device.device_type, "value": device.value, "unit": device.unit, "status": device.status})
            return {"sim_time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"), "total_devices": len(self.devices), "zones": zones}

    def device_state(self, device_id: str) -> dict | None:
        with self.lock:
            device = self.devices.get(device_id)
            if device is None:
                return None
            return {"device_id": device.id, "zone_id": device.zone, "device_type": device.device_type, "current_value": device.value, "unit": device.unit, "seq": device.seq,
                    "status": device.status, "actuator_state": {}, "ts": device.ts, "verdict": dict(device.verdict)}

    def public_key(self, device_id: str) -> str | None:
        with self.lock:
            return self.keys.public_b64(device_id) if device_id in self.devices or device_id in self.calls else None

    def raise_call(self, call_id: str, location: dict | None) -> dict:
        """One emergency call as a signed reading of the device `call-<request id>` (value 1, seq 1), so the Guardian can judge it the moment it is
        raised; its key is then answered by get_device_key like any device's."""
        device = f"call-{call_id}"
        lat, lon = self.position(location or {})
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        body = {"device_id": device, "device_type": "emergency_call", "reading_id": f"r-{device}-1", "value": 1.0, "unit": "call", "ts": stamp, "seq": 1,
                "location": {"lat": lat, "lon": lon}}
        body["sig"] = self.keys.sign(device, body)
        with self.lock:
            self.calls.add(device)
            if len(self.calls) > 4096:                  # a long run: forget the oldest half (their verdicts are long over)
                self.calls = set(sorted(self.calls)[2048:])
        return body

    def readings(self, device_id: str | None, since: str | None, limit: int) -> list[dict]:
        with self.lock:
            rows = [row for row in self.recent.values() if (not device_id or row["device_id"] == device_id) and (not since or row["ts"] >= since)]
        return rows[-max(1, limit):]

    def reading(self, reading_id: str) -> dict | None:
        with self.lock:
            row = self.recent.get(reading_id)
            return dict(row, status="rolled_back") if row and reading_id in self.rolled_back else row

    # ---- containment (Guardian -> twin)

    def contain(self, device_id: str, status: str) -> dict:
        if status not in STATUSES:
            return {"status": "error", "message": f"unknown status {status!r}"}
        with self.lock:
            device = self.devices.get(device_id)
            if device is None:
                return {"status": "error", "message": f"unknown device {device_id!r}"}
            device.status = status
        return {"status": "ok", "device_id": device_id, "new_status": status}

    def rollback(self, reading_id: str) -> dict:
        with self.lock:
            if reading_id not in self.recent:
                return {"status": "error", "message": f"unknown reading {reading_id!r}"}
            self.rolled_back.add(reading_id)
        return {"status": "ok", "reading_id": reading_id, "new_status": "rolled_back"}

    def contained(self) -> list[dict]:
        with self.lock:
            return [{"device_id": device.id, "status": device.status, "since_verdict": device.verdict.get("verdict_id", "")} for device in self.devices.values() if device.status != "ok"]
