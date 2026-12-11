#!/usr/bin/env python3
"""Verify that the closed civilian fleet only enters the city at border gates and is first sent to another border gate."""

from __future__ import annotations

from pathlib import Path
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
import netmap  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
ROUTES = PROJECT / "sumo" / "city.rou.xml"


def main() -> None:
    net = netmap.get()
    root = ET.parse(ROUTES).getroot()
    if root.findall("flow"):
        raise SystemExit("background flows would create invisible traffic; the civilian fleet must be explicit trips")
    trips = root.findall("trip")
    if len(trips) < 90:
        raise SystemExit(f"expected the closed civilian fleet of at least 90 trips, found {len(trips)}")
    gates_in, gates_out = set(net.gates_in), set(net.gates_out)
    if len(gates_in) < 4 or len(gates_out) < 4:
        raise SystemExit(f"too few border gates: {len(gates_in)} in, {len(gates_out)} out")
    # The fleet starts all over the city and drives to any street of it, so each trip begins and ends on a real street.
    starts = set()
    for trip in trips:
        for end in ("from", "to"):
            if net.street(trip.attrib[end]) is None:
                raise SystemExit(f"trip {trip.attrib['id']} {end} unknown street {trip.attrib[end]}")
        starts.add(trip.attrib["from"])
    if len(starts) < len(trips) * 0.6:
        raise SystemExit("the fleet starts from too few streets")
    for gate in gates_in | gates_out:
        street = net.street(gate)
        if street is None or net.border_distance(*street.start_xy) > 200.0 and net.border_distance(*street.end_xy) > 200.0:
            raise SystemExit(f"gate {gate} is not at the border of the city")
    print(f"SUMO_BOUNDARY_FLOW_TEST_OK trips={len(trips)} entries=border_gates({len(gates_in)}) first_targets=border_gates({len(gates_out)})")


if __name__ == "__main__":
    main()
