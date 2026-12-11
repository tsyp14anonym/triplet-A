"""A signal command the Twin does not have: favour the queued approaches of one sector's traffic lights, for the Brain's jam response.

The Twin changes signals only for its own emergency units, so a jam had no controller to act on (INTEGRATION.md). Two halves, neither
changing the Twin team's files: `install_gateway` adds the tool `favour_signals` for the Brain (deploy/city/calls_to_guardian.py calls it);
run in place of sumo_bridge.py (deploy/city/twin.sh), this file runs their bridge with the command handled. Only the length of a phase is
changed, so each junction keeps its own order and ambers. Drop this once the Twin offers signal control.
"""

import json
import os
import socket
import sys

TOOL = "favour_signals"
GREEN_S, CUT_S = 40.0, 5.0  # what a queued green gets; what is left of a green that holds up a much longer queue


def controllers_in(signals, to_world, centres, sector) -> list[str]:
    """The junctions nearer to `sector`'s centre than to any other, as the Brain places an incident."""
    def nearest(x, z):
        return min(centres, key=lambda s: (centres[s][0] - x) ** 2 + (centres[s][1] - z) ** 2)

    return sorted({s["controller"] for s in signals if nearest(*to_world(s["x"], s["y"])) == sector})


class Favour:
    def __init__(self) -> None:
        self.until: dict[str, float] = {}
        self.phase: dict[str, int] = {}  # decided once per phase

    def ask(self, controllers, seconds: float, now: float) -> None:
        for tls in controllers:
            self.until[tls] = now + seconds
            self.phase.pop(tls, None)

    def step(self, traci) -> None:
        if not self.until:
            return
        now, lights = traci.simulation.getTime(), traci.trafficlight
        for tls, until in list(self.until.items()):
            if now >= until:
                del self.until[tls]
                continue
            if self.phase.get(tls) == (phase := lights.getPhase(tls)):
                continue
            self.phase[tls] = phase
            state = lights.getRedYellowGreenState(tls)
            if lights.getProgram(tls) != "0" or "y" in state.lower():  # held for an emergency unit, or amber
                continue
            green, red = set(), set()
            for index, links in enumerate(lights.getControlledLinks(tls)):
                (green if state[index] in "gG" else red).update(link[0] for link in links)
            waiting, held = (sum(traci.lane.getLastStepHaltingNumber(lane) for lane in lanes) for lanes in (green, red - green))
            seconds = GREEN_S if waiting and waiting >= held else CUT_S if held > 2 * waiting else None
            if seconds:
                lights.setPhaseDuration(tls, seconds)
                print(f"signal {tls}: {waiting} waiting on green, {held} on red: this phase now has {seconds:.0f} s", flush=True)


def install_sumo(bridge) -> None:
    favour = Favour()
    apply, poll = bridge.apply_operator_command, bridge.poll_operator_commands

    def apply_operator_command(command, traci, paused, engine=None):
        if command.get("command") != TOOL:
            return apply(command, traci, paused, engine)
        controllers = controllers_in(bridge.NET.signals, bridge.NET.to_world, command["centres"], command["sector"])
        favour.ask(controllers, command["seconds"], traci.simulation.getTime())
        message = f"favouring {len(controllers)} signal(s) in sector {command['sector']}"
        print(message, flush=True)
        return paused, message

    def poll_operator_commands(receiver, traci, paused, engine=None):  # called once a tick
        result = poll(receiver, traci, paused, engine)
        favour.step(traci)
        return result

    bridge.apply_operator_command, bridge.poll_operator_commands = apply_operator_command, poll_operator_commands


def to_sumo(command: dict) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.sendto(json.dumps(command).encode(), ("127.0.0.1", int(os.environ["CITY_SUMO_CONTROL_PORT"])))


def install_gateway(gateway_class, server_class, tool_class, send=to_sumo) -> None:
    build, allow_list = server_class._build_tools, gateway_class._allow_list

    def favour(server, args):
        centres = {s["sector"]: [s["centre"]["x"], s["centre"]["z"]] for s in server.sim.request("list_sectors")["sectors"]}
        sector = str(args["sector"])
        if sector not in centres:
            raise ValueError(f"unknown sector {sector!r}")
        seconds = min(max(int(args.get("seconds", 120)), 1), 600)
        send({"command": TOOL, "sector": sector, "centres": centres, "seconds": seconds})
        return {"applied": f"signals of sector {sector} favour the queued approaches for {seconds} s"}

    def _build_tools(self):
        schema = {"type": "object", "properties": {"sector": {"type": "string"}, "seconds": {"type": "integer"}}, "required": ["sector"]}
        return [*build(self), tool_class(TOOL, "Give the queued approaches of one sector's traffic lights more green for a while.", schema, favour, read_only=False)]

    def _allow_list(self, identity):
        allowed = allow_list(self, identity)
        return [*allowed, TOOL] if allowed and self.role_of(identity) == "brain" else allowed

    server_class._build_tools, gateway_class._allow_list = _build_tools, _allow_list


if __name__ == "__main__":
    sys.path.insert(0, "/city/twin/src/scripts")
    import sumo_bridge

    install_sumo(sumo_bridge)
    raise SystemExit(sumo_bridge.main())
