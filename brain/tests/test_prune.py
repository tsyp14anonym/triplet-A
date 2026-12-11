"""The City Graph forgets old readings nothing refers to, so a Brain that runs for days does not grow without end."""

from datetime import UTC, datetime, timedelta

from brain.citygraph import MemoryGraphStore
from brain.contracts import Incident, SensorReading, TrustVerdict, VerdictStatus

T0 = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)


def city():
    store = MemoryGraphStore()
    store.load_topology({"zones": [{"id": "zone-01", "name": "One"}, {"id": "zone-02", "name": "Two"}], "adjacency": [["zone-01", "zone-02"]],
                         "sensors": [{"id": "s-1", "zone_id": "zone-01", "type": "water_level"}]})
    return store


def add(store, n, minutes):
    at = T0 + timedelta(minutes=minutes)
    reading = SensorReading(contract_version="2026-09-17", sensor_id="s-1", type="water_level", zone_id="zone-01", timestamp=at, sequence_no=n, value={"level_m": 0.2})
    store.add_reading(reading, TrustVerdict(verdict_id=f"v-{n}", reading_ref={"sensor_id": "s-1", "sequence_no": n}, status=VerdictStatus.TRUSTED,
                                            issued_at=at, expires_at=at + timedelta(seconds=30)))
    return reading.reading_id


def test_readings_older_than_the_horizon_that_nothing_cites_are_forgotten_with_their_verdicts():
    store = city()
    old, recent = add(store, 1, 0), add(store, 2, 100)

    gone = store.prune(T0 + timedelta(minutes=60))

    assert gone == 1 and store.reading(old) is None and store.verdict_of(old) is None
    assert store.reading(recent) is not None and store.verdict_of(recent) is not None
    assert ("verdict", "v-1") not in store.g and ("verdict", "v-2") in store.g


def test_a_reading_an_incident_holds_as_evidence_is_kept_however_old():
    store = city()
    evidence, other = add(store, 1, 0), add(store, 2, 1)
    store.add_incident(Incident(incident_id="inc-1", type="flood", zone_id="zone-01", occurred_at=T0, evidence=[evidence]))
    store.link_evidence(evidence, "inc-1")

    store.prune(T0 + timedelta(minutes=60))

    assert store.reading(evidence) is not None and store.reading(other) is None


def test_an_old_sighting_is_forgotten_and_a_recent_one_is_kept():
    from brain.contracts import CitizenActivity

    store = city()
    for n, minutes in ((1, 0), (2, 100)):
        at = T0 + timedelta(minutes=minutes)
        reading = SensorReading(contract_version="2026-09-17", sensor_id="cit-1", type="citizen_activity", zone_id="zone-01", timestamp=at, sequence_no=n,
                                value={"citizen_id": "p-1", "zone_id": "zone-01", "activity": "walking", "speed_kmh": 4.0})
        store.add_reading(reading, TrustVerdict(verdict_id=f"c-{n}", reading_ref={"sensor_id": "cit-1", "sequence_no": n}, status=VerdictStatus.TRUSTED, issued_at=at))
        store.add_sighting(reading, CitizenActivity.model_validate(reading.value))

    store.prune(T0 + timedelta(minutes=60))

    assert [s.time for s in store.sightings("p-1")] == [T0 + timedelta(minutes=100)]


def test_pruning_with_nothing_old_changes_nothing():
    store = city()
    add(store, 1, 100)

    assert store.prune(T0) == 0 and store.reading("s-1#1") is not None
