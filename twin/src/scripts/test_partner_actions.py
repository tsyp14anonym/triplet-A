#!/usr/bin/env python3
"""The actions a partner layer takes on the road network, on the real SUMO city:

* signals (traffic_signals.py through the bridge's operator command): a junction held at red and at flashing amber shows it, goes
  back to its own plan when the time is up, and a junction an emergency or a scene holds is left alone; favouring a sector keeps the
  plan running;
* recall_unit: a unit working an incident is stood down, drives home, and the call it answered is open again.
"""
from __future__ import annotations

import sys

import sumo_bridge

STEP = 0.1


def run(traci, traffic, engine, seconds: float) -> None:
    for _ in range(int(seconds / STEP)):
        traci.simulationStep()
        sumo_bridge.SIGNALS.step(traci)
        sumo_bridge.make_state(traffic, engine, build_packet=False)


def main() -> int:
    sumo_bridge.prepare_environment()
    import traci  # type: ignore

    traci.start(sumo_bridge.sumo_command(STEP), verbose=False)
    traffic = sumo_bridge.TrafficState(traci)
    engine = sumo_bridge.create_engine(traci, True, STEP)
    failures: list[str] = []
    try:
        run(traci, traffic, engine, 30)
        lights = traci.trafficlight
        net = sumo_bridge.NET
        controllers = sorted({s["controller"] for s in net.signals})
        first, second = controllers[0], controllers[1]

        def command(target: str, mode: str, seconds: float, centres: dict | None = None) -> str:
            _, message = sumo_bridge.apply_operator_command({"command": "signals", "target": target, "mode": mode, "seconds": seconds, "centres": centres or {}}, traci, False, engine)
            return message

        # red, then back to the plan
        print(command(first, "red", 5))
        state = lights.getRedYellowGreenState(first)
        if set(state) != {"r"}:
            failures.append(f"{first} held at red shows {state}")
        run(traci, traffic, engine, 6)
        if lights.getProgram(first) != "0":
            failures.append(f"{first} did not go back to its plan after the red hold (program {lights.getProgram(first)})")
        # flashing amber
        print(command(first, "flashing", 3))
        if set(lights.getRedYellowGreenState(first)) != {"o"}:
            failures.append(f"{first} flashing shows {lights.getRedYellowGreenState(first)}")
        print(command(first, "restore", 1))
        if lights.getProgram(first) != "0":
            failures.append(f"{first} restore left program {lights.getProgram(first)}")
        # a junction someone else holds is left alone, and never released by us
        width = len(lights.getRedYellowGreenState(second))
        lights.setRedYellowGreenState(second, "G" * width)
        message = command(second, "red", 5)
        if "left alone" not in message or set(lights.getRedYellowGreenState(second)) != {"G"}:
            failures.append(f"a held junction was taken over: {message} / {lights.getRedYellowGreenState(second)}")
        lights.setProgram(second, "0")
        # a sector: favour its junctions (two made-up sectors split the city east and west)
        centres = {"W": (-500.0, 0.0), "E": (500.0, 0.0)}
        west = sumo_bridge.SIGNALS.junctions(net, "SIG-W", centres)
        east = sumo_bridge.SIGNALS.junctions(net, "SIG-E", centres)
        if not west or not east or set(west) & set(east) or len(west) + len(east) != len(controllers):
            failures.append(f"sector split is wrong: west {len(west)}, east {len(east)}, of {len(controllers)}")
        print(command("SIG-W", "favour", 20, centres))
        run(traci, traffic, engine, 10)
        if any(lights.getProgram(tls) != "0" for tls in west):
            failures.append("favouring took a junction off its plan")
        if sumo_bridge.SIGNALS.state(0)["favour"] != len(west):
            failures.append(f"favour state counts {sumo_bridge.SIGNALS.state(0)}")
        print(command("nowhere", "red", 5, centres))

        # recall: a unit working an incident goes home and its call opens again
        incident_id = engine.handle_command({"command": "incident", "action": "trigger", "type": "rear_end", "params": {}, "request": "t-recall"})
        if not incident_id.startswith("INC-"):
            failures.append(f"trigger failed: {incident_id}")
        else:
            incident = engine.incidents[incident_id]
            unit_id = ""
            for _ in range(int(240 / STEP)):
                traci.simulationStep()
                sumo_bridge.make_state(traffic, engine, build_packet=False)
                if incident.units:
                    unit_id = next(iter(incident.units))
                    break
            if not unit_id:
                failures.append("no unit was dispatched to the collision in 240 s")
            else:
                kind = incident.units[unit_id]["kind"]
                print(engine.handle_command({"command": "incident", "action": "recall_unit", "unit": unit_id, "incident": "INC-9999", "request": "t-r0"}))
                result = engine.handle_command({"command": "incident", "action": "recall_unit", "unit": unit_id, "incident": incident_id, "request": "t-r1"})
                print(result)
                unit = engine.fleet.units[unit_id]
                if "recalled" not in result or unit_id in incident.units or unit.incident_id:
                    failures.append(f"recall did not stand {unit_id} down: {result}, incident_id={unit.incident_id!r}")
                reopened = [r for r in incident.unit_requests if r["kind"] == kind and not r["unit"]]
                if not reopened:
                    failures.append(f"the {kind} call {unit_id} answered was not reopened")
                again = engine.handle_command({"command": "incident", "action": "recall_unit", "unit": unit_id, "incident": incident_id, "request": "t-r2"})
                if "not working" not in again:
                    failures.append(f"a second recall was accepted: {again}")
                run(traci, traffic, engine, 30)
                if unit.status in ("en_route", "mobilizing", "on_scene") and unit.incident_id != incident_id:
                    failures.append(f"{unit_id} is still {unit.status} after the recall")
                print(f"{unit_id} after recall: {unit.status}; incident units now {sorted(incident.units)}")
    finally:
        traci.close()
    if failures:
        print("PARTNER_ACTIONS_TEST_FAILED\n  " + "\n  ".join(failures))
        return 1
    print("PARTNER_ACTIONS_TEST_OK signals red/flashing/restore/favour, held junctions left alone, recall reopens the call")
    return 0


if __name__ == "__main__":
    sys.exit(main())
