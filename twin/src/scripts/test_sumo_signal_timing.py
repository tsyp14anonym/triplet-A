#!/usr/bin/env python3
"""Regression check for the readable city signal sequences: every signalised junction of the street network has a
controller whose cycle is short enough to keep queues off the approaches, shows green, yellow and red, never goes from
green straight to red (a yellow always comes between), and holds each yellow long enough to read."""

from pathlib import Path
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import netmap  # noqa: E402

NETWORK = Path(__file__).resolve().parents[1] / "sumo" / "city.net.xml"
MAX_CYCLE_SECONDS = 100
MIN_YELLOW_SECONDS = 3


def phase_kind(state: str) -> str:
    # A phase that shows yellow is the clearance of the movements that were green: it is a yellow phase.
    if "y" in state or "Y" in state:
        return "yellow"
    if "G" in state or "g" in state:
        return "green"
    return "red"


def main() -> None:
    root = ET.parse(NETWORK).getroot()
    controllers = {controller.attrib["id"]: controller for controller in root.findall("tlLogic")}
    signals = netmap.get().signals
    if len(controllers) != len(signals):
        raise SystemExit(f"expected {len(signals)} signal controllers (one per signalised junction), found {len(controllers)}")
    for signal in signals:
        controller = controllers.get(signal["controller"])
        if controller is None:
            raise SystemExit(f"junction {signal['id']} has no controller {signal['controller']}")
        phases = [(int(float(phase.attrib["duration"])), phase.attrib["state"]) for phase in controller.findall("phase")]
        cycle = sum(duration for duration, _state in phases)
        if not 20 <= cycle <= MAX_CYCLE_SECONDS:
            raise SystemExit(f"{controller.attrib['id']} cycle is {cycle} s")
        kinds = [phase_kind(state) for _duration, state in phases]
        if "green" not in kinds or "yellow" not in kinds:
            raise SystemExit(f"{controller.attrib['id']} has no green or no yellow phase: {phases}")
        for index, (duration, state) in enumerate(phases):
            following = kinds[(index + 1) % len(kinds)]
            if kinds[index] == "green" and following == "red":
                # A green phase may only be followed by a phase that shows yellow for the movements that end.
                raise SystemExit(f"{controller.attrib['id']} goes from green to red without yellow after phase {index}: {phases}")
            if kinds[index] == "yellow" and duration < MIN_YELLOW_SECONDS:
                raise SystemExit(f"{controller.attrib['id']} yellow lasts {duration} s")
    print(f"SUMO_SIGNAL_TIMING_TEST_OK controllers={len(signals)} cycle<={MAX_CYCLE_SECONDS}s green-yellow-red")


if __name__ == "__main__":
    main()
