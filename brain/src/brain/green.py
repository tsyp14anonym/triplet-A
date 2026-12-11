"""The green watch: each sector's air, its trend and an estimated traffic CO2 index, and the sectors that deserve an early alert.

It holds no clock and does no I/O: the caller passes the time of the reading that is being handled, so a replayed run checks at the same moments.
The CO2 figure is an estimate, not a measurement: the Twin has no CO2 sensor, so it is a 0 to 100 index of how crowded and slow the sector's
roads are (the constants below). Only readings the Guardian vouched for are passed in (`BrainService._green`).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from brain.config import GreenPolicy

FRESH_INTERVALS = 10  # a reading counts for this many intervals: the city feed sends only changes, so a steady sensor says nothing for minutes
HISTORY = 5           # checks the trend is fitted over
REARM_CHECKS = 3      # checks in a row without cause before a sector can be warned again
FREE_SPEED_KMH = 50.0  # at or above this a road is not stop-and-go
IDLE_WEIGHT = 1.0     # how much worse stop-and-go counts than free flow in the CO2 index


@dataclass(frozen=True)
class SectorReport:
    zone_id: str
    aqi: float                            # mean of the sector's fresh air sensors
    trend_aqi_per_min: float | None       # None until three checks of history
    seconds_to_smog: int | None           # only for a rising trend below the smog line
    co2_index: int | None                 # 0..100 from the sector's fresh traffic sensors; None without any
    evidence: str                         # the newest fresh air reading of the sector: what the alert stands on
    watch: bool                           # poor for sensitive people, or trending into smog soon: what the alert and the screen go by


@dataclass(frozen=True)
class AirWarning:
    zone_id: str
    kind: Literal["level", "rising"]
    aqi: float
    seconds_to_smog: int | None
    evidence: str
    episode: int  # 1 for the sector's first warning, 2 for its next: the gate takes the same name twice for a repeat


class GreenWatch:
    def __init__(self, settings: GreenPolicy) -> None:
        self.settings = settings
        self._air: dict[str, tuple[str, float, str, datetime, int]] = {}   # sensor -> zone, aqi, reading id, time, arrival number
        self._road: dict[str, tuple[str, float, float, datetime]] = {}     # sensor -> zone, congestion 0..1, speed km/h, time
        self._arrivals = 0
        self._last_check: datetime | None = None
        self._history: dict[str, deque[tuple[datetime, float]]] = {}
        self._episodes: dict[str, int] = {}  # warnings given so far, per sector
        self._quiet: dict[str, int] = {}  # a zone present here has been warned (or is in smog); the count is checks in a row without cause

    def observe(self, reading_type: str, sensor_id: str, zone_id: str, reading_id: str, at: datetime, value: Any) -> None:
        if reading_type == "air_quality":
            self._arrivals += 1
            self._air[sensor_id] = (zone_id, float(value.aqi), reading_id, at, self._arrivals)
        elif reading_type == "traffic_camera":
            self._road[sensor_id] = (zone_id, float(value.congestion_score), float(value.avg_speed_kmh), at)
        else:
            return
        if self._last_check is None:
            self._last_check = at

    def check(self, now: datetime) -> list[SectorReport]:
        """The sectors' report if a check is due at `now` (reading time), else nothing."""
        s = self.settings
        if self._last_check is None or (now - self._last_check).total_seconds() < s.interval_s:
            return []
        self._last_check = now
        fresh_since = now - timedelta(seconds=FRESH_INTERVALS * s.interval_s)  # a sensor silent for longer than this is taken to be gone
        by_zone: dict[str, list[tuple[float, str, datetime, int]]] = {}
        for zone, aqi, reading_id, at, number in self._air.values():
            if at >= fresh_since:
                by_zone.setdefault(zone, []).append((aqi, reading_id, at, number))
        for gone in set(self._history) - set(by_zone):  # a gap in the readings breaks the trend and ends the episode
            del self._history[gone]
            self._quiet.pop(gone, None)
        reports = []
        for zone, rows in sorted(by_zone.items()):
            aqi = round(sum(r[0] for r in rows) / len(rows), 1)  # the report, the watch flag and the time to smog all go by the number shown
            history = self._history.setdefault(zone, deque(maxlen=HISTORY))
            history.append((now, aqi))
            slope = _slope_per_min(history)
            coming = round((s.smog_aqi - aqi) / slope * 60) if slope is not None and slope > 0 and aqi < s.smog_aqi else None
            coming = coming if coming is not None and coming <= s.horizon_s else None  # a time further off than the horizon is no news
            roads = [(c, v) for z, c, v, at in self._road.values() if z == zone and at >= fresh_since]
            watch = aqi >= s.watch_aqi or coming is not None
            reports.append(SectorReport(zone, aqi, None if slope is None else round(slope, 3), coming,
                                        self._co2_index(roads), max(rows, key=lambda r: (r[2], r[3]))[1], watch))
        return reports

    def warnings(self, reports: list[SectorReport], smog_zones: set[str]) -> list[AirWarning]:
        """The sectors to warn now: poor air, or a trend into smog, once per episode, and none where a smog incident already speaks."""
        s = self.settings
        out = []
        for r in reports:
            if not r.watch:
                if r.zone_id in self._quiet:
                    self._quiet[r.zone_id] += 1
                    if self._quiet[r.zone_id] >= REARM_CHECKS:
                        del self._quiet[r.zone_id]
                continue
            warned = r.zone_id in self._quiet
            self._quiet[r.zone_id] = 0
            if not warned and r.zone_id not in smog_zones:
                self._episodes[r.zone_id] = episode = self._episodes.get(r.zone_id, 0) + 1
                out.append(AirWarning(r.zone_id, "level" if r.aqi >= s.watch_aqi else "rising", r.aqi, r.seconds_to_smog, r.evidence, episode))
        return out

    def _co2_index(self, roads: list[tuple[float, float]]) -> int | None:
        """Slow and crowded roads score highest: congestion, counted up to twice over as the speed falls from the free speed to a standstill."""
        if not roads:
            return None
        weights = [c * (1 + IDLE_WEIGHT * (1 - min(v, FREE_SPEED_KMH) / FREE_SPEED_KMH)) / (1 + IDLE_WEIGHT) for c, v in roads]
        return round(sum(weights) / len(weights) * 100)


def _slope_per_min(history: deque[tuple[datetime, float]]) -> float | None:
    """Least-squares slope of the sector's air index over its recent checks, per minute; None below three checks."""
    if len(history) < 3:
        return None
    first = history[0][0]
    xs = [(t - first).total_seconds() / 60 for t, _ in history]
    mean_x, mean_y = sum(xs) / len(xs), sum(y for _, y in history) / len(history)
    return sum((x - mean_x) * (y - mean_y) for x, (_, y) in zip(xs, history, strict=True)) / sum((x - mean_x) ** 2 for x in xs)
