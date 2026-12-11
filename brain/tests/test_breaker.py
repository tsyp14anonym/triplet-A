"""The circuit breaker in front of the Guardian: a Guardian that does not answer costs one deadline, not one per reading, and fails closed."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from brain.breaker import GuardianBreaker
from brain.ports import GuardianDown, GuardianUnavailable

READING = {"sensor_id": "wl-01", "sequence_no": 1}


class Guardian:
    """Answers with what it is told to: a verdict, a plain "no verdict" (unknown), or no answer at all."""

    def __init__(self):
        self.calls, self.next = 0, "down"

    async def get_verdict(self, reading, deadline_s):
        self.calls += 1
        if self.next == "down":
            raise GuardianDown("ConnectError: refused")
        if self.next == "unknown":
            raise GuardianUnavailable("no verdict for wl-01#1: unknown")
        return "verdict"

    async def is_quarantined(self, device_id):
        self.calls += 1
        if self.next == "down":
            raise GuardianDown("ConnectError: refused")
        return False


def breaker(inner, events, clock):
    return GuardianBreaker(inner, 3, 5.0, lambda kind, subject, data: events.append((kind, data.get("component"))), now=lambda: clock[0])


async def ask(guard, times=1):
    for _ in range(times):
        with pytest.raises(GuardianUnavailable):
            await guard.get_verdict(READING, 2.0)


async def test_three_unanswered_requests_open_the_breaker_and_it_then_fails_at_once_without_asking():
    inner, events, clock = Guardian(), [], [datetime(2026, 12, 5, tzinfo=UTC)]
    guard = breaker(inner, events, clock)

    await ask(guard, 3)
    await ask(guard, 5)
    with pytest.raises(GuardianDown):
        await guard.is_quarantined("pump-1")  # the gate's question fails closed too

    assert inner.calls == 3 and guard.is_open
    assert events == [("brain.degraded", "guardian")]


async def test_after_the_cool_down_one_question_goes_through_and_an_answer_closes_the_breaker():
    inner, events, clock = Guardian(), [], [datetime(2026, 12, 5, tzinfo=UTC)]
    guard = breaker(inner, events, clock)
    await ask(guard, 3)

    clock[0] += timedelta(seconds=5)
    await ask(guard)  # the probe: still down, so the breaker opens again for another cool-down, without a second "degraded"
    await ask(guard)
    assert inner.calls == 4 and events == [("brain.degraded", "guardian")]

    clock[0] += timedelta(seconds=5)
    inner.next = "verdict"
    assert await guard.get_verdict(READING, 2.0) == "verdict"
    assert not guard.is_open and events == [("brain.degraded", "guardian"), ("brain.recovered", "guardian")]


async def test_no_verdict_for_a_reading_is_an_answer_and_never_opens_the_breaker():
    # The real Guardian has no verdict for an emergency call: counting those would blank out the readings it does judge.
    inner, events, clock = Guardian(), [], [datetime(2026, 12, 5, tzinfo=UTC)]
    inner.next = "unknown"
    guard = breaker(inner, events, clock)

    await ask(guard, 10)

    assert inner.calls == 10 and not guard.is_open and events == []


async def test_the_v1_adapter_tells_no_answer_from_no_verdict():
    from tests.test_guardian_v1 import adapter

    def refused(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(GuardianDown):
        await adapter(refused).get_verdict(READING, 0.1)
    with pytest.raises(GuardianUnavailable) as plain:
        await adapter(lambda request: httpx.Response(200, json={"status": "unknown", "reasons": []})).get_verdict(READING, 0.05)
    assert not isinstance(plain.value, GuardianDown)


async def test_a_brain_whose_guardian_is_down_stops_asking_it_and_acts_on_nothing():
    from brain.scenario import load_scenario
    from tests.test_scenarios import play

    down = Guardian()

    def unplug(service):
        service.guardian._inner = down  # behind the breaker the runtime put in front of the Guardian

    result = await play(load_scenario("t14"), on_service=unplug)

    readings = len(result.sink.of("brain.reading.received"))
    assert down.calls < readings  # asked 3 times, then once per cool-down, not once per reading
    assert {e.data["status"] for e in result.sink.of("brain.verdict.received")} == {"unavailable"}
    assert [e.data["component"] for e in result.sink.of("brain.degraded")] == ["guardian"]
    assert not [c for c in result.actuator_calls if c["call"]["action"] == "dispatch_unit"]
