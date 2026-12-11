"""Cross-incident reasoning, each switch off by default: hazard-aware routes, severity by sources, preempting a lower incident, compound incidents."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

from brain.config import Policy, WorkspacePolicy
from brain.contracts import Incident
from brain.departments import load_manifest
from brain.departments.team import ToolBox
from brain.engines.corridor import corridor
from brain.engines.dispatch import OptimalChooser, route_hops, scaled_severity, trusted_sources
from brain.engines.hazard import compound_signal, load_compound, open_zones
from brain.graph import actuation
from brain.knowledge.embedding import HashingEmbedder
from brain.knowledge.memory import MemoryKnowledgeBase
from brain.mind.salience import salience
from tests.conftest import T0
from tests.test_corridor import city as diamond
from tests.test_engines_dispatch import city as line
from tests.test_engines_dispatch import incident

SEVERITY = {"crime": 0.7, "fire": 0.9, "flood": 0.8, "accident": 0.7, "jam": 0.3, "overload": 0.8}


def test_every_switch_is_off_by_default():
    tactics = Policy().tactics

    assert not (tactics.avoid_hazard_zones or tactics.severity_by_sources or tactics.preempt_any or tactics.compound_incidents)


# ---- 1. hazard-aware routing

def test_the_corridor_goes_round_a_blocked_zone_and_times_the_real_road():
    free, round_it = corridor(diamond(), "H", "I", congestion={}), corridor(diamond(), "H", "I", congestion={}, blocked={"M"})

    assert free.path == ["H", "M", "I"] and round_it.path == ["H", "N1", "N2", "I"]
    assert round_it.eta_s == 180.0  # three crossings: the penalty steers the route, it is not time


def test_a_blocked_zone_with_no_way_round_is_still_crossed():
    assert corridor(diamond(), "H", "I", congestion={}, blocked={"M", "N1"}).path == ["H", "M", "I"]


def test_a_route_that_must_cross_a_hazard_is_no_dispatch_arc_and_the_end_zones_are_free():
    store, _ = line()  # zones 1..6 on a line

    hops = route_hops(store, {}, {"2"})

    assert hops("1", "3") is None and hops("1", "2") == 1.0 and hops("2", "4") == 2.0 and hops("6", "3") == 3.0


def test_the_chooser_sends_the_far_station_when_a_flood_cuts_the_near_one_off():
    store, act = line()
    incident(store, "inc-flood", "2", "flood", 0)
    asking = incident(store, "inc-2", "3", "robbery", 1)

    assert OptimalChooser({}).choose(act, asking, "3", {}, "police_station")["id"] == "ps-A"
    assert OptimalChooser({}, avoid_hazards=True).choose(act, asking, "3", {}, "police_station")["id"] == "ps-B"


# ---- 2. severity by sources

def test_severity_grows_a_quarter_a_source_up_to_a_cap():
    assert [scaled_severity(1.0, n) for n in (0, 1, 2, 3)] == [1.0, 1.0, 1.25, 1.5] and scaled_severity(1.0, 40) == 2.0


def test_only_trusted_sensors_count_as_sources(world):
    readings = [world.reading("wl-01-01", "water_level", "zone-01", {"level_m": 1.3}, 5), world.reading("wl-01-01", "water_level", "zone-01", {"level_m": 1.4}, 6),
                world.reading("wl-02-01", "water_level", "zone-02", {"level_m": 1.3}, 5), world.reading("wl-03-01", "water_level", "zone-03", {"level_m": 1.3}, 5, status="untrusted")]
    found = Incident(incident_id="inc-1", type="flood", zone_id="zone-01", occurred_at=T0, evidence=readings)

    assert trusted_sources(world.store, found) == 2


def test_congestion_makes_an_arc_cost_its_travel_time():
    hops = route_hops(diamond(), {"M": 1.0}, None)

    assert hops("H", "I") == 3.0  # round by N1 and N2: three crossings beat the jammed M (three times as slow as an empty zone, then I)
    assert route_hops(diamond(), {}, None)("H", "I") == 2.0


# ---- 3. preempting a lower-severity incident

def desk_for(world, monkeypatch):
    freed = []

    async def fake_stand_down(act, owner, units, **kw):
        freed.extend(u["unit_id"] for u in units)
        act.store.release_unit(units[0]["unit_id"])

    monkeypatch.setattr(actuation, "stand_down", fake_stand_down)
    events = []
    act = SimpleNamespace(store=world.store, rules=[SimpleNamespace(scope="preempted")], gate=SimpleNamespace(capabilities={"recall_unit"}),
                          timeline=SimpleNamespace(emit=lambda type, subject, data, *a, **k: events.append((type, data))),
                          preempt_severity=SEVERITY, asked_person=set())
    return act, freed, events


def out(world, owner_id, type_, unit_id, station="police-dispatch-05", at=0):
    owner = Incident(incident_id=owner_id, type=type_, zone_id="zone-05", occurred_at=T0 + timedelta(seconds=at), evidence=[])
    world.store.add_incident(owner)
    world.store.commit_unit(station, unit_id, incident_id=owner_id, mode="respond", zone_id="zone-05")


CALL = {"unit_type": "police", "zone_id": "zone-07", "mode": "pursuit", "target_id": "p-1"}
MANIFEST = SimpleNamespace(facility_type="police_station")


def preempt(act, asking):
    return asyncio.run(actuation.preempt_lower(act, asking, CALL, MANIFEST, asking.evidence, None))


def test_a_unit_is_taken_from_the_lowest_severity_incident_below_the_asking_one(world, monkeypatch):
    asking = world.crime()
    out(world, "inc-9", "accident", "u-accident")
    out(world, "inc-8", "jam", "u-jam")
    act, freed, events = desk_for(world, monkeypatch)

    assert preempt(act, asking) and freed == ["u-jam"] and not events


def test_nothing_is_taken_from_an_incident_that_is_not_lower_and_a_person_is_asked_once(world, monkeypatch):
    asking = world.crime()
    out(world, "inc-9", "accident", "u-accident")  # as severe as the crime: not lower
    act, freed, events = desk_for(world, monkeypatch)

    assert not preempt(act, asking) and not preempt(act, asking)
    assert freed == [] and [t for t, _ in events] == ["brain.human.needed"] and events[0][1]["why"] == "no_unit"


def test_a_unit_of_another_kind_of_station_is_no_help(world, monkeypatch):
    asking = world.crime()
    out(world, "inc-8", "jam", "u-fire", station="fire-dispatch-04")
    act, freed, _ = desk_for(world, monkeypatch)

    assert not preempt(act, asking) and freed == []


def test_a_call_that_already_went_out_takes_nothing(world, monkeypatch):
    asking = world.crime()
    world.store.commit_unit("police-dispatch-05", "u-mine", incident_id=asking.incident_id, mode="pursuit", zone_id="zone-07", target_id="p-1")
    out(world, "inc-8", "jam", "u-jam")
    act, freed, events = desk_for(world, monkeypatch)

    assert not preempt(act, asking) and freed == [] and not events


# ---- 4. compound incidents

def add(world, id_, type_, zone, readings=()):
    found = Incident(incident_id=id_, type=type_, zone_id=zone, occurred_at=T0, evidence=list(readings))
    world.store.add_incident(found)
    return found


def test_a_flood_beside_an_overload_or_jam_is_compound_and_one_two_hops_away_is_not(world):
    flood = add(world, "inc-1", "flood", "zone-02")
    near = add(world, "inc-2", "overload", "zone-05")  # one hop from zone-02
    far = add(world, "inc-3", "jam", "zone-08")

    assert compound_signal(flood, [flood, far], world.store) == 0.0
    assert compound_signal(flood, [flood, near, far], world.store) == 1.0
    assert compound_signal(near, [flood, near], world.store) == 0.0  # only a hazard is raised


def test_compound_salience_is_higher_but_never_lifts_untrusted_evidence(world):
    trusted = world.reading("wl-02-01", "water_level", "zone-02", {"level_m": 1.3}, 5)
    doubted = world.reading("wl-02-02", "water_level", "zone-02", {"level_m": 1.3}, 5, status="untrusted")
    policy = WorkspacePolicy()

    def score(evidence, compound):
        return salience(add(world, f"inc-{len(world.store.g)}", "flood", "zone-02", [evidence]), world.store, [], T0 + timedelta(seconds=10), policy, compound=compound)

    plain, lifted = score(trusted, 0.0), score(trusted, 1.0)
    assert lifted[0] > plain[0] and lifted[1]["compound"] == 1.0 and "compound" not in plain[1]
    assert score(doubted, 1.0)[0] == 0.0


def test_the_links_are_data_in_dependencies_yaml():
    assert load_compound() == {"hazards": ["flood", "fire"], "stress": ["overload", "jam"], "radius_hops": 1, "cut": ["flood"]}


async def test_a_flooded_zone_counts_as_cut_in_the_cascade_only_when_the_switch_is_on(world):
    flood = add(world, "inc-1", "flood", "zone-04")
    assert open_zones(world.store, ["flood"]) == {"zone-04"}

    def box(on):
        return ToolBox(world.store, MemoryKnowledgeBase(HashingEmbedder()), Policy.model_validate({"tactics": {"compound_incidents": on}}), flood, "UTILITIES", set(), flood.incident_id,
                       manifests={"UTILITIES": load_manifest("utilities")})

    assert (await box(False).graph_cascade("zone-05"))["cut"] == ["zone-05"]
    on = await box(True).graph_cascade("zone-05")
    assert on["cut"] == ["zone-05", "zone-04"] and set(on["dark"]) > set((await box(False).graph_cascade("zone-05"))["dark"])
