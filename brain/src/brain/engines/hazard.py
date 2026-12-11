"""Open hazards and what they touch: the zones a route should avoid, and a flood or fire that sits next to a second trouble.

Pure functions over the store and the incidents, so each is tested without the runtime. The compound links (which types are hazards,
which are stress on the city, how near) are data in `departments/dependencies.yaml`, like the feeders.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

import yaml

from brain.engines.cascade import DEPENDENCIES

HAZARD_TYPES = ("flood", "fire")
COMPOUND = {"hazards": list(HAZARD_TYPES), "stress": ["overload", "jam"], "radius_hops": 1, "cut": ["flood"]}


def open_incidents(store: Any, types: Iterable[str]) -> list[Any]:
    wanted = set(types)
    found = (attrs.get("incident") for node, attrs in store.g.nodes(data=True) if node[0] == "incident")
    return [i for i in found if i is not None and i.status == "open" and i.type in wanted]


def open_zones(store: Any, types: Iterable[str] = HAZARD_TYPES) -> set[str]:
    """The zones of the open incidents of these types (by default floods and fires)."""
    return {i.zone_id for i in open_incidents(store, types)}


def load_compound(path: Path = DEPENDENCIES) -> dict[str, Any]:
    """`compound: {hazards, stress, radius_hops, cut}` from dependencies.yaml; a key left out keeps its default."""
    raw = (yaml.safe_load(path.read_text()) or {}).get("compound", {}) if path.exists() else {}
    return {**COMPOUND, **(raw or {})}


def compound_signal(incident: Any, incidents: Iterable[Any], store: Any, spec: dict[str, Any] | None = None) -> float:
    """1.0 when this open hazard has an open stress incident (overload, jam) within the link's radius, else 0.0."""
    spec = spec or COMPOUND
    if incident.status != "open" or incident.type not in spec["hazards"]:
        return 0.0
    near = store.zones_within(incident.zone_id, int(spec["radius_hops"]))
    return float(any(o.status == "open" and o.type in spec["stress"] and o.zone_id in near for o in incidents))
