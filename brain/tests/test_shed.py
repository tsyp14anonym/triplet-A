"""Load shedding: remove at least the excess, at the least impact, exactly (checked against brute force)."""

import itertools

from brain.engines.shed import shed

LOADS = {"z1": 400.0, "z2": 300.0, "z3": 250.0, "z4": 120.0}
IMPACT = {"z1": 10.0, "z2": 1.0, "z3": 2.0, "z4": 1.0}  # z1 has the hospital


def brute(loads, capacity, ratio, impact):
    excess = sum(loads.values()) - ratio * capacity
    best = None
    for r in range(len(loads) + 1):
        for combo in itertools.combinations(sorted(loads), r):
            if sum(loads[z] for z in combo) >= excess:
                cost = sum(impact[z] for z in combo)
                best = cost if best is None or cost < best else best
    return best


def test_shedding_removes_enough_load_with_the_least_impact_matching_brute_force():
    result = shed(LOADS, 900.0, 0.8, IMPACT)  # 1070 kW against a 720 kW target: 350 kW to lose

    assert result.load_removed_kw >= result.excess_kw == 350.0
    assert result.impact == brute(LOADS, 900.0, 0.8, IMPACT) and result.certificate.status == "optimal"


def test_shedding_never_picks_a_zone_whose_cut_would_darken_a_hospital_if_another_set_suffices():
    assert "z1" not in shed(LOADS, 900.0, 0.8, IMPACT).disconnect


def test_a_hospital_zone_is_chosen_only_when_nothing_else_will_do():
    assert "z1" in shed({"z1": 400.0, "z2": 100.0}, 300.0, 0.8, {"z1": 10.0, "z2": 1.0}, protected={"z1"}).disconnect


def test_two_zones_are_shed_rather_than_one_that_darkens_a_hospital_even_when_their_weights_add_up_to_more():
    # H darkens the hospital (weight 10); P and F a police and a fire station (8 each). Either H alone or P and F cover the excess.
    loads, impact = {"H": 400.0, "P": 200.0, "F": 200.0}, {"H": 10.0, "P": 8.0, "F": 8.0}

    result = shed(loads, 562.5, 0.8, impact, protected={"H"})  # 800 kW against a 450 kW target: 350 kW to lose

    assert result.disconnect == ["F", "P"] and result.impact == 16.0
    assert shed(loads, 562.5, 0.8, impact).disconnect == ["H"]  # without the protection, the weights alone pick the hospital


def test_nothing_is_shed_when_the_grid_is_under_the_target():
    result = shed(LOADS, 2000.0, 0.8, IMPACT)

    assert result.disconnect == [] and result.certificate.status == "optimal"


def test_the_same_loads_give_the_same_choice_every_time():
    assert len({tuple(shed(LOADS, 900.0, 0.8, IMPACT).disconnect) for _ in range(5)}) == 1


async def test_the_feeder_shedder_protects_each_zone_whose_loss_darkens_a_hospital(monkeypatch):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from brain.engines import cascade as cascade_module
    from brain.engines.cascade import Impact
    from brain.engines.shed import FeederShedder

    loads = {"H": 400.0, "P": 200.0, "F": 200.0}
    dark = {"H": Impact(["hosp"], 10.0, {"hospital": 1}), "P": Impact(["pol"], 8.0, {"police_station": 1}), "F": Impact(["fire"], 8.0, {"fire_station": 1})}
    readings = {("reading", f"pl-{z}#1"): {"reading": SimpleNamespace(type="power_load", zone_id=z, value={"load_kw": kw}, timestamp=datetime(2026, 12, 5, tzinfo=UTC), reading_id=f"pl-{z}#1")}
                for z, kw in loads.items()}
    store = SimpleNamespace(g=SimpleNamespace(nodes=lambda data=False: list(readings.items())),
                            verdict_of=lambda reading_id: SimpleNamespace(status=SimpleNamespace(value="trusted")))
    monkeypatch.setattr(cascade_module, "load_feeders", lambda store: {"north": {"capacity_kw": 562.5, "zones": ["H", "P", "F"]}})
    monkeypatch.setattr(cascade_module, "load_dependencies", lambda store: {})
    monkeypatch.setattr(cascade_module, "cascade", lambda store, deps, zones: dark[next(iter(zones))])

    feeder, plan, kw, impact = await FeederShedder(0.8).plan(store, "H")

    assert feeder == "north" and plan.disconnect == ["F", "P"]
