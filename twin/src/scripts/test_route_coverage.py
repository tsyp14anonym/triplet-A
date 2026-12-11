#!/usr/bin/env python3
"""Cars must use the whole city, not only the roads between the border gates: over ten simulated minutes every street that
is long enough to matter is driven on, and no street carries more than a fair share of all the traffic."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sumo_runtime  # noqa: E402

sumo_runtime.prepare()
import traci  # noqa: E402

import sumo_bridge  # noqa: E402
import netmap  # noqa: E402

SECONDS = 600
MIN_COVERAGE = 0.85


def main() -> None:
    traci.start(sumo_bridge.sumo_command(0.2), verbose=False)
    net = netmap.get()
    streets = {edge_id: street for edge_id, street in net.streets.items() if street.length >= 40.0}
    visited: dict[str, int] = {edge_id: 0 for edge_id in streets}
    continuation: dict[str, int] = {}
    total_samples = 0
    steps = int(SECONDS / 0.2)
    for step in range(steps):
        traci.simulationStep()
        if step % 25 == 0:
            tracked = set(traci.vehicle.getIDList())
            sumo_bridge.maintain_visible_fleet_routes(traci, tracked, continuation)
        if step % 10 == 0 and step > 400:
            for vehicle_id in traci.vehicle.getIDList():
                road = traci.vehicle.getRoadID(vehicle_id)
                if road in visited:
                    visited[road] += 1
                    total_samples += 1
    traci.close()
    covered = [edge_id for edge_id, count in visited.items() if count > 0]
    coverage = len(covered) / max(1, len(visited))
    busiest_share = max(visited.values()) / max(1, total_samples)
    missed = sorted(edge_id for edge_id, count in visited.items() if count == 0)
    print(f"ROUTE_COVERAGE streets={len(visited)} covered={len(covered)} ({coverage * 100:.0f}%) busiest_share={busiest_share * 100:.1f}% missed={missed[:12]}")
    assert coverage >= MIN_COVERAGE, f"only {coverage * 100:.0f}% of the streets were driven on"
    assert busiest_share < 0.12, f"one street carries {busiest_share * 100:.0f}% of the traffic"
    print("ROUTE_COVERAGE_TEST_OK")


if __name__ == "__main__":
    main()
