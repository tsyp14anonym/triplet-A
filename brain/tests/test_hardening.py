"""Hardening: the gate's later refusals, a guarded Twin reset, bounded growth and a log that rotates."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from brain.config import GatePolicy, Policy
from brain.contracts import CctvAnomaly, TimelineEvent, VerdictStatus, utcnow
from brain.departments.builder import Deliberations
from brain.graph.actuation import Lane
from brain.runtime import BrainService
from brain.timeline import JsonlSink, MemorySink, verify_chain
from brain.triage import Triage
from tests.test_gate import RecordingTwin, StubGuardian, make_gate, setup  # noqa: F401 - `setup` is a fixture


async def test_an_incident_the_store_never_saw_is_refused_but_a_recall_is_not(setup):  # noqa: F811
    world, gate, _, proposal = setup
    unknown = proposal.model_copy(update={"incident_id": "inc-9999", "params": {**proposal.params, "incident_id": "inc-9999"}})

    refused = await gate.check(unknown)
    recall = proposal.model_copy(update={"incident_id": "inc-9999", "action": "recall_unit", "params": {"unit_id": "unit-p-01", "incident_id": "inc-9999"}})
    gate.capabilities.add("recall_unit")

    assert (refused.allowed, refused.check) == (False, "incident")
    assert (await gate.check(recall)).check != "incident"
    assert (await gate.check(proposal)).allowed  # the same call for the known incident is fine


async def test_evidence_from_a_zone_far_from_the_target_is_refused(setup):  # noqa: F811
    world, gate, _, proposal = setup
    far = [world.reading(f"cam-09-0{n}", "cctv_anomaly", "zone-01", {"anomaly_type": "x", "confidence": 0.9}, 12) for n in (1, 2)]
    refused = await gate.check(proposal.model_copy(update={"evidence_reading_ids": far, "trust_ref": world.store.verdict_of(far[0]).verdict_id,
                                                           "params": {**proposal.params, "zone_id": "zone-12"}}))

    assert (refused.allowed, refused.check) == (False, "evidence") and "hops" in refused.reason
    assert (await make_gate(world, policy=GatePolicy(evidence_zone_hops=None)).check(proposal)).allowed


async def test_a_direct_reading_replaces_the_second_source_only_where_the_policy_lists_it(setup):  # noqa: F811
    world, gate, _, proposal = setup
    crime = proposal.evidence_reading_ids[0]
    alone = proposal.model_copy(update={"evidence_reading_ids": [crime], "direct_reading_id": crime, "params": {**proposal.params, "zone_id": "zone-07", "mode": "respond", "target_id": None}})

    assert (await make_gate(world).check(alone)).allowed
    refused = await make_gate(world, policy=GatePolicy(direct_evidence=[])).check(alone)
    assert (refused.allowed, refused.check) == (False, "evidence")


async def test_a_verdict_with_no_expiry_runs_out_and_the_cap_can_be_switched_off(setup):  # noqa: F811
    world, gate, _, proposal = setup
    for reading_id in proposal.evidence_reading_ids:
        old = world.store.verdict_of(reading_id)
        world.store.replace_verdict(reading_id, old.model_copy(update={"expires_at": None, "issued_at": utcnow() - timedelta(hours=2)}))

    refused = await gate.check(proposal)
    assert (refused.allowed, refused.check) == (False, "trust_ref") and "no expiry" in refused.reason
    assert (await make_gate(world, policy=GatePolicy(verdict_max_age_s=None)).check(proposal)).allowed


async def test_a_call_that_waited_is_checked_again_before_it_is_sent(setup):  # noqa: F811
    world, _, _, proposal = setup
    guardian, twin = StubGuardian(), RecordingTwin()
    gate = make_gate(world, twin, guardian, GatePolicy(recheck_after_s=0))
    decision = await gate.check(proposal)
    guardian.quarantined.add(proposal.actuator_id)  # isolated while the call waited

    try:
        await gate.execute(decision.approval_id)
        raise AssertionError("a quarantined actuator was driven")
    except PermissionError as error:
        assert "quarantined" in str(error)
    assert twin.calls == []

    again = make_gate(world, twin, StubGuardian(), GatePolicy(recheck_after_s=0))
    decision = await again.check(proposal)
    first = proposal.evidence_reading_ids[0]
    world.store.replace_verdict(first, world.store.verdict_of(first).model_copy(update={"status": VerdictStatus.UNTRUSTED}))
    try:
        await again.execute(decision.approval_id)
        raise AssertionError("a verdict set aside still sent the call")
    except PermissionError:
        pass
    assert twin.calls == []


def _fake_service(world, incidents, **brain):
    probe = world.store
    return SimpleNamespace(triage=SimpleNamespace(incidents=incidents), store=probe, _reset_at=-1e9,
                           partners=SimpleNamespace(brain=SimpleNamespace(reset_min_interval_s=brain.get("gap", 10.0))),
                           timeline=SimpleNamespace(emit=lambda *a, **k: None), bus=SimpleNamespace(publish=lambda *a: _done()))


async def _done():
    return None


async def test_a_twin_reset_with_a_unit_out_or_too_soon_is_refused_and_asks_a_person(world):
    crime = world.crime()
    world.store.commit_unit("police-dispatch-05", "unit-p-01", incident_id=crime.incident_id)
    service = _fake_service(world, {crime.incident_id: crime})

    _, why = await BrainService.twin_reset(service, "run 2")

    assert why == "actions_out" and crime.status == "open"
    world.store.release_unit("unit-p-01")
    assert (await BrainService.twin_reset(service, "run 2"))[1] == "rate_limited"
    service._reset_at = -1e9
    service.triage = SimpleNamespace(incidents=service.triage.incidents, close=lambda i, o: setattr(crime, "status", "closed") or crime)
    service.store = SimpleNamespace(units_out=world.store.units_out, close_incident=lambda c: None)
    assert await BrainService.twin_reset(service, "run 2") == (["inc-0001"], None)


async def test_the_edge_refuses_a_reset_push_and_the_route_answers_429_for_a_second(tmp_path):
    import httpx

    from brain.api import Hub, create_app
    from brain.config import PartnersConfig
    from tests.test_api import MODELS  # noqa: F401

    hub = Hub(PartnersConfig(), Policy(), MODELS, mocks="inproc", log_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        await client.post("/api/scenarios/t14/run", params={"speed": 0})
        await hub.wait()
        hub.service.timeline.sinks = [MemorySink(), hub.broadcaster]  # the run's log file is closed; a live Brain's never is
        push = {"specversion": "1.0", "id": "twin-1", "source": "twin", "type": "twin.live_reset", "subject": "run 2"}

        assert (await client.post("/api/events", json=push)).status_code == 202
        assert (await client.post("/api/events", json=push)).status_code == 429


def _crime(world, n):
    at = datetime(2026, 11, 2, 14, 0, tzinfo=UTC) + timedelta(seconds=n * 1000)  # past the merge window: each one a new incident
    reading = world.store.reading(world.reading("cam-07-02", "cctv_anomaly", "zone-07", {"anomaly_type": "robbery", "confidence": 0.9}, n * 1000))
    return reading, CctvAnomaly(anomaly_type="robbery", confidence=0.9), at


async def test_what_only_grew_stays_bounded_over_thousands_of_readings(world):
    triage = Triage(Policy(), world.store)
    gate = make_gate(world)
    lane, deliberations = Lane(lambda *a, **k: None), Deliberations(None, SimpleNamespace(llm=None), SimpleNamespace(emit=lambda *a, **k: None), 1.0)
    service = SimpleNamespace(triage=triage, store=world.store, deliberations=deliberations, _actuation=SimpleNamespace(gate=gate, lane=lane))
    keep_s, peak = 3600, 0
    for n in range(1, 3001):
        reading, value, at = _crime(world, n)
        _, opened = triage.on_reading(reading, value)
        incident = opened.incident_id
        gate._used.add(f"{incident}|dispatch_unit|police|respond|zone-07")
        gate._per_incident[incident] = 1
        lane.lock(incident, "police")
        deliberations._done.add((incident, "cit-1", "plan", 0))
        deliberations._taken.add((incident, "cit-1", "plan", 0))
        triage.close(incident, "cleared")
        if n % 50 == 0:
            BrainService._forget_closed(service, world.store.latest_at - timedelta(seconds=keep_s))
        peak = max(peak, len(triage.incidents))

    assert peak < 150 and len(triage.incidents) < 150
    assert len(gate._used) == len(gate._per_incident) == len(lane._locks) == len(deliberations._done) == len(deliberations._taken) < 150
    assert world.store.incident("inc-0001") is None and world.store.incident("inc-3000") is not None


async def test_an_incident_with_a_unit_out_is_kept_whatever_its_age(world):
    triage = Triage(Policy(), world.store)
    reading, value, _ = _crime(world, 1)
    _, opened = triage.on_reading(reading, value)
    triage.close(opened.incident_id, "cleared")
    world.store.commit_unit("police-dispatch-05", "unit-p-01", incident_id=opened.incident_id)

    assert triage.evict(utcnow() + timedelta(days=9999)) == []
    world.store.release_unit("unit-p-01")
    assert triage.evict(utcnow() + timedelta(days=9999)) == [opened.incident_id]


def _event(n):
    return TimelineEvent(type="brain.test", subject=f"s{n}", data={"n": n}, time=datetime(2026, 11, 5, 10, 0, 0, tzinfo=UTC))


def test_resume_appends_and_never_rewrites_the_log(tmp_path):
    log = tmp_path / "a.jsonl"
    first = JsonlSink(log)
    for n in range(3):
        first.write(_event(n))
    first.close()
    before = log.read_bytes()
    with log.open("ab") as file:
        file.write(b'{"type": "brain.test", "sub')  # a crash cut the last line short

    again = JsonlSink(log, resume=True)
    assert log.read_bytes() == before  # the torn tail is gone and nothing else moved
    again.write(_event(3))
    again.close()

    assert log.read_bytes().startswith(before) and verify_chain(log) == (True, "4 records, chain intact")


def test_a_rotated_log_carries_the_chain_over_and_verifies(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIN_HMAC_SECRET", "rotation-secret")
    log = tmp_path / "a.jsonl"
    sink = JsonlSink(log, rotate_bytes=1200)
    for n in range(20):
        sink.write(_event(n))
    sink.close()

    parts = sorted(tmp_path.glob("a.jsonl.*[0-9]"))
    assert len(parts) >= 2 and all(verify_chain(p)[0] for p in parts)
    assert json.loads(log.read_text().splitlines()[0])["type"] == "brain.log.rotated"
    ok, message = verify_chain(log)
    assert ok, message
    from brain.timeline import verify_head
    assert verify_head(log, "rotation-secret")[0] == "ok" and verify_head(parts[0], "rotation-secret")[0] == "ok"

    parts[0].write_text(parts[0].read_text().replace('"n": 0', '"n": 7'))  # change an old segment: the newest no longer verifies
    assert not verify_chain(log)[0]


def test_rotation_is_off_by_default(tmp_path):
    sink = JsonlSink(tmp_path / "a.jsonl")
    for n in range(200):
        sink.write(_event(n))
    sink.close()

    assert list(tmp_path.glob("a.jsonl.*[0-9]")) == []
