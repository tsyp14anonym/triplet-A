#!/usr/bin/env python3
"""Assert that every two-way street is a pair of carriageways, each lane one lane width beside the other, with the lane on the
right of its own direction of travel in the Godot world (the city drives on the right)."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import netmap  # noqa: E402

TOLERANCE = 0.35


def main() -> None:
    net = netmap.get()
    checked = 0
    for street in net.streets.values():
        if not street.reverse or street.id > street.reverse:
            continue
        other = net.streets[street.reverse]
        # Where the opposite carriageway lies, seen from this one: one lane width away on the side away from the kerb.
        middle = other.point(other.length * 0.5)
        along, lateral = street.project(*middle)
        if abs(lateral + street.width) > TOLERANCE:
            raise SystemExit(f"{street.id}: the opposite lane is {lateral:.2f} m from this lane, expected {-street.width:.2f} m (right-hand traffic)")
        if not 0.0 <= along <= street.length:
            raise SystemExit(f"{street.id}: the opposite carriageway does not lie alongside it")
        if abs(street.width - other.width) > 0.01:
            raise SystemExit(f"{street.id}: carriageways of different widths")
        checked += 1
    if checked < 60:
        raise SystemExit(f"expected a street network with at least 60 two-way streets, got {checked}")
    print(f"SUMO_LANE_ALIGNMENT_TEST_OK two_way_streets={checked} traffic=right-hand")


if __name__ == "__main__":
    main()
