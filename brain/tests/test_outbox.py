"""The actuator outbox (plan step S2.3): an approved call is on disk before it is sent, so a crash between the two is recovered, never blindly repeated."""

from brain.config import PartnersConfig
from brain.contracts import ActuatorCall, ActuatorResult
from brain.persistence import open_state
from brain.scenario import inproc_partners, load_scenario
from tests.test_gate import make_gate, setup  # noqa: F401 - `setup` is a fixture used below
from tests.test_restart import Life, actuator_log, start_scenario


class Killed(BaseException):
    """The process dies here: nothing after it runs, and nothing more is saved."""


def test_an_outbox_row_is_committed_on_its_own_without_the_readings_journal(state_at):
    state = open_state(state_at("s.sqlite"))
    state.record("reading", {"id": "r1"})  # half a reading: not saved
    state.outbox_put("tok-1", "inc-1|dispatch_unit|police|respond|z1", "2999-01-01T00:00:00+00:00", {"decision_id": "dec-0001"})
    state.outbox_put("tok-2", "inc-1|broadcast_alert|z1", "2999-01-01T00:00:00+00:00", {"decision_id": "dec-0002"})
    state.outbox_mark("tok-2", "sent")
    state.close()

    again = open_state(state_at("s.sqlite"))
    assert again.load() is None  # the half-handled reading is not part of the state
    rows = again.outbox_open()
    assert [(r["token"], r["state"], r["entry"]["decision_id"]) for r in rows] == [("tok-1", "pending", "dec-0001"), ("tok-2", "sent", "dec-0002")]
    again.outbox_mark("tok-1", "acked")
    assert [r["token"] for r in again.outbox_open()] == ["tok-2"]
    again.save({"meta": {"saved_at": "x"}})
    again.clear()
    assert again.outbox_open() == []


async def test_a_retry_carries_the_same_token_and_a_released_key_gets_a_new_one(setup):
    class LostAnswer:  # the call reaches the Twin, the answer does not reach the Brain
        def __init__(self) -> None:
            self.calls: list[ActuatorCall] = []
            self.lose = True

        async def call_actuator(self, call: ActuatorCall) -> ActuatorResult:
            self.calls.append(call)
            if self.lose:
                raise ConnectionError("answer lost")
            return ActuatorResult(status="dispatched", unit_id="unit-p-01")

    world, _, _, proposal = setup
    twin = LostAnswer()
    gate = make_gate(world, twin)
    first = await gate.check(proposal)
    try:
        await gate.execute(first.approval_id)
    except ConnectionError:
        pass
    twin.lose = False
    again = await gate.check(proposal)
    await gate.execute(again.approval_id)
    assert first.token == again.token and twin.calls[0].nonce == twin.calls[1].nonce == first.token

    gate.release(again.idempotency_key)  # the unit came back: a new dispatch is a new call
    third = await gate.check(proposal)
    assert third.token != first.token


def test_the_guardian_call_id_is_the_same_for_every_attempt_of_one_call():
    from datetime import UTC, datetime

    from brain.adapters.guardian_v1 import to_guardian_call

    def call(nonce, at):
        return ActuatorCall(actuator_id="v", action="set_valve_state", params={"valve_id": "v", "state": "open"}, justification="j",
                            trust_ref="verdict-1", nonce=nonce, issued_at=datetime(2026, 12, 5, 0, 0, at, tzinfo=UTC))

    assert to_guardian_call(call("tok-a", 1))["call_id"] == to_guardian_call(call("tok-a", 9))["call_id"]  # a retry, signed again later
    assert to_guardian_call(call("tok-a", 1))["call_id"] != to_guardian_call(call("tok-b", 1))["call_id"]


def _kill_on(life: Life, event_type: str) -> None:
    class Kill:
        def write(self, event):
            if event.type == event_type:
                raise Killed
    life.service.timeline.sinks.append(Kill())


async def _first_life_killed(twin_server, guardian_client, path, how: str, partners=None) -> None:
    async with Life(twin_server, guardian_client, path, partners) as first:
        await first.handle(5)
        if how == "before_send":
            _kill_on(first, "brain.action.requested")  # the row is written, the call not yet sent
        else:
            async def dies_mid_send(call):
                raise Killed
            first.service._actuation.gate.twin.call_actuator = dies_mid_send  # marked sent; whether it arrived nobody knows
        try:
            await first.handle(6)  # the sighting that sends the pursuit
        except Killed:
            pass


async def test_a_call_written_but_not_sent_before_a_crash_is_sent_exactly_once_after_it(state_at):
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        await _first_life_killed(twin_server, guardian_client, state_at("brain.sqlite"), "before_send")
        assert await actuator_log(twin_server) == []

        async with Life(twin_server, guardian_client, state_at("brain.sqlite")) as second:
            recovered = second.sink.of("brain.outbox.recovered")
            await second.service.run_until_quiet()
            left = second.state.outbox_open()

        assert [(e.data["was"], e.data["action"]) for e in recovered] == [("pending", "dispatch_unit")]
        log = await actuator_log(twin_server)
        assert log.count("dispatched") == 3 and "duplicate" not in log  # one pursuit, two perimeter units: nothing twice
        pursuits = [e for e in second.sink.of("brain.decision.made") if e.data["params"].get("mode") == "pursuit"]
        assert len(pursuits) == 1
        assert left == []


async def test_a_row_past_its_time_to_live_is_dropped_not_sent(state_at):
    short = PartnersConfig.model_validate({"brain": {"outbox_ttl_s": 0}})
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        await _first_life_killed(twin_server, guardian_client, state_at("brain.sqlite"), "before_send", short)

        async with Life(twin_server, guardian_client, state_at("brain.sqlite")) as second:
            recovered = second.sink.of("brain.outbox.recovered")
            assert await actuator_log(twin_server) == []  # nothing sent at restore
            await second.service.run_until_quiet()

        assert recovered[0].data["state"] == "expired" and "time to live" in recovered[0].data["then"]
        log = await actuator_log(twin_server)
        assert log.count("dispatched") == 3 and "duplicate" not in log  # the reading, delivered again, decides afresh


async def test_a_call_that_may_have_reached_a_twin_that_cannot_be_asked_is_not_sent_again(state_at):
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        await _first_life_killed(twin_server, guardian_client, state_at("brain.sqlite"), "mid_send")

        async with Life(twin_server, guardian_client, state_at("brain.sqlite")) as second:
            recovered = second.sink.of("brain.outbox.recovered")
            await second.service.run_until_quiet()

        assert recovered[0].data["was"] == "sent" and recovered[0].data["state"] == "dropped"
        assert "no way to check" in recovered[0].data["then"]
        pursuits = [e for e in second.sink.of("brain.decision.made") if e.data["params"].get("mode") == "pursuit"]
        assert pursuits == []  # the key stays spent: never a blind resend
        assert "brain.action.repeated" in second.sink.types()


async def test_a_call_that_may_have_reached_a_twin_that_keeps_the_fleet_is_checked_on_the_twin_again(state_at):
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        await _first_life_killed(twin_server, guardian_client, state_at("brain.sqlite"), "mid_send")

        second = Life(twin_server, guardian_client, state_at("brain.sqlite"))
        second.twin.keeps_fleet = True  # like the city Twin: its adapter lists the open requests before it answers any
        async with second:
            recovered = second.sink.of("brain.outbox.recovered")
            await second.service.run_until_quiet()

        assert recovered[0].data["was"] == "sent" and "checked on the Twin" in recovered[0].data["then"]
        pursuits = [e for e in second.sink.of("brain.decision.made") if e.data["params"].get("mode") == "pursuit"]
        assert len(pursuits) == 1
        log = await actuator_log(twin_server)
        assert "duplicate" not in log


def _actuation(world, gate, state, sink):
    from brain.departments import load_manifest
    from brain.graph.actuation import Actuation
    from brain.timeline import Timeline

    police = load_manifest("police")
    return Actuation(world.store, gate, Timeline([sink]), police, "hash", manifests={"POLICE": police}, outbox=state)


async def test_a_pending_call_goes_back_through_the_gate_and_out_with_its_own_token(setup, state_at):
    from brain.graph.actuation import gate_proposals, recover_outbox
    from brain.timeline import MemorySink
    from tests.test_gate import RecordingTwin

    world, _, _, proposal = setup
    state = open_state(state_at("s.sqlite"))
    before = _actuation(world, make_gate(world, RecordingTwin()), state, MemorySink())
    approvals, _ = await gate_proposals(before, [proposal.model_dump(mode="json")], [], "t")  # approved, then the process died

    twin, sink = RecordingTwin(), MemorySink()
    after = _actuation(world, make_gate(world, twin), state, sink)  # a new process: a gate that remembers nothing
    assert await recover_outbox(after, check_on_twin=False) == 1
    assert [c.nonce for c in twin.calls] == [approvals[0]["token"]]  # sent once, as the same call
    assert sink.of("brain.outbox.recovered")[0].data["then"] == "back through the gate" and state.outbox_open() == []
    assert not (await after.gate.check(proposal)).allowed  # and its key is spent


async def test_an_unanswered_call_on_a_twin_that_cannot_be_asked_keeps_its_key_spent(setup, state_at):
    from brain.graph.actuation import gate_proposals, recover_outbox
    from brain.timeline import MemorySink
    from tests.test_gate import RecordingTwin

    world, _, _, proposal = setup
    state = open_state(state_at("s.sqlite"))
    before = _actuation(world, make_gate(world, RecordingTwin()), state, MemorySink())
    approvals, _ = await gate_proposals(before, [proposal.model_dump(mode="json")], [], "t")
    state.outbox_mark(approvals[0]["token"], "sent")  # the call went out; the answer never came back

    twin = RecordingTwin()
    after = _actuation(world, make_gate(world, twin), state, MemorySink())
    await recover_outbox(after, check_on_twin=False)
    decision = await after.gate.check(proposal)
    assert twin.calls == [] and not decision.allowed and decision.check == "idempotency"
