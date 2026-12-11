"""A jam is acted on: a public advisory once it has lasted, with or without a signal to set, and never for a blip that clears at once."""

from brain.scenario import inproc_partners
from tests.test_green_service import play, reading, scenario_of, sent

NO_SIGNALS = frozenset({"set_signal_phase"})  # a Twin that cannot set a signal, like the city Twin


def jam(at_s, congestion=0.85):
    return reading(at_s, "tcam-03-01", "traffic_camera", "zone-03", congestion_score=congestion, vehicle_count=30, avg_speed_kmh=8.0)


async def test_a_jam_that_lasts_gets_one_public_advisory_even_when_the_twin_has_no_signal_to_set():
    result = await play(scenario_of([jam(0), jam(40), jam(80)]), inproc_partners(NO_SIGNALS))

    advisories = sent(result)
    assert len(advisories) == 1 and "traffic" in advisories[0].lower()  # three readings of one jam: one advisory, not three
    assert [e.data["action"] for e in result.sink.of("brain.decision.made")] == ["broadcast_alert"]


async def test_a_jam_that_clears_at_once_is_not_announced_to_the_public():
    result = await play(scenario_of([jam(0), jam(5, congestion=0.2)]), inproc_partners(NO_SIGNALS))

    assert sent(result) == []
    assert [e.data["outcome"] for e in result.sink.of("brain.incident.closed")] == ["cleared"]


async def test_a_lasting_jam_with_a_signal_to_set_is_given_green_and_announced():
    result = await play(scenario_of([jam(0), jam(40)]))

    assert sorted({c["call"]["action"] for c in result.actuator_calls}) == ["broadcast_alert", "set_signal_phase"]


async def test_a_jam_that_flaps_is_one_incident_until_it_has_been_gone_for_two_minutes():
    flap = [jam(0), jam(20, 0.2), jam(40), jam(60, 0.2), jam(80), jam(100, 0.2), jam(400), jam(420, 0.2)]

    result = await play(scenario_of(flap), inproc_partners(NO_SIGNALS))

    assert len(result.sink.of("brain.incident.opened")) == 2  # the flapping one, and the one 5 minutes later
    assert len(sent(result)) == 1  # announced once: the reopened incident is the same incident, and its alert is not repeated


async def test_one_long_jam_is_one_incident_and_one_advisory_however_long_it_lasts():
    result = await play(scenario_of([jam(30 * i) for i in range(60)]), inproc_partners(NO_SIGNALS))  # 30 minutes of readings, past the 10-minute merge window

    assert len(result.sink.of("brain.incident.opened")) == 1 and len(sent(result)) == 1


async def test_a_jam_that_comes_back_is_announced_as_reopened():
    result = await play(scenario_of([jam(0), jam(20, 0.2), jam(40)]), inproc_partners(NO_SIGNALS))

    assert [(e.subject, e.data["zone_id"]) for e in result.sink.of("brain.incident.reopened")] == [("inc-0001", "zone-03")]
