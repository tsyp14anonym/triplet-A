"""Actuation off the reading path (plan step S1.5): a slow Twin delays the calls it is asked, not the readings and other incidents."""

import asyncio
import time

from brain.config import PartnersConfig
from brain.scenario import load_scenario
from tests.test_conditions import call, scenario
from tests.test_scenarios import failed, play

LANE = PartnersConfig.model_validate({"brain": {"actuation_lane": True}})


class SlowTwin:
    """Every actuator call takes `delay_s`, and the calls in flight at once are counted per incident and unit type."""

    def __init__(self, inner, delay_s=0.5) -> None:
        self.inner, self.delay_s = inner, delay_s
        self.active: dict[tuple, int] = {}
        self.peak: dict[tuple, int] = {}
        self.most_at_once = 0

    def __getattr__(self, name):
        return getattr(self.inner, name)

    async def call_actuator(self, envelope):
        kind = (envelope.params.get("incident_id"), envelope.params.get("unit_type") or envelope.action)
        self.active[kind] = self.active.get(kind, 0) + 1
        self.peak[kind] = max(self.peak.get(kind, 0), self.active[kind])
        self.most_at_once = max(self.most_at_once, sum(self.active.values()))
        try:
            await asyncio.sleep(self.delay_s)
            return await self.inner.call_actuator(envelope)
        finally:
            self.active[kind] -= 1


class Clocked:
    def __init__(self) -> None:
        self.times: list[tuple[float, object]] = []

    def write(self, event) -> None:
        self.times.append((time.monotonic(), event))


def _slow(holder):
    def hook(service):
        holder["twin"] = service.twin = SlowTwin(service.twin)
    return hook


async def test_two_fires_at_once_each_get_their_first_unit_within_a_second_on_a_slow_twin():
    fires = [{**call(100, "fire", f"call-{zone}-{n}", zone), "value": {"call_id": f"c-{zone}-{n}", "category": "fire"}}
             for zone in ("zone-06", "zone-02") for n in (1, 2)]
    clocked, holder = Clocked(), {}

    result = await play(scenario(fires), partners=LANE, extra_sinks=[clocked], on_service=_slow(holder))

    assert all(c.passed for c in result.checks[:2]), failed(result)  # finished, and no reading broke the Brain
    start = next(t for t, e in clocked.times if e.type == "brain.reading.received")
    first = {}
    for t, e in clocked.times:
        if e.type == "brain.action.result" and e.data.get("status") == "dispatched":
            first.setdefault(e.subject, t - start)
    assert len(first) == 2, first  # both fires
    assert all(seconds < 1.0 for seconds in first.values()), first
    assert holder["twin"].most_at_once >= 2  # the incidents' calls were in flight together


async def test_calls_of_one_incident_and_one_unit_type_never_overlap(world):
    from brain.contracts import ActuatorCall, ActuatorResult
    from brain.departments import load_manifest
    from brain.graph.actuation import Actuation, Lane, execute_approvals
    from brain.timeline import MemorySink, Timeline

    class Twin:
        async def call_actuator(self, envelope):
            return ActuatorResult(status="dispatched", unit_id=f"unit-{envelope.params['zone_id']}")

    class Gate:  # approves nothing itself: these calls were approved already
        def __init__(self, twin, approvals):
            self.twin, self.calls = twin, {a["approval_id"]: a["proposal"] for a in approvals}

        async def execute(self, approval_id):
            p = self.calls.pop(approval_id)
            envelope = ActuatorCall(actuator_id=p["actuator_id"], action=p["action"], params=p["params"], justification="j", trust_ref="v")
            return envelope.model_dump(mode="json"), await self.twin.call_actuator(envelope)

    def approval(n, unit_type, zone):
        params = {"unit_type": unit_type, "zone_id": zone, "incident_id": "inc-0001"}
        return {"decision_id": f"dec-{n}", "approval_id": f"a-{n}", "token": f"t-{n}",
                "proposal": {"incident_id": "inc-0001", "action": "dispatch_unit", "actuator_id": f"{unit_type}-dispatch", "params": params, "trust_ref": "v",
                             "department": "POLICE", "tier": "reflex", "justification": "j", "evidence_reading_ids": []}}

    police = [approval(1, "police", "zone-01"), approval(2, "police", "zone-02"), approval(3, "police", "zone-03")]
    ambulance = [approval(4, "ambulance", "zone-01")]
    twin = SlowTwin(Twin(), delay_s=0.05)
    manifest = load_manifest("police")
    act = Actuation(world.store, Gate(twin, police + ambulance), Timeline([MemorySink()]), manifest, "hash", lane=Lane(lambda *a, **k: None))

    # One batch with two police calls and an ambulance, and a second batch of the same incident's police at the same time.
    first, second = await asyncio.gather(execute_approvals(act, [police[0], ambulance[0], police[1]], None), execute_approvals(act, [police[2]], None))

    assert [a["decision_id"] for a in first] == ["dec-1", "dec-4", "dec-2"] and len(second) == 1  # in the order asked
    assert twin.peak[("inc-0001", "police")] == 1  # never two police calls of the incident in flight at once
    assert twin.most_at_once == 2  # but the ambulance went out beside them


async def test_a_deterministic_run_acts_inline_whatever_the_setting():
    from brain.scenario import inproc_partners, run_scenario
    from tests.test_scenarios import MODELS

    inline = await run_scenario(load_scenario("t14"), inproc_partners(), deterministic=True, speed=0, models=MODELS)
    lane = await run_scenario(load_scenario("t14"), inproc_partners(), deterministic=True, speed=0, models=MODELS, partners=LANE)

    def strip(result):
        return [(e.type, e.subject, e.data) for e in result.sink.events if e.type != "brain.started"]

    assert strip(inline) == strip(lane)


async def test_calls_a_stopping_brain_did_not_send_stay_pending_and_go_out_once_after_the_restart(tmp_path):
    from brain.scenario import inproc_partners
    from tests.test_restart import Life, actuator_log, start_scenario

    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        async with Life(twin_server, guardian_client, tmp_path / "brain.sqlite", LANE) as first:
            await first.handle(5)
            first.service.stop()  # SIGTERM: the lane sends nothing more
            await first.handle(6)  # the pursuit is approved, and the reading saved, but the call is not sent
            await first.service._actuation.lane.drain()
            pending = first.state.outbox_open()
        assert await actuator_log(twin_server) == []
        assert pending and all(row["state"] == "pending" for row in pending)

        async with Life(twin_server, guardian_client, tmp_path / "brain.sqlite", LANE) as second:
            recovered = second.sink.of("brain.outbox.recovered")
            await second.service._actuation.lane.drain()
            at_restore = [e.data["status"] for e in second.sink.of("brain.action.result")]
            await second.service.run_until_quiet()

        assert [(e.data["was"], e.data["state"]) for e in recovered] == [("pending", "rechecked")] * len(pending)
        assert at_restore.count("dispatched") >= 1  # out from the outbox before any new reading
        sent = [e.data["params"].get("mode") for e in second.sink.of("brain.action.requested") if e.data["action"] == "dispatch_unit"]
        assert sent.count("pursuit") == 1  # sent once, by the restored outbox: the saved reading is not delivered again
        log = await actuator_log(twin_server)
        assert "duplicate" not in log and "rejected" not in log
