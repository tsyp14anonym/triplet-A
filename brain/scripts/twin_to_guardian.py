#!/usr/bin/env python3
"""A stand-in for the Twin's own publisher: the city Twin's readings into the Guardian's `telemetry-ingest` topic, one JSON record each.

    uv run --extra kafka python scripts/twin_to_guardian.py --config config/partners.city.yaml        (from brain/)

When the Twin does not publish to Kafka itself (the gateway of `twin/run_control_room.sh` does), nothing feeds the Guardian, so it
judges nothing and the Brain has no verdicts to read. This reads the same readings the Brain reads (through the Brain's own city adapter) and
writes them in the shape the Guardian's `twin_v1` transformer takes (`TwinSensorReading`): `device_id`, `device_type`, `reading_id`, one float
`value`, `unit`, `ts`, `seq`, `location`. The Guardian's dev mode verifies no signature and decrypts nothing; this does not sign either.

Each Twin type has several metrics, and the Guardian judges one number per device, so METRIC names the one that stands for the type.
Calls (`emergency_call`) and anything with no number are not sent: the Guardian has no verdict for a call, by its own design.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# Twin type -> (the Guardian's device_type, the value's field, its unit, a factor to that unit). The Guardian knows water_level (metres, 0 to
# 12), power_load and air_quality; any other name is accepted with no unit rule. The Twin sends the flood depth in millimetres.
METRIC: dict[str, tuple[str, str, str, float]] = {
    "flood": ("water_level", "surface_water_depth", "m", 0.001),
    "air": ("air_quality", "air_quality_index", "AQI", 1.0),
    "traffic": ("traffic", "speed", "km/h", 1.0),
    "water_level": ("water_level", "level_m", "m", 1.0),
    "air_quality": ("air_quality", "aqi", "AQI", 1.0),
}


def to_guardian(reading: dict[str, Any]) -> dict[str, Any] | None:
    """One Twin reading as the Guardian's raw record, or None when the Guardian is not asked to judge it."""
    kind, value = reading.get("type"), reading.get("value")
    if not isinstance(value, dict) or kind == "emergency_call":
        return None
    device_type, field, unit, factor = METRIC.get(kind, (kind, "", "", 1.0))
    number = value.get(field) if field else next((v for v in value.values() if isinstance(v, (int, float)) and not isinstance(v, bool)), None)
    if isinstance(number, bool) or not isinstance(number, (int, float)) or number != number or number in (float("inf"), float("-inf")):
        return None
    stamp = datetime.fromisoformat(str(reading["timestamp"]).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return {
        "device_id": reading["sensor_id"], "device_type": device_type, "reading_id": f"{reading['sensor_id']}#{reading['sequence_no']}",
        "value": float(number) * factor, "unit": unit or "unit", "ts": stamp.isoformat(), "seq": int(reading["sequence_no"]), "location": reading.get("zone_id"),
    }


def read_only_partners(path: str) -> Any:
    """The partners file, with the city adapter's push listener off: this only reads. The Twin pushes its calls to one address, the Brain's; a
    second listener here would take them (and answer "accepted") or fail to bind."""
    from brain import config
    from brain.config import PartnersConfig

    partners = config.load(PartnersConfig, "partners", path)
    partners.twin.city.listen_port = None
    return partners


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--config", default="config/partners.city.yaml", help="the partners file whose `twin` section names the city Twin")
    parser.add_argument("--bootstrap", default="localhost:29094,localhost:29095,localhost:29096", help="the Guardian's brokers, as seen from this host")
    parser.add_argument("--user", default="twin")
    parser.add_argument("--password-file", default=str(ROOT.parent / "guardian" / "secrets" / "kafka_twin_password.txt"))
    parser.add_argument("--topic", default="telemetry-ingest")
    parser.add_argument("--seconds", type=float, default=0, help="stop after this long (0: until Ctrl+C)")
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT / "src"))
    from aiokafka import AIOKafkaProducer

    from brain.adapters import open_twin

    partners = read_only_partners(args.config)
    producer = AIOKafkaProducer(
        bootstrap_servers=args.bootstrap.split(","), security_protocol="SASL_PLAINTEXT", sasl_mechanism="PLAIN", sasl_plain_username=args.user,
        sasl_plain_password=Path(args.password_file).read_text().strip(), linger_ms=50, acks="all",
    )
    sent = skipped = 0
    started = asyncio.get_running_loop().time()
    await producer.start()
    try:
        async with open_twin(partners.twin) as twin:
            await twin.get_topology()
            async for reading in twin.stream_readings():
                record = to_guardian(reading)
                if record is None:
                    skipped += 1
                    continue
                await producer.send(args.topic, json.dumps(record).encode(), key=record["device_id"].encode())
                sent += 1
                if sent % 2000 == 0:
                    print(f"sent {sent} readings to {args.topic} ({skipped} not sent)", flush=True)
                if args.seconds and asyncio.get_running_loop().time() - started > args.seconds:
                    break
    finally:
        await producer.stop()
        print(f"done: {sent} readings sent, {skipped} not sent", flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        raise SystemExit(0) from None
