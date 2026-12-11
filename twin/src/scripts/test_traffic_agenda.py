#!/usr/bin/env python3
"""The vehicles' agendas against a real SUMO run (from scripts/, with the bundled Python): at 09:00 the agenda's share of the
fleet drives; a clock jump to 02:00 takes every vehicle whose agenda says parked off the road at once (parked in a lot or away)
and announces them for Godot to fade out; a jump to 08:00 brings the morning traffic back in through the gates and out of
the lots; every vehicle's agenda reaches Godot within about a second (sent when it changes, otherwise about once a second,
so the packet stays well inside the UDP limit)."""
from __future__ import annotations

import sys

import sumo_bridge


def civilians(state: dict) -> list[dict]:
    return [vehicle for vehicle in state["vehicles"] if str(vehicle["id"]).startswith("civ_") and not str(vehicle["id"]).startswith("civ_inc")]


def agendas_within(traffic, wall_seconds: float) -> tuple[set, dict]:
    ## Steps the simulation for a little more than the resend interval (wall clock) and returns which vehicles had their
    ## agenda in at least one packet, with the last state.
    import time
    import traci  # type: ignore
    seen: set = set()
    state = {}
    started = time.monotonic()
    while time.monotonic() - started < wall_seconds:
        traci.simulationStep()
        state = sumo_bridge.make_state(traffic, None, build_packet=True)
        seen.update(str(vehicle["id"]) for vehicle in state["vehicles"] if "agenda" in vehicle)
    return seen, state


def run(traffic, seconds: float) -> dict:
    import traci  # type: ignore
    state = {}
    for _ in range(int(seconds * 15)):
        traci.simulationStep()
        state = sumo_bridge.make_state(traffic, None, build_packet=True)
    return state


def main() -> int:
    sumo_bridge.prepare_environment()
    import traci  # type: ignore
    import parking_lots
    import traffic_agenda
    import xml.etree.ElementTree as ET
    traci.start(sumo_bridge.sumo_command(1.0 / 15.0), verbose=False)
    traffic = sumo_bridge.TrafficState(traci)
    sumo_bridge.PARKING = parking_lots.ParkingLots(traci, sumo_bridge.OUTBOUND_GATES, sumo_bridge.visual_class_for_type)
    trips = [(str(t.get("id")), str(t.get("type", "car"))) for t in ET.parse(sumo_bridge.ROUTES).getroot().findall("trip")]
    sumo_bridge.FLEET = traffic_agenda.FleetScheduler(traci, traffic_agenda.FleetAgenda(trips), sumo_bridge.PARKING, sumo_bridge.OUTBOUND_GATES,
                                                      sumo_bridge.INBOUND_GATES, sumo_bridge.CIVILIAN_TYPES)
    failures = 0

    def check(ok: bool, text: str) -> None:
        nonlocal failures
        print(("PASS " if ok else "FAIL ") + text)
        failures += 0 if ok else 1

    run(traffic, 90.0)                                   # the warm-up: the whole fleet enters
    sumo_bridge.apply_operator_command({"command": "city_clock", "minute": 540, "day": 0}, traci, False)
    state = run(traffic, 30.0)
    day = civilians(state)
    target_day = state["traffic_agenda"]["driving_target"]
    seen, recent = agendas_within(traffic, 1.3)
    missing = [str(vehicle["id"]) for vehicle in civilians(recent) if vehicle.get("type") in sumo_bridge.CIVILIAN_TYPES and str(vehicle["id"]) not in seen]
    check(not missing, f"09:00: every civilian vehicle's agenda arrives within a second (missing: {missing[:5]})")
    size = len(sumo_bridge.encode_state(recent))
    check(size < 50000, f"09:00: a packet is {size} bytes, well inside the UDP limit")
    check(abs(len(day) - target_day) <= 12, f"09:00: {len(day)} vehicles in the streets for an agenda target of {target_day}")

    sumo_bridge.apply_operator_command({"command": "city_clock", "minute": 120, "day": 0, "jump": True}, traci, False)
    state = run(traffic, 1.5)
    night = civilians(state)
    vanished = state.get("vanished", [])
    check(len(vanished) >= 25, f"02:00 jump: {len(vanished)} vehicles taken off the road at once and announced for fading")
    check(len(night) <= state["traffic_agenda"]["driving_target"] + 2, f"02:00 jump: {len(night)} vehicles left in the streets (agenda: {state['traffic_agenda']['driving_target']})")
    parked = state["traffic_agenda"]["parked"]
    capacity = sum(lot["capacity"] for lot in state["parking"]["lots"])
    check(parked >= min(capacity - 4, 80), f"02:00: {parked} of {capacity} bays taken by the parked fleet")
    quiet = sum(1 for lot in state["parking"]["lots"] for car in lot["cars"] if car.get("quiet"))
    check(quiet >= 20, f"02:00: {quiet} cars put straight in a bay, nobody walking from them")
    state = run(traffic, 60.0)
    agenda_now = state["traffic_agenda"]
    check(len(civilians(state)) <= agenda_now["driving_target"] + agenda_now["leaving_city"] + 2,
          f"02:00 + 1 min: still only {len(civilians(state))} vehicles out (agenda {agenda_now['driving_target']}, {agenda_now['leaving_city']} driving out of the city)")

    sumo_bridge.apply_operator_command({"command": "city_clock", "minute": 480, "day": 1, "jump": True}, traci, False)
    state = run(traffic, 90.0)
    morning = civilians(state)
    check(len(morning) >= 25, f"08:00 jump: the morning traffic comes back ({len(morning)} vehicles out after 90 s, agenda {state['traffic_agenda']['driving_target']})")
    left = sum(lot["left_total"] for lot in state["parking"]["lots"])
    check(left >= 3, f"08:00: parked cars leave their bays for the morning ({left} so far)")
    traci.close()
    print("traffic agenda: %s" % ("OK" if failures == 0 else f"{failures} FAILED"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
