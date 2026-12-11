"""Shared by the reflex graph and the department teams: turning an intention into a
ProposedAction, passing proposals through the gate, executing what it approves, and
standing units down again."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from brain.citygraph import MemoryGraphStore
from brain.contracts import Incident, ProposedAction, VerdictStatus, utcnow
from brain.departments import Manifest, Rule, matches, render
from brain.gate import ActuationGate, idempotency_key
from brain.timeline import Timeline


@dataclass
class Actuation:
    store: MemoryGraphStore
    gate: ActuationGate
    timeline: Timeline
    manifest: Manifest
    config_hash: str
    rules: list[Rule] = field(default_factory=list)
    # Every department by code, for rules and proposals that belong to a department other than `manifest`.
    manifests: dict[str, Manifest] = field(default_factory=dict)
    # (incident, suspect) -> the perimeter in force: where it was planned from and the zones it expects them in.
    plans: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    decisions: int = 0
    # Chooses the station for a dispatch when set (`optimiser.dispatch: on`); None keeps nearest-first.
    chooser: Any = None
    # Called after the Twin confirms a dispatch (the emergency corridor); None when `orchestration.planner` is off.
    on_dispatch: Any = None
    # Plans an overload's disconnections across a feeder when `optimiser.shed` is on; None keeps the plain rule.
    shedder: Any = None
    # The corridors opened so far (a compact record of each), for the Traffic control desk's brief.
    corridors: list[dict[str, Any]] = field(default_factory=list)
    # The Twin keeps the fleet (`twin.adapter: city`): it asks only when it has a unit free or mutual aid is allowed, and answers
    # with either, while the Brain never hears of the units its own dispatcher sends or frees. An empty station on the Brain's books
    # then does not stop a dispatch.
    fleet_on_twin: bool = False
    # The state file's actuator outbox (`StateFile.outbox_*`); None when no state is kept. Rows live `outbox_ttl_s` seconds.
    outbox: Any = None
    outbox_ttl_s: float = 120.0
    # Set when actuation is off the reading path (`brain.actuation_lane`); None acts inline.
    lane: Any = None
    # Severity by incident type when `tactics.preempt_any` is on (see `preempt_lower`); None leaves it off. `asked_person` keeps each plea to once.
    preempt_severity: dict[str, float] | None = None
    asked_person: set[str] = field(default_factory=set)

    def next_decision_id(self) -> str:
        self.decisions += 1
        return f"dec-{self.decisions:04d}"


class Lane:
    """Where approved calls go out when actuation is off the reading path (`brain.actuation_lane`).

    `submit` runs work in a task of its own, so the reading that approved it does not wait for the Twin. `lock` keeps calls of one
    incident and one unit type (whose free-unit lists must not race), and the writes to one incident's graph state, one at a time.
    Once `closed` (the Brain is stopping), a call not yet sent is not sent: it stays `pending` in the outbox for the next start.
    """

    def __init__(self, emit: Any, after: Any = None) -> None:
        self._emit, self._after = emit, after
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self.closed = False

    def lock(self, incident_id: str, kind: str) -> asyncio.Lock:
        return self._locks.setdefault((incident_id, kind), asyncio.Lock())

    def forget(self, incident_ids: list[str]) -> None:
        """An evicted closed incident's locks (one still held stays)."""
        gone = set(incident_ids)
        self._locks = {k: v for k, v in self._locks.items() if k[0] not in gone or v.locked()}

    def submit(self, work: Any) -> None:
        task = asyncio.ensure_future(self._run(work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _run(self, work: Any) -> None:
        try:
            await work
            if self._after is not None:
                await self._after()
        except Exception as error:  # noqa: BLE001 - one batch that breaks must not end the Brain or the other batches
            self._emit("brain.degraded", None, {"component": "actuation", "reason": f"{type(error).__name__}: {str(error)[:200]}",
                                                "answering_from": "calls already answered stand; any not sent stay in the outbox"})

    async def drain(self) -> bool:
        """Wait until every call handed over has been answered. True if there was any."""
        busy = bool(self._tasks)
        while self._tasks:
            await asyncio.gather(*list(self._tasks))
        return busy


def trust_ref_for(store: MemoryGraphStore, incident: Incident) -> str | None:
    """The verdict on the first trusted piece of evidence that the incident happened."""
    for reading_id in incident.evidence:
        verdict = store.verdict_of(reading_id)
        if verdict and verdict.status == VerdictStatus.TRUSTED:
            return verdict.verdict_id
    return None


# Where each kind of unit is based. A unit type not listed here falls back to the department's own facility.
UNIT_FACILITY = {"police": "police_station", "fire": "fire_station", "ambulance": "hospital", "tow": "tow_yard"}


def _station(act: Actuation, zone_id: str, reserved: dict[str, int], kind: str, incident: Incident | None = None) -> dict[str, Any] | None:
    if act.chooser is not None and incident is not None:
        return act.chooser.choose(act, incident, zone_id, reserved, kind)
    return act.store.nearest_facility(zone_id, kind, need_unit=True, reserved=reserved)


def _station_kind(params: dict[str, Any], manifest: Manifest) -> str:
    return UNIT_FACILITY.get(params.get("unit_type", "")) or manifest.facility_type or ""


def make_proposal(
    act: Actuation,
    incident: Incident,
    evidence_reading_ids: list[str],
    action: str,
    params: dict[str, Any],
    *,
    tier: str,
    justification: str,
    rule_id: str | None = None,
    knowledge_citations: list[str] | None = None,
    reserved: dict[str, int] | None = None,
    direct_reading_id: str | None = None,
    actuator_id: str | None = None,
    trust_ref: str | None = None,
    manifest: Manifest | None = None,
) -> ProposedAction | None:
    """Build a proposal, choosing the station a dispatch should come from.

    `manifest` names the department the proposal belongs to; it defaults to the acting department.

    `reserved` counts units already promised to earlier proposals in the same plan.
    `trust_ref` defaults to the verdict on the evidence that the incident happened.
    Returns None when the action needs a unit and no station has one.
    """
    reserved = reserved if reserved is not None else {}
    manifest = manifest or act.manifest
    if actuator_id is None and action == "dispatch_unit":
        zone, kind = params.get("zone_id", incident.zone_id), _station_kind(params, manifest)
        station = _station(act, zone, reserved, kind, incident) or (act.store.nearest_facility(zone, kind) if act.fleet_on_twin else None)
        if station is None:
            return None
        reserved[station["id"]] = reserved.get(station["id"], 0) + 1
        actuator_id = station.get("actuator_id") or f"{manifest.code.lower()}-dispatch"
    elif actuator_id is None:
        actuator_id = f"{action.replace('_', '-')}-{params.get('zone_id', incident.zone_id)}"

    trust_ref = trust_ref or trust_ref_for(act.store, incident)
    knowledge = list(dict.fromkeys([*(knowledge_citations or []), *([rule_id] if rule_id else [])]))
    return ProposedAction(
        department=manifest.code,
        tier=tier,
        incident_id=incident.incident_id,
        action=action,
        actuator_id=actuator_id,
        params=params,
        justification=justification[:500],
        trust_ref=trust_ref,
        evidence_reading_ids=evidence_reading_ids,
        direct_reading_id=direct_reading_id,
        citations=[*evidence_reading_ids, *([trust_ref] if trust_ref else []), *knowledge],
        knowledge_citations=knowledge,
        rule_id=rule_id,
    )


async def gate_proposals(
    act: Actuation, proposals: list[dict[str, Any]], already_blocked: list[str], trace_id: str | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """Returns (approvals to execute, dedupe keys of the blocks reported this time)."""
    approvals: list[dict[str, Any]] = []
    new_blocked: list[str] = []
    for dumped in proposals:
        proposal = await act.gate.refresh(ProposedAction.model_validate(dumped))   # a report judged alone may be corroborated by now
        decision = await act.gate.check(proposal)

        # A quarantined station is not the end of the road: try the next nearest one.
        while not decision.allowed and decision.check == "quarantine" and proposal.action == "dispatch_unit":
            _report_block(act, proposal, decision.check, decision.reason, already_blocked, new_blocked, trace_id, decision.detail)
            manifest = act.manifests.get(proposal.department, act.manifest)
            station = _station(act, proposal.params.get("zone_id", ""), {}, _station_kind(proposal.params, manifest))
            if station is None or station.get("actuator_id") == proposal.actuator_id:
                break
            proposal = proposal.model_copy(update={"actuator_id": station["actuator_id"]})
            decision = await act.gate.check(proposal)

        if decision.check == "idempotency":
            _report_repeat(act, proposal, decision.reason, already_blocked, new_blocked, trace_id)
            continue
        if decision.check == "quarantine":
            continue  # said inside the loop above, station by station
        if not decision.allowed:
            _report_block(act, proposal, decision.check, decision.reason, already_blocked, new_blocked, trace_id, decision.detail)
            continue

        decision_id = act.next_decision_id()
        act.store.add_decision(decision_id, proposal, act.config_hash)
        # The Twin requests this decision answers: every call the incident holds now (calls of one Twin case never join another's).
        incident = act.store.incident(proposal.incident_id)
        twin_refs = act.store.twin_refs(incident.evidence if incident is not None else proposal.evidence_reading_ids)
        act.timeline.emit(
            "brain.decision.made", proposal.incident_id,
            {"decision_id": decision_id, "department": proposal.department, "tier": proposal.tier,
             "action": proposal.action, "actuator_id": proposal.actuator_id, "params": proposal.params,
             "justification": proposal.justification, "citations": proposal.citations,
             "trust_ref": proposal.trust_ref, "config_hash": act.config_hash,
             "evidence": proposal.evidence_reading_ids, "direct_reading": proposal.direct_reading_id,
             "rule_id": proposal.rule_id, "knowledge": proposal.knowledge_citations, "gate": decision.detail, **twin_refs},
            trace_id,
        )
        approval = {"decision_id": decision_id, "approval_id": decision.approval_id, "token": decision.token, "proposal": proposal.model_dump(mode="json")}
        if act.outbox is not None:
            act.outbox.outbox_put(decision.token, decision.idempotency_key, (utcnow() + timedelta(seconds=act.outbox_ttl_s)).isoformat(),
                                  {"decision_id": decision_id, "proposal": approval["proposal"], "trace_id": trace_id, **_epoch(act)})
        approvals.append(approval)
    return approvals, new_blocked


def _report_repeat(
    act: Actuation, proposal: ProposedAction, reason: str, already_blocked: list[str], new_blocked: list[str], trace_id: str | None,
) -> None:
    """The gate refused a call as already issued (every new reading reruns the reflex, which proposes it again). Not a hold: what was
    asked is already done or under way. Said once per call, so a refusal is never silent and never repeated on every reading."""
    subject = proposal.params.get("target_id") or proposal.params.get("zone_id")
    key = f"repeat|{proposal.action}|{proposal.params.get('mode')}|{subject}|{proposal.actuator_id}"
    if key in already_blocked or key in new_blocked:
        return
    new_blocked.append(key)
    act.timeline.emit(
        "brain.action.repeated", proposal.incident_id,
        {"check": "idempotency", "reason": reason, "would_have": proposal.action, "actuator_id": proposal.actuator_id, "params": proposal.params},
        trace_id,
    )


def _report_block(
    act: Actuation, proposal: ProposedAction, check: str, reason: str,
    already_blocked: list[str], new_blocked: list[str], trace_id: str | None, detail: dict[str, Any] | None = None,
) -> None:
    subject = proposal.params.get("target_id") or proposal.params.get("zone_id")
    key = f"gate|{check}|{proposal.action}|{proposal.params.get('mode')}|{subject}|{proposal.actuator_id}"
    if key in already_blocked or key in new_blocked:
        return
    new_blocked.append(key)
    act.timeline.emit(
        "brain.action.blocked", proposal.incident_id,
        {"stage": "gate", "check": check, "reason": reason, "would_have": proposal.action,
         "actuator_id": proposal.actuator_id, "params": proposal.params, "gate": detail or {},
         "evidence": proposal.evidence_reading_ids, "trust_ref": proposal.trust_ref},
        trace_id,
    )


async def execute_approvals(
    act: Actuation, approvals: list[dict[str, Any]], trace_id: str | None
) -> list[dict[str, Any]]:
    """Send each approved call. Returns one record per call: decision, proposal and result.

    With a lane, calls of different unit types go out at once, and calls of one incident and unit type one at a time, in order.
    """
    if act.lane is None:
        return [await _execute_one(act, approval, trace_id) for approval in approvals]
    actions: list[dict[str, Any] | None] = [None] * len(approvals)
    kinds: dict[tuple[str, str], list[int]] = {}
    for index, approval in enumerate(approvals):
        proposal = approval["proposal"]
        kinds.setdefault((proposal["incident_id"], proposal["params"].get("unit_type") or proposal["action"]), []).append(index)

    async def send(kind: tuple[str, str], indexes: list[int]) -> None:
        async with act.lane.lock(*kind):
            for index in indexes:
                if not act.lane.closed:
                    actions[index] = await _execute_one(act, approvals[index], trace_id)

    await asyncio.gather(*(send(kind, indexes) for kind, indexes in kinds.items()))
    return [action for action in actions if action is not None]


def _epoch(act: Actuation) -> dict[str, int]:
    """The leader's epoch for the record, when Brains elect one (brain.leader); nothing at all otherwise."""
    return {"epoch": act.gate.epoch} if getattr(act.gate, "epoch", None) is not None else {}


async def _execute_one(act: Actuation, approval: dict[str, Any], trace_id: str | None) -> dict[str, Any]:
    proposal, decision_id = approval["proposal"], approval["decision_id"]
    act.timeline.emit(
        "brain.action.requested", proposal["incident_id"],
        {"decision_id": decision_id, "actuator_id": proposal["actuator_id"], "action": proposal["action"],
         "params": proposal["params"], "trust_ref": proposal["trust_ref"], **_epoch(act)},
        trace_id,
    )
    started = time.perf_counter()
    if act.outbox is not None:
        act.outbox.outbox_mark(approval["token"], "sent")  # from here a crash leaves the outcome unknown: never sent again blindly
    try:
        call, result = await act.gate.execute(approval["approval_id"])
        outcome = result.model_dump(mode="json", exclude_none=True)
        if act.outbox is not None:
            act.outbox.outbox_mark(approval["token"], "acked")
    except Exception as error:  # a Twin that is down or rejects the call must not crash the Brain  # noqa: BLE001
        call, outcome = {}, {"status": "error", "reason": f"{type(error).__name__}: {error}"}  # the row stays `sent`: no answer came
    action, params, status, unit_id = proposal["action"], proposal["params"], outcome.get("status"), outcome.get("unit_id")
    released = None
    # `duplicate` is the Twin saying it already holds this dispatch (the mock Twin says it; the city Twin never does): after a
    # restart that is how the Brain learns which unit it sent, so it goes on the books like a fresh one.
    if action == "dispatch_unit" and unit_id and status in ("dispatched", "duplicate"):
        act.store.commit_unit(
            proposal["actuator_id"], str(unit_id), incident_id=proposal["incident_id"],
            mode=params.get("mode") or "respond", zone_id=params.get("zone_id"), target_id=params.get("target_id"),
            key=idempotency_key(ProposedAction.model_validate(proposal)),
        )
    elif action == "dispatch_unit" and status == "dispatched":
        act.store.commit_unit(proposal["actuator_id"])
    elif action == "recall_unit" and status in ("recalled", "duplicate"):
        released = _write_off(act, {"unit_id": params.get("unit_id")})
    action_id = str(unit_id) if action == "dispatch_unit" and unit_id else f"{decision_id}-action"
    act.store.add_action(decision_id, action_id, call, outcome)
    act.timeline.emit("brain.action.result", proposal["incident_id"], {"decision_id": decision_id, **outcome}, trace_id,
                      timing={"elapsed_ms": round((time.perf_counter() - started) * 1000, 1)})
    if action == "dispatch_unit" and act.on_dispatch is not None:
        await act.on_dispatch(proposal, outcome, trace_id)
    return {
        "decision_id": decision_id, "action": action, "actuator_id": proposal["actuator_id"],
        "params": params, "result": outcome, **({"released": released} if released else {}),
    }


async def recover_outbox(act: Actuation, check_on_twin: bool) -> int:
    """After a restart: the calls the outbox holds that were never sent, or sent with no answer. Returns how many there were.

    Past its time to live, a call is dropped. A call never sent goes back through the gate, which checks it afresh (its verdicts
    included) and sends it with its own token. A call that may have reached the Twin is never sent blindly again: a dispatch on a
    Twin that keeps the fleet (`check_on_twin`, the city Twin) is checked there, because its adapter lists the open requests and
    answers only those still waiting; on any other Twin it is dropped and its key stays spent, and the event says a person should look.
    """
    rows = act.outbox.outbox_open() if act.outbox is not None else []
    now = utcnow()
    for row in rows:
        entry, key, token = row["entry"], row["key"], row["token"]
        proposal, trace_id = entry["proposal"], entry.get("trace_id")
        recheck = row["state"] == "pending" or (check_on_twin and proposal["action"] == "dispatch_unit")
        if datetime.fromisoformat(row["expires_at"]) < now:
            state, then = "expired", "dropped: past its time to live, so not sent late"
            if not recheck:
                act.gate.hold(key)
        elif not recheck:
            state, then = "dropped", "dropped: it may have reached the Twin, which offers no way to check, so it is not sent again; a person should check"
            act.gate.hold(key)
        else:
            state, then = None, "back through the gate" if row["state"] == "pending" else "checked on the Twin: its open requests are listed again first"
        act.timeline.emit("brain.outbox.recovered", proposal["incident_id"], {
            "token": token, "decision_id": entry["decision_id"], "action": proposal["action"], "actuator_id": proposal["actuator_id"],
            "params": proposal["params"], "was": row["state"], "state": state or "rechecked", "then": then}, trace_id)
        if state is not None:
            act.outbox.outbox_mark(token, state)
            continue
        if row["state"] == "sent":
            act.gate.release(key)
        act.gate.tokens[key] = token  # the same call: the same token and nonce
        approvals, _ = await gate_proposals(act, [proposal], [], trace_id)
        if approvals:
            await execute_approvals(act, approvals, trace_id)
        else:
            act.outbox.outbox_mark(token, "dropped")  # the gate refused it now; its own event says why
    return len(rows)


def _write_off(act: Actuation, unit: dict[str, Any]) -> dict[str, Any] | None:
    """Take a unit off the Brain's books and free its place at the gate."""
    released = act.store.release_unit(unit["unit_id"])
    if released is not None:
        act.gate.release(released.get("key"))
    return released


async def stand_down(
    act: Actuation,
    incident: Incident,
    units: list[dict[str, Any]],
    *,
    scope: str,
    reading_id: str,
    cause: str,
    trace_id: str | None,
    already_blocked: list[str] | None = None,
    returned: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Recall units through the gate and report which are free again.

    `scope` picks the department's rules (`closed` or `departed`); `reading_id` is the trusted
    reading that justifies standing down. `returned` are units that ended their own task
    and need no call. A unit no rule covers, or that the Twin offers no recall for, is only
    taken off the Brain's books. Returns the dedupe keys of any blocks reported.
    """
    verdict = act.store.verdict_of(reading_id)
    trust_ref = verdict.verdict_id if verdict is not None and verdict.status == VerdictStatus.TRUSTED else None
    proposals, uncovered = [], []
    for unit in units:
        context = {"incident": incident.model_dump(mode="json"), "unit": unit}
        rule = next((r for r in act.rules if r.scope == scope and matches(r, context)), None)
        template = next((t for t in rule.do if t.action in act.gate.capabilities), None) if rule else None
        if rule is None or template is None or trust_ref is None:
            uncovered.append(unit)
            continue
        proposal = make_proposal(
            act, incident, [reading_id], template.action, render(template, context), tier="reflex",
            justification=f"{cause}. Standing down {unit['unit_id']} ({unit.get('mode')}, {unit.get('zone_id')}). Rule {rule.id}.",
            rule_id=rule.id, actuator_id=unit["actuator_id"], trust_ref=trust_ref,
        )
        proposals.append(proposal.model_dump(mode="json"))

    approvals, new_blocked = await gate_proposals(act, proposals, already_blocked or [], trace_id)
    actions = await execute_approvals(act, approvals, trace_id)
    freed = [{**a["released"], "recalled": True} for a in actions if a.get("released")]
    for unit in [*uncovered, *(returned or [])]:
        if (released := _write_off(act, unit)) is not None:
            freed.append({**released, "recalled": False})
    if freed:
        act.timeline.emit(
            "brain.units.released", incident.incident_id,
            {"cause": cause, "units": [
                {key: unit.get(key) for key in ("unit_id", "mode", "zone_id", "actuator_id", "recalled")} for unit in freed
            ]},
            trace_id,
        )
    return new_blocked


async def preempt_for(act: Actuation, asking: Incident, zone_id: str, evidence_reading_ids: list[str], trace_id: str | None) -> bool:
    """Free one unit for a named suspect's pursuit by recalling a perimeter unit of another incident. True if one was freed.

    Only a unit that holds a perimeter (never a pursuit unit), only from an incident that still has its own pursuit unit
    out, never from the incident that is asking, and the one whose station is nearest to where the unit is needed. The
    recall goes through the gate like any other, on a trusted reading of the asking incident. A unit is never written
    off the books unless the recall really went out.
    """
    rule = next((r for r in act.rules if r.scope == "preempted"), None)
    trusted = next((r for r in evidence_reading_ids if (v := act.store.verdict_of(r)) is not None and v.status == VerdictStatus.TRUSTED), None)
    if rule is None or trusted is None or "recall_unit" not in act.gate.capabilities:
        return False
    stations = {f["actuator_id"]: f for f in act.store.facilities() if not f["quarantined"]}
    candidates = []
    for unit in act.store.units_out(mode="contain"):
        owner = act.store.incident(unit.get("incident_id") or "")
        station = stations.get(unit.get("actuator_id"))
        if owner is None or owner.status != "open" or owner.incident_id == asking.incident_id or station is None:
            continue
        if not act.store.units_out(owner.incident_id, "pursuit"):
            continue  # that incident has nothing but this unit left on the street
        distance = act.store.hop_distance(zone_id, station["zone_id"])
        candidates.append((99 if distance is None else distance, unit["unit_id"], unit, owner))
    if not candidates:
        return False
    _, _, unit, owner = min(candidates, key=lambda c: (c[0], c[1]))
    await stand_down(
        act, owner, [unit], scope="preempted", reading_id=trusted, trace_id=trace_id,
        cause=f"Preempted: a named suspect in {asking.incident_id} has no unit and the stations are empty, "
              f"so one perimeter unit of {owner.incident_id} is sent there instead",
    )
    return not any(u["unit_id"] == unit["unit_id"] for u in act.store.units_out())


async def preempt_lower(act: Actuation, asking: Incident, params: dict[str, Any], manifest: Manifest, evidence_reading_ids: list[str], trace_id: str | None) -> bool:
    """No station has a unit of the kind `asking` needs: recall one from an open incident of lower severity, of any department. True if one was freed.

    The lowest severity gives its unit up first, then the one whose station is nearest. The recall goes through the gate like any other
    (rule `preempted`), on a trusted reading of the asking incident. When nobody has a unit to give, a person is asked, once.
    """
    sent = (params.get("mode") or "respond", params.get("zone_id"), params.get("target_id"))
    if any((u.get("mode"), u.get("zone_id"), u.get("target_id")) == sent for u in act.store.units_out(asking.incident_id)):
        return False  # this very call went out already (every new reading reruns the reflex): its unit is why the station is empty
    severity, kind = act.preempt_severity or {}, _station_kind(params, manifest)
    rank = lambda i: severity.get(i.type, 1.0)  # noqa: E731
    rule = next((r for r in act.rules if r.scope == "preempted"), None)
    trusted = next((r for r in evidence_reading_ids if (v := act.store.verdict_of(r)) is not None and v.status == VerdictStatus.TRUSTED), None)
    stations = {f["actuator_id"]: f for f in act.store.facilities(kind) if not f["quarantined"]}
    candidates = []
    for unit in act.store.units_out():
        owner, station = act.store.incident(unit.get("incident_id") or ""), stations.get(unit.get("actuator_id"))
        if owner is None or owner.status != "open" or station is None or rank(owner) >= rank(asking):
            continue
        distance = act.store.hop_distance(params.get("zone_id", asking.zone_id), station["zone_id"])
        candidates.append((rank(owner), 99 if distance is None else distance, unit["unit_id"], unit, owner))
    if candidates and rule is not None and trusted is not None and "recall_unit" in act.gate.capabilities:
        *_, unit, owner = min(candidates, key=lambda c: c[:3])
        await stand_down(
            act, owner, [unit], scope="preempted", reading_id=trusted, trace_id=trace_id,
            cause=f"Preempted: {asking.type} {asking.incident_id} ranks above {owner.type} {owner.incident_id} and no {kind.replace('_', ' ')} has a unit free",
        )
        if not any(u["unit_id"] == unit["unit_id"] for u in act.store.units_out()):
            return True
    if (key := f"{asking.incident_id}|{kind}") not in act.asked_person:
        act.asked_person.add(key)
        act.timeline.emit("brain.human.needed", asking.incident_id, {
            "why": "no_unit", "type": asking.type, "zone_id": asking.zone_id,
            "detail": f"no {kind.replace('_', ' ')} has a unit free and no lower-severity incident has one to give"}, trace_id)
    return False
