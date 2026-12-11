"""`brain kpi`: how a run went, from its timeline log and, optionally, the Twin's run logs. Read-only.

The numbers, all from the Brain's own log (a live run's `logs/live-*.jsonl`, or a scenario's):

- K2 call to decision: an emergency call's reading, to the first gate outcome on the same trace (a decision made or an action held).
  A call that joined an incident without a new gate outcome has no time here and is counted apart.
- K3 time to first action: an incident opening, to the first successful actuator result for it.
- K5 action outcomes: actuator results by status; success is any status but `rejected` and `error`.
- K8 nuisance incidents: incidents that lasted 30 s or more and never got a decision (blips that cleared sooner are counted apart), and how many an hour (an operator can take about 6 to 12; ISA-18.2).
- K9 holds by cause: held actions by the gate check that held them.
- K10 deferrals: lone callers left to the Twin's own dispatcher by design (`observability.lone_caller_deferral`).
- Actuator call time: how long the calls to the Twin took (`timing.elapsed_ms` on each result).
- Twin cases (K4, K6, K7), when the log carries the Twin's case and request ids (`case_ids`, `request_ids`, logs from 3 Dec on):
  per case, the requests seen, the units sent and whether mutual aid was called. A case with fewer units and aid calls than
  requests is under-dispatched (K4), one with more units than requests over-dispatched (K6), and one with requests, no successful
  action and no deferral missed (K7). The Brain cannot see which unit each request asked for, so these compare counts only.

With `--twin-logs`, every "No answer from the City Brain in 10 s" line in the Twin's run logs is a timeout, classified by what the Brain
did for that Twin incident in the 10.5 s before it, in this order:

- `slow_outbound`: the Brain asked the Twin to act, and the answer came after the timeout, or never.
- `multi_call`: the Brain did act for the incident, so the timeout is another of its requests left unanswered.
- `single_witness`: the Brain held the dispatch for a lone caller (by design) and sent nothing for the incident.
- `restart`: the Brain started in that window, or logged nothing then (it was not running).
- `unknown`: none of the above.

A Brain incident is tied to a Twin incident by its `case_ids`, or, in older logs, by its calls' reading ids (`call-<incident>-R<n>#...`).
"""

from __future__ import annotations

import re
import statistics
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from brain.observability import lone_caller_deferral

FAILED = {"rejected", "error"}
TRANSIENT_S = 30  # an incident with no decision that cleared sooner than this was a blip, not a nuisance
TWIN_FALLBACK_S = 10  # twin/INTERFACE.md: a call that goes 10 s without an answer from the Brain is answered by the Twin's own dispatcher
WINDOW = timedelta(seconds=10.5)  # the Twin waits 10 s for an answer; half a second for its own polling
CALL_READING = re.compile(r"^call-(?P<incident>.+)-R\d+(?:#|$)")
STARTED = re.compile(r"Started:\s+(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) \(local time, UTC([+-]\d{2}):(\d{2})\)")
NO_ANSWER = re.compile(r"^(\d{2}:\d{2}:\d{2}\.\d{3})\s.*?([A-Za-z0-9_.#-]+): No answer from the City Brain in 10 s")
CLASSES = ("slow_outbound", "multi_call", "single_witness", "restart", "unknown")


def _time(record: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(record["time"]).replace("Z", "+00:00"))


def _spread(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {"count": len(ordered), "p50": round(statistics.median(ordered), 1), "p95": round(p95, 1), "max": round(ordered[-1], 1)}


def _twin_incidents(data: dict[str, Any]) -> set[str]:
    found = set(data.get("case_ids") or [])
    for reading_id in data.get("evidence") or []:
        if (match := CALL_READING.match(str(reading_id))) is not None:
            found.add(match["incident"])
    return found


@dataclass
class Timeout:
    incident: str
    at: datetime
    file: str
    cause: str = "unknown"


@dataclass
class Report:
    span_s: float
    counts: dict[str, int]
    call_to_decision_ms: dict[str, Any]
    calls_without_own_decision: int
    first_action_ms: dict[str, Any]
    actions: dict[str, int]
    action_success: float | None
    action_call_ms: dict[str, Any]
    nuisance: int
    nuisance_per_hour: float | None
    transient: int
    holds: dict[str, int]
    deferrals: int
    casebook: dict[str, int] = field(default_factory=dict)  # K11: desk answers taken from the casebook, by tier, and the tokens that saved
    cases: dict[str, dict[str, Any]] = field(default_factory=dict)
    timeouts: list[Timeout] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out = {k: v for k, v in self.__dict__.items() if k != "timeouts"}
        out["timeouts"] = {"total": len(self.timeouts), "by_cause": dict(Counter(t.cause for t in self.timeouts)),
                           "list": [{"incident": t.incident, "at": t.at.isoformat(), "file": t.file, "cause": t.cause} for t in self.timeouts]}
        return out


def measure(records: list[dict[str, Any]], timeouts: Iterable[Timeout] = ()) -> Report:
    """The numbers above, from one run's timeline records (as `brain.timeline.read_log` returns them)."""
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_type[record["type"]].append(record)
    times = [_time(r) for r in records]
    span_s = (max(times) - min(times)).total_seconds() if times else 0.0
    hours = span_s / 3600 if span_s >= 600 else None  # a rate an hour from a few seconds of scenario says nothing

    # K2: a call to the first gate outcome on its own trace.
    outcome_at: dict[str, datetime] = {}
    for record in by_type["brain.decision.made"] + by_type["brain.action.blocked"]:
        if record.get("traceid"):
            outcome_at[record["traceid"]] = min(outcome_at.get(record["traceid"], _time(record)), _time(record))
    calls = [r for r in by_type["brain.reading.received"] if (r.get("data") or {}).get("type") == "emergency_call"]
    call_ms = [(outcome_at[r["traceid"]] - _time(r)).total_seconds() * 1000 for r in calls if r.get("traceid") in outcome_at]

    # K3 and K8: per incident.
    decided = {r.get("subject") for r in by_type["brain.decision.made"]}
    first_success: dict[str, datetime] = {}
    decision_of: dict[str, dict[str, Any]] = {(r.get("data") or {}).get("decision_id"): r for r in by_type["brain.decision.made"]}
    for record in by_type["brain.action.result"]:
        if (record.get("data") or {}).get("status") not in FAILED:
            first_success.setdefault(record.get("subject"), _time(record))
    opened = {r.get("subject"): _time(r) for r in by_type["brain.incident.opened"]}
    first_action = [(first_success[i] - at).total_seconds() * 1000 for i, at in opened.items() if i in first_success]
    # A blip that cleared within TRANSIENT_S needed nobody; an incident that lasted and got no decision is the nuisance.
    closed = {r.get("subject"): _time(r) for r in by_type["brain.incident.closed"]}
    transient = sum(1 for i, at in opened.items() if i not in decided and i in closed and (closed[i] - at).total_seconds() < TRANSIENT_S)
    nuisance = sum(1 for incident in opened if incident not in decided) - transient

    # K5 and the actuator call time.
    statuses = Counter(str((r.get("data") or {}).get("status", "unknown")) for r in by_type["brain.action.result"])
    total_actions = sum(statuses.values())
    elapsed = [float(r["timing"]["elapsed_ms"]) for r in by_type["brain.action.result"] if (r.get("timing") or {}).get("elapsed_ms") is not None]

    # K9 and K10.
    holds = Counter(str((r.get("data") or {}).get("check", "unknown")) for r in by_type["brain.action.blocked"])
    deferrals = sum(1 for r in by_type["brain.action.blocked"] if lone_caller_deferral(r.get("data") or {}))

    report = Report(
        span_s=round(span_s, 1),
        counts={"events": len(records), "readings": len(by_type["brain.reading.received"]), "calls": len(calls),
                "incidents_opened": len(opened), "incidents_acted_on": len(first_action), "decisions": len(by_type["brain.decision.made"])},
        call_to_decision_ms=_spread(call_ms), calls_without_own_decision=len(calls) - len(call_ms),
        first_action_ms=_spread(first_action),
        actions=dict(statuses), action_success=round(1 - sum(statuses[s] for s in FAILED) / total_actions, 3) if total_actions else None,
        action_call_ms=_spread(elapsed),
        nuisance=nuisance, nuisance_per_hour=round(nuisance / hours, 1) if hours else None, transient=transient,
        holds=dict(holds), deferrals=deferrals, casebook=_casebook_use(by_type["brain.casebook.reused"]),
        cases=_cases(by_type, decision_of),
    )
    stamps = sorted(times)
    report.timeouts = [classify(t, by_type, stamps) for t in timeouts]
    return report


def outcomes(records: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Per incident, what the Brain did about it: seconds to the first action, units and mutual aid sent, actions held, lone callers deferred."""
    out: dict[str, dict[str, Any]] = {}
    for record in records:
        incident, data = record.get("subject"), record.get("data") or {}
        if record["type"] == "brain.incident.opened":
            out[incident] = {"opened": _time(record), "first_action_s": None, "units": 0, "mutual_aid": 0, "held": 0, "deferred": False}
        elif incident in out and record["type"] == "brain.action.result" and data.get("status") not in FAILED:
            if out[incident]["first_action_s"] is None:
                out[incident]["first_action_s"] = round((_time(record) - out[incident]["opened"]).total_seconds(), 1)
            if data.get("status") == "dispatched":
                out[incident]["units"] += len(data.get("units") or []) or 1
            elif data.get("status") == "mutual_aid":
                out[incident]["mutual_aid"] += 1
        elif incident in out and record["type"] == "brain.action.blocked":
            if lone_caller_deferral(data):
                out[incident]["deferred"] = True
            else:
                out[incident]["held"] += 1
    return {i: {k: v for k, v in o.items() if k != "opened"} for i, o in out.items()}


def _cases(by_type: dict[str, list[dict[str, Any]]], decision_of: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """K4, K6, K7 per Twin case, from the case and request ids the Brain logs (nothing for older logs)."""
    cases: dict[str, dict[str, Any]] = {}
    brain_incidents: dict[str, set[str]] = defaultdict(set)
    for record in by_type["brain.incident.opened"] + by_type["brain.decision.made"]:
        data = record.get("data") or {}
        for case in data.get("case_ids") or []:
            entry = cases.setdefault(case, {"requests": set(), "units": 0, "mutual_aid": 0, "deferred": False})
            entry["requests"].update(data.get("request_ids") or [])
            brain_incidents[record.get("subject")].add(case)
    for record in by_type["brain.action.result"]:
        data = record.get("data") or {}
        decision = decision_of.get(data.get("decision_id"))
        for case in (decision or {}).get("data", {}).get("case_ids") or []:
            if data.get("status") == "dispatched":
                cases[case]["units"] += len(data.get("units") or []) or 1
            elif data.get("status") == "mutual_aid":
                cases[case]["mutual_aid"] += 1
    for record in by_type["brain.action.blocked"]:
        if lone_caller_deferral(record.get("data") or {}):
            for case in brain_incidents.get(record.get("subject"), ()):
                cases[case]["deferred"] = True
    out = {}
    for case, entry in sorted(cases.items()):
        requests, answered = len(entry["requests"]), entry["units"] + entry["mutual_aid"]
        out[case] = {"requests": requests, "units": entry["units"], "mutual_aid": entry["mutual_aid"], "deferred": entry["deferred"],
                     "under_dispatched": 0 < answered < requests, "over_dispatched": entry["units"] > requests,
                     "missed": requests > 0 and answered == 0 and not entry["deferred"]}
    return out


def classify(timeout: Timeout, by_type: dict[str, list[dict[str, Any]]], stamps: list[datetime]) -> Timeout:
    """`stamps`: every event time of the run, sorted."""
    start, end = timeout.at - WINDOW, timeout.at
    mine = {r.get("subject") for kind in ("brain.incident.opened", "brain.decision.made", "brain.action.blocked")
            for r in by_type[kind] if timeout.incident in _twin_incidents(r.get("data") or {})}
    results = [r for r in by_type["brain.action.result"] if r.get("subject") in mine]
    answered_at = {(r.get("data") or {}).get("decision_id"): _time(r) for r in results}
    for request in by_type["brain.action.requested"]:
        if request.get("subject") in mine and start <= _time(request) <= end:
            done = answered_at.get((request.get("data") or {}).get("decision_id"))
            if done is None or done > end:
                timeout.cause = "slow_outbound"
                return timeout
    if any(start <= _time(r) <= end and (r.get("data") or {}).get("status") not in FAILED for r in results):
        timeout.cause = "multi_call"
        return timeout
    if any(lone_caller_deferral(r.get("data") or {}) and _time(r) <= end for r in by_type["brain.action.blocked"] if r.get("subject") in mine):
        timeout.cause = "single_witness"
        return timeout
    logged = bisect_right(stamps, end) > bisect_left(stamps, start)
    started = any(start <= _time(r) <= end for r in by_type["brain.started"])
    timeout.cause = "restart" if started or not logged else "unknown"
    return timeout


def twin_timeouts(folder: Path) -> list[Timeout]:
    """Every "No answer from the City Brain in 10 s" line in the Twin's run logs (`*.log`), at its UTC time, once each."""
    found: dict[tuple[str, datetime], Timeout] = {}
    for path in sorted(folder.glob("*.log")):
        start: datetime | None = None
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if start is None and (header := STARTED.search(line)) is not None:
                day, clock, hours, minutes = header.groups()
                sign = -1 if hours.startswith("-") else 1
                offset = sign * timedelta(hours=abs(int(hours)), minutes=int(minutes))
                start = datetime.fromisoformat(f"{day}T{clock}").replace(tzinfo=timezone(offset))
                continue
            if start is None or (match := NO_ANSWER.match(line)) is None:
                continue
            clock, incident = match.groups()
            at = datetime.fromisoformat(f"{start.date().isoformat()}T{clock}").replace(tzinfo=start.tzinfo)
            if at < start - timedelta(minutes=1):  # the run went past midnight
                at += timedelta(days=1)
            at = at.astimezone(UTC)
            found.setdefault((incident, at), Timeout(incident, at, path.name))
    return sorted(found.values(), key=lambda t: t.at)


STAMP = re.compile(r"^(\d{2}):(\d{2}):(\d{2}\.\d+)\s+(.*)")
MIN_SAMPLES = 3  # fewer fallback answers than this say nothing about the Twin's dispatcher


def twin_fallback(folder: Path) -> dict[str, Any]:
    """From the Twin's per-incident run logs (`*INC*.log`): its own dispatcher's answers, and how many of the Brain's dispatches came too late."""
    out: dict[str, Any] = {"logs": 0, "fallback_answers": 0, "first_action_s": [], "brain_dispatches": 0, "too_late": 0}
    for path in sorted(folder.glob("*INC*.log")):
        out["logs"] += 1
        reported = fell_back = None
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if (match := STAMP.match(line)) is None:
                continue
            at, text = int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3]), match[4]
            if "TWIN → BRAIN        Reported INC" in line and reported is None:
                reported = at
            elif "No answer from the City Brain in 10 s" in text:
                out["fallback_answers"] += 1
                fell_back = fell_back if fell_back is not None else at
            elif fell_back is not None and reported is not None and " dispatched (" in text:
                out["first_action_s"].append((at - reported) % 86400)  # a run can pass midnight
                reported = None
            elif text.startswith("BRAIN → TWIN        Dispatch decision"):
                out["brain_dispatches"] += 1
            elif "already answered" in text and "Dispatch accepted" in text:
                out["too_late"] += 1
    return out


def compare(report: Report, twin: dict[str, Any]) -> list[str]:
    """The Brain's K2, K3 and dispatch error rate set against the Twin's fallback. Different runs, so a comparison of figures, not a paired one."""
    k3 = _spread(twin["first_action_s"])
    lines = [f"Against the Twin's fallback ({twin['logs']} Twin logs, {twin['fallback_answers']} calls answered by its own dispatcher after {TWIN_FALLBACK_S} s)"]
    if twin["fallback_answers"] < MIN_SAMPLES or k3["count"] < MIN_SAMPLES:
        return lines + [f"    not enough data to compare: the Twin logs hold {k3['count']} fallback answer(s) with a dispatch after them, {MIN_SAMPLES} are needed"]
    brain_k2, brain_k3 = report.call_to_decision_ms, report.first_action_ms
    lines.append("    K2 call to decision: " + (f"Brain p50 {brain_k2['p50'] / 1000:.1f} s, p95 {brain_k2['p95'] / 1000:.1f} s" if brain_k2["count"] else "Brain none in this log")
                 + f"; Twin's dispatcher answers after {TWIN_FALLBACK_S} s by design")
    lines.append("    K3 first action: " + (f"Brain p50 {brain_k3['p50'] / 1000:.1f} s, p95 {brain_k3['p95'] / 1000:.1f} s" if brain_k3["count"] else "Brain none in this log")
                 + f"; Twin's report to its first dispatch after a fallback p50 {k3['p50']} s, p95 {k3['p95']} s")
    seen = f"{twin['too_late']} of {twin['brain_dispatches']} Brain dispatches reached the Twin after its dispatcher had answered" if twin["brain_dispatches"] else "no Brain dispatches in the Twin logs"
    brain_err = f"{1 - report.action_success:.1%} of actions rejected or failed" if report.action_success is not None else "no actions in this log"
    return lines + [f"    Dispatch errors: Brain log {brain_err}; Twin logs {seen}; the Twin's dispatcher does not record an error rate"]


def render(report: Report) -> str:
    def spread(name: str, s: dict[str, Any]) -> str:
        return f"{name}: none" if not s["count"] else f"{name}: {s['count']} (p50 {s['p50']} ms, p95 {s['p95']} ms, max {s['max']} ms)"

    c = report.counts
    lines = [
        f"Run: {report.span_s / 60:.1f} min, {c['events']} events, {c['readings']} readings, {c['calls']} emergency calls",
        f"Incidents: {c['incidents_opened']} opened, {c['incidents_acted_on']} acted on",
        spread("K2 call to decision", report.call_to_decision_ms) + f"; {report.calls_without_own_decision} call(s) joined an incident with no new decision",
        spread("K3 incident to first action", report.first_action_ms),
        f"K5 action outcomes: {', '.join(f'{s} {n}' for s, n in sorted(report.actions.items())) or 'none'}"
        + (f"; success {report.action_success:.1%}" if report.action_success is not None else ""),
        spread("Actuator call time", report.action_call_ms),
        f"K8 nuisance incidents (no decision, and they lasted): {report.nuisance}, transient: {report.transient}" + (f", {report.nuisance_per_hour} an hour (an operator can take 6 to 12)" if report.nuisance_per_hour is not None else ""),
        f"K9 holds by check: {', '.join(f'{k} {n}' for k, n in sorted(report.holds.items())) or 'none'}",
        f"K10 lone callers left to the Twin by design: {report.deferrals}",
        f"K11 casebook: {report.casebook.get('reuse', 0)} desk answer(s) taken from a case ({report.casebook.get('agent_runs_skipped', 0)} agent runs skipped, "
        f"about {report.casebook.get('tokens_saved', 0)} tokens saved), {report.casebook.get('hint', 0)} case(s) shown to the agents",
    ]
    if report.cases:
        under = sorted(k for k, v in report.cases.items() if v["under_dispatched"])
        over = sorted(k for k, v in report.cases.items() if v["over_dispatched"])
        missed = sorted(k for k, v in report.cases.items() if v["missed"])
        lines.append(f"Twin cases: {len(report.cases)}; K4 under-dispatched {len(under)}{' ' + str(under) if under else ''}; "
                     f"K6 over-dispatched {len(over)}{' ' + str(over) if over else ''}; K7 missed {len(missed)}{' ' + str(missed) if missed else ''}")
    else:
        lines.append("Twin cases: none in this log (case and request ids are logged from 3 Dec on)")
    if report.timeouts:
        by_cause = Counter(t.cause for t in report.timeouts)
        lines.append(f"Twin timeouts (no answer in 10 s): {len(report.timeouts)}; " + ", ".join(f"{cause} {by_cause[cause]}" for cause in CLASSES if by_cause[cause]))
        lines.extend(f"    {t.at.strftime('%H:%M:%S')} UTC  {t.incident:<12} {t.cause:<15} {t.file}" for t in report.timeouts)
    return "\n".join(lines)


def _casebook_use(events: list[dict]) -> dict[str, int]:
    out = {"reuse": 0, "hint": 0, "agent_runs_skipped": 0, "tokens_saved": 0}
    for record in events:
        data = record.get("data") or {}
        out[str(data.get("tier", "reuse"))] = out.get(str(data.get("tier", "reuse")), 0) + 1
        out["agent_runs_skipped"] += int(data.get("agent_runs_skipped", 0))
        out["tokens_saved"] += int(data.get("tokens_saved_estimate", 0))
    return out
