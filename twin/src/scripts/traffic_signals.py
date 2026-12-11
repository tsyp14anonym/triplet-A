"""Signal control for any partner layer: one controller per sector (SIG-<sector>), or one SUMO junction by its id.

Modes, each for a while and then back to the junction's own plan:
  * favour:   the queued approaches get more green. Only the length of the current phase changes, so every junction keeps its own
              order and ambers (a green with cars waiting runs 40 s, a green that holds up a much longer queue is cut to 5 s).
  * red:      every approach held at red (a closure, a hazard ahead).
  * flashing: amber flashing on every approach: drivers give way as at an unsigned junction.
A junction an emergency unit, a police officer or an incident scene is holding (its program is not the plan "0") is left alone, and a
hold of ours is never lifted over someone else's: it is restored only while the lights still show what we set.
"""
from __future__ import annotations

GREEN_S, CUT_S = 40.0, 5.0
MAX_S = 3600.0
MODES = ("favour", "red", "flashing", "restore")


def nearest_sector(centres: dict[str, tuple[float, float]], x: float, z: float) -> str:
    return min(centres, key=lambda s: (centres[s][0] - x) ** 2 + (centres[s][1] - z) ** 2)


class SignalControl:
    def __init__(self) -> None:
        self.favour_until: dict[str, float] = {}
        self.favour_phase: dict[str, int] = {}          # decided once per phase
        self.holds: dict[str, dict] = {}                # junction -> {"state": what we set, "until": time, "mode": red|flashing}
        self.log: list[str] = []

    # ---- which junctions

    @staticmethod
    def junctions(net, target: str, centres: dict[str, tuple[float, float]]) -> list[str]:
        """SIG-<sector> (or a bare sector letter): the junctions nearer that sector's centre than any other; else one junction id."""
        ids = {signal["controller"] for signal in net.signals}
        name = target.strip()
        if name in ids:
            return [name]
        sector = name.upper().removeprefix("SIG-")
        if sector not in centres:
            return []
        return sorted({s["controller"] for s in net.signals if nearest_sector(centres, *net.to_world(s["x"], s["y"])) == sector})

    # ---- commands

    def command(self, traci, junctions: list[str], mode: str, seconds: float) -> str:
        now = traci.simulation.getTime()
        seconds = max(1.0, min(float(seconds), MAX_S))
        lights = traci.trafficlight
        if mode not in MODES:
            return f"unknown signal mode {mode!r}"
        busy = 0
        for tls in junctions:
            self.favour_until.pop(tls, None)
            self.favour_phase.pop(tls, None)
            mine = self.holds.pop(tls, None)
            if mine is not None:
                self._release(lights, tls, mine)
            if mode == "restore":
                continue
            if lights.getProgram(tls) != "0":
                busy += 1                               # held by an emergency unit, the police or an incident scene
                continue
            if mode == "favour":
                self.favour_until[tls] = now + seconds
            else:
                count = len(lights.getRedYellowGreenState(tls))
                state = ("r" if mode == "red" else "o") * count
                lights.setRedYellowGreenState(tls, state)
                self.holds[tls] = {"state": state, "until": now + seconds, "mode": mode}
        done = len(junctions) - busy
        words = {"favour": "favour their queued approaches", "red": "held at red", "flashing": "flashing amber", "restore": "back on their own plan"}[mode]
        return f"{done} of {len(junctions)} signal(s) {words}" + ("" if mode == "restore" else f" for {seconds:.0f} s") + (f"; {busy} held by an emergency or a scene, left alone" if busy else "")

    @staticmethod
    def _release(lights, tls: str, hold: dict) -> None:
        try:
            if lights.getRedYellowGreenState(tls) == hold["state"]:
                lights.setProgram(tls, "0")
        except Exception:                               # the junction went away with the net: nothing to give back
            pass

    def state(self, now: float) -> dict[str, int]:
        """How many junctions are under each mode (small: it rides in every state packet)."""
        out = {"favour": len(self.favour_until), "red": 0, "flashing": 0}
        for hold in self.holds.values():
            out[hold["mode"]] += 1
        return out

    def junction_modes(self, now: float) -> dict[str, dict]:
        out = {tls: {"mode": "favour", "seconds_left": round(until - now, 1)} for tls, until in self.favour_until.items()}
        out |= {tls: {"mode": hold["mode"], "seconds_left": round(hold["until"] - now, 1)} for tls, hold in self.holds.items()}
        return out

    # ---- every step

    def step(self, traci) -> None:
        if not self.favour_until and not self.holds:
            return
        now, lights = traci.simulation.getTime(), traci.trafficlight
        for tls, hold in list(self.holds.items()):
            if now >= hold["until"]:
                del self.holds[tls]
                self._release(lights, tls, hold)
        for tls, until in list(self.favour_until.items()):
            if now >= until:
                del self.favour_until[tls]
                self.favour_phase.pop(tls, None)
                continue
            try:
                phase = lights.getPhase(tls)
                if self.favour_phase.get(tls) == phase:
                    continue
                self.favour_phase[tls] = phase
                state = lights.getRedYellowGreenState(tls)
                if lights.getProgram(tls) != "0" or "y" in state.lower():
                    continue
                green, red = set(), set()
                for index, links in enumerate(lights.getControlledLinks(tls)):
                    (green if state[index] in "gG" else red).update(link[0] for link in links if link)
                waiting = sum(traci.lane.getLastStepHaltingNumber(lane) for lane in green)
                held = sum(traci.lane.getLastStepHaltingNumber(lane) for lane in red - green)
                seconds = GREEN_S if waiting and waiting >= held else CUT_S if held > 2 * waiting else None
                if seconds:
                    lights.setPhaseDuration(tls, seconds)
            except Exception:
                self.favour_until.pop(tls, None)
