"""The city's street network as the Python layers use it (the bridge, the incident engine, the car parks).

``sumo/city_map.json`` is written by ``build_sumo_city.py`` from the SUMO network. Every position along a street is a
SUMO lane position (metres from the lane's start), so a place found here is the place TraCI reports.

Coordinates: SUMO x/y in metres. Godot world = SUMO minus ``half`` (the city is centred on the origin).
"""

from __future__ import annotations

import bisect
import json
import math
from pathlib import Path

STRAIGHT_TOLERANCE = 1.0
MAP_FILE = Path(__file__).resolve().parents[1] / "sumo" / "city_map.json"

# SUMO link directions that cross oncoming traffic. SUMO drives on its left in this mirrored network, so the turn that
# crosses the opposite lane is its "right" turn (a real-world left turn). "t" is a U-turn.
CROSSING_TURNS = ("r", "R", "t", "T")


class Street:
    """One directed street (a SUMO edge, one lane): its centre line and measured length."""

    __slots__ = ("id", "start", "end", "length", "speed", "width", "kind", "reverse", "shape", "straight", "standard", "_cumulative", "_scale")

    def __init__(self, edge_id: str, data: dict) -> None:
        self.id = edge_id
        self.start = data["from"]
        self.end = data["to"]
        self.length = float(data["len"])
        self.speed = float(data["speed"])
        self.width = float(data["width"])
        self.kind = data["kind"]
        self.reverse = data["rev"]
        self.shape: list[tuple[float, float]] = [(float(p[0]), float(p[1])) for p in data["shape"]]
        cumulative = [0.0]
        for a, b in zip(self.shape, self.shape[1:]):
            cumulative.append(cumulative[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self._cumulative = cumulative
        # A street that stays within a metre of the chord between its ends: scenes that are laid out with straight-line
        # geometry (crashes, depots, car parks) only use these.
        first, last = self.shape[0], self.shape[-1]
        chord = math.hypot(last[0] - first[0], last[1] - first[1]) or 1.0
        deviation = max(
            (abs((p[0] - first[0]) * (last[1] - first[1]) - (p[1] - first[1]) * (last[0] - first[0])) / chord for p in self.shape),
            default=0.0,
        )
        self.straight = deviation <= STRAIGHT_TOLERANCE
        # A full-width two-way street (4.5 m lanes, an 11.5 m carriageway): the only kind incident scenes, depots and car parks are laid out on.
        self.standard = self.width >= 4.4 and bool(self.reverse)
        # SUMO's lane length can differ a little from the drawn polyline: positions are SUMO's.
        self._scale = cumulative[-1] / self.length if self.length > 0.0 and cumulative[-1] > 0.0 else 1.0

    def _segment(self, position: float) -> tuple[int, float]:
        along = min(max(position, 0.0), self.length) * self._scale
        index = min(max(bisect.bisect_right(self._cumulative, along) - 1, 0), len(self.shape) - 2)
        return index, along

    def point(self, position: float, lateral: float = 0.0) -> tuple[float, float]:
        """The point at a lane position, ``lateral`` metres toward the kerb from the lane centre.

        The network is mirrored (see build_sumo_city.py): SUMO drives on its left, so the kerb side of a lane is
        SUMO's left, and in the Godot world (same x/y, y = z) it is the true right of travel."""
        if len(self.shape) < 2:
            return self.shape[0]
        index, along = self._segment(position)
        a, b = self.shape[index], self.shape[index + 1]
        span = self._cumulative[index + 1] - self._cumulative[index]
        t = (along - self._cumulative[index]) / span if span > 0.0 else 0.0
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        if lateral:
            dx, dy = self.direction(position)
            x, y = x - dy * lateral, y + dx * lateral
        return x, y

    def direction(self, position: float) -> tuple[float, float]:
        """Unit vector of travel at a lane position."""
        if len(self.shape) < 2:
            return 0.0, 1.0
        index, _along = self._segment(position)
        a, b = self.shape[index], self.shape[index + 1]
        length = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        return (b[0] - a[0]) / length, (b[1] - a[1]) / length

    def heading(self, position: float) -> float:
        """SUMO angle in degrees (0 = +y, clockwise) at a lane position."""
        dx, dy = self.direction(position)
        return math.degrees(math.atan2(dx, dy)) % 360.0

    def project(self, x: float, y: float) -> tuple[float, float]:
        """(lane position, signed distance toward the kerb from the lane centre) of the closest point on the street."""
        best = (math.inf, 0.0, 0.0)
        for index in range(len(self.shape) - 1):
            a, b = self.shape[index], self.shape[index + 1]
            sx, sy = b[0] - a[0], b[1] - a[1]
            span = sx * sx + sy * sy
            t = 0.0 if span == 0.0 else min(max(((x - a[0]) * sx + (y - a[1]) * sy) / span, 0.0), 1.0)
            px, py = a[0] + sx * t, a[1] + sy * t
            distance = math.hypot(x - px, y - py)
            if distance < best[0]:
                side = ((y - py) * sx - (x - px) * sy) / (math.sqrt(span) or 1.0)
                along = self._cumulative[index] + math.sqrt(span) * t
                best = (distance, along / self._scale, side)
        return best[1], best[2]

    def distance_to(self, x: float, y: float) -> float:
        """Shortest distance from a point to the street's centre line."""
        position, side = self.project(x, y)
        px, py = self.point(position)
        return math.hypot(x - px, y - py)

    @property
    def start_xy(self) -> tuple[float, float]:
        return self.shape[0]

    @property
    def end_xy(self) -> tuple[float, float]:
        return self.shape[-1]


class NetMap:
    def __init__(self, path: Path = MAP_FILE) -> None:
        data = json.loads(path.read_text(encoding="utf-8"))
        self.width, self.height = (float(v) for v in data["size"])
        self.half_x, self.half_y = (float(v) for v in data["half"])
        self.nodes: dict[str, dict] = data["nodes"]
        self.streets: dict[str, Street] = {edge_id: Street(edge_id, edge) for edge_id, edge in data["edges"].items()}
        self.signals: list[dict] = data["signals"]
        self.signals_by_id: dict[str, dict] = {signal["id"]: signal for signal in self.signals}
        self.gates_in: list[str] = list(data["gates"]["in"])
        self.gates_out: list[str] = list(data["gates"]["out"])
        self._incoming: dict[str, list[str]] = {}
        self._outgoing: dict[str, list[str]] = {}
        for street in self.streets.values():
            self._outgoing.setdefault(street.start, []).append(street.id)
            self._incoming.setdefault(street.end, []).append(street.id)

    # -- lookups -------------------------------------------------------------------------------------------------
    def has(self, edge_id: str) -> bool:
        return edge_id in self.streets

    def street(self, edge_id: str) -> Street | None:
        return self.streets.get(edge_id)

    def incoming(self, node_id: str) -> list[str]:
        return list(self._incoming.get(node_id, ()))

    def outgoing(self, node_id: str) -> list[str]:
        return list(self._outgoing.get(node_id, ()))

    def node_xy(self, node_id: str) -> tuple[float, float]:
        node = self.nodes[node_id]
        return float(node["x"]), float(node["y"])

    # -- geometry ------------------------------------------------------------------------------------------------
    def edge_point(self, edge_id: str, lane_position: float, lateral: float = 0.0) -> tuple[float, float] | None:
        """SUMO coordinates of a lane position (``lateral`` metres right of the lane centre)."""
        street = self.streets.get(edge_id)
        return street.point(lane_position, lateral) if street is not None else None

    def lane_position_of(self, edge_id: str, x: float, y: float) -> float:
        street = self.streets.get(edge_id)
        return street.project(x, y)[0] if street is not None else 0.0

    def gate_xy(self, edge_id: str, end: bool) -> tuple[float, float]:
        street = self.streets.get(edge_id)
        if street is None:
            return (math.inf, math.inf)
        return street.end_xy if end else street.start_xy

    def to_world(self, x: float, y: float) -> tuple[float, float]:
        return x - self.half_x, y - self.half_y

    def from_world(self, x: float, z: float) -> tuple[float, float]:
        return x + self.half_x, z + self.half_y

    def border_distance(self, x: float, y: float) -> float:
        return min(x, y, self.width - x, self.height - y)

    def is_perimeter(self, x: float, y: float, margin: float = 90.0) -> bool:
        return self.border_distance(x, y) <= margin

    def nearest_street(self, x: float, y: float, within: float = 60.0, predicate=None) -> tuple[Street | None, float]:
        best, best_distance = None, within
        for street in self.streets.values():
            if predicate is not None and not predicate(street):
                continue
            ex, ey = street.end_xy
            sx, sy = street.start_xy
            if min(sx, ex) - within > x or max(sx, ex) + within < x or min(sy, ey) - within > y or max(sy, ey) + within < y:
                if len(street.shape) <= 2:
                    continue
            distance = street.distance_to(x, y)
            if distance < best_distance:
                best, best_distance = street, distance
        return best, best_distance

    def approach_label(self, edge_id: str) -> str | None:
        """Side label of a signalled approach ("north" .. "west", in the signal's own frame), or None."""
        street = self.streets.get(edge_id)
        if street is None:
            return None
        signal = self.signals_by_id.get(street.end)
        return None if signal is None else signal["approaches"].get(edge_id)


_INSTANCE: NetMap | None = None


def get() -> NetMap:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = NetMap()
    return _INSTANCE
