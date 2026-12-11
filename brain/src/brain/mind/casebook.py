"""The casebook: sleep's memory of what each department desk decided, kept so that a close repeat is answered without the agents.

A case is one verified desk decision (the Analyst's severity and the zones the Chief told) with what the situation looked like: the kind of
incident, how many independent sources agreed, the department's weight, the numbers the engines computed, and the shape of the city around the
zone. A new incident is matched by likeness (no embedding model, no API: this is arithmetic). A very close match is re-aimed at the new zone and
answered from the case; a merely close one is shown to the agents as a starting point. Re-aiming keeps the *places* of the plan (so many zones one
hop away, so many two hops away), never the names, and the result still goes through `verify_desk` and the gate like any other desk answer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any, Literal

import networkx as nx
from pydantic import BaseModel, Field

from brain.citygraph import MemoryGraphStore

FILE = "cases.jsonl"
WEIGHTS = {"zone": 0.30, "sources": 0.20, "weight": 0.15, "facts": 0.35}
TOLERANCE = 0.5      # a computed number that differs by this share of the larger one counts for nothing; 5% still counts for 0.9
SKIPPED_KEYS = {"assignment", "corridors"}  # the incident ids inside them change from run to run
BAD_OUTCOMES = {"stalled", "twin_reset"}    # an incident that ended like this is not a case to copy (learning.casebook_outcomes)
SLOW_DISCOUNT = 0.9                          # a case slower to close than the median of its type counts for this much less


class DeskCase(BaseModel):
    id: str
    department: str
    incident_type: str
    zone_id: str
    sources: int
    weight: float
    facts: dict[str, Any] = Field(default_factory=dict)
    profile: tuple[int, int]                   # zones one hop and two hops from the incident zone
    send_advisory: bool
    severity: str
    hops: list[int] = Field(default_factory=list)   # for each zone told, how far it was from the incident zone
    zones: list[str] = Field(default_factory=list)
    playbook_ids: list[str] = Field(default_factory=list)
    summary: str = ""
    justification: str = ""
    learned: dict[str, Any] = Field(default_factory=dict)  # sources (episode ids), created, crew, tokens: what one run of the agents cost
    outcome: str = ""                          # how the incident closed (episode.outcome); "" in a case stored before this was kept
    time_to_close_s: float | None = None


@dataclass(frozen=True)
class Probe:
    """What the desk knows about an incident before it asks the agents."""

    department: str
    incident_type: str
    zone_id: str
    sources: int
    weight: float
    facts: dict[str, Any]
    profile: tuple[int, int]


def flat_facts(facts: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """The numbers and short words in the engines' facts, by dotted name. Ids, lists and the keys in SKIPPED_KEYS are left out."""
    flat: dict[str, Any] = {}
    for key, value in facts.items():
        if key in SKIPPED_KEYS or key.endswith(("_id", "_ids")):
            continue
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(flat_facts(value, f"{name}."))
        elif isinstance(value, bool):
            flat[name] = value
        elif isinstance(value, (int, float)) or (isinstance(value, str) and len(value) <= 24):
            flat[name] = value
    return flat


def _ring(store: MemoryGraphStore, zone: str) -> tuple[list[str], list[str]]:
    one = store.zones_within(zone, 1) - {zone}
    two = store.zones_within(zone, 2) - one - {zone}
    return sorted(one), sorted(two)


def zone_profile(store: MemoryGraphStore, zone: str) -> tuple[int, int]:
    one, two = _ring(store, zone)
    return len(one), len(two)


def _ratio(a: int, b: int) -> float:
    return 1.0 - abs(a - b) / max(a, b, 1)


def _closeness(a: Any, b: Any) -> float:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        larger = max(abs(a), abs(b))
        return 1.0 if larger == 0 else max(0.0, 1.0 - (abs(a - b) / larger) / TOLERANCE)
    return 1.0 if a == b else 0.0


def similarity(case: DeskCase, probe: Probe) -> float:
    """0 when the department or the kind of incident differs; otherwise 0 to 1, and 1 only for the same situation in the same zone."""
    if case.department != probe.department or case.incident_type != probe.incident_type:
        return 0.0
    zone = 1.0 if case.zone_id == probe.zone_id else 0.95 * (_ratio(case.profile[0], probe.profile[0]) + _ratio(case.profile[1], probe.profile[1])) / 2
    sources = 1.0 if case.sources == probe.sources else 0.5 if abs(case.sources - probe.sources) == 1 else 0.0
    weight = max(0.0, 1.0 - abs(case.weight - probe.weight) / 0.25)
    parts = [(WEIGHTS["zone"], zone), (WEIGHTS["sources"], sources), (WEIGHTS["weight"], weight)]
    keys = set(case.facts) | set(probe.facts)
    if keys:
        parts.append((WEIGHTS["facts"], sum(_closeness(case.facts.get(k), probe.facts.get(k)) if k in case.facts and k in probe.facts else 0.0 for k in keys) / len(keys)))
    return round(sum(w * s for w, s in parts) / sum(w for w, _ in parts), 4)


def reaim(case: DeskCase, store: MemoryGraphStore, zone: str) -> list[str] | None:
    """The zones to tell for `zone`, or None when the plan cannot be laid out there (then the agents are asked)."""
    if zone not in store.zones:
        return None
    one, two = _ring(store, zone)
    if zone == case.zone_id:
        return list(case.zones) if all(z in one or z in two for z in case.zones) else None
    ring = {1: one, 2: two}
    out: list[str] = []
    for hop in sorted(set(case.hops)):
        wanted = case.hops.count(hop)
        pool = ring.get(hop, [])
        if len(pool) < wanted:
            return None
        out += pool[:wanted]
    return out


# ------------------------------------------------------------------------------ Police: the plan made for a suspect

class PlanStep(BaseModel):
    """One step of a plan the Police team made: a rule template, and for a step aimed at a zone, where that zone sits around the suspect."""

    action: str
    params: dict[str, Any]                       # as a rule's `do`: `$incident.incident_id` and `$assessment.entity_id` stand for the ids
    place: tuple[int, int | None] | None = None  # (hops from where the suspect was last seen, hops from where they were heading) of its zone_id
    zone_name: str | None = None                 # the name in the alert's wording, so another zone's name can take its place


class PlanCase(BaseModel):
    kind: Literal["plan"] = "plan"
    id: str
    incident_zone: str
    last_zone: str
    heading: str | None = None
    profile: tuple[int, int]                     # zones one and two hops from the last sighting
    gap: int | None = None                       # hops from the last sighting to the zone they were heading to
    steps: list[PlanStep]
    learned: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class PlanProbe:
    incident_zone: str
    last_zone: str
    heading: str | None
    profile: tuple[int, int]
    gap: int | None


def _dist(store: MemoryGraphStore, a: str, b: str) -> int | None:
    try:
        return int(nx.shortest_path_length(store.zones, a, b))
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None


def plan_probe(store: MemoryGraphStore, incident_zone: str, last_zone: str, heading: str | None) -> PlanProbe | None:
    if last_zone not in store.zones or (heading and heading not in store.zones):
        return None
    return PlanProbe(incident_zone, last_zone, heading, zone_profile(store, last_zone), _dist(store, last_zone, heading) if heading else None)


def plan_similarity(case: PlanCase, probe: PlanProbe) -> float:
    """0 when one suspect was heading somewhere and the other was not; 1 only for the same incident zone, last sighting and heading."""
    if (case.heading is None) != (probe.heading is None):
        return 0.0
    if (case.last_zone, case.heading) == (probe.last_zone, probe.heading):
        return 1.0 if case.incident_zone == probe.incident_zone else 0.96
    if case.last_zone == probe.last_zone:
        return 0.5  # the same place but another way out: the plan's zones are not the right ones
    shape = (_ratio(case.profile[0], probe.profile[0]) + _ratio(case.profile[1], probe.profile[1])) / 2
    return round(0.95 * shape * (1.0 if case.gap == probe.gap else 0.6), 4)


def plan_steps(case: PlanCase, store: MemoryGraphStore, probe: PlanProbe, alert_message: str) -> list[PlanStep] | None:
    """The case's steps laid out around the new suspect, or None when they cannot be (then the team is asked)."""
    if (case.last_zone, case.heading) == (probe.last_zone, probe.heading):
        return [s.model_copy() for s in case.steps]
    out: list[PlanStep] = []
    for step in case.steps:
        if step.place is None:
            out.append(step.model_copy())
            continue
        hops_last, hops_heading = step.place
        pool = sorted(z for z in store.zones.nodes if _dist(store, probe.last_zone, z) == hops_last
                      and (hops_heading is None or probe.heading is None or _dist(store, probe.heading, z) == hops_heading))
        if len(pool) < 1:
            return None
        # Two steps with the same place (two units to the same ring) take different zones: the first one not already taken.
        taken = {s.params.get("zone_id") for s in out}
        zone = next((z for z in pool if z not in taken), None)
        if zone is None:
            return None
        params = {**step.params, "zone_id": zone}
        name = str(store.zones.nodes[zone].get("name", zone))
        if step.action == "broadcast_alert":
            if step.zone_name is None or params.get("message") != alert_message.format(zone=step.zone_name):
                return None
            params["message"] = alert_message.format(zone=name)
        out.append(PlanStep(action=step.action, params=params, place=step.place, zone_name=name))
    return out


class Casebook:
    def __init__(self, cases: list[DeskCase], plans: list[PlanCase] | None = None) -> None:
        self.cases = cases
        self.plans = plans or []

    def __len__(self) -> int:
        return len(self.cases) + len(self.plans)

    @classmethod
    def load(cls, folder: Path) -> Casebook:
        path = folder / FILE
        if not path.is_file():
            return cls([])
        cases: list[DeskCase] = []
        plans: list[PlanCase] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    raw = json.loads(line)
                    (plans if raw.get("kind") == "plan" else cases).append((PlanCase if raw.get("kind") == "plan" else DeskCase).model_validate(raw))
                except ValueError:
                    continue   # a hand edit or a crash mid-write costs that case, not the book
        return cls(cases, plans)

    def _judged(self, case: DeskCase, score: float) -> float:
        """A case whose incident ended badly is never matched; a slower-than-median one (for its department and type) is matched less."""
        if case.outcome in BAD_OUTCOMES:
            return 0.0
        times = [c.time_to_close_s for c in self.cases if (c.department, c.incident_type) == (case.department, case.incident_type) and c.time_to_close_s is not None]
        return score * SLOW_DISCOUNT if case.time_to_close_s is not None and times and case.time_to_close_s > median(times) else score

    def nearest(self, probe: Probe, outcomes: bool = False) -> tuple[DeskCase | None, float]:
        best, score = None, 0.0
        for case in self.cases:
            s = similarity(case, probe)
            if outcomes and s:
                s = self._judged(case, s)
            if s > score:
                best, score = case, s
        return best, score

    def nearest_plan(self, probe: PlanProbe) -> tuple[PlanCase | None, float]:
        best, score = None, 0.0
        for case in self.plans:
            s = plan_similarity(case, probe)
            if s > score:
                best, score = case, s
        return best, score

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / FILE).write_text("".join(json.dumps(c.model_dump(mode="json"), sort_keys=True) + "\n" for c in [*self.cases, *self.plans]), encoding="utf-8")
