"""Triage: decide which readings open an incident and which incidents a reading touches.

Deterministic on purpose. It owns the incident register for this process.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel

from brain.citygraph import MemoryGraphStore
from brain.config import Policy
from brain.contracts import (
    CctvAnomaly,
    CitizenActivity,
    EmergencyCall,
    Gunshot,
    Incident,
    SensorReading,
)
from brain.departments import Manifest, discover_manifests
from brain.departments.detectors import Detector, first_match, holds

REPEATS_KEPT = 20  # newest readings of one sensor an incident keeps, beside that sensor's first


class Triage:
    def __init__(self, policy: Policy, store: MemoryGraphStore, manifests: dict[str, Manifest] | None = None) -> None:
        self.policy = policy
        self.store = store
        # Non-crime incidents come from the packs' detectors, highest priority first (stable, so file order breaks ties).
        packs = manifests if manifests is not None else discover_manifests()[0]
        self._detectors: list[tuple[str, Detector]] = sorted(
            ((code, detector) for code, pack in packs.items() for detector in pack.detectors), key=lambda pair: -pair[1].priority
        )
        self.incidents: dict[str, Incident] = {}
        self._counter = 0
        self.closed_total = 0  # a cheap counter for "did an incident close": the runtime compares it per reading
        self._closed_at: dict[str, datetime] = {}  # on the readings' clock, for `evict`
        self._stalled: set[str] = set()  # incidents already reported as stalled; new evidence clears the flag
        self._unrecognised: set[tuple[str, str]] = set()  # (kind, zone) of alarms already reported as unknown
        # When a condition's newest evidence arrived, on the readings' clock: the merge window runs from here, so one long jam stays one incident.
        # shortcut: not saved, so after a restart the window runs from the opening again; fine until a restart lands in a jam older than the window.
        self._last_seen: dict[str, datetime] = {}
        self.reopened: Incident | None = None  # the incident the latest reading brought back, for the runtime to announce

    def kept(self) -> list[Incident]:
        """The incidents a restart needs: the open ones, and the closed ones with a unit still out (its return or recall names them).
        Every other closed incident lives on in the log, which is what `explain` reads."""
        return [i for i in self.incidents.values() if i.status == "open" or self.store.units_out(i.incident_id)]

    def snapshot(self) -> dict[str, Any]:
        kept = self.kept()
        return {"counter": self._counter, "stalled": sorted(self._stalled & {i.incident_id for i in kept}),
                "incidents": [incident.model_dump(mode="json") for incident in kept]}

    def restore(self, saved: dict[str, Any]) -> None:
        """Rebuild the register in place (other components hold a reference to it) and re-link the graph."""
        self._counter = int(saved.get("counter", 0))
        self._stalled = set(saved.get("stalled", []))
        self.incidents.clear()
        self._last_seen.clear()
        for dumped in saved.get("incidents", []):
            incident = Incident.model_validate(dumped)
            self.incidents[incident.incident_id] = incident
            MemoryGraphStore.add_incident(self.store, incident)
            for reading_id in incident.evidence:
                MemoryGraphStore.link_evidence(self.store, reading_id, incident.incident_id)

    def _is_crime_trigger(self, value: BaseModel | None) -> bool:
        triage = self.policy.triage
        if isinstance(value, CctvAnomaly):
            return value.anomaly_type in triage.crime_anomaly_types and value.confidence >= triage.min_confidence
        if isinstance(value, Gunshot):
            return value.detected and value.confidence >= triage.min_confidence
        if isinstance(value, EmergencyCall):
            return value.category == "police"
        return False

    def on_reading(self, reading: SensorReading, value: BaseModel | None) -> tuple[list[str], Incident | None]:
        """Returns (incident ids to evaluate, the incident this reading opened if any)."""
        self.reopened = None
        if self._is_crime_trigger(value):
            return self._attach(reading, "crime", ["POLICE"], self.policy.triage.incident_merge_window_s)
        if (match := first_match(self._detectors, reading.type, self._data(reading, value))) is not None:
            code, detector = match
            return self._attach(reading, detector.incident, [code], self.policy.triage.condition_merge_window_s, getattr(value, "case_id", None))
        if isinstance(value, CitizenActivity):
            return self._incidents_near(reading, value.zone_id or reading.zone_id), None
        return [], None

    @staticmethod
    def _data(reading: SensorReading, value: BaseModel | None) -> dict[str, Any]:
        """What detectors see: the typed value (defaults filled, unknown fields gone), or the raw value of an unknown type."""
        return value.model_dump() if value is not None else dict(reading.value)

    def cleared_by(self, reading: SensorReading, value: BaseModel | None) -> list[str]:
        """Open incidents this reading says are over. Nothing changes: the caller checks the verdict, then closes."""
        data = self._data(reading, value)
        ended = {d.incident for _, d in self._detectors if d.reading == reading.type and d.clear and holds(d.clear, data)}
        return [i.incident_id for i in self.incidents.values()
                if i.status == "open" and i.type in ended and i.zone_id == reading.zone_id]

    def _case_of(self, incident: Incident) -> str | None:
        """The Twin's case an incident's calls belong to, read from its evidence (so it survives a restart)."""
        return next((case for r in incident.evidence if (seen := self.store.reading(r)) is not None and (case := seen.value.get("case_id"))), None)

    def open_incidents_of_case(self, case_id: str) -> list[Incident]:
        """The open incidents opened or joined by the calls of one Twin case."""
        return [i for i in self.incidents.values() if i.status == "open" and self._case_of(i) == case_id]

    def _join(self, incident: Incident, reading: SensorReading) -> None:
        """Add the reading to the incident's evidence, keeping of each sensor its first reading and its newest ones. Everything that
        weighs an incident reads its whole evidence, so without a limit the Brain slows for as long as the incident stays open.
        A caller is a sensor of its own, so no call is ever let go."""
        incident.evidence.append(reading.reading_id)
        self.store.link_evidence(reading.reading_id, incident.incident_id)
        repeats = [r for r in incident.evidence if r.split("#")[0] == reading.sensor_id]
        for old in repeats[1:-REPEATS_KEPT]:
            incident.evidence.remove(old)
            self.store.unlink_evidence(old, incident.incident_id)

    def _attach(self, reading: SensorReading, type: str, departments: list[str], window_s: float, case: str | None = None) -> tuple[list[str], Incident | None]:
        """Add the reading to the open incident of this type and place, or open one. A call of one Twin case never joins another case's incident."""
        merge = timedelta(seconds=window_s)
        for incident in self.incidents.values():
            same_place = incident.zone_id == reading.zone_id
            if incident.status == "open" and incident.type == type and same_place and (case is None or self._case_of(incident) in (None, case)):
                since = self._last_seen.get(incident.incident_id, incident.occurred_at) if type != "crime" else incident.occurred_at
                if abs(reading.timestamp - since) <= merge:
                    self._join(incident, reading)
                    self._last_seen[incident.incident_id] = reading.timestamp
                    self._stalled.discard(incident.incident_id)
                    return [incident.incident_id], None

        if case is None and type != "crime" and (back := self._recently_closed(reading, type)) is not None:
            back.status, back.outcome = "open", None
            self.reopened = back
            self._last_seen[back.incident_id] = reading.timestamp
            self._join(back, reading)
            self._closed_at.pop(back.incident_id, None)
            return [back.incident_id], None

        self._counter += 1
        incident = Incident(
            incident_id=f"inc-{self._counter:04d}",
            type=type,
            zone_id=reading.zone_id,
            occurred_at=reading.timestamp,
            evidence=[reading.reading_id],
            departments=list(departments),
        )
        self.incidents[incident.incident_id] = incident
        self._last_seen[incident.incident_id] = reading.timestamp
        self.store.add_incident(incident)
        self.store.link_evidence(reading.reading_id, incident.incident_id)
        return [incident.incident_id], incident

    def _recently_closed(self, reading: SensorReading, type: str) -> Incident | None:
        """The incident of this type and place that closed less than `reopen_s` ago on the readings' clock."""
        window = self.policy.triage.reopen_s
        for incident in self.incidents.values():
            at = self._closed_at.get(incident.incident_id)
            if (incident.status == "closed" and incident.type == type and incident.zone_id == reading.zone_id and at is not None
                    and 0 <= (reading.timestamp - at).total_seconds() < window):
                return incident
        return None

    def _incidents_near(self, reading: SensorReading, zone_id: str) -> list[str]:
        scoring = self.policy.scoring
        touched = []
        for incident in self.incidents.values():
            if incident.status != "open" or incident.type != "crime":
                continue
            start = incident.occurred_at - timedelta(seconds=scoring.copresence_window_s.before)
            end = incident.occurred_at + timedelta(seconds=scoring.flight_window_s)
            near = zone_id in self.store.zones_within(incident.zone_id, scoring.flight_radius_hops)
            if near and start <= reading.timestamp <= end:
                touched.append(incident.incident_id)
        return touched

    def unrecognised(self, reading: SensorReading, value: BaseModel | None) -> str | None:
        """An alarm the Twin sent that no pack's detector and no crime rule recognises, named once per kind and zone; None for anything else.

        A camera anomaly above the confidence line that is not a crime type or a collision, or an emergency call whose category is `other`: the
        Brain cannot open an incident for it, so a person should hear of it instead of nothing happening."""
        triage = self.policy.triage
        if self._is_crime_trigger(value) or first_match(self._detectors, reading.type, self._data(reading, value)) is not None:
            return None
        if isinstance(value, CctvAnomaly) and value.confidence >= triage.min_confidence:
            kind = f"cctv_anomaly:{value.anomaly_type}"
        elif isinstance(value, EmergencyCall) and value.category == "other":
            kind = "emergency_call:other"
        else:
            return None
        if (kind, reading.zone_id) in self._unrecognised:
            return None
        self._unrecognised.add((kind, reading.zone_id))
        return kind

    def stalled(self, now: datetime) -> list[Incident]:
        """Open incidents with no new evidence for `stall_s` before `now`, each reported once until new evidence joins.

        shortcut: checked when a reading arrives, so a city that goes completely silent is not noticed; add a timer if the Twin streams slowly.
        """
        limit = self.policy.triage.stall_s
        if limit <= 0:
            return []
        found = []
        for incident in self.incidents.values():
            if incident.status != "open" or incident.incident_id in self._stalled:
                continue
            seen = [r.timestamp for rid in incident.evidence if (r := self.store.reading(rid)) is not None]
            if (now - max(seen, default=incident.occurred_at)).total_seconds() >= limit:
                self._stalled.add(incident.incident_id)
                found.append(incident)
        return found

    def close(self, incident_id: str, outcome: str) -> Incident | None:
        incident = self.incidents.get(incident_id)
        if incident is None or incident.status == "closed":
            return None
        incident.status = "closed"
        incident.outcome = outcome
        self.closed_total += 1
        if self.store.latest_at is not None:
            self._closed_at[incident_id] = self.store.latest_at
        return incident

    def milestone(self) -> tuple[int, int]:
        return self._counter, self.closed_total

    def evict(self, before: datetime) -> list[str]:
        """Forget the closed incidents that closed before `before` and have no unit out (the others are what a restart still needs)."""
        gone = [i.incident_id for i in self.incidents.values() if i.status == "closed"
                and self._closed_at.setdefault(i.incident_id, before) < before and not self.store.units_out(i.incident_id)]
        for incident_id in gone:
            del self.incidents[incident_id]
            self._closed_at.pop(incident_id, None)
            self._last_seen.pop(incident_id, None)
            self._stalled.discard(incident_id)
        return gone
