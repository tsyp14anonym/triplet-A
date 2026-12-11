"""A Guardian verdict that answers another reading is no verdict for this one."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from brain.config import GuardianConfig
from brain.contracts import ReadingRef, TrustVerdict, VerdictStatus
from brain.runtime import BrainService


def verdict(sensor, seq):
    return TrustVerdict(verdict_id="v", reading_ref=ReadingRef(sensor_id=sensor, sequence_no=seq), status=VerdictStatus.TRUSTED,
                        issued_at=datetime(2026, 1, 1, tzinfo=UTC))


def ask(answer, kind="camera"):
    async def get_verdict(raw, deadline):
        return answer
    me = SimpleNamespace(partners=SimpleNamespace(guardian=SimpleNamespace(mode="rest", verdict_deadline_ms=2000, unjudged_types=["emergency_call"])), guardian=SimpleNamespace(get_verdict=get_verdict),
                         _guardian_up=True, timeline=SimpleNamespace(emit=lambda *a, **k: None))
    reading = SimpleNamespace(sensor_id="cam-1", sequence_no=7, reading_id="cam-1#7", trust=None, type=kind)
    return asyncio.run(BrainService._verdict(me, reading, {}, "t"))


def test_the_answer_for_another_sensor_or_sequence_is_unavailable_not_trusted():
    assert ask(verdict("cam-1", 7)).status == VerdictStatus.TRUSTED
    assert ask(verdict("cam-2", 7)).status == VerdictStatus.UNAVAILABLE
    assert ask(verdict("cam-1", 6)).status == VerdictStatus.UNAVAILABLE


def test_a_type_the_guardian_never_judges_gets_no_verdict_without_asking_or_flagging_an_outage():
    def boom(*a):
        raise AssertionError("asked the Guardian")
    answered = ask(boom, "emergency_call")

    assert answered.status == VerdictStatus.UNAVAILABLE and answered.reasons == ["not_judged_by_guardian"]


def test_the_kafka_guardian_is_not_waited_on_for_what_it_never_receives():
    assert "emergency_call" in GuardianConfig(adapter="kafka").unjudged_types  # the Twin's launcher writes only this much
    assert GuardianConfig(adapter="kafka", unjudged_types=[]).unjudged_types == []
    assert GuardianConfig().unjudged_types == []


async def test_a_unit_the_guardian_never_judges_is_taken_back_on_the_twins_word():
    """The return is the Twin's own push over mutual TLS and only frees a unit; without this a dispatched unit stays out for good."""
    returned = []

    async def unit_returned(status, reading, trace_id):
        returned.append(status.unit_id)

    def brain(unjudged):
        return SimpleNamespace(partners=SimpleNamespace(guardian=SimpleNamespace(unjudged_types=unjudged)), timeline=SimpleNamespace(emit=lambda *a: None), _unit_returned=unit_returned)

    status = SimpleNamespace(unit_id="POL-4", state="returning", incident_id="inc-1")
    reading = SimpleNamespace(type="unit_status", zone_id="B")
    no_verdict = SimpleNamespace(status=VerdictStatus.UNAVAILABLE)

    await BrainService._unit_status(brain(unjudged=[]), status, no_verdict, reading, "t")
    assert returned == []  # a Guardian that does judge them: no verdict, no release

    await BrainService._unit_status(brain(unjudged=["unit_status"]), status, no_verdict, reading, "t")
    assert returned == ["POL-4"]
