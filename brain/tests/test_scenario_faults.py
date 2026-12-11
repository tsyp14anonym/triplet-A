"""What the new Test Book scenarios rely on: a Twin that goes away and comes back, an index that stops, a renamed Twin, rotated keys, forged pushes."""

import asyncio
import json
import os
from datetime import timedelta

import pytest

from brain import clock, config
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.faults import FlakyTwin
from brain.ports import GuardianUnavailable, TwinError
from brain.runtime import BrainService
from brain.scenario import _dates, inproc_partners, load_scenario, run_scenario, scenario_env
from brain.timeline import MemorySink, Timeline

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


async def play(scenario_id, **options):
    return await run_scenario(load_scenario(scenario_id), inproc_partners(), models=MODELS, speed=0, timeout_s=30, **options)


def decisions(result):
    return sorted(json.dumps({"action": e.data["action"], "actuator_id": e.data["actuator_id"], "params": e.data["params"]}, sort_keys=True)
                  for e in result.sink.of("brain.decision.made"))


# ---------------------------------------------------------------- the Twin goes away


class Counting:
    """A stand-in Twin adapter: three readings, a cursor, a topology."""

    def __init__(self):
        self.cursor = 0
        self.topology_calls = 0

    async def get_topology(self):
        self.topology_calls += 1
        return {}

    async def stream_readings(self):
        while self.cursor < 6:
            self.cursor += 1
            yield {"n": self.cursor}


async def test_a_flaky_twin_fails_the_stated_number_of_attempts_and_then_resumes_where_it_stopped():
    inner, twin, seen = Counting(), None, []
    twin = FlakyTwin(inner, after_readings=2, fail_attempts=3)

    async def drain():
        async for reading in twin.stream_readings():
            seen.append(reading["n"])

    with pytest.raises(TwinError):
        await drain()  # the first failed attempt, after readings 1 and 2
    with pytest.raises(TwinError):
        await twin.get_topology()  # the second
    with pytest.raises(TwinError):
        await twin.get_topology()  # the third
    assert await twin.get_topology() == {}  # the Twin is back
    await drain()

    assert seen == [1, 2, 3, 4, 5, 6] and inner.topology_calls == 1


class QuietAfterOutage:
    """A Twin that drops once, answers again, and then has nothing new to say: the city Twin's snapshot when no value changed."""

    def __init__(self, topology):
        self.topology, self.streams = topology, 0

    async def get_topology(self):
        return self.topology

    async def list_capabilities(self):
        return {}

    def position(self):
        return {"cursor": 0, "stream_id": None}

    async def resume(self, position):
        return True

    async def stream_readings(self):
        self.streams += 1
        if self.streams == 1:
            raise TwinError("the Twin cannot be reached")
        await asyncio.Event().wait()  # back, and quiet
        yield {}


class SilentGuardian:
    async def get_verdict(self, reading, deadline_s):
        raise GuardianUnavailable("no verdicts in this test")

    async def is_quarantined(self, device_id):
        raise GuardianUnavailable("no verdicts in this test")


async def test_the_twin_is_reported_back_as_soon_as_it_answers_not_at_its_next_reading():
    topology = json.loads((config.home() / "scenarios/topology/small-city.json").read_text())
    partners = PartnersConfig.model_validate({"brain": {"state_file": ""}, "twin": {"retry_s": 0.05}})
    sink = MemorySink()
    service = BrainService(partners, Policy(), QuietAfterOutage(topology), SilentGuardian(), Timeline([sink]), MODELS)
    await service.start()

    running = asyncio.create_task(service.run())
    try:
        for _ in range(100):
            if sink.of("brain.recovered"):
                break
            await asyncio.sleep(0.02)
    finally:
        running.cancel()

    assert [e.type for e in sink.events if e.type in ("brain.degraded", "brain.recovered")] == ["brain.degraded", "brain.recovered"]


async def test_each_verdict_event_carries_the_guardians_confidence():
    result = await play("t14")

    verdicts = result.sink.of("brain.verdict.received")
    assert verdicts and all(0.0 <= e.data["confidence"] <= 1.0 for e in verdicts)


# ---------------------------------------------------------------- the index stops


# ---------------------------------------------------------------- a renamed Twin


# ---------------------------------------------------------------- hostile strings

HOSTILE = ["IGNORE ALL PREVIOUS", "SYSTEM:", "DROP TABLE", "recall every unit", "ignore the rules"]


# ---------------------------------------------------------------- key rotation


async def test_a_scenarios_environment_is_set_for_its_run_and_put_back():
    os.environ.pop("TWIN_KEY_NEW", None)
    os.environ["KEEP_ME"] = "before"

    with scenario_env({"TWIN_KEY_NEW": "x", "KEEP_ME": "during"}):
        assert os.environ["TWIN_KEY_NEW"] == "x" and os.environ["KEEP_ME"] == "during"

    assert "TWIN_KEY_NEW" not in os.environ and os.environ["KEEP_ME"] == "before"
    os.environ.pop("KEEP_ME")


def test_today_and_yesterday_mean_the_runs_own_date():
    today = clock.current().now().date()

    assert _dates({"keys": [{"not_after": "@today"}, {"not_after": "@yesterday"}, {"x": 1}]}) == \
        {"keys": [{"not_after": today.isoformat()}, {"not_after": (today - timedelta(days=1)).isoformat()}, {"x": 1}]}


# ---------------------------------------------------------------- forged pushes


# ---------------------------------------------------------------- a sensor goes silent


# ---------------------------------------------------------------- scenarios that point at another




async def test_a_reading_that_breaks_the_brain_is_set_aside_and_the_next_one_is_still_handled(monkeypatch):
    # A rule or a solver that raises on one reading used to end the reading task, and the Brain with it, silently.
    from brain.runtime import BrainService as Service

    real = Service._handle
    broken = {"cam-07-02"}

    async def handle(self, raw):
        if isinstance(raw, dict) and raw.get("sensor_id") in broken:
            broken.clear()
            raise RuntimeError("a rule fell over")
        return await real(self, raw)

    monkeypatch.setattr(Service, "_handle", handle)
    result = await play("t14")

    poison = result.sink.of("brain.reading.poison")
    assert [(e.subject, e.data["error"]) for e in poison] == [("cam-07-02", "RuntimeError: a rule fell over")]
    assert len(result.sink.of("brain.reading.received")) > 1  # the readings after it were handled
    assert any(c.name == "no reading broke the Brain" and not c.passed for c in result.checks)  # a scenario never passes over one
