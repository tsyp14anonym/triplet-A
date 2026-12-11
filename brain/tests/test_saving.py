"""Saving stays cheap on a busy stream: routine readings share a save, and what is saved stops growing with closed incidents."""

import json

from brain.citygraph import MemoryGraphStore
from brain.config import PartnersConfig, Policy
from brain.contracts import Incident
from brain.persistence import open_state
from brain.scenario import inproc_partners, load_scenario
from brain.triage import Triage
from tests.test_conditions import scenario, water
from tests.test_restart import Life, start_scenario
from tests.test_scenarios import play


def kept_state(state_at, saves, **brain):
    """An on_service hook: give the scenario's Brain a state file and note every snapshot it saves."""
    def attach(service):
        service.partners.brain = service.partners.brain.model_copy(update=brain)
        service._state = state = open_state(state_at("brain.sqlite"))
        real = state.save

        def save(snapshot):
            saves.append(json.loads(json.dumps(snapshot, default=str)))
            real(snapshot)
        state.save = save
    return attach


async def test_routine_readings_share_a_save_but_a_reading_that_opens_an_incident_is_saved_at_once(state_at):
    calm = [water(100 * i, 0.3) for i in range(1, 31)]
    saves = []
    await play(scenario([*calm, water(3100, 1.4)]), on_service=kept_state(state_at, saves, save_coalesce_s=60))

    seqs = [s["perception"]["last_seq"].get("wl-01-01") for s in saves]
    assert len(saves) <= 3, seqs  # 31 readings: the first, the flood, and at most a flush at the end
    flood = next(s for s in saves if s["perception"]["last_seq"].get("wl-01-01") == 31)
    assert [i["incident_id"] for i in flood["triage"]["incidents"]] == ["inc-0001"]


async def test_with_no_coalescing_every_reading_is_saved(state_at):
    saves = []
    await play(scenario([water(100 * i, 0.3) for i in range(1, 6)]), on_service=kept_state(state_at, saves, save_coalesce_s=0))
    assert saves[0]["perception"]["last_seq"] == {}  # a new session saves once at start, before any reading
    assert [s["perception"]["last_seq"]["wl-01-01"] for s in saves[1:]] == [1, 2, 3, 4, 5]


async def test_the_saved_incident_register_does_not_grow_as_incidents_close(state_at):
    events = []
    for cycle in range(8):  # a flood that comes and goes, eight times, each well past the re-open window
        events += [water(1_000_000 * cycle + 100_000, 1.4), water(1_000_000 * cycle + 500_000, 0.2)]
    saves = []
    result = await play(scenario(events), on_service=kept_state(state_at, saves, save_coalesce_s=0))

    assert len(result.sink.of("brain.incident.closed")) == 8
    assert max(len(s["triage"]["incidents"]) for s in saves) == 1
    assert saves[-1]["triage"]["incidents"] == [] and saves[-1]["triage"]["counter"] == 8  # ids are never reused


def test_a_closed_incident_with_a_unit_still_out_stays_in_the_snapshot():
    store = MemoryGraphStore()
    triage = Triage(Policy(), store)
    for n, status in enumerate(["closed", "closed", "open"], 1):
        triage.incidents[f"inc-{n}"] = Incident(incident_id=f"inc-{n}", type="fire", zone_id="zone-01", occurred_at="2026-01-01T00:00:00Z",
                                                evidence=[], departments=["FIRE"], status=status)
    store._units["unit-f-01"] = {"unit_id": "unit-f-01", "actuator_id": "fire-01", "incident_id": "inc-2"}

    assert [i["incident_id"] for i in triage.snapshot()["incidents"]] == ["inc-2", "inc-3"]


def test_the_city_run_does_not_wait_on_a_team_between_readings():
    from brain import config

    partners = config.load(PartnersConfig, "partners", config.home() / "config" / "partners.city.yaml")
    assert partners.brain.head_start_s == 0


def journal_rows(spec) -> int:
    state = open_state(spec)
    state.close()
    return state.rows


async def test_the_journal_stays_bounded_across_many_saves(state_at):
    saves = []
    readings = [water(100 * i, 0.3) for i in range(1, 61)]
    await play(scenario(readings), on_service=kept_state(state_at, saves, save_coalesce_s=0, journal_keep_rows=10))
    assert len(saves) == 61 and journal_rows(state_at("brain.sqlite")) <= 20  # a save at start and one per reading; at most twice the rows kept


async def test_a_state_restored_after_compaction_is_the_state_restored_before_it(state_at):
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        async with Life(twin_server, guardian_client, state_at("whole.sqlite")) as first:
            await first.handle(7)  # crime, pursuit, perimeter: inc-0001 is open with four decisions
        state_at.copy("whole.sqlite", "compacted.sqlite")
        compacting = PartnersConfig.model_validate({"brain": {"journal_keep_rows": 1}})
        async with Life(twin_server, guardian_client, state_at("compacted.sqlite"), compacting) as life:
            await life.service._save()

        def state(life):
            service = life.service
            incident = service.triage.incidents["inc-0001"]
            return (service.triage.snapshot(), service.store.snapshot(), service._actuation.gate.snapshot(), service.perception.snapshot(),
                    [service.store.provenance(f"dec-000{n}") for n in range(1, 5)],
                    [(r, service.store.verdict_of(r).status) for r in incident.evidence], service.store.twin_refs(incident.evidence))

        async with Life(twin_server, guardian_client, state_at("whole.sqlite")) as whole:
            expected = state(whole)
        async with Life(twin_server, guardian_client, state_at("compacted.sqlite")) as compacted:
            assert state(compacted) == expected

    assert journal_rows(state_at("compacted.sqlite")) < journal_rows(state_at("whole.sqlite"))


async def test_a_closed_incidents_threads_leave_the_checkpointers():
    services = []
    result = await play(load_scenario("t14"), on_service=services.append)
    service = services[0]

    assert [e.subject for e in result.sink.of("brain.incident.closed")] == ["inc-0001"]
    assert "inc-0001" not in service._graph.checkpointer.storage
    assert result.sink.of("brain.deliberation.finished") and not service.deliberations._graph.checkpointer.storage  # a team thread ends with its run


async def test_the_corridor_planner_keeps_its_checkpoints_beside_the_state_file(state_at):
    services = []

    def attach(service):
        kept_state(state_at, [])(service)
        services.append(service)
    await play(load_scenario("t12"), on_service=attach)

    beside = state_at("brain.plan.sqlite") if state_at.backend == "sqlite" else state_at("brain.sqlite")  # Postgres: the same database
    assert services[0]._actuation.on_dispatch.__self__.checkpoint_db == str(beside)
