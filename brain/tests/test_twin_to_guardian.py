"""The stand-in publisher: the city Twin's readings in the shape the Guardian's twin_v1 transformer takes."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("twin_to_guardian", ROOT / "scripts" / "twin_to_guardian.py")
bridge = sys.modules["twin_to_guardian"] = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bridge)


def reading(kind, value, sensor="FLOOD-F.1", seq=1796589122440, zone="F", at="2026-12-06T20:32:02.843009+00:00"):
    return {"sensor_id": sensor, "type": kind, "zone_id": zone, "sequence_no": seq, "timestamp": at, "value": value}


def test_a_flood_reading_becomes_a_water_level_in_metres_with_one_float():
    # The Twin sends the depth in millimetres; the Guardian's water_level is metres (0 to 12).
    record = bridge.to_guardian(reading("flood", {"rise_rate": 0.0, "surface_water_depth": 420.0}))

    assert record == {"device_id": "FLOOD-F.1", "device_type": "water_level", "reading_id": "FLOOD-F.1#1796589122440", "value": 0.42, "unit": "m",
                      "ts": "2026-12-06T20:32:02.843009+00:00", "seq": 1796589122440, "location": "F"}


def test_the_record_is_what_the_guardians_twin_transformer_requires():
    # TwinSensorReading: device_id, device_type, reading_id, value (float), unit, ts (with an offset), seq (int); location a dict or a string.
    record = bridge.to_guardian(reading("air", {"air_quality_index": 47.7, "pm10": 17.8}, sensor="AIR-F.1"))

    assert isinstance(record["value"], float) and isinstance(record["seq"], int) and record["ts"].endswith("+00:00")
    assert record["device_type"] == "air_quality" and record["value"] == 47.7 and isinstance(record["location"], str)


def test_a_type_the_guardian_has_no_name_for_keeps_its_name_and_its_first_number():
    record = bridge.to_guardian(reading("pump", {"state": "on", "flow": 3.5}, sensor="PUMP-1"))

    assert record["device_type"] == "pump" and record["value"] == 3.5


def test_a_call_a_reading_with_no_number_and_a_value_that_is_not_finite_are_not_sent():
    assert bridge.to_guardian(reading("emergency_call", {"call_id": "c-1", "category": "fire"})) is None
    assert bridge.to_guardian(reading("pump", {"state": "on"})) is None
    assert bridge.to_guardian(reading("flood", {"surface_water_depth": float("nan")})) is None
    assert bridge.to_guardian(reading("flood", {"surface_water_depth": True})) is None


def test_a_timestamp_with_no_offset_is_taken_as_utc():
    assert bridge.to_guardian(reading("flood", {"surface_water_depth": 1.0}, at="2026-12-06T20:32:02"))["ts"] == "2026-12-06T20:32:02+00:00"


def test_the_bridge_never_listens_for_the_twins_calls(monkeypatch):
    # The Twin pushes its emergency calls to the Brain's address only. A listener in the bridge would take them or fail to bind.
    monkeypatch.chdir(ROOT)

    partners = bridge.read_only_partners("config/partners.city.yaml")

    assert partners.twin.city.listen_port is None
