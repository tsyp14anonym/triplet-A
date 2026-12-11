"""Metrics in the Prometheus text format, computed from the timeline.

A sink on the same event stream that feeds the screen: it counts events by type, gate decisions by outcome and check, solver work, retrieval
outages and what is open right now. `GET /metrics` renders them. Labels are event types, check names and component names only: never an id,
a token or a reading's value. No client library is needed for the text format; a collector scrapes the endpoint.
"""

from __future__ import annotations

import asyncio
import time
import urllib.request
from collections import Counter, defaultdict, deque

from brain.config import GraphConfig
from brain.contracts import TimelineEvent
from brain.invariants import INVARIANTS, Checker


def _labels(**labels: str) -> str:
    return "{" + ",".join(f'{k}="{str(v).replace(chr(92), "").replace(chr(34), "")}"' for k, v in labels.items()) + "}" if labels else ""


_LOGIN: dict[str, tuple[float, int]] = {}


def _neo4j_answers(graph: GraphConfig, timeout: float) -> int:
    """1 when Neo4j accepts the Brain's login. The port answering is not enough: a wrong password answers too, and the Brain then runs in memory without anyone noticing.
    The login is tried once every 30 s, so a wrong password does not keep Neo4j's own lock-out (three failures) running against the people logging in."""
    now = time.monotonic()
    if (cached := _LOGIN.get(graph.uri)) and now - cached[0] < 30:
        return cached[1]
    from neo4j import GraphDatabase

    from brain.backends import LOCAL_NEO4J_PASSWORD
    from brain.config import secret

    try:
        with GraphDatabase.driver(graph.uri, auth=(graph.user, secret(graph.password_env) or LOCAL_NEO4J_PASSWORD), connection_timeout=timeout) as driver:
            driver.verify_connectivity()
        up = 1
    except Exception:  # noqa: BLE001 - unreachable, refused or a wrong password: all mean the City Graph is not being kept
        up = 0
    _LOGIN[graph.uri] = (now, up)
    return up


def store_status(graph: GraphConfig, timeout: float = 0.5) -> dict[str, int]:
    """1 for each configured store that answers right now: Neo4j when it accepts the Brain's login, a Qdrant server on /readyz (an embedded folder is always up).
    Neo4j Community has no metrics endpoint of its own, so this is how Prometheus learns whether the City Graph is being kept."""
    status: dict[str, int] = {}
    if graph.backend == "neo4j":
        status["neo4j"] = _neo4j_answers(graph, timeout)
    if graph.backend in ("neo4j", "qdrant") and (graph.qdrant_url or graph.qdrant_location):
        if graph.qdrant_url:
            url = graph.qdrant_url.rstrip("/") + "/readyz"
            try:
                # B310 below is a false positive: only http and https get here, so a config value cannot make this a file: or custom-scheme read.
                if not url.startswith(("http://", "https://")):
                    raise OSError("not an http(s) address")
                urllib.request.urlopen(url, timeout=timeout).close()  # nosec B310
                status["qdrant"] = 1
            except OSError:
                status["qdrant"] = 0
        else:
            status["qdrant"] = 1
    return status


def lone_caller_deferral(blocked: dict) -> bool:
    """A dispatch held because only one trusted witness backs it (a lone caller). By design: the gate needs two independent sources
    for a dispatch, and staying silent lets the Twin's own dispatcher answer after its 10 s wait. Answering `hold` or `decline`
    instead would switch that fallback off (twin/INTERFACE.md), so these are counted, not budgeted as misses."""
    gate = blocked.get("gate") or {}
    return blocked.get("check") == "evidence" and blocked.get("would_have") == "dispatch_unit" and len(gate.get("witnesses") or []) == 1


class LoopLag:
    """How late the event loop wakes from a 0.1 s sleep, the worst of the last 10 s: CPU work left on the loop (plan step S1.4) shows here."""

    def __init__(self, interval_s: float = 0.1, window: int = 100) -> None:
        self.interval_s = interval_s
        self.samples: deque[float] = deque(maxlen=window)

    def seconds(self) -> float:
        return max(self.samples, default=0.0)

    async def run(self) -> None:
        while True:
            started = time.perf_counter()
            await asyncio.sleep(self.interval_s)
            self.samples.append(round(max(time.perf_counter() - started - self.interval_s, 0.0), 6))


class Histogram:
    """Cumulative bucket counts in seconds, as Prometheus wants them: the Brain's time per reading, from taking it to its save."""

    def __init__(self, buckets: tuple[float, ...] = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)) -> None:
        self.buckets, self.counts, self.sum, self.count = buckets, [0] * len(buckets), 0.0, 0

    def observe(self, seconds: float) -> None:
        self.sum, self.count = self.sum + seconds, self.count + 1
        for i, le in enumerate(self.buckets):
            self.counts[i] += seconds <= le


class Metrics:
    def __init__(self) -> None:
        self.events: Counter[str] = Counter()
        self.gate: Counter[tuple[str, str]] = Counter()  # (allowed, check)
        self.deferrals: Counter[str] = Counter({"single_witness": 0})
        self.casebook: Counter[str] = Counter({"reuse": 0, "hint": 0})  # the casebook's answers by tier
        self.llm: tuple[str, str | None] | None = None  # the hosted model's state from the last brain.llm.status: (live | down | scripted, why)
        self.tokens_saved = 0  # the agents' tokens that reuse did not spend (an estimate: what the learned run cost)
        self.degraded: dict[str, int] = {}
        self.solver_ms: dict[str, list[float]] = defaultdict(list)
        self.action_ms: dict[str, list[float]] = defaultdict(list)
        self.regret: float = 0.0
        self.open_incidents = 0
        self.units_out = 0
        self.invariants = Checker(forget_after_s=3600.0)
        self.violations: Counter[str] = Counter(dict.fromkeys(INVARIANTS, 0))

    def write(self, event: TimelineEvent) -> None:
        kind, data = event.type, event.data or {}
        self.events[kind] += 1
        for violation in self.invariants.feed(event):
            self.violations[violation.spec] += 1
        if kind == "brain.decision.made":
            self.gate["true", "passed"] += 1
        elif kind == "brain.action.blocked":
            self.gate["false", str(data.get("check", "unknown"))] += 1
            if lone_caller_deferral(data):
                self.deferrals["single_witness"] += 1
        elif kind == "brain.llm.status":
            self.llm = (str(data.get("state", "live")), data.get("reason"))
        elif kind == "brain.casebook.reused":
            self.casebook[str(data.get("tier", "reuse"))] += 1
            self.tokens_saved += int(data.get("tokens_saved_estimate", 0))
        elif kind == "brain.incident.opened":
            self.open_incidents += 1
        elif kind == "brain.incident.closed":
            self.open_incidents = max(self.open_incidents - 1, 0)
        elif kind == "brain.action.result":
            self.units_out += data.get("status") == "dispatched"
            if event.timing and "elapsed_ms" in event.timing:
                self.action_ms[str(data.get("status", "unknown"))].append(float(event.timing["elapsed_ms"]))
        elif kind == "brain.units.released":
            self.units_out = max(self.units_out - len(data.get("units", [])), 0)
        elif kind == "brain.degraded":
            self.degraded[str(data.get("component", "unknown"))] = 1
        elif kind == "brain.recovered":
            self.degraded[str(data.get("component", "unknown"))] = 0
        elif kind.startswith("brain.solver.") and event.timing and "elapsed_ms" in event.timing:
            self.solver_ms[kind.rsplit(".", 1)[1]].append(float(event.timing["elapsed_ms"]))
        if kind == "brain.solver.solved":
            self.regret = float(data.get("regret_vs_nearest") or 0.0)

    def render(self, stores: dict[str, int] | None = None, live: dict[str, float] | None = None, handling: Histogram | None = None) -> str:
        """`live`: what the running Brain holds now (`open_incidents`, `units_out`, `twin_inbox` for a Twin that pushes calls, and `loop_lag`
        from a served Brain's `LoopLag`). Counted from events, these gauges would start at 0
        after a restart that restored incidents and units without replaying their events; the scrape reads the state instead.
        `handling`: the running Brain's time per reading (no event marks a reading's end, and one per reading would double the log)."""
        live = live or {}
        lines: list[str] = []

        def metric(name: str, kind: str, help_: str, rows: list[tuple[str, float]]) -> None:
            lines.extend([f"# HELP {name} {help_}", f"# TYPE {name} {kind}", *(f"{name}{labels} {value}" for labels, value in rows)])

        metric("brain_events_total", "counter", "Timeline events by type.", [(_labels(type=t), n) for t, n in sorted(self.events.items())])
        metric("brain_gate_decisions_total", "counter", "Actions the gate passed or held, by the check that decided.",
               [(_labels(allowed=a, check=c), n) for (a, c), n in sorted(self.gate.items())])
        metric("brain_deferrals_total", "counter", "Dispatches left to the Twin's own dispatcher by design, by reason (single_witness: a lone caller).",
               [(_labels(reason=r), n) for r, n in sorted(self.deferrals.items())])
        metric("brain_casebook_total", "counter", "Desk questions the casebook answered (reuse: the agents were skipped) or helped (hint: they were shown a similar case).",
               [(_labels(tier=r), n) for r, n in sorted(self.casebook.items())])
        metric("brain_casebook_tokens_saved_total", "counter", "Estimated agent tokens the casebook saved (what the learned run cost, per reuse).", [("", self.tokens_saved)])
        if self.llm is not None:  # absent until the model's state has changed once: with no model configured there is nothing to say
            metric("brain_llm_up", "gauge", "1 while the hosted model answers the agent teams; 0 while the scripted team stands in (down or chosen).",
                   [("", 1 if self.llm[0] == "live" else 0)])
            metric("brain_llm_state", "gauge", "The hosted model's state: live, down (with the reason) or scripted (chosen by a person).",
                   [(_labels(state=self.llm[0], reason=self.llm[1] or "none"), 1)])
        metric("brain_degraded", "gauge", "1 while a component is answering from its fallback.", [(_labels(component=c), v) for c, v in sorted(self.degraded.items())])
        metric("brain_solver_seconds_sum", "counter", "Time spent in solvers, by outcome.", [(_labels(outcome=o), round(sum(v) / 1000, 6)) for o, v in sorted(self.solver_ms.items())])
        metric("brain_solver_seconds_count", "counter", "Solver runs, by outcome.", [(_labels(outcome=o), len(v)) for o, v in sorted(self.solver_ms.items())])
        metric("brain_action_seconds_sum", "counter", "Time spent on actuator calls (gate to Twin and back), by result.", [(_labels(status=s), round(sum(v) / 1000, 6)) for s, v in sorted(self.action_ms.items())])
        metric("brain_action_seconds_count", "counter", "Actuator calls timed, by result.", [(_labels(status=s), len(v)) for s, v in sorted(self.action_ms.items())])
        metric("brain_invariant_violations_total", "counter", "Safety invariants I1 to I5 broken, checked live on the timeline (brain invariants).",
               [(_labels(invariant=name), n) for name, n in sorted(self.violations.items())])
        metric("brain_solver_regret", "gauge", "How much worse nearest-first was than the last dispatch solution.", [("", self.regret)])
        metric("brain_store_up", "gauge", "1 while a configured store (neo4j: the City Graph, qdrant: the knowledge vectors) answers.", [(_labels(store=s), v) for s, v in sorted((stores or {}).items())])
        metric("brain_open_incidents", "gauge", "Incidents open now.", [("", live.get("open_incidents", self.open_incidents))])
        metric("brain_units_out", "gauge", "Units dispatched and not yet back.", [("", live.get("units_out", self.units_out))])
        metric("brain_twin_inbox", "gauge", "Calls the Twin pushed that wait to be read.", [("", live["twin_inbox"])] if "twin_inbox" in live else [])
        metric("brain_loop_lag_seconds", "gauge", "How late the event loop woke from a 0.1 s sleep, the worst of the last 10 s.",
               [("", live["loop_lag"])] if "loop_lag" in live else [])
        if handling is not None:
            lines.extend(["# HELP brain_handling_seconds Time per reading, from taking it off the stream to its save (or a coalesced skip).",
                          "# TYPE brain_handling_seconds histogram",
                          *(f"brain_handling_seconds_bucket{_labels(le=le)} {n}" for le, n in zip(handling.buckets, handling.counts, strict=True)),
                          f"brain_handling_seconds_bucket{_labels(le='+Inf')} {handling.count}",
                          f"brain_handling_seconds_sum {round(handling.sum, 6)}", f"brain_handling_seconds_count {handling.count}"])
        return "\n".join(lines) + "\n"
