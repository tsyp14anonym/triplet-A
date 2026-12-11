"""The workspace inside the running Brain: behind a flag, and never changing what the Brain decides."""


from brain.config import ModelsConfig, Policy
from brain.scenario import load_scenario
from tests.test_scenarios import failed, play

ALL = [f"b{n}" for n in range(1, 15)]


async def test_an_incident_that_is_not_lit_gets_its_reflex_response_but_no_team():
    policy = Policy.model_validate({"workspace": {"slots": 0}})

    result = await play(load_scenario("t14"), policy=policy)

    modes = [c["call"]["params"].get("mode") for c in result.actuator_calls if c["call"]["action"] == "dispatch_unit"]
    assert modes == ["pursuit"]
    assert "brain.deliberation.started" not in result.sink.types()
    assert result.sink.of("brain.workspace.deferred")


DESKS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}, "team": {"departments": "on"}})


def desk_runs(result):
    return [e for e in result.sink.of("brain.deliberation.started") if e.data.get("reason") == "desk"]


async def test_a_desk_is_not_asked_about_an_incident_no_department_can_act_on():
    # A jam on a Twin with no signal controller: every pack bids 0, so a desk could only advise what nobody can do.
    from brain.scenario import inproc_partners
    from tests.test_conditions import camera, scenario

    result = await play(scenario([camera(100 * n, 0.85) for n in range(1, 6)]), inproc_partners(disabled_actuators=frozenset({"set_signal_phase"})), models=DESKS)

    assert result.sink.of("brain.pack.uncovered")
    assert desk_runs(result) == []


async def test_a_desk_is_not_asked_about_an_incident_attention_passed_over():
    from tests.test_conditions import scenario, water

    result = await play(scenario([water(100, 1.2), water(200, 1.4)], guardian={"default": "trusted", "overrides": {"wl-01-01": "untrusted"}}), models=DESKS)

    assert result.sink.of("brain.incident.opened") and not result.sink.of("brain.workspace.ignited")
    assert desk_runs(result) == []


async def test_a_desk_still_reviews_a_real_flood():
    from tests.test_conditions import scenario, water

    result = await play(scenario([water(100, 1.2), water(200, 1.4)]), models=DESKS)

    assert result.sink.of("brain.workspace.ignited") and desk_runs(result)


async def test_the_started_event_reports_the_workspace_settings():
    result = await play(load_scenario("t12"))

    assert result.sink.of("brain.started")[0].data["workspace"] == {"enabled": True, "slots": 2}


async def test_a_crime_that_the_team_works_holds_a_slot_until_it_closes():
    result = await play(load_scenario("t14"))

    assert result.passed, failed(result)
    order = result.sink.types()
    assert order.index("brain.workspace.ignited") < order.index("brain.deliberation.started")
    assert [e.data["reason"] for e in result.sink.of("brain.workspace.released")] == ["closed"]


async def test_an_incident_that_stays_open_with_no_new_evidence_says_a_person_may_be_needed_once():
    stalls = await play(load_scenario("t14"), policy=Policy.model_validate({"triage": {"stall_s": 1}}))
    plain = await play(load_scenario("t14"))

    needed = [e for e in stalls.sink.of("brain.human.needed") if e.data["why"] == "stalled"]
    assert needed and len({e.subject for e in needed}) == len(needed)
    assert not plain.sink.of("brain.human.needed")
