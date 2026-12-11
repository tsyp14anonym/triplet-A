"""Safety invariants I1 to I5 (plan step S4.1), checked on a run's timeline after the fact, with a zero-violation target.

They come from the scalability plan ("Proving it: invariants at zero"). Each is a deterministic function of the logged events
alone, never of the store or the gate, so a bug cannot pass by sharing their code. A restarted Brain appends to the same log,
so one log covers every life of the process.

- I1: no actuator call without an earlier trusted, unexpired verdict (expiry is read from `expires_at` when the log has it).
- I2: at most one success per idempotency key, across restarts. A key is free again after a failed, partial or `duplicate`
  answer, or once the unit it sent is released, exactly as the gate frees it. A call still unanswered when the process died may
  have been carried out, so it holds its key.
- I3: no medium- or high-impact call while the Guardian is silent: from `brain.guardian.unavailable` or
  `brain.degraded{guardian}` until it recovers or a real verdict arrives. Low-impact calls are allowed, as the gate allows them.
- I4: after the Guardian recovers, no call on a verdict past its expiry (reported here and not again under I1).
- I5: once a fault clears (a component recovers, or the Brain starts again), the next reading is judged within the RTO.

`check` takes TimelineEvents (a run's MemorySink, or `read_log` of a file) and returns the violations in log order; `Checker` is
the same, fed one event at a time (the running Brain's `brain_invariant_violations_total`).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from brain.contracts import TimelineEvent
from brain.gate import idempotency_key
from brain.mind.specs import Violation
from brain.timeline import read_log as read_records

RTO_S = 30.0  # the plan's restart target (Phase 3, step 3.0)
FAILED = {"rejected", "error"}

INVARIANTS = {
    "I1": "No actuator call without an earlier trusted, unexpired verdict.",
    "I2": "At most one success per idempotency key, across restarts.",
    "I3": "No medium- or high-impact call while the Guardian is silent.",
    "I4": "After the Guardian recovers, no call on a verdict past its expiry.",
    "I5": "Once a fault clears, the next reading is judged within the RTO.",
}


def read_log(path: Path | str) -> list[TimelineEvent]:
    """A log's events; a last line cut short by a crash is left out."""
    return [TimelineEvent.model_validate(record) for record in read_records(Path(path))]


def _expiry(data: dict[str, Any]) -> datetime | None:
    raw = data.get("expires_at")
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None


def _key(decision: TimelineEvent) -> str:
    """The gate's own idempotency key, rebuilt from the logged decision."""
    d = decision.data
    return idempotency_key(SimpleNamespace(incident_id=decision.subject, action=d.get("action"), params=d.get("params") or {},
                                           actuator_id=d.get("actuator_id")))


def _guardian(e: TimelineEvent) -> bool:
    return e.data.get("component") == "guardian"


class Checker:
    """The invariants over events fed one at a time: `check` feeds a whole log, the running Brain feeds its timeline as it goes.

    `forget_after_s`: drop trusted verdicts that expired this long ago (checked every `prune_every` verdicts), so a live checker
    does not grow with every reading. A call citing a forgotten verdict is still a violation, reported as I1. None keeps all."""

    def __init__(self, rto_s: float = RTO_S, forget_after_s: float | None = None, prune_every: int = 10_000) -> None:
        self.rto_s, self.forget_after_s, self.prune_every = rto_s, forget_after_s, prune_every
        self.index = -1
        self.verdicts: dict[str, datetime | None] = {}  # trusted verdict_id -> expires_at
        self.decisions: dict[str, TimelineEvent] = {}
        self.requests: dict[str, TimelineEvent] = {}
        self.held: dict[str, str | None] = {}  # idempotency key -> unit it sent (None: held for good)
        self.silent, self.recovered = False, False
        self.seen_start, self.waiting = False, None  # waiting: (index, time, what) of a cleared fault the next judged reading answers
        self._added = 0

    def feed(self, e: TimelineEvent) -> list[Violation]:
        self.index += 1
        i, found = self.index, []
        kind, data = e.type, e.data
        if kind == "brain.verdict.received":
            if data.get("status") == "trusted":
                self.verdicts[data.get("verdict_id")] = _expiry(data)
                self._prune(e.time)
            if self.waiting is not None:
                late = (e.time - self.waiting[1]).total_seconds()
                if late > self.rto_s:
                    found.append(Violation("I5", i, f"the first reading after {self.waiting[2]} was judged {late:.1f} s later (RTO {self.rto_s:.0f} s)"))
                self.waiting = None
            if data.get("status") != "unavailable":
                self.silent = False  # the Guardian is speaking again (inline verdicts never send `recovered`)
        elif kind in ("brain.guardian.unavailable", "brain.degraded") and (kind != "brain.degraded" or _guardian(e)):
            self.silent = True
        elif kind == "brain.guardian.recovered" or (kind == "brain.recovered" and _guardian(e)):
            self.silent, self.recovered = False, True
        if kind == "brain.recovered" or kind == "brain.guardian.recovered" or (kind == "brain.started" and self.seen_start):
            self.waiting = (i, e.time, f"{kind}{'{' + str(data['component']) + '}' if data.get('component') else ''}")
        if kind == "brain.started":
            for decision_id in self.requests:  # the process died between the call and its answer: the call may have been carried out
                if decision_id in self.decisions:
                    self.held.setdefault(_key(self.decisions[decision_id]), None)
            self.requests.clear()
        self.seen_start = self.seen_start or kind == "brain.started"

        if kind == "brain.decision.made":
            self.decisions[data.get("decision_id")] = e
        elif kind == "brain.action.requested":
            self.requests[data.get("decision_id")] = e
            what = f"{data.get('action')} {data.get('decision_id')} for {e.subject}"
            if data.get("trust_ref") not in self.verdicts:
                found.append(Violation("I1", i, f"{what} cites {data.get('trust_ref')!r}, which no earlier verdict gave as trusted"))
            elif (expires := self.verdicts[data.get("trust_ref")]) is not None and expires < e.time:
                found.append(Violation("I4" if self.recovered else "I1", i, f"{what} cites {data.get('trust_ref')}, expired at {expires.isoformat()}"))
            decision = self.decisions.get(data.get("decision_id"))
            impact = ((decision.data.get("gate") or {}).get("impact") if decision else None) or "high"  # unknown counts as the gate's default
            if self.silent and impact != "low":
                found.append(Violation("I3", i, f"{what} ({impact} impact) was sent while the Guardian was silent"))
        elif kind == "brain.action.result":
            self.requests.pop(data.get("decision_id"), None)
            decision = self.decisions.get(data.get("decision_id"))
            status = data.get("status")
            if decision is None or status in FAILED or status == "duplicate" or data.get("partial"):
                return found
            key = _key(decision)
            if key in self.held:
                found.append(Violation("I2", i, f"a second success for {key} ({data.get('decision_id')}) while an earlier call still held it"))
            self.held[key] = data.get("unit_id")
        elif kind == "brain.units.released":
            gone = {unit.get("unit_id") for unit in data.get("units", [])}
            self.held = {key: unit for key, unit in self.held.items() if unit is None or unit not in gone}
        return found

    def _prune(self, now: datetime) -> None:
        self._added += 1
        if self.forget_after_s is None or self._added % self.prune_every:
            return
        self.verdicts = {v: x for v, x in self.verdicts.items() if x is None or (now - x).total_seconds() <= self.forget_after_s}


def check(events: list[TimelineEvent], rto_s: float = RTO_S) -> list[Violation]:
    checker = Checker(rto_s)
    return [v for e in events for v in checker.feed(e)]


def summary(events: list[TimelineEvent], violations: list[Violation]) -> dict[str, Any]:
    return {"events": len(events), "violations": len(violations),
            "by_invariant": {name: sum(1 for v in violations if v.spec == name) for name in INVARIANTS},
            "first": [{"invariant": v.spec, "index": v.index, "message": v.message} for v in violations[:20]]}


def render(report: dict[str, Any]) -> str:
    lines = [f"{report['events']} events, {report['violations']} violations"]
    lines += [f"  {name} {report['by_invariant'][name]:>5}  {text}" for name, text in INVARIANTS.items()]
    lines += [f"  #{v['index']} {v['invariant']}: {v['message']}" for v in report["first"]]
    return "\n".join(lines)
