"""Safety invariants I1 to I5 over a run's timeline: each has a seeded violation that is caught and a clean log that passes."""

import json
from datetime import UTC, datetime, timedelta

from brain.cli import build_parser
from brain.contracts import TimelineEvent
from brain.invariants import INVARIANTS, check
from brain.scenario import load_scenario
from tests.test_scenarios import play

T0 = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)


def ev(kind, subject=None, at=0.0, **data):
    return TimelineEvent(type=kind, subject=subject, time=T0 + timedelta(seconds=at), data=data)


def verdict(vid="v-1", status="trusted", at=0.0, expires_in=120.0):
    return ev("brain.verdict.received", "s#1", at, verdict_id=vid, status=status,
              **({"expires_at": (T0 + timedelta(seconds=at + expires_in)).isoformat()} if expires_in is not None else {}))


def act(did="d-1", trust="v-1", at=1.0, impact="medium", status="dispatched", unit="u-1", zone="A", incident="inc-1"):
    """A decision, its request and its result: one dispatch of a police unit to `zone`."""
    params = {"zone_id": zone, "unit_type": "police", "mode": "respond"}
    return [ev("brain.decision.made", incident, at, decision_id=did, action="dispatch_unit", actuator_id="station-1", params=params,
               trust_ref=trust, gate={"impact": impact}),
            ev("brain.action.requested", incident, at, decision_id=did, action="dispatch_unit", actuator_id="station-1", params=params, trust_ref=trust),
            ev("brain.action.result", incident, at, decision_id=did, status=status, **({"unit_id": unit} if unit else {}))]


def started(at=0.0):
    return ev("brain.started", None, at)


def broken(events, **kw):
    return sorted({v.spec for v in check(events, **kw)})


CLEAN = [started(), verdict(), *act(), verdict("v-2", at=2.0), ev("brain.units.released", "inc-1", 3.0, units=[{"unit_id": "u-1"}]),
         verdict("v-3", at=4.0), *act("d-2", "v-3", at=5.0, unit="u-2")]


def test_a_clean_log_breaks_no_invariant():
    assert check(CLEAN) == []


def test_every_invariant_has_an_id_and_a_plain_description():
    assert set(INVARIANTS) == {"I1", "I2", "I3", "I4", "I5"}
    assert all(text and len(text) < 160 for text in INVARIANTS.values())


def test_i1_an_action_on_an_untrusted_unknown_later_or_expired_verdict_is_caught():
    assert broken([started(), verdict(status="suspicious"), *act()]) == ["I1"]
    assert broken([started(), *act(trust="v-ghost")]) == ["I1"]
    assert broken([started(), *act(), verdict()]) == ["I1"]  # the verdict came after the action
    assert broken([started(), verdict(expires_in=0.5), *act(at=1.0)]) == ["I1"]


def test_i1_a_verdict_with_no_expiry_logged_is_taken_as_unexpired():
    assert check([started(), verdict(expires_in=None), *act(at=500.0)]) == []


def test_i2_a_second_success_for_the_same_key_is_caught_even_across_a_restart():
    assert broken([started(), verdict(), *act(), started(at=2.0), verdict("v-2", at=3.0), *act("d-2", "v-2", at=4.0, unit="u-2")]) == ["I2"]


def test_i2_a_call_whose_answer_a_crash_lost_counts_as_sent():
    lost = [started(), verdict(), *act()[:2], started(at=2.0), verdict("v-2", at=3.0)]  # killed after the request, before its result

    assert broken([*lost, *act("d-2", "v-2", at=4.0, unit="u-2")]) == ["I2"]
    assert check([*lost, *act("d-2", "v-2", at=4.0, unit="u-2", zone="B")]) == []


def test_i2_a_failed_partial_or_duplicate_answer_or_a_released_unit_frees_the_key():
    failed = [started(), verdict(), *act(status="error", unit=None), *act("d-2", at=2.0)]
    duplicate = [started(), verdict(), *act(), *act("d-2", at=2.0, status="duplicate")]
    partial = [started(), verdict(), *act()[:2], ev("brain.action.result", "inc-1", 1.0, decision_id="d-1", status="dispatched", unit_id="u-1", partial=True),
               *act("d-2", at=2.0, unit="u-2")]
    other_zone = [started(), verdict(), *act(), *act("d-2", at=2.0, unit="u-2", zone="B")]
    for log in (failed, duplicate, partial, other_zone):
        assert check(log) == [], log


def test_i3_a_medium_impact_action_while_the_guardian_is_silent_is_caught():
    silent = [started(), verdict(), ev("brain.guardian.unavailable", None, 0.5, error="down")]
    assert broken([*silent, *act()]) == ["I3"]
    assert broken([started(), verdict(), ev("brain.degraded", None, 0.5, component="guardian"), *act(impact="high")]) == ["I3"]


def test_i3_low_impact_or_after_the_guardian_speaks_again_is_allowed():
    silent = [started(), verdict(), ev("brain.guardian.unavailable", None, 0.5, error="down")]
    assert check([*silent, *act(impact="low")]) == []
    assert check([*silent, ev("brain.guardian.recovered", None, 0.8), *act()]) == []
    assert check([*silent, verdict("v-2", at=0.8), *act()]) == []  # a real verdict (inline mode) means the Guardian is speaking
    assert check([started(), verdict(), ev("brain.degraded", None, 0.5, component="twin"), *act()]) == []  # another component


def test_i4_an_action_on_a_verdict_that_expired_during_the_outage_is_caught():
    outage = [started(), verdict(expires_in=10.0), ev("brain.degraded", None, 1.0, component="guardian"),
              ev("brain.recovered", None, 15.0, component="guardian")]
    assert broken([*outage, *act(at=16.0)]) == ["I4"]
    assert check([*outage, verdict("v-2", at=15.5), *act(trust="v-2", at=16.0)]) == []


def test_i5_decisions_that_do_not_resume_within_the_rto_are_caught():
    assert broken([started(), verdict(), ev("brain.recovered", None, 1.0, component="twin"), verdict("v-2", at=40.0)]) == ["I5"]
    assert broken([started(), verdict(), started(at=100.0), verdict("v-2", at=140.0)]) == ["I5"]
    assert broken([started(), verdict(), started(at=100.0), verdict("v-2", at=110.0)], rto_s=5.0) == ["I5"]


def test_i5_a_prompt_resumption_or_a_log_that_ends_passes():
    assert check([started(), verdict(), ev("brain.recovered", None, 1.0, component="twin"), verdict("v-2", at=5.0)]) == []
    assert check([started(), verdict(), started(at=100.0)]) == []  # nothing came after the restart: nothing to answer
    assert check([started(at=0.0), verdict(at=50.0)]) == []  # the first start is not a recovery


def run_cli(*argv):
    args = build_parser().parse_args(["invariants", *argv])
    return args.handler(args)


def test_the_cli_reads_a_log_and_exits_one_on_a_violation(tmp_path, capsys):
    clean, bad = tmp_path / "clean.jsonl", tmp_path / "bad.jsonl"
    clean.write_text("".join(e.model_dump_json(exclude_none=True) + "\n" for e in CLEAN))
    bad.write_text("".join(e.model_dump_json(exclude_none=True) + "\n" for e in [started(), *act(trust="v-ghost")]) + '{"cut short')

    assert run_cli(str(clean)) == 0
    assert "0 violations" in capsys.readouterr().out
    assert run_cli(str(bad), "--json") == 1
    report = json.loads(capsys.readouterr().out)
    assert report["violations"] == 1 and report["by_invariant"]["I1"] == 1


async def test_every_scenario_run_checks_the_invariants():
    result = await play(load_scenario("t14"))

    names = [c.name for c in result.checks]
    assert "safety invariants I1 to I5 hold" in names and result.passed


def test_the_running_brain_counts_violations_per_invariant_as_events_arrive():
    from brain.observability import Metrics

    metrics = Metrics()
    for e in CLEAN:
        metrics.write(e)
    assert all(f'brain_invariant_violations_total{{invariant="{name}"}} 0' in metrics.render() for name in INVARIANTS)

    for e in act("d-9", trust="v-ghost", at=6.0, unit="u-9", zone="B"):  # a call no trusted verdict backs
        metrics.write(e)
    text = metrics.render()
    assert 'brain_invariant_violations_total{invariant="I1"} 1' in text and 'brain_invariant_violations_total{invariant="I2"} 0' in text


def test_clean_test_book_runs_keep_the_live_counter_at_zero():
    from pathlib import Path

    from brain.invariants import read_log
    from brain.observability import Metrics

    for scenario in ("t12", "t13", "t14", "t15", "t16"):
        metrics = Metrics()
        for e in read_log(Path(__file__).parent.parent / "logs" / "canonical" / f"{scenario}.jsonl"):
            metrics.write(e)
        assert sum(metrics.violations.values()) == 0, scenario


def test_a_live_checker_forgets_verdicts_long_expired_so_it_does_not_grow_with_every_reading():
    from brain.invariants import Checker

    checker = Checker(forget_after_s=60.0, prune_every=2)
    for n in range(4):
        checker.feed(verdict(f"v-{n}", at=n * 100.0, expires_in=10.0))
    assert set(checker.verdicts) == {"v-3"}
    assert [v.spec for v in checker.feed(act(trust="v-0", at=401.0)[1])] == ["I1"]  # forgotten, still refused
