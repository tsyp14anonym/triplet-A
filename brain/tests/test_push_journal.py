"""S2.2: a call the Twin pushed is on disk before the Brain says `accepted`, so a kill between the push and its handling loses nothing."""
import json
import time

import pytest

from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.perception import ContractError, Perception
from brain.persistence import open_state
from brain.ports import GuardianUnavailable
from brain.runtime import BrainService
from brain.timeline import MemorySink, Timeline
from tests.test_twin_city import FakeCity, call, device

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
PARTNERS = PartnersConfig.model_validate({"twin": {"require_signature": False}})
CRASH = ({"id": "INC-0007", "category": "collision", "block": "B.2"}, [{"id": "INC-0007-R1", "kind": "ambulance"}])


class SilentGuardian:
    async def get_verdict(self, reading, deadline_s):
        raise GuardianUnavailable("no verdicts in this test")

    async def is_quarantined(self, device_id):
        return False


class City(FakeCity):
    async def list_capabilities(self):
        return {"dispatch_unit": "dispatch_units"}


class Life:
    """One run of the Brain process; leaving it is a kill: nothing more is saved."""

    def __init__(self, path, frames):
        self.sink, self.state = MemorySink(), open_state(path)
        self.twin = City([[], *frames], state=self.state)  # the first read_all is the topology's: the same, empty, in every life
        self.service = BrainService(PARTNERS, Policy(), self.twin, SilentGuardian(), Timeline([self.sink]), MODELS, state=self.state)

    async def __aenter__(self):
        await self.service.start()
        return self

    async def __aexit__(self, *exc):
        self.state.close()

    async def handle(self, count):
        stream = self.twin.stream_readings()
        for _ in range(count):
            await self.service.handle(await anext(stream))
        await stream.aclose()

    def received(self):
        return [e.subject.split("#")[0] for e in self.sink.of("brain.reading.received")]


async def test_a_call_pushed_but_not_handled_before_a_kill_is_handled_after_the_restart(state_at):
    async with Life(state_at("brain.sqlite"), [[device(7.5)]]) as first:
        await first.handle(1)  # a routine reading, saved
        assert (await first.twin.report_incident(*CRASH))["accepted"]
        # killed here: the call was acknowledged and never handled

    async with Life(state_at("brain.sqlite"), []) as second:
        assert second.sink.of("brain.state.restored")
        await second.handle(1)

    assert second.received() == ["call-INC-0007-R1"]  # RPO 0: the acknowledged call is not lost
    assert "brain.reading.rejected" not in second.sink.types()
    assert second.twin._zone == {"INC-0007": "B"}  # and the adapter knows the case again, so the Twin's close still reaches it


async def test_a_call_pushed_before_a_new_session_saved_anything_is_handled_after_the_restart(state_at):
    async with Life(state_at("brain.sqlite"), []) as first:
        assert (await first.twin.report_incident(*CRASH))["accepted"]
        # killed before any reading was handled: a brand-new session, nothing saved by a reading yet

    async with Life(state_at("brain.sqlite"), []) as second:
        assert second.sink.of("brain.state.restored")
        await second.handle(1)

    assert second.received() == ["call-INC-0007-R1"]


async def test_a_call_handled_and_saved_is_not_handed_over_again_after_the_restart(state_at):
    async with Life(state_at("brain.sqlite"), [[device(7.5)]]) as first:
        await first.twin.report_incident(*CRASH)
        await first.handle(2)  # the call, then the routine reading

    async with Life(state_at("brain.sqlite"), [[device(8.0)]]) as second:
        await second.handle(1)

    assert first.received() == ["call-INC-0007-R1", "AIR-B.1"] and second.received() == ["AIR-B.1"]


async def test_a_close_pushed_but_not_handled_is_passed_on_first_after_the_restart(state_at):
    state = open_state(state_at("brain.sqlite"))
    before = FakeCity(state=state)
    await before.report_incident({"id": "INC-0001", "category": "crime", "block": "B.1"}, [])
    await before.call_actuator(call())
    saved = json.loads(json.dumps(before.position()))
    before.committed()  # the Brain saved the snapshot holding that position
    await before.close_incident("INC-0001", "resolved", 61.0, ["POL-4"])
    state.close()  # killed before the close was handled

    state = open_state(state_at("brain.sqlite"))
    after = FakeCity(state=state)
    await after.report_incident({"id": "INC-0002", "category": "fire", "block": "A.1"}, [{"id": "INC-0002-R1", "kind": "fire"}])  # pushed while starting
    assert await after.resume(saved)

    order = [after._inbox.get_nowait()["sensor_id"] for _ in range(3)]
    assert order == ["unit-POL-4", "case-INC-0001", "call-INC-0002-R1"]  # the recovered close first, as the Twin sent it
    assert "INC-0001" not in after._sent and "INC-0001" not in after._zone  # the close's own effect is replayed too
    state.close()


async def test_a_partly_handled_push_is_passed_on_whole_and_perception_drops_what_it_has_seen(state_at):
    state = open_state(state_at("brain.sqlite"))
    before = FakeCity(state=state)
    await before.report_incident({"id": "INC-0003", "category": "collision", "block": "B.1"},
                                 [{"id": "INC-0003-R1", "kind": "police"}, {"id": "INC-0003-R2", "kind": "ambulance"}])
    stream = before.stream_readings()
    first = await anext(stream)
    perception = Perception(["2026-09-17"], None, False)
    perception.ingest(first)
    saved = json.loads(json.dumps(before.position()))  # saved after the first call, killed before the second
    await stream.aclose()
    state.close()

    state = open_state(state_at("brain.sqlite"))
    after = FakeCity(state=state)
    await after.resume(saved)
    again = [after._inbox.get_nowait() for _ in range(2)]
    assert again[0] == first  # the same reading, its sequence number kept
    with pytest.raises(ContractError):
        perception.ingest(again[0])  # so it is refused as a replay, not handled twice
    assert perception.ingest(again[1]).reading.sensor_id == "call-INC-0003-R2"
    state.close()


async def test_journalling_a_push_adds_about_a_millisecond_to_its_ack(state_at):
    state = open_state(state_at("brain.sqlite"))
    journalled, bare = FakeCity(state=state), FakeCity()

    async def ack_ms(twin):
        times = []
        for n in range(50):
            started = time.perf_counter()
            await twin.report_incident({"id": f"INC-{n}", "category": "collision", "block": "B.1"}, [{"id": f"INC-{n}-R1", "kind": "police"}])
            times.append((time.perf_counter() - started) * 1000)
        return sorted(times)[len(times) // 2]

    added = await ack_ms(journalled) - await ack_ms(bare)
    print(f"added ack latency, median of 50: {added:.3f} ms")
    assert added < 20  # about a millisecond on a quiet disk; loose for a loaded test machine
    state.close()


def test_a_push_commits_only_itself_not_the_facts_of_a_reading_still_in_hand(state_at):
    state = open_state(state_at("brain.sqlite"))
    state.save({"meta": {"saved_at": "2026-12-05T00:00:00+00:00"}})
    state.record("reading", {"id": "r-1"})  # a reading in hand, not saved yet
    state.push({"readings": []}, 0)
    state.close()  # killed

    again = open_state(state_at("brain.sqlite"))
    assert again.load()[1] == []  # the file still describes the Brain after a whole reading
    assert [payload for _, payload in again.pushes()] == [{"readings": []}]
    again.close()


def test_a_live_run_gives_the_city_adapter_the_brains_state_file(state_at):
    from brain.adapters import open_twin
    from brain.config import TwinConfig

    state = open_state(state_at("brain.sqlite"))
    assert open_twin(TwinConfig(adapter="city", url="http://twin:8740/mcp"), state=state)._state is state
    assert open_twin(TwinConfig(adapter="http", url="http://twin:9000"), state=state) is not None  # the others keep no pushes
    state.close()
