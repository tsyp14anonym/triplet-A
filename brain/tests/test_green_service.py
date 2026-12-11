"""The green watch inside a running Brain: a scenario of air readings a minute apart, in a deterministic run (reading time follows `at_ms`)."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from brain.config import GreenPolicy, ModelsConfig, Policy
from brain.contracts import VerdictStatus
from brain.contracts.models import AirQuality
from brain.explain import explain_decision
from brain.green import GreenWatch
from brain.runtime import BrainService
from brain.scenario import inproc_partners, load_scenario, run_scenario

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


def reading(at_s, sensor, kind, zone, **value):
    return {"at_ms": at_s * 1000, "sensor_id": sensor, "type": kind, "zone_id": zone, "value": value}


def air(values, sensor="air-01-01", zone="zone-01", every_s=60, start_s=0):
    return [reading(start_s + i * every_s, sensor, "air_quality", zone, aqi=aqi) for i, aqi in enumerate(values)]


def scenario_of(events, untrusted=(), **extra):
    scenario = load_scenario("t15")  # any city will do: its topology, with its own streams and faults replaced
    scenario.update(events=sorted(events, key=lambda e: e["at_ms"]), faults={}, expect={}, guardian={"default": "trusted", "overrides": {s: "untrusted" for s in untrusted}}, **extra)
    return scenario


async def play(scenario, partners=None):
    return await run_scenario(scenario, partners or inproc_partners(), models=MODELS, speed=0, timeout_s=30, deterministic=True)


def reports(result):
    return [e.data["sectors"] for e in result.sink.of("brain.green.report")]


async def test_a_trusted_air_reading_stream_gives_periodic_reports():
    result = await play(scenario_of(air([60, 70, 80, 90])))

    found = reports(result)
    assert len(found) >= 2
    assert found[-1] == [{"zone_id": "zone-01", "aqi": 90.0, "trend_aqi_per_min": 10.0, "seconds_to_smog": 360, "co2_index": None, "watch": True}]


async def test_an_untrusted_air_reading_counts_for_nothing():
    spoof = air([400, 400, 400, 400], sensor="air-01-02")  # the Guardian does not vouch for this one

    found = reports(await play(scenario_of(air([60, 70, 80, 90]) + spoof, untrusted=["air-01-02"])))

    assert found and found[-1][0]["aqi"] == 90.0  # not the mean with 400


async def test_traffic_alone_gives_no_report_but_rides_along_in_a_sector_with_air():
    road = [reading(i * 60, "tcam-01-01", "traffic_camera", "zone-01", congestion_score=0.8, vehicle_count=20, avg_speed_kmh=10.0) for i in range(4)]
    road += [reading(i * 60, "tcam-02-01", "traffic_camera", "zone-02", congestion_score=0.9, vehicle_count=30, avg_speed_kmh=5.0) for i in range(4)]

    found = reports(await play(scenario_of(air([60, 70, 80, 90]) + road)))

    assert {s["zone_id"] for sectors in found for s in sectors} == {"zone-01"}  # zone-02 has traffic only
    assert found[-1][0]["co2_index"] == 72


async def test_switched_off_gives_nothing():
    events = air([60, 70, 80, 90])

    on = await play(scenario_of(events))
    off = await play(scenario_of(events, policy={"green": {"watch": "off"}}))

    assert reports(on) and not [t for t in off.sink.types() if t.startswith("brain.green.")]


# --- the early alert -------------------------------------------------------------------------------------------------


def alerts(result):
    return [e for e in result.sink.of("brain.decision.made") if e.data["action"] == "broadcast_alert"]


def sent(result):
    return [c["call"]["params"]["message"] for c in result.actuator_calls if c["call"]["action"] == "broadcast_alert"]


async def test_a_rising_sector_gets_one_gated_alert():
    result = await play(scenario_of(air([60, 70, 80, 90])))

    assert [(e.subject, e.data["kind"], e.data["aqi"], e.data["seconds_to_smog"]) for e in result.sink.of("brain.green.warned")] == [("air-zone-01-1", "rising", 90.0, 360)]
    assert [e.subject for e in alerts(result)] == ["watch-air-zone-01-1"]
    assert sent(result) == [Policy().desks.air_rising.format(zone="Harbor", when="6 minutes")]  # the zone's name, the time to the smog line


async def test_every_episode_of_a_sector_is_sent_not_only_the_first():
    values = []
    for _ in range(9):
        values += [105, 105, 40, 40, 40, 40]  # an episode, then three quiet checks to re-arm

    result = await play(scenario_of(air(values)))

    assert len(sent(result)) == 9 and result.sink.of("brain.action.repeated") == []  # the gate does not take a new episode for a repeat of the first
    assert [e.subject for e in alerts(result)][:3] == ["watch-air-zone-01-1", "watch-air-zone-01-2", "watch-air-zone-01-3"]


async def test_the_flood_prewarning_is_sent_again_for_a_second_episode_on_the_same_gauge():
    up, down = [0.30, 0.35, 0.40, 0.45, 0.50, 0.55], [0.30, 0.25, 0.20, 0.20, 0.20, 0.20]  # +0.1 m a minute: the 1 m line in about 5 minutes
    events = [reading(i * 30, "wl-01-01", "water_level", "zone-01", level_m=m) for i, m in enumerate(up + down + up + down + up)]

    result = await play(scenario_of(events))

    assert len(sent(result)) == 3 and result.sink.of("brain.action.repeated") == []
    assert [e.subject for e in alerts(result)] == ["watch-wl-01-01", "watch-wl-01-01-2", "watch-wl-01-01-3"]  # the first keeps the id it always had


async def test_a_steady_high_sector_gets_one_alert_only():
    result = await play(scenario_of(air([105, 105, 105, 105, 105])))

    assert [e.data["kind"] for e in result.sink.of("brain.green.warned")] == ["level"]
    assert sent(result) == [Policy().desks.air_watch.format(zone="Harbor")]


async def test_no_alert_while_a_smog_incident_is_open():
    result = await play(scenario_of(air([160, 160, 160, 160])))

    assert [e.data["type"] for e in result.sink.of("brain.incident.opened")] == ["smog"]
    assert result.sink.of("brain.green.warned") == []  # the incident's own advisory speaks for the sector


async def test_a_twin_that_cannot_send_alerts_does_not_break_the_run():
    result = await play(scenario_of(air([60, 70, 80, 90])), inproc_partners(frozenset({"broadcast_alert"})))

    blocked = result.sink.of("brain.action.blocked")
    assert result.actuator_calls == [] and len(result.sink.of("brain.green.warned")) == 1  # said once, and the gate says why nothing was sent
    assert [(e.subject, e.data["check"], e.data["would_have"]) for e in blocked] == [("watch-air-zone-01-1", "capability", "broadcast_alert")]


async def test_the_explanation_of_an_air_alert_names_the_watch():
    result = await play(scenario_of(air([60, 70, 80, 90])))
    events = [e.model_dump(mode="json") for e in result.sink.events]

    explanation = explain_decision(events, alerts(result)[0].data["decision_id"])

    assert any(s.event_type == "brain.green.warned" and "AQI 90" in s.fact and "proposed an early warning" in s.fact for s in explanation.steps), [s.fact for s in explanation.steps]


# --- the watch is a side job on the reading path --------------------------------------------------------------------


def watched(green):
    """A bare Brain with just what `_green` touches, and the events it emitted."""
    emitted = []
    brain = SimpleNamespace(green=green, timeline=SimpleNamespace(emit=lambda *event: emitted.append(event)), triage=SimpleNamespace(incidents={}))
    brain._green_check = lambda *args: BrainService._green_check(brain, *args)
    t0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    def feed(at_s, aqi, status=VerdictStatus.TRUSTED):
        reading = SimpleNamespace(type="air_quality", sensor_id="a1", zone_id="A", reading_id=f"r{at_s}", timestamp=t0 + timedelta(seconds=at_s))
        return BrainService._green(brain, reading, AirQuality(aqi=aqi), SimpleNamespace(status=status), "t")

    return feed, emitted


async def test_a_reading_the_guardian_does_not_vouch_for_cannot_move_the_watchs_clock():
    feed, emitted = watched(GreenWatch(GreenPolicy()))

    await feed(0, 60)
    await feed(86400, 400, VerdictStatus.UNTRUSTED)  # a device whose clock is a day ahead
    await feed(60, 70)
    await feed(120, 80)

    assert [e[0] for e in emitted] == ["brain.green.report"] * 2  # the watch still checks on the readings it trusts


async def test_a_failure_in_the_watch_never_stops_the_reading_behind_it():
    class Broken(GreenWatch):
        def observe(self, *args, **kwargs):
            raise RuntimeError("boom")

    feed, emitted = watched(Broken(GreenPolicy()))

    await feed(0, 60)  # must not raise: the reflexes after it still have to run

    assert [e[0] for e in emitted] == ["brain.green.failed"] and "boom" in emitted[0][2]["error"]
