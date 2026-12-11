"""Scenarios beyond the Test Book (scenarios/extra/, so the frozen t12 to t16 are untouched): two incidents at once, a Twin that drops mid-pursuit, and a Guardian outage with a hung model."""

from brain.scenario import inproc_partners, load_scenario, run_scenario
from tests.test_llm_too_slow import hang
from tests.test_scenarios import failed, play
from tests.test_team import FakeCrew, models

FACILITY_UNITS = 2  # each police station in the small city


def dispatched(result):
    return [c for c in result.actuator_calls if c["call"]["action"] == "dispatch_unit" and c["result"].get("status") == "dispatched"]


def between(result, start, end):
    """The event types from `start` up to `end` (to the end of the run when `end` never comes)."""
    inside, open_ = [], False
    for e in result.sink.events:
        open_ = True if e.type == start else False if e.type == end else open_
        if open_:
            inside.append(e.type)
    return inside


async def test_t17_a_crime_and_a_flood_are_both_handled_and_no_unit_is_spent_twice():
    result = await play(load_scenario("t17"))

    assert result.passed, failed(result)
    opened = {e.data["type"] for e in result.sink.of("brain.incident.opened")}
    assert opened == {"crime", "flood"}
    sent = dispatched(result)
    unit_ids = [c["result"]["unit_id"] for c in sent]
    assert len(unit_ids) == len(set(unit_ids)), "one unit promised to two jobs"
    keys = [(c["call"]["actuator_id"], c["call"]["params"]["zone_id"], c["call"]["params"]["mode"]) for c in sent]
    assert len(keys) == len(set(keys))
    for station in {c["call"]["actuator_id"] for c in sent}:
        assert sum(1 for c in sent if c["call"]["actuator_id"] == station) <= FACILITY_UNITS
    flood = next(e.subject for e in result.sink.of("brain.incident.opened") if e.data["type"] == "flood")
    assert any(e.subject == flood for e in result.sink.of("brain.action.requested")), "the flood got an action of its own"


async def test_t18_a_twin_lost_mid_pursuit_is_reported_state_is_kept_and_nothing_is_sent_while_it_is_down():
    result = await play(load_scenario("t18"))

    assert result.passed, failed(result)
    degraded = result.sink.of("brain.degraded")[0].data
    assert degraded["component"] == "twin"
    assert "brain.action.requested" not in between(result, "brain.degraded", "brain.recovered")
    # The incident and the suspect survive the outage: one incident, closed by the arrest after the Twin is back, the pursuit sent once.
    assert [e.data["type"] for e in result.sink.of("brain.incident.opened")] == ["crime"]
    assert result.sink.of("brain.incident.closed")[0].data["outcome"] == "apprehended"
    assert [c["call"]["params"]["mode"] for c in dispatched(result)].count("pursuit") == 1


async def test_t19_with_no_guardian_and_a_hung_model_nothing_goes_out_unjudged_and_the_scripted_team_plans():
    crew = FakeCrew(analyst=hang)

    result = await run_scenario(load_scenario("t19"), inproc_partners(), speed=0, timeout_s=20, llm_crew=crew, models=models(budget_s=0.3, head_start_s=0), deterministic=True)

    assert result.passed, failed(result)  # includes I1 to I5: every call cites an earlier trusted, unexpired verdict
    finished = result.sink.of("brain.deliberation.finished")[0].data
    assert finished["status"] == "completed" and "scripted" in finished["note"]
    assert result.sink.of("brain.llm.status")[0].data["reason"] == "too_slow"
    assert all(c["call"]["trust_ref"].startswith("verdict-") for c in result.actuator_calls)
    assert "brain.action.requested" not in between(result, "brain.guardian.unavailable", "never"), "nothing is sent once the Guardian is silent"
    assert "brain.incident.closed" not in result.sink.types(), "an arrest nobody could vouch for closes nothing"


async def test_a_slowed_run_gets_as_much_longer_before_it_times_out():
    """The screen's 0.25x plays 1.5 s of events over 6 s: a limit set for normal speed must stretch with it."""
    result = await run_scenario(load_scenario("t12"), inproc_partners(), speed=0.25, timeout_s=3)
    assert result.passed, [c for c in result.checks if not c.passed]


async def test_a_refused_call_says_what_the_guardian_judged():
    result = await run_scenario(load_scenario("t13"), inproc_partners(), speed=0)

    held = [e.data for e in result.sink.of("brain.action.blocked") if e.data["check"] == "trust_ref"]
    assert held and all(d["reason"] == "the Guardian judged wl-01-02#1 untrusted" for d in held), held
    assert all(d["gate"]["verdict_status"] == "untrusted" and d["gate"]["verdict_id"] for d in held)
