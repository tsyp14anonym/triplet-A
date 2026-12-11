"""The casebook: what sleep keeps of every desk decision, matched by likeness so a close repeat is answered without the agents."""

from brain.citygraph import MemoryGraphStore
from brain.config import Policy
from brain.mind.casebook import Casebook, DeskCase, Probe, flat_facts, reaim, similarity, zone_profile


def city():
    """zone-04 has two neighbours (03, 05) and two more at two hops (02, 06); zone-01 is the end of the line."""
    store = MemoryGraphStore()
    store.load_topology({"zones": [{"id": f"zone-0{n}", "name": f"Name {n}"} for n in range(1, 8)],
                         "adjacency": [[f"zone-0{n}", f"zone-0{n + 1}"] for n in range(1, 7)]})
    return store


def case(**over):
    base = {"id": "CASE-1", "department": "DISASTER", "incident_type": "flood", "zone_id": "zone-04", "sources": 2, "weight": 0.8,
            "facts": {"forecast.level_m": 0.9, "forecast.rate_m_per_min": 4.0}, "profile": (2, 2), "send_advisory": True, "severity": "high",
            "hops": [1, 1], "zones": ["zone-03", "zone-05"], "playbook_ids": ["DIS-PB-001"], "summary": "s", "justification": "j"}
    return DeskCase(**{**base, **over})


def probe(**over):
    base = {"department": "DISASTER", "incident_type": "flood", "zone_id": "zone-04", "sources": 2, "weight": 0.8,
            "facts": {"forecast.level_m": 0.9, "forecast.rate_m_per_min": 4.0}, "profile": (2, 2)}
    return Probe(**{**base, **over})


def test_the_casebook_is_on_by_default_and_reuses_only_what_is_nearly_identical():
    learning = Policy().learning

    assert learning.casebook is True and learning.reuse_at >= 0.9 and learning.hint_at < learning.reuse_at


def test_the_same_situation_is_a_perfect_match():
    assert similarity(case(), probe()) == 1.0


def test_another_kind_of_incident_or_another_department_never_matches():
    assert similarity(case(), probe(incident_type="fire")) == 0.0
    assert similarity(case(), probe(department="FIRE")) == 0.0


def test_a_small_difference_in_the_computed_numbers_still_reuses_and_a_big_one_does_not():
    near = similarity(case(), probe(facts={"forecast.level_m": 0.93, "forecast.rate_m_per_min": 4.1}))
    far = similarity(case(), probe(facts={"forecast.level_m": 1.6, "forecast.rate_m_per_min": 9.0}))

    assert near >= Policy().learning.reuse_at
    assert far < Policy().learning.hint_at


def test_a_missing_fact_or_another_number_of_sources_lowers_the_match():
    assert similarity(case(), probe(facts={"forecast.level_m": 0.9})) < Policy().learning.reuse_at
    assert similarity(case(), probe(sources=3)) < Policy().learning.reuse_at


def test_another_zone_with_the_same_shape_around_it_is_a_close_match_and_a_different_shape_is_not():
    same_shape = similarity(case(), probe(zone_id="zone-05", profile=(2, 2)))
    other_shape = similarity(case(), probe(zone_id="zone-01", profile=(1, 1)))

    assert same_shape >= Policy().learning.reuse_at and other_shape < same_shape


def test_the_zone_profile_counts_the_neighbours_at_one_and_two_hops():
    store = city()

    assert zone_profile(store, "zone-04") == (2, 2) and zone_profile(store, "zone-01") == (1, 1)


def test_the_same_zone_gets_the_same_zones_back_and_another_zone_gets_the_ones_in_the_same_places():
    store = city()

    assert reaim(case(), store, "zone-04") == ["zone-03", "zone-05"]
    assert reaim(case(), store, "zone-05") == ["zone-04", "zone-06"]


def test_a_plan_that_cannot_be_laid_out_around_the_new_zone_is_not_reused():
    assert reaim(case(), city(), "zone-01") is None              # one neighbour, the plan needs two
    assert reaim(case(), city(), "zone-99") is None              # not a zone of this city
    assert reaim(case(zone_id="zone-04", zones=["zone-09"], hops=[1]), city(), "zone-04") is None   # the saved zone is gone


def test_the_casebook_finds_the_nearest_case_and_says_how_near():
    book = Casebook([case(id="CASE-1", sources=3), case(id="CASE-2")])

    found, score = book.nearest(probe())

    assert found.id == "CASE-2" and score == 1.0
    assert Casebook([]).nearest(probe()) == (None, 0.0)


def test_only_numbers_and_short_words_in_the_facts_are_matched_and_ids_are_left_out():
    flat = flat_facts({"forecast": {"level_m": 0.5, "sensor_id": "wl-01", "within_10_min": 1.0},
                       "allocation": {"assignment": {"inc-0001": "fire-02"}, "cost": 4.0, "status": "optimal"}, "corridors": [{"a": 1}]})

    assert flat == {"forecast.level_m": 0.5, "forecast.within_10_min": 1.0, "allocation.cost": 4.0, "allocation.status": "optimal"}


# ---------------------------------------------------------------- from a desk run to an episode to a case

import json  # noqa: E402

from brain.config import BrainConfig, ModelsConfig, PartnersConfig  # noqa: E402
from brain.mind.episodes import EpisodeStore  # noqa: E402
from brain.scenario import load_scenario  # noqa: E402
from tests.test_scenarios import play  # noqa: E402

DESKS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}, "team": {"departments": "on"}})


def flood(extra=()):
    """A flood that is seen by two sensors, judged by the desk, and then clears: the episode closes with the desk's run in it."""
    from tests.test_conditions import scenario, water

    return scenario([water(100, 1.3), water(150, 1.4, sensor="wl-01-02"), water(300, 0.4, sensor="wl-01-02"), water(400, 0.4), *extra])


async def record_flood(folder, runs=1):
    partners = PartnersConfig(brain=BrainConfig(episodes_dir=str(folder)))
    for _ in range(runs):
        await play(flood(), partners=partners, models=DESKS)


async def test_a_desk_run_leaves_what_it_knew_and_what_it_decided_in_the_episode(tmp_path):
    await record_flood(tmp_path / "episodes")

    episodes, bad = EpisodeStore(tmp_path / "episodes").all()

    desks = [d for e in episodes for d in e.desks]
    assert bad == 0 and desks, "the flood's desk run is in an episode"
    last = desks[-1]
    assert (last.department, last.incident_type, last.zone_id) == ("DISASTER", "flood", "zone-01")
    assert last.mode == "scripted" and last.sources >= 1 and json.loads(json.dumps(last.model_dump()))["facts"] == last.facts


# ---------------------------------------------------------------- sleep learns cases through a gate

from brain.departments.desk import ScriptedDesk  # noqa: E402
from brain.mind.casebook import FILE  # noqa: E402
from brain.mind.sleep import Sleeper, rollback  # noqa: E402
from brain.timeline import MemorySink, Timeline  # noqa: E402


def room(tmp_path, **policy):
    sink = MemorySink()
    return Sleeper(tmp_path / "episodes", tmp_path / "learned", Policy.model_validate(policy), Timeline([sink]), suite=[], held_out=[], models=DESKS), sink


async def taught(tmp_path, runs=1):
    await record_flood(tmp_path / "episodes", runs)
    sleeper, sink = room(tmp_path)
    return await sleeper.run(), sink


def kept_cases(tmp_path):
    return Casebook.load(tmp_path / "learned").cases


async def test_sleep_keeps_each_verified_desk_decision_as_a_case(tmp_path):
    report, sink = await taught(tmp_path)

    assert report.cases and not report.cases_rejected
    (case, *_) = kept_cases(tmp_path)
    assert case.id == "CASE-1" and (case.department, case.incident_type, case.zone_id) == ("DISASTER", "flood", "zone-01")
    assert case.learned["sources"] and case.learned["checks"] == ["provenance", "safety", "cap", "rehearsal"]
    assert "brain.sleep.case.learned" in sink.types()


async def test_the_same_situation_twice_is_one_case_not_two(tmp_path):
    await taught(tmp_path, runs=2)

    keys = [(c.department, c.zone_id, c.sources, c.send_advisory, tuple(c.zones)) for c in kept_cases(tmp_path)]
    assert len(keys) == len(set(keys))


async def test_a_second_sleep_learns_nothing_new_from_the_same_episodes(tmp_path):
    first, _ = await taught(tmp_path)
    again = await room(tmp_path)[0].run()

    assert first.cases and again.cases == [] and len(kept_cases(tmp_path)) == len(first.cases)


async def test_nothing_is_learned_from_a_run_whose_readings_the_guardian_did_not_trust(tmp_path):
    partners = PartnersConfig(brain=BrainConfig(episodes_dir=str(tmp_path / "episodes")))
    guardian = {"default": "trusted", "overrides": {"wl-01-01": "untrusted"}}
    from tests.test_conditions import scenario, water

    await play(scenario([water(100, 1.3), water(150, 1.4, sensor="wl-01-02"), water(300, 0.4, sensor="wl-01-02"), water(400, 0.4)], guardian=guardian),
               partners=partners, models=DESKS)
    report = await room(tmp_path)[0].run()

    assert report.cases == [] and (not report.cases_rejected or all(r["check"] == "provenance" for r in report.cases_rejected))


async def test_a_retracted_reading_revokes_the_case_it_taught(tmp_path):
    await taught(tmp_path)
    (case, *_) = kept_cases(tmp_path)
    reading = next(r.reading_id for e in EpisodeStore(tmp_path / "episodes").all()[0] if e.episode_id in case.learned["sources"] for r in e.readings)
    (tmp_path / "learned" / "retractions.jsonl").write_text(json.dumps({"reading_id": reading}) + "\n")

    report = await room(tmp_path)[0].run()

    assert case.id in report.cases_revoked and all(c.id != case.id for c in kept_cases(tmp_path))


async def test_rollback_forgets_the_cases_too(tmp_path):
    await taught(tmp_path)

    rollback(tmp_path / "learned", "all")

    assert kept_cases(tmp_path) == [] and not (tmp_path / "learned" / FILE).read_text().strip()


async def test_the_cap_on_cases_is_kept(tmp_path):
    await record_flood(tmp_path / "episodes")

    report = await room(tmp_path, learning={"max_cases": 0})[0].run()

    assert report.cases == [] and any(r["check"] == "cap" for r in report.cases_rejected)


# ---------------------------------------------------------------- a close repeat is answered from the case, and said

class Spy:
    """Counts what the agents were asked and what brief they saw."""

    def __init__(self, monkeypatch):
        self.analyst_briefs, self.chief_briefs = [], []
        real_analyst, real_chief = ScriptedDesk.analyst, ScriptedDesk.chief

        async def analyst(desk, brief, tools):
            self.analyst_briefs.append(brief)
            return await real_analyst(desk, brief, tools)

        async def chief(desk, brief, tools):
            self.chief_briefs.append(brief)
            return await real_chief(desk, brief, tools)

        monkeypatch.setattr(ScriptedDesk, "analyst", analyst)
        monkeypatch.setattr(ScriptedDesk, "chief", chief)


def learned(tmp_path):
    return PartnersConfig(brain=BrainConfig(learned_dir=str(tmp_path / "learned")))


def told(result):
    return sorted((c["call"]["params"].get("zone_id"), c["call"]["params"].get("message")) for c in result.actuator_calls if c["call"]["action"] == "broadcast_alert")


async def test_a_repeat_of_a_learned_flood_is_answered_without_the_agents_and_decides_the_same(tmp_path, monkeypatch):
    await taught(tmp_path)
    plain = await play(flood(), models=DESKS)
    spy = Spy(monkeypatch)

    again = await play(flood(), partners=learned(tmp_path), models=DESKS)

    assert spy.analyst_briefs == [] and spy.chief_briefs == []
    assert told(again) == told(plain) and told(again)
    reused = again.sink.of("brain.casebook.reused")
    assert reused and reused[0].data["tier"] == "reuse" and reused[0].data["case_id"] == "CASE-1" and reused[0].data["similarity"] >= 0.93
    assert {e.data["mode"] for e in again.sink.of("brain.desk.decided")} == {"case"}


async def test_the_reuse_is_alerted_with_what_it_saved(tmp_path):
    await taught(tmp_path)

    again = await play(flood(), partners=learned(tmp_path), models=DESKS)

    event = again.sink.of("brain.casebook.reused")[0]
    assert {"case_id", "department", "similarity", "tier", "zones", "agent_runs_skipped", "tokens_saved_estimate", "why"} <= set(event.data)
    assert event.data["agent_runs_skipped"] == 2 and "agents were not asked" in event.data["why"]


async def test_a_case_that_cannot_be_laid_out_around_the_new_zone_leaves_the_question_to_the_agents(tmp_path, monkeypatch):
    await taught(tmp_path)
    book = Casebook.load(tmp_path / "learned")
    for c in book.cases:
        c.hops, c.zones = [1, 2], ["zone-02", "zone-99"]   # a plan with a zone this city does not have
    book.save(tmp_path / "learned")
    spy = Spy(monkeypatch)

    again = await play(flood(), partners=learned(tmp_path), models=DESKS)

    assert spy.analyst_briefs, "the run that needs the zones was left to the agents"
    assert all(e.data["zones"] == [] for e in again.sink.of("brain.casebook.reused")), "only the case that tells nobody could be reused"


async def test_a_merely_similar_case_is_shown_to_the_agents_and_does_not_replace_them(tmp_path, monkeypatch):
    await taught(tmp_path)
    book = Casebook.load(tmp_path / "learned")
    for c in book.cases:
        c.sources += 5       # far fewer in common on sources: likeness about 0.8, below the reuse line and above the hint line
    book.save(tmp_path / "learned")
    spy = Spy(monkeypatch)

    again = await play(flood(), partners=learned(tmp_path), models=DESKS)

    hinted = [b for b in spy.analyst_briefs if "similar_case" in b]
    assert spy.analyst_briefs and hinted
    hint = hinted[0]["similar_case"]
    assert {"severity", "zones", "similarity", "summary"} <= set(hint) and 0.75 <= hint["similarity"] < 0.93
    assert [e.data["tier"] for e in again.sink.of("brain.casebook.reused")] == ["hint"] * len(again.sink.of("brain.casebook.reused"))


async def test_the_casebook_can_be_switched_off(tmp_path, monkeypatch):
    await taught(tmp_path)
    spy = Spy(monkeypatch)

    again = await play(flood(), partners=learned(tmp_path), models=DESKS, policy=Policy.model_validate({"learning": {"casebook": False}}))

    assert spy.analyst_briefs and not again.sink.of("brain.casebook.reused")


# ---------------------------------------------------------------- the alert is counted and shown in the numbers

async def test_a_reuse_is_counted_as_a_metric_and_in_the_kpis(tmp_path):
    from brain.kpi import measure, render
    from brain.observability import Metrics

    await taught(tmp_path)
    log = tmp_path / "logs"
    again = await play(flood(), partners=learned(tmp_path), models=DESKS, log_dir=log)
    metrics = Metrics()
    for event in again.sink.events:
        metrics.write(event)

    text = metrics.render({})
    assert 'brain_casebook_total{tier="reuse"} ' in text and 'brain_casebook_total{tier="reuse"} 0' not in text
    assert "brain_casebook_tokens_saved_total" in text
    report = measure(_records(again.log_path))
    assert report.casebook["reuse"] >= 1 and report.casebook["agent_runs_skipped"] >= 2
    assert "K11 casebook" in render(report)


def _records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


# ---------------------------------------------------------------- Police: a plan for a suspect, laid out around another suspect

from brain.mind.casebook import PlanCase, PlanStep, plan_probe, plan_similarity, plan_steps  # noqa: E402

ALERT = "Police activity in {zone}. Please avoid the area."


def grid():
    """Three by three: zone-01..03 on top, 04..06, 07..09; every zone touches its row and column neighbours."""
    store = MemoryGraphStore()
    adjacency = [[f"zone-0{r * 3 + c + 1}", f"zone-0{r * 3 + c + 2}"] for r in range(3) for c in range(2)] + \
                [[f"zone-0{r * 3 + c + 1}", f"zone-0{r * 3 + c + 4}"] for r in range(2) for c in range(3)]
    store.load_topology({"zones": [{"id": f"zone-0{n}", "name": f"Name {n}"} for n in range(1, 10)], "adjacency": adjacency})
    return store


def plan_case(**over):
    # The suspect was last seen in zone-07 heading to zone-08: one unit holds zone-04 (a hop from the sighting, two from the heading),
    # one holds the heading zone itself, and the sighting's zone is told.
    base = {"id": "CASE-9", "incident_zone": "zone-07", "last_zone": "zone-07", "heading": "zone-08", "profile": (2, 2), "gap": 1,
            "steps": [PlanStep(action="dispatch_unit", params={"mode": "contain", "unit_type": "police", "zone_id": "zone-04", "incident_id": "$incident.incident_id"}, place=(1, 2)),
                      PlanStep(action="dispatch_unit", params={"mode": "contain", "unit_type": "police", "zone_id": "zone-08", "incident_id": "$incident.incident_id"}, place=(1, 0)),
                      PlanStep(action="broadcast_alert", params={"channel": "app", "message": ALERT.format(zone="Name 7"), "zone_id": "zone-07"}, place=(0, 1), zone_name="Name 7")]}
    return PlanCase(**{**base, **over})


def test_the_same_suspect_in_the_same_place_is_a_perfect_match_and_the_same_place_another_way_is_not():
    store = grid()
    same = plan_probe(store, "zone-07", "zone-07", "zone-08")
    other_way = plan_probe(store, "zone-07", "zone-07", "zone-04")

    assert plan_similarity(plan_case(), same) == 1.0
    assert plan_similarity(plan_case(), other_way) == 0.5


def test_a_suspect_with_nowhere_to_head_never_matches_one_who_was_heading_somewhere():
    assert plan_similarity(plan_case(), plan_probe(grid(), "zone-07", "zone-07", None)) == 0.0


def test_a_suspect_in_a_like_corner_gets_the_plan_laid_out_around_them():
    store = grid()
    probe = plan_probe(store, "zone-03", "zone-03", "zone-02")      # the other top corner, heading along the row

    assert plan_similarity(plan_case(profile=zone_profile(store, "zone-03")), probe) >= Policy().learning.reuse_at
    steps = plan_steps(plan_case(profile=zone_profile(store, "zone-03")), store, probe, ALERT)

    assert steps is not None
    zones = [s.params["zone_id"] for s in steps]
    assert len(set(zones[:2])) == 2 and zones[1] == "zone-02", "the unit that held the heading zone holds the new heading zone"
    assert steps[2].params["message"] == ALERT.format(zone="Name 3"), "the alert names the new zone, from the policy's own wording"


def test_a_plan_with_a_custom_alert_wording_is_not_reused_for_another_zone():
    case = plan_case()
    case.steps[2].params["message"] = "Something else entirely"

    assert plan_steps(case, grid(), plan_probe(grid(), "zone-03", "zone-03", "zone-02"), ALERT) is None


from tests.test_learned_plans import decisions  # noqa: E402


async def record_t14(folder, runs=1):
    partners = PartnersConfig(brain=BrainConfig(episodes_dir=str(folder)))
    for _ in range(runs):
        await play(load_scenario("t14"), partners=partners)


def police_room(tmp_path, **policy):
    return Sleeper(tmp_path / "episodes", tmp_path / "learned", Policy.model_validate(policy), Timeline([MemorySink()]), suite=[], held_out=[])


async def test_a_plan_the_police_team_made_once_is_kept_as_a_case_through_the_same_gate(tmp_path):
    await record_t14(tmp_path / "episodes")

    report = await police_room(tmp_path).run()

    assert report.promoted == [] and len(report.cases) == 1, "one run is not enough for a reflex, and is enough for a case"
    (plan,) = Casebook.load(tmp_path / "learned").plans
    assert (plan.last_zone, plan.heading) == ("zone-07", "zone-08") and plan.learned["checks"] == ["provenance", "safety", "cap", "rehearsal"]
    assert [s.action for s in plan.steps] == ["dispatch_unit", "dispatch_unit", "broadcast_alert"] and plan.steps[0].place is not None


async def test_the_same_pursuit_again_is_planned_from_the_case_without_the_team_and_decides_the_same(tmp_path):
    await record_t14(tmp_path / "episodes")
    await police_room(tmp_path).run()
    team = await play(load_scenario("t14"))

    again = await play(load_scenario("t14"), partners=learned(tmp_path))

    assert decisions(again) == decisions(team)
    assert not [e for e in again.sink.of("brain.deliberation.started") if e.data.get("reason") == "plan"]
    compiled = again.sink.of("brain.plan.compiled")
    assert compiled and compiled[0].data["rule_id"] == "CASE-1"
    reused = [e for e in again.sink.of("brain.casebook.reused") if e.data["department"] == "POLICE"]
    assert reused and reused[0].data["tier"] == "reuse" and reused[0].data["agent_runs_skipped"] >= 1


async def test_a_police_case_is_shown_to_the_team_when_it_is_only_close(tmp_path, monkeypatch):
    from brain.departments.team import ScriptedCrew

    await record_t14(tmp_path / "episodes")
    await police_room(tmp_path).run()
    book = Casebook.load(tmp_path / "learned")
    for plan in book.plans:
        plan.heading, plan.last_zone = "zone-04", "zone-07"      # the same place, another way out: close, not the same
    book.save(tmp_path / "learned")
    briefs = []
    real = ScriptedCrew.tactician

    async def tactician(crew, brief, tools):
        briefs.append(brief)
        return await real(crew, brief, tools)

    monkeypatch.setattr(ScriptedCrew, "tactician", tactician)

    again = await play(load_scenario("t14"), partners=learned(tmp_path))

    assert again.passed and not again.sink.of("brain.plan.compiled")
    assert briefs and "similar_case" not in briefs[0], "a case at 0.5 is not close enough to be shown"


async def test_a_police_case_that_is_close_but_not_close_enough_is_shown_to_the_team(tmp_path, monkeypatch):
    from brain.departments.team import ScriptedCrew

    await record_t14(tmp_path / "episodes")
    await police_room(tmp_path).run()
    book = Casebook.load(tmp_path / "learned")
    for plan in book.plans:
        plan.last_zone, plan.profile = "zone-05", (3, 3)      # a like place with a different shape around it: about 0.76 of the way there
    book.save(tmp_path / "learned")
    briefs = []
    real = ScriptedCrew.tactician

    async def tactician(crew, brief, tools):
        briefs.append(brief)
        return await real(crew, brief, tools)

    monkeypatch.setattr(ScriptedCrew, "tactician", tactician)

    again = await play(load_scenario("t14"), partners=learned(tmp_path))

    hinted = [b for b in briefs if "similar_case" in b]
    assert again.passed and not again.sink.of("brain.plan.compiled") and hinted
    assert hinted[0]["similar_case"]["plan"] and hinted[0]["similar_case"]["note"]
    assert [e.data["tier"] for e in again.sink.of("brain.casebook.reused")] == ["hint"]


# ---------------------------------------------------------------- a plan the model made, not the scripted team


def model_made_plan():
    """What a real model did on t14 (6 December, Groq): a perimeter on zone-08 alone, not the scripted team's zone-04 and zone-08."""
    from tests.test_team import FakeCrew, choose, offer, pursue

    return FakeCrew(analyst=pursue("cam-07-02#1", "cit-feed-07#4"), tactician=offer(["zone-08"]), chief=choose(("perimeter", ["POL-PB-004"])))


def contained(result):
    return sorted(c["call"]["params"]["zone_id"] for c in result.actuator_calls if c["call"]["params"].get("mode") == "contain")


async def test_a_plan_the_model_made_is_learned_and_replayed_as_it_was_even_though_the_scripted_team_decides_otherwise(tmp_path):
    from tests.test_team import play as team_play

    partners = PartnersConfig(brain=BrainConfig(episodes_dir=str(tmp_path / "episodes")))
    made = await team_play(load_scenario("t14"), model_made_plan(), partners=partners)
    scripted = await team_play(load_scenario("t14"))
    assert contained(made) == ["zone-08"] and contained(scripted) != contained(made), "the model and the scripted team disagree"

    report = await police_room(tmp_path).run()

    assert len(report.cases) == 1, report.cases_rejected
    again = await play(load_scenario("t14"), partners=learned(tmp_path))
    assert contained(again) == ["zone-08"], "the case replays what the model decided, not what the scripted team would"
    assert again.sink.of("brain.casebook.reused")[0].data["tier"] == "reuse"


async def test_a_case_that_adds_a_call_the_recorded_plan_did_not_make_is_refused(tmp_path):
    from tests.test_team import play as team_play

    partners = PartnersConfig(brain=BrainConfig(episodes_dir=str(tmp_path / "episodes")))
    await team_play(load_scenario("t14"), model_made_plan(), partners=partners)
    sleeper = police_room(tmp_path)
    (episode,), _ = sleeper.episodes.all()
    (candidate, ids, _), = sleeper._plan_candidates([episode])[0]
    candidate.steps = [*candidate.steps, candidate.steps[0].model_copy(update={"params": {**candidate.steps[0].params, "zone_id": "zone-01"}, "place": None})]
    book = Casebook([], [])

    result = await sleeper._rehearse_case(candidate.model_copy(update={"id": "CASE-1"}), [episode], book, Casebook([], [candidate.model_copy(update={"id": "CASE-1"})]))

    assert not result.passed and "adds" in result.detail


def test_outcome_awareness_is_off_by_default_and_old_cases_without_the_fields_still_load():
    old = DeskCase.model_validate({k: v for k, v in case().model_dump().items() if k not in ("outcome", "time_to_close_s")})

    assert Policy().learning.casebook_outcomes is False
    assert (old.outcome, old.time_to_close_s) == ("", None)
    assert Casebook([case(outcome="twin_reset")]).nearest(probe())[1] == 1.0  # off: a badly ended case is reused as before


def test_a_case_whose_incident_ended_stalled_or_twin_reset_is_never_reused_when_outcomes_count():
    for bad in ("stalled", "twin_reset"):
        assert Casebook([case(outcome=bad)]).nearest(probe(), outcomes=True) == (None, 0.0)
    assert Casebook([case(outcome="cleared")]).nearest(probe(), outcomes=True)[1] == 1.0
    assert Casebook([case()]).nearest(probe(), outcomes=True)[1] == 1.0  # no outcome kept: as good as before


def test_a_case_slower_than_the_median_for_its_type_is_matched_less():
    book = Casebook([case(id="A", time_to_close_s=10.0, zone_id="zone-01"), case(id="B", time_to_close_s=20.0, zone_id="zone-02"),
                     case(id="C", time_to_close_s=90.0)])

    slow, fast = book.cases[2], book.cases[0]

    assert book._judged(fast, 1.0) == 1.0 and 0.89 < book._judged(slow, 1.0) < 0.91
    assert book.nearest(probe(zone_id="zone-04"))[1] == 1.0
