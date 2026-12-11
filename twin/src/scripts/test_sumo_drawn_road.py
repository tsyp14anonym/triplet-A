#!/usr/bin/env python3
"""Assert that SUMO's cars only drive where Godot draws asphalt: every lane of sumo/city.net.xml, the turns across the
junctions included, lies on a street ribbon (scripts/roads_builder.gd: the street's width plus the shoulder) or inside a
junction polygon grown by the shoulder. A junction stretched over the street between two crossroads (see
build_sumo_city.crossing_nodes) had turn lanes running over grass and pavement."""

from __future__ import annotations

import json
import math
from pathlib import Path
import xml.etree.ElementTree as ET

SUMO_DIR = Path(__file__).resolve().parents[1] / "sumo"
SHOULDER = 1.25        # RoadGeometry.SHOULDER (scripts/incidents/road_geometry.gd)
TOLERANCE = 0.05
STEP = 1.0
CELL = 40.0


def _segment_distance(p: tuple[float, float], a: list[float], b: list[float]) -> float:
    ax, ay = b[0] - a[0], b[1] - a[1]
    length = ax * ax + ay * ay
    t = 0.0 if length == 0.0 else max(0.0, min(1.0, ((p[0] - a[0]) * ax + (p[1] - a[1]) * ay) / length))
    return math.dist(p, (a[0] + t * ax, a[1] + t * ay))


def _inside(p: tuple[float, float], polygon: list[list[float]]) -> bool:
    inside = False
    for i, a in enumerate(polygon):
        b = polygon[(i + 1) % len(polygon)]
        if (a[1] > p[1]) != (b[1] > p[1]) and p[0] < a[0] + (p[1] - a[1]) * (b[0] - a[0]) / (b[1] - a[1]):
            inside = not inside
    return inside


def main() -> None:
    data = json.loads((SUMO_DIR / "city_map.json").read_text(encoding="utf-8"))
    # Drawn pieces bucketed by grid cell: ("street", reach, a, b) segments and ("junction", polygon).
    grid: dict[tuple[int, int], list[tuple]] = {}

    def add(piece: tuple, low: tuple[float, float], high: tuple[float, float]) -> None:
        for cx in range(int(math.floor(low[0] / CELL)), int(math.floor(high[0] / CELL)) + 1):
            for cy in range(int(math.floor(low[1] / CELL)), int(math.floor(high[1] / CELL)) + 1):
                grid.setdefault((cx, cy), []).append(piece)

    for edge in data["edges"].values():
        reach = float(edge["width"]) * 0.5 + SHOULDER + TOLERANCE
        for a, b in zip(edge["shape"], edge["shape"][1:]):
            add(("street", reach, a, b), (min(a[0], b[0]) - reach, min(a[1], b[1]) - reach), (max(a[0], b[0]) + reach, max(a[1], b[1]) + reach))
    for node in data["nodes"].values():
        shape = node["shape"]
        if len(shape) >= 3:
            reach = SHOULDER + TOLERANCE
            add(("junction", shape), (min(p[0] for p in shape) - reach, min(p[1] for p in shape) - reach),
                (max(p[0] for p in shape) + reach, max(p[1] for p in shape) + reach))

    def drawn(p: tuple[float, float]) -> bool:
        for piece in grid.get((int(math.floor(p[0] / CELL)), int(math.floor(p[1] / CELL))), []):
            if piece[0] == "street":
                if _segment_distance(p, piece[2], piece[3]) <= piece[1]:
                    return True
            else:
                polygon = piece[1]
                if _inside(p, polygon) or min(_segment_distance(p, polygon[i], polygon[(i + 1) % len(polygon)]) for i in range(len(polygon))) <= SHOULDER + TOLERANCE:
                    return True
        return False

    lanes = 0
    off_road: dict[str, tuple[float, float]] = {}
    for edge in ET.parse(SUMO_DIR / "city.net.xml").getroot().iter("edge"):
        for lane in edge.findall("lane"):
            lanes += 1
            points = [tuple(map(float, xy.split(","))) for xy in lane.get("shape").split()]
            samples = [points[-1]]
            for a, b in zip(points, points[1:]):
                count = max(1, int(math.dist(a, b) / STEP))
                samples += [(a[0] + (b[0] - a[0]) * i / count, a[1] + (b[1] - a[1]) * i / count) for i in range(count)]
            for p in samples:
                if not drawn(p):
                    off_road[lane.get("id")] = p
                    break
    if off_road:
        listed = ", ".join(f"{lane_id} at ({p[0]:.0f}, {p[1]:.0f})" for lane_id, p in list(off_road.items())[:8])
        raise SystemExit(f"{len(off_road)} SUMO lanes leave the drawn road: {listed}")
    if lanes < 300:
        raise SystemExit(f"expected a street network with at least 300 lanes, got {lanes}")
    print(f"SUMO_DRAWN_ROAD_TEST_OK lanes={lanes}")


if __name__ == "__main__":
    main()
