"""Readings from the Guardian's `telemetry-validated` (their `Sensor` JSON) as the Twin's stream."""
import json

import pytest

from brain.adapters import KafkaTwinAdapter, open_twin
from brain.adapters.twin_kafka import to_envelope
from brain.config import FieldProfile, KafkaConfig, TwinConfig
from brain.contracts import CONTRACT_VERSION
from brain.perception import Perception


def sensor(seq=1, device="z1-wl-01", value=3.45, **meta):
    """`Sensor.model_dump_json()` of guardian/src/guardian_layer/models/sensor.py, as the Flink job writes it."""
    return {"sensor_id": device, "cluster_id": "water_level", "value": value, "unit": "m", "timestamp": "2026-11-28T10:45:00Z", "reading_id": f"r-{device}-{seq}",
            "status": "ok", "metadata": {"lat": 36.8, "lon": 10.18, "packet_order": seq, "type": "water_level", "upper_range": 12.0, "lower_range": 0.0, "zone_id": "zone-01", **meta},
            "quality_flags": []}


class Feed:
    """A broker that sends what it is given, then ends."""

    def __init__(self, *items):
        self.items = items

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def subscribe(self, topic_filter, qos):
        return None

    async def messages(self):
        for item in self.items:
            yield "", item if isinstance(item, bytes) else json.dumps(item).encode()


def adapter(*items) -> KafkaTwinAdapter:
    return KafkaTwinAdapter("http://twin", KafkaConfig(reorder_ms=50), transport=lambda: Feed(*items))


async def test_their_sensor_becomes_a_brain_reading_in_order():
    got = [r async for r in adapter(sensor(1), sensor(3), sensor(2)).stream_readings()]

    assert [r["sequence_no"] for r in got] == [1, 2, 3]
    assert got[0] == {"contract_version": CONTRACT_VERSION, "sensor_id": "z1-wl-01", "type": "water_level", "zone_id": "zone-01",
                      "timestamp": "2026-11-28T10:45:00Z", "sequence_no": 1, "value": {"value": 3.45, "unit": "m"}, "status": "ok"}


async def test_what_is_not_a_reading_is_dropped_and_counted():
    twin = adapter(b"not json", b"[]", {"sensor_id": "x"}, sensor(1))
    got = [r async for r in twin.stream_readings()]

    assert [r["sequence_no"] for r in got] == [1] and twin.dropped == 3


def test_a_sensor_without_a_zone_still_has_one():
    assert to_envelope(sensor(zone_id=None))["zone_id"] == "unknown"
    assert to_envelope({"sensor_id": "a", "cluster_id": "water_level", "timestamp": "t", "value": 1.0}) is None  # no packet_order


async def test_a_profile_builds_the_fields_the_brain_needs_and_the_reading_is_accepted_unsigned():
    perception = Perception([CONTRACT_VERSION], None, require_signature=False, profiles={"water_level": {"level_m": FieldProfile(**{"from": "value"})}})
    [raw] = [r async for r in adapter(sensor(7, value=4.2)).stream_readings()]

    perceived = perception.ingest(raw)

    assert perceived.reading.sensor_id == "z1-wl-01" and perceived.value.level_m == 4.2


def test_open_twin_picks_it_from_the_config(monkeypatch):
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setenv("KAFKA_BRAIN_PASSWORD", "x")
    config = TwinConfig(adapter="kafka", url="http://twin", require_signature=False)
    assert isinstance(open_twin(config), KafkaTwinAdapter)


def test_unsigned_readings_must_be_said_to_be_unsigned():
    with pytest.raises(ValueError, match="require_signature: false"):
        TwinConfig(adapter="kafka")
