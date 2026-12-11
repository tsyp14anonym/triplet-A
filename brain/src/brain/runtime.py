"""BrainService: the loop that turns a stream of readings into decisions.

    reading -> perception -> Guardian verdict -> City Graph -> triage -> reflex graph
                                                                             |
                                                           department team (background)

Given a state file, the service saves what it knows after every reading and picks it up
again on the next start (see `brain.persistence`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from brain import clock, config
from brain.approval import ApprovalStore
from brain.breaker import GuardianBreaker
from brain.citygraph import MemoryGraphStore
from brain.config import ModelsConfig, PartnersConfig, Policy, fingerprint, secret
from brain.contracts import (
    AirQuality,
    CaseStatus,
    CctvAnomaly,
    CitizenActivity,
    EmergencyCall,
    Gunshot,
    Incident,
    PowerLoad,
    ReadingRef,
    SensorReading,
    TrafficCamera,
    TrustVerdict,
    UnitStatus,
    VerdictStatus,
    WaterLevel,
    utcnow,
)
from brain.contracts.keyring import KeyRing
from brain.contracts.models import SAFE_ID
from brain.departments import at_flood_line, discover_manifests, load_learned_rules, load_rules
from brain.departments.builder import Deliberations, TeamDeps, _cassette, build_department, make_crews
from brain.departments.police import assess
from brain.departments.team import LLMCrew
from brain.gate import ActuationGate
from brain.graph import Deps, build_incident_graph
from brain.graph.actuation import Actuation, Lane, execute_approvals, gate_proposals, recover_outbox, stand_down
from brain.green import AirWarning, GreenWatch
from brain.journal import JournalWriter, reading_record
from brain.knowledge import (
    KnowledgeBase,
    capabilities_as_knowledge,
    load_playbook,
    playbook_exists,
    rules_as_knowledge,
)
from brain.knowledge.corpus import reference_items
from brain.knowledge.embedding import make_embedder
from brain.knowledge.graph import check_links
from brain.knowledge.memory import MemoryKnowledgeBase
from brain.llm_health import LLMHealth
from brain.mind.bids import bid
from brain.mind.bus import Bus, IncidentClosed, IncidentTouched, Percept
from brain.mind.effects import ActionEffects
from brain.mind.episodes import EpisodeRecorder, EpisodeStore
from brain.mind.forward import ForwardModels
from brain.mind.neighbours import NeighbourModels
from brain.mind.surface import apply_overlay, load_overlay
from brain.mind.workspace import Workspace
from brain.observability import Histogram
from brain.perception import ContractError, Perception
from brain.persistence import Fenced, StateFile
from brain.ports import GuardianPort, GuardianUnavailable, TwinError, TwinPort, twin_keeps_fleet
from brain.timeline import Timeline
from brain.triage import Triage


def _summary(value: Any) -> str:
    """A few words on what a reading says, for the timeline. Built from typed fields only."""
    if isinstance(value, CitizenActivity):
        return f"{value.activity}, {value.speed_kmh:.0f} km/h"
    if isinstance(value, CctvAnomaly):
        return f"{value.anomaly_type} ({value.confidence:.2f})"
    if isinstance(value, Gunshot):
        return f"gunshot {'detected' if value.detected else 'not detected'} ({value.confidence:.2f})"
    if isinstance(value, EmergencyCall):
        return f"{value.category} call"
    if isinstance(value, UnitStatus):
        return f"{value.unit_id} {value.state.replace('_', ' ')}"
    if isinstance(value, TrafficCamera):
        return f"congestion {value.congestion_score:.2f}, {value.avg_speed_kmh:.0f} km/h" + (", smoke" if value.smoke_detected else "")
    if isinstance(value, WaterLevel):
        return f"level {value.level_m:.2f} m"
    if isinstance(value, PowerLoad):
        return f"load {value.load_kw:.0f} of {value.capacity_kw:.0f} kW"
    if isinstance(value, AirQuality):
        return f"AQI {value.aqi}"
    return ""


class BrainService:
    def __init__(
        self,
        partners: PartnersConfig,
        policy: Policy,
        twin: TwinPort,
        guardian: GuardianPort,
        timeline: Timeline,
        models: ModelsConfig | None = None,
        *,
        store: MemoryGraphStore | None = None,
        kb: KnowledgeBase | None = None,
        llm_crew: LLMCrew | None = None,
        llm_health: LLMHealth | None = None,
        state: StateFile | None = None,
        journal: JournalWriter | None = None,
    ) -> None:
        self.journal = journal
        self.partners = partners
        # What the Academy tuned, if anything: an overlay over the policy, limited to the tunable surface.
        self.tuned, self.tuned_problem = load_overlay(partners.brain.tuned_dir)
        policy = apply_overlay(policy, self.tuned)
        if spread := partners.twin.min_spread:
            policy = policy.model_copy(update={"forward": policy.forward.model_copy(update={"min_spread": {**policy.forward.min_spread, **spread}})})
        if not partners.twin.history_check:
            policy = policy.model_copy(update={"forward": policy.forward.model_copy(update={"enabled": False})})
        self.policy = policy
        self.twin = twin
        settings = partners.guardian
        # Behind a circuit breaker (brain/breaker.py): a Guardian that hangs costs one deadline, not one per reading. The gate asks it too.
        self.guardian = GuardianBreaker(guardian, settings.breaker_failures, settings.breaker_cool_down_s, timeline.emit) if settings.breaker_failures > 0 else guardian
        self.timeline = timeline
        # With `approval.mode: human` a held high-impact call waits here for a person (see brain.approval); otherwise the gate just holds it.
        self.approvals = None
        self.answering = asyncio.Lock()  # held while a person's yes is being carried out, so a run does not end under it
        if partners.approval.mode == "human":
            self.approvals = ApprovalStore(partners.approval.path, secret(partners.approval.secret_env) or "", partners.approval.ttl_s)
            self.approvals.emit = timeline.emit
        self.models = models or ModelsConfig()
        self.store = store or MemoryGraphStore()
        self.kb = kb
        self._twin_down = False
        self.keyring = KeyRing.from_config(partners.security.keys) if partners.security.keys else None
        self.perception = Perception(
            partners.brain.accepted_contract_versions,
            secret(partners.twin.hmac_secret_env),
            partners.twin.require_signature,
            partners.twin.profiles,
            partners.twin.type_aliases,
            self.keyring,
            partners.twin.max_age_s,
            partners.twin.dialect,
            partners.twin.max_age_by_type,
        )
        packs_dir = partners.brain.packs_dir
        self._packs_dir = (Path(packs_dir) if Path(packs_dir).is_absolute() else config.home() / packs_dir) if packs_dir else None
        self.packs, self._pack_problems = discover_manifests(self._packs_dir)
        if line := partners.twin.flood_line_m:
            policy, self.packs = at_flood_line(policy, self.packs, line)
            self.policy = policy
        self.triage = Triage(policy, self.store, self.packs)
        self.bus = Bus()
        self._ended: set[str] = set()  # closed incidents whose reflex thread `handle` deletes once the reading is done with them
        self.bus.subscribe(IncidentClosed, lambda closed: self._ended.add(closed.incident_id))
        self.workspace: Workspace | None = None
        self.forward: ForwardModels | None = None
        self._trackers: dict[str, Any] = {}  # one level tracker per water sensor (`math.kalman: on`)
        self._last_estimate: dict[str, float] = {}
        self.forecasts: dict[str, dict[str, Any]] = {}  # the latest crossing forecast per water sensor, for the teams' briefs and the early alert
        self._warned: set[str] = set()  # sensors already warned about; the level falling back, or moving away from the line, rearms them
        self._prewarns: dict[str, int] = {}  # warnings sent so far, per sensor: the gate takes the same watch name twice for a repeat
        self.green = GreenWatch(policy.green) if policy.green.watch == "on" else None  # the periodic air and CO2 check; its state is not saved
        self.neighbours: NeighbourModels | None = None
        if policy.forward.enabled:
            self.forward = ForwardModels(policy.forward)
            if policy.forward.coupled:
                self.neighbours = NeighbourModels(policy.forward, self.forward)
            self.bus.subscribe(Percept, self._on_percept)
            if policy.forward.effects:
                timeline.sinks.append(ActionEffects(policy.forward.effects, self.store, self.forward))
        if policy.workspace.enabled:
            # A pack rates its own incident types; the policy's table covers whatever no pack rates.
            severity = {**policy.workspace.severity, **{k: v for pack in self.packs.values() for k, v in pack.severity.items()}}
            workspace_policy = policy.workspace.model_copy(update={"severity": severity})
            self.workspace = Workspace(workspace_policy, self.store, self.triage.incidents, timeline, self._surprise_of, self._bids if policy.workspace.bids else None, self._urgency_of,
                                       self._compound_of if policy.tactics.compound_incidents else None)
            self.bus.subscribe(IncidentClosed, self.workspace.on_closed)
            self.bus.subscribe(IncidentTouched, self.workspace.on_touched)
        self.recorder: EpisodeRecorder | None = None
        if partners.brain.episodes_dir:
            folder = Path(partners.brain.episodes_dir)
            self.recorder = EpisodeRecorder(self.store, EpisodeStore(folder if folder.is_absolute() else config.home() / folder))
            timeline.sinks.append(self.recorder)
        self.deliberations: Deliberations | None = None
        self.desks: Deliberations | None = None  # the agent desks of the other departments (`team.departments: on`)
        self._actuation: Actuation | None = None
        self._llm_crew = llm_crew
        # Shared by every model crew of this Brain; a server passes one that outlives a scenario, so a person's choice of the scripted team stays.
        self.llm_health = llm_health if llm_health is not None else LLMHealth(emit=timeline.emit)
        self._state = state
        self._pruned_at = time.monotonic()  # when the memory graph last forgot old readings
        self._reset_at = -1e9  # when a Twin reset was last asked for (monotonic)
        self._saved_at = float("-inf")  # monotonic time of the last save
        self._unsaved = False  # routine readings handled since then (`handle`)
        self._handling = False
        self._in_reading = False  # from taking a reading off the stream until it is saved
        self._stopping = False
        self._topology_hash = ""
        self._guardian_up = True
        self.started = False  # set when start() is done, the saved state restored: readiness waits for it
        self.poisoned = 0  # readings set aside because handling them raised (`_handle_supervised`)
        self.handling = Histogram()  # seconds per reading handled, for /metrics
        self._last_trusted: float | None = None  # monotonic time of the last trusted verdict, for readiness
        self._capabilities: set[str] = set()
        self._reported_capabilities: set[str] | None = None
        self._capabilities_checked = datetime.min.replace(tzinfo=UTC)
        self._graph: Any = None

    async def start(self) -> None:
        topology = await self.twin.get_topology()
        self.store.load_topology(topology)
        self._topology_hash = fingerprint(topology)
        capabilities = await self.twin.list_capabilities()
        self._capabilities = self._reported_capabilities = set(capabilities)
        if self.recorder is not None:
            self.recorder.set_topology(topology)

        # Police has the agent team; the other packs are reflex-only (flood, jam, fire...).
        manifests = self.packs
        manifest = manifests["POLICE"]
        rules = [rule for m in manifests.values() if m.reflex_rules for rule in load_rules(m.reflex_rules, m.code, self._packs_dir)]
        if self.policy.tactics.flood_units == "on":   # a flood also sends the fire unit and the police (config/policy.yaml, tactics)
            rules += load_rules("disaster_units.yaml", "DISASTER", self._packs_dir)
        learned = self.policy.learning.use_learned and self.partners.brain.learned_dir
        if learned:
            folder = Path(learned)
            rules += load_learned_rules(folder if folder.is_absolute() else config.home() / folder, "POLICE")
        ids = [rule.id for rule in rules]
        if len(ids) != len(set(ids)):  # a rule id is the citation in every explanation: two rules sharing one make the "why" ambiguous
            raise ValueError(f"duplicate rule ids: {sorted({i for i in ids if ids.count(i) > 1})}")
        casebook = self._casebook()
        config_hash = fingerprint(self.policy, [m.model_dump(mode="json") for m in manifests.values()], [rule.model_dump(mode="json") for rule in rules])
        gate = ActuationGate(
            self.store, self.twin, self.guardian, self.policy.gate, manifests,
            set(capabilities), secret(self.partners.brain.signing_secret_env), approvals=self.approvals, keyring=self.keyring,
        )
        gate.epoch = self._state.epoch if self._state is not None else None
        gate.on_refreshed = lambda reading_id, verdict: self.timeline.emit("brain.verdict.received", reading_id, {
            "verdict_id": verdict.verdict_id, "status": verdict.status.value, "confidence": verdict.confidence, "reasons": verdict.reasons,
            "refreshed": True,  # asked again by the gate because the verdict in force had run out; a call may cite it
            **({"expires_at": verdict.expires_at.isoformat()} if verdict.expires_at else {}),
        })
        fleet_on_twin = twin_keeps_fleet(self.twin)
        actuation = self._actuation = Actuation(self.store, gate, self.timeline, manifest, config_hash, rules=rules,
                                                manifests=manifests, fleet_on_twin=fleet_on_twin, outbox=self._state,
                                                outbox_ttl_s=self.partners.brain.outbox_ttl_s)
        if self.partners.brain.actuation_lane and not clock.current().deterministic:  # a repeatable run acts inline, in order
            actuation.lane = Lane(self.timeline.emit, after=self._team_finished)
        # A corridor is signals held green along a route: without a signal controller on the Twin there is nothing to plan.
        if self.policy.orchestration.planner == "on" and "set_signal_phase" in capabilities:
            from brain.plan.corridor import CorridorPlanner

            settings = self.policy.orchestration
            # Only a run that keeps a state file gets a file: scenario runs would otherwise share one and meet each other's threads.
            db = settings.checkpoint_db or (self._state.plan_db if self._state is not None else ":memory:")
            actuation.on_dispatch = CorridorPlanner(actuation, set(capabilities), settings.corridor_units, db, settings.max_checkpoints,
                                                    self.policy.tactics.avoid_hazard_zones).on_dispatch
        if self.policy.tactics.preempt_any:
            actuation.preempt_severity = {**self.policy.workspace.severity, **{t: v for m in manifests.values() for t, v in m.severity.items()}}
        if self.policy.optimiser.shed == "on":
            from brain.engines.shed import FeederShedder

            actuation.shedder = FeederShedder(self.policy.optimiser.shed_target_ratio, self.policy.optimiser.time_limit_ms)
        if self.policy.optimiser.dispatch == "on" and not fleet_on_twin:  # a Twin that keeps the fleet picks its own unit; a chosen station would be thrown away
            from brain.engines.dispatch import OptimalChooser

            severity = {**self.policy.workspace.severity, **{t: v for m in manifests.values() for t, v in m.severity.items()}}
            actuation.chooser = OptimalChooser(severity, self.policy.optimiser.time_limit_ms, self.policy.optimiser.unmet_penalty,
                                               self.policy.tactics.avoid_hazard_zones, self.policy.tactics.severity_by_sources)

        embedder_note = ""
        if self.kb is None:
            embedder, embedder_note = make_embedder(self.models.embeddings.provider, self.models.embeddings.model)
            self.kb = MemoryKnowledgeBase(embedder, self.models.knowledge)
        knowledge = [
            *(item for m in manifests.values() if playbook_exists(m.code) for item in load_playbook(m.code)),
            *(item for m in manifests.values() for item in rules_as_knowledge(m.code, [r for r in rules if r.department == m.code])),
            *capabilities_as_knowledge(capabilities),
            *reference_items(self.partners.brain.reference_docs, config.home()),
        ]
        knowledge, link_problems = check_links(knowledge)  # an item with a bad link stays; only the link goes
        if link_problems:
            self._pack_problems.append(("playbooks", "a knowledge link was dropped, the item stays: " + "; ".join(link_problems)))
        if getattr(self.kb, "emit", False) is None:  # a resilient knowledge base says when it falls back and when it is back
            self.kb.emit = self.timeline.emit
        await self.kb.sync(knowledge)
        if (record := getattr(self.store, "record_knowledge", None)) is not None:  # a Neo4j graph holds the items decisions cite, whichever store holds their vectors
            record(knowledge)

        team = self.models.team
        crew = "off"
        if team.enabled:
            scripted, llm = make_crews(manifest, self.policy, self.models)
            llm = self._llm_crew or llm
            if llm is not None:
                llm.health = self.llm_health
            crew = "llm" if llm is not None else "scripted"
            deps = TeamDeps(
                actuation=actuation, policy=self.policy, kb=self.kb, incidents=self.triage.incidents,
                capabilities=set(capabilities), scripted=scripted, llm=llm, max_revisions=team.max_revisions,
                stories=self._stories if self.partners.brain.episodes_dir else None, embedder=self.kb.embedder,
                relative_times=team.relative_times, forecasts=lambda: self.forecasts, casebook=casebook,
            )
            self.deliberations = Deliberations(
                build_department(manifest, deps), deps, self.timeline, team.budget_s, self._team_started_pursuit,
                self._team_finished, health=self.llm_health,
            )
            if team.departments == "on":  # the other departments' desks: an analyst and a chief each, advising neighbouring zones
                from brain.departments.desk import DeskGraph, make_desk_crews

                crews = make_desk_crews(manifests, self.models.roles, {k: self.models.options_for(k) for k in self.models.roles}, team.structured_output,
                                        team.llm and team.cassette != "replay", _cassette(self.models))
                for desk_crew in crews.llm.values():
                    desk_crew.health = self.llm_health
                desk_deps = TeamDeps(
                    actuation=actuation, policy=self.policy, kb=self.kb, incidents=self.triage.incidents, capabilities=set(capabilities),
                    scripted=scripted, llm=None, embedder=self.kb.embedder, relative_times=team.relative_times, forecasts=lambda: self.forecasts,
                    casebook=casebook)
                self.desks = Deliberations(DeskGraph(desk_deps, crews, manifests), desk_deps, self.timeline, team.budget_s, None, self._team_finished,
                                           crew="llm" if crews.llm else "scripted", health=self.llm_health)

        self._graph = build_incident_graph(Deps(
            actuation=actuation, policy=self.policy, rules=rules, incidents=self.triage.incidents,
            request_deliberation=self._deliberation_request(),
            doubted=self.forward.is_doubted if self.forward else None, casebook=casebook,
        ))
        self.timeline.emit("brain.started", None, {
            "capabilities": sorted(capabilities),
            "topology": self.store.topology(),
            "departments": list(manifests),
            "team": {"crew": crew, "budget_s": team.budget_s},
            "workspace": {"enabled": self.workspace is not None, "slots": self.policy.workspace.slots},
            "forward": {"enabled": self.forward is not None},
            "knowledge": {"items": len(knowledge), "backend": type(self.kb).__name__, "note": embedder_note},
            "graph_backend": type(self.store).__name__,
            "guardian_mode": self.partners.guardian.mode,
            "verify_twin_signatures": self.perception.twin_secret is not None,
            "config_hash": config_hash,
            "tuned": self.tuned, "tuned_problem": self.tuned_problem,
            "state_file": str(self._state.path) if self._state else None,
            **({"epoch": self._state.epoch} if self._state is not None and self._state.epoch is not None else {}),
        })
        for file_name, reason in self._pack_problems:
            self.timeline.emit("brain.pack.rejected", file_name, {"file": file_name, "reason": reason})
        if self._state is not None:
            await self._restore()
            self.store.journal = self._state.record
            # calls approved before a crash and never answered; or a new session: saved at once, so a restart re-injects pushes not yet handled
            if await recover_outbox(actuation, fleet_on_twin) or self._state.meta() is None:
                await self._save()
        self.started = True

    @property
    def guardian_up(self) -> bool:
        return self._guardian_up

    def seconds_since_trusted(self) -> float | None:
        """How long ago the Guardian last vouched for a reading; None if it never has in this process."""
        return None if self._last_trusted is None else time.monotonic() - self._last_trusted

    def _stories(self) -> list:
        """The episodes kept so far, for the Analyst's `episodes.similar` tool."""
        folder = Path(self.partners.brain.episodes_dir)
        return EpisodeStore(folder if folder.is_absolute() else config.home() / folder).all()[0]

    def _bids(self, incident: Incident) -> list:
        return [bid(pack, incident, self._capabilities, self.store) for pack in self.packs.values()]

    def _desk_may_review(self, incident: Incident) -> bool:
        """The same recruit gate as the Police team's: attention must have lit the incident (when the workspace is on), and some
        department must be able to act on it. A desk only advises, so one asked about what nobody can do, or about an incident
        built on untrusted evidence, spends a model call (or the scripted crew's time) for nothing."""
        if self.workspace is not None and not self.workspace.is_lit(incident.incident_id):
            self.workspace.counts["desk_suppressed"] += 1
            return False
        if not any(b.score > 0 for b in self._bids(incident)):
            if self.workspace is not None:
                self.workspace.counts["desk_suppressed"] += 1
            return False
        return True

    def _surprise_of(self, incident: Incident) -> float:
        """0 to 1: how far the newest evidence sat from what the forward models predicted."""
        if self.forward is None:
            return 0.0
        return min(self.forward.strongest_z(incident.evidence) / (2 * self.policy.forward.z_threshold), 1.0)

    def _urgency_of(self, incident: Incident) -> float:
        """0 to 1: for a flood, how fast the water is still rising, from the level forecast (full at `urgency_full_rate_m_per_min`)."""
        full = self.policy.workspace.urgency_full_rate_m_per_min
        if incident.type != "flood" or full <= 0:
            return 0.0
        rates = [f["rate_m_per_min"] for f in self.forecasts.values() if f["zone_id"] == incident.zone_id]
        return min(max(max(rates, default=0.0), 0.0) / full, 1.0)

    def _compound_of(self, incident: Incident) -> float:
        """1 for an open flood or fire with an overload or jam within a hop (links in dependencies.yaml), else 0."""
        from brain.engines.hazard import compound_signal, load_compound

        return compound_signal(incident, self.triage.incidents.values(), self.store, load_compound())

    def retract(self, reading_id: str, reason: str) -> dict[str, Any] | None:
        """The Guardian (or an operator) takes back its verdict on a reading. Returns None if the Brain never saw it.

        Every later action that cites the reading is refused at the gate (`trust_ref`); actions already sent are not
        recalled. Any forward-model baseline that learned from the reading is rebuilt without it. The retraction is kept
        in the learned folder so that sleep revokes what the reading taught.
        """
        revised = self.store.retract_verdict(reading_id, reason)
        if revised is None:
            return None
        incidents = sorted(i.incident_id for i in self.triage.incidents.values() if reading_id in i.evidence)
        rebuilt = self.forward.forget(reading_id) if self.forward is not None else []
        withdrawn = self.store.reading(reading_id)
        if withdrawn is not None and withdrawn.sensor_id in self._trackers:
            self._trackers[withdrawn.sensor_id].retract(withdrawn.timestamp.timestamp())
        episodes, rules = self._taught_by(reading_id)
        self.timeline.emit("brain.evidence.retracted", reading_id, {
            "reading_id": reading_id, "reason": reason, "verdict_id": revised.verdict_id, "incidents": incidents,
            "baselines_rebuilt": [f"{sensor}.{field}" for sensor, field in rebuilt],
            # The rest of what rests on the reading: stored episodes that contain it, and learned rules those taught.
            # Sleep revokes the rules; this says so before it does.
            "episodes": episodes, "rules": rules,
        })
        if self.partners.brain.learned_dir:
            folder = Path(self.partners.brain.learned_dir)
            folder = folder if folder.is_absolute() else config.home() / folder
            folder.mkdir(parents=True, exist_ok=True)
            with (folder / "retractions.jsonl").open("a", encoding="utf-8") as file:
                file.write(json.dumps({"reading_id": reading_id, "reason": reason, "at": utcnow().isoformat()}) + "\n")
        return {"reading_id": reading_id, "incidents": incidents}

    def _taught_by(self, reading_id: str) -> tuple[list[str], list[str]]:
        """(stored episodes containing this reading, learned rules those episodes taught)."""
        brain = self.partners.brain
        if not brain.episodes_dir:
            return [], []
        folder = Path(brain.episodes_dir)
        episodes, _ = EpisodeStore(folder if folder.is_absolute() else config.home() / folder).all()
        hit = sorted(e.episode_id for e in episodes if any(r.reading_id == reading_id for r in e.readings))
        rules: list[str] = []
        if hit and brain.learned_dir:
            learned = Path(brain.learned_dir)
            path = (learned if learned.is_absolute() else config.home() / learned) / "rules.yaml"
            if path.is_file():
                import yaml

                rules = sorted(r["id"] for r in (yaml.safe_load(path.read_text()) or {}).get("rules", [])
                               if set((r.get("learned") or {}).get("sources", [])) & set(hit))
        return hit, rules

    def _estimate(self, percept: Percept, trusted: bool) -> None:
        """With `math.kalman: on`, track each water level and say, when the estimate moves by a tenth, when it will cross the line."""
        settings = self.policy.math
        if settings.kalman != "on" or percept.reading.type != "water_level":
            return
        from brain.engines.kalman import LevelTracker

        sensor = percept.reading.sensor_id
        tracker = self._trackers.setdefault(sensor, LevelTracker(measurement_var=settings.kalman_measurement_var))
        tracker.update(percept.reading.timestamp.timestamp(), float(percept.value.level_m), trusted)
        arrival = tracker.time_to(settings.kalman_threshold_m)
        if not trusted:
            return
        level, rate, _ = tracker.state()
        coming = 0 < arrival.mean_s <= settings.kalman_horizon_s
        # kept after the line is crossed too (without a time): the Disaster desk reads the trend of a flood that has begun
        self.forecasts[sensor] = {"sensor_id": sensor, "zone_id": percept.reading.zone_id, "level_m": round(level, 3), "rate_m_per_min": round(rate * 60, 3),
                                  "threshold_m": settings.kalman_threshold_m, "seconds_to_threshold": round(arrival.mean_s) if coming else None,
                                  "interval_s": round(arrival.sd_s) if coming else None, "within_10_min": round(arrival.p_within(600.0), 2) if coming else 0.0}
        if not coming:
            self._warned.discard(sensor)
            return
        previous = self._last_estimate.get(sensor)
        if previous is not None and abs(arrival.mean_s - previous) < 0.1 * previous:
            return
        self._last_estimate[sensor] = arrival.mean_s
        known = self.forecasts[sensor]
        self.timeline.emit("brain.math.estimated", sensor, {k: known[k] for k in ("sensor_id", "level_m", "rate_m_per_min", "threshold_m", "seconds_to_threshold", "interval_s", "within_10_min")},
                           percept.trace_id)

    async def _green(self, reading: SensorReading, value: Any, verdict: TrustVerdict, trace_id: str) -> None:
        """The green watch on one reading. A side job: whatever goes wrong in it is said on the timeline, and the reflexes behind it still run."""
        if self.green is None:
            return
        try:
            await self._green_check(reading, value, verdict, trace_id)
        except Exception as error:  # noqa: BLE001 - a side job: say it on the timeline and let the reflexes behind it run
            self.timeline.emit("brain.green.failed", reading.reading_id, {"error": f"{type(error).__name__}: {error}"[:200]}, trace_id)

    async def _green_check(self, reading: SensorReading, value: Any, verdict: TrustVerdict, trace_id: str) -> None:
        """Feed the watch what the Guardian vouched for, and report when a check is due.

        Only a trusted reading counts, and only one can move the watch's clock: the check runs on this reading's own time (so a replay checks at the same
        moments), and a device whose clock is a day ahead must not silence the watch for a day."""
        if verdict.status != VerdictStatus.TRUSTED or value is None:
            return
        self.green.observe(reading.type, reading.sensor_id, reading.zone_id, reading.reading_id, reading.timestamp, value)
        reports = self.green.check(reading.timestamp)
        if not reports:
            return
        self.timeline.emit("brain.green.report", "city", {"sectors": [
            {"zone_id": r.zone_id, "aqi": r.aqi, "trend_aqi_per_min": r.trend_aqi_per_min, "seconds_to_smog": r.seconds_to_smog, "co2_index": r.co2_index, "watch": r.watch} for r in reports]}, trace_id)
        smog = {i.zone_id for i in self.triage.incidents.values() if i.type == "smog" and i.status == "open"}  # their own advisory speaks for them
        for warning in self.green.warnings(reports, smog):
            await self._air_alert(warning, reading, trace_id)

    async def _air_alert(self, warning: AirWarning, reading: SensorReading, trace_id: str) -> None:
        """The green watch's early alert to a sector whose air is poor for sensitive people or trending into smog, through the gate."""
        act = self._actuation
        manifest = act.manifests.get("UTILITIES") if act is not None else None
        if manifest is None or "broadcast_alert" not in manifest.actuators:
            return
        zone, desks, green = self._zone_name(warning.zone_id), self.policy.desks, self.policy.green
        if warning.kind == "rising":
            minutes = max(1, round((warning.seconds_to_smog or 0) / 60))
            message = desks.air_rising.format(zone=zone, when=f"{minutes} minute{'' if minutes == 1 else 's'}")
            why = f"the air in {zone} is at AQI {warning.aqi:g} and rising: about {warning.seconds_to_smog} s to the smog line ({green.smog_aqi:g})."
        else:
            message = desks.air_watch.format(zone=zone)
            why = f"the air in {zone} is at AQI {warning.aqi:g}, at or above the watch line ({green.watch_aqi:g})."
        watch = Incident(incident_id=f"watch-air-{warning.zone_id}-{warning.episode}", type="smog", zone_id=warning.zone_id, occurred_at=reading.timestamp,
                         evidence=[warning.evidence], departments=["UTILITIES"])
        await self._watch_alert(manifest, watch, message, why, lambda: self.timeline.emit("brain.green.warned", f"air-{warning.zone_id}-{warning.episode}", {
            "zone_id": warning.zone_id, "kind": warning.kind, "aqi": warning.aqi, "seconds_to_smog": warning.seconds_to_smog}, trace_id), "air alert sent", trace_id)

    async def _prewarn(self, reading: SensorReading, trace_id: str) -> None:
        """A flood forecast close enough to the line sends one low-impact alert before the line is crossed, through the gate like any alert.

        It belongs to no incident (none is open yet): the proposal names a watch on the sensor, and the real flood incident, if the line is crossed, gets its own alert."""
        known, settings = self.forecasts.get(reading.sensor_id), self.policy.math
        if known is None or known["seconds_to_threshold"] is None or settings.prewarn_s <= 0 or reading.sensor_id in self._warned or known["seconds_to_threshold"] > settings.prewarn_s:
            return
        if self.forward is not None and self.forward.is_doubted(reading.reading_id):
            return  # a level the forward models doubt, or a coupled sensor disputes, is no ground for a public alert: it waits like the reflex does
        if self.neighbours is not None:  # sensors the Twin says move together must forecast the crossing too, or the partner would dispute this one
            partners = {s for group in self.neighbours.groups if reading.sensor_id in group for s in group} - {reading.sensor_id}
            if any((self.forecasts.get(s) or {}).get("seconds_to_threshold") is None for s in partners):
                return
        if any(i.type == "flood" and i.zone_id == reading.zone_id and i.status == "open" for i in self.triage.incidents.values()):
            return  # the line is already crossed: the incident's own alert is the warning
        act = self._actuation
        manifest = act.manifests.get("DISASTER") if act is not None else None
        if manifest is None or "broadcast_alert" not in manifest.actuators:
            return
        self._warned.add(reading.sensor_id)
        self._prewarns[reading.sensor_id] = episode = self._prewarns.get(reading.sensor_id, 0) + 1
        tag = reading.sensor_id if episode == 1 else f"{reading.sensor_id}-{episode}"  # the first keeps the name it always had
        minutes = max(1, round(known["seconds_to_threshold"] / 60))
        watch = Incident(incident_id=f"watch-{tag}", type="flood", zone_id=reading.zone_id, occurred_at=reading.timestamp,
                         evidence=[reading.reading_id], departments=["DISASTER"])
        await self._watch_alert(
            manifest, watch, self.policy.desks.prewarning.format(zone=self._zone_name(reading.zone_id), when=f"{minutes} minute{'' if minutes == 1 else 's'}"),
            f"{reading.sensor_id} is at {known['level_m']} m and rising {known['rate_m_per_min']} m/min: about {known['seconds_to_threshold']} s to the {known['threshold_m']} m line.",
            lambda: self.timeline.emit("brain.forecast.warned", tag, {**{k: known[k] for k in ("sensor_id", "zone_id", "level_m", "rate_m_per_min", "threshold_m", "seconds_to_threshold")}, "minutes": minutes}, trace_id),
            "forecast alert sent", trace_id)

    def _zone_name(self, zone_id: str) -> str:
        return str(self.store.zones.nodes[zone_id].get("name", zone_id)) if zone_id in self.store.zones else zone_id

    async def _watch_alert(self, manifest: Any, watch: Incident, message: str, justification: str, announce: Callable[[], object], outcome: str, trace_id: str) -> None:
        """One low-impact alert to a zone before anything is an incident, through the gate like any alert: the flood pre-warning and the green watch's air alert.

        The decision links to `watch`, a stand-in incident; it is closed again at once, so nothing else treats it as an open incident."""
        from brain.graph.actuation import make_proposal

        act = self._actuation
        proposal = make_proposal(act, watch, watch.evidence, "broadcast_alert", {"message": message, "channel": self.policy.tactics.alert_channel, "zone_id": watch.zone_id},
                                 tier="reflex", justification=justification, manifest=manifest)
        if proposal is None:
            return
        announce()  # the caller's own timeline emit, so each event type stays in the source as a literal (scripts/gen_asyncapi.py reads them)
        self.store.add_incident(watch)
        try:
            approvals, _ = await gate_proposals(act, [proposal.model_dump(mode="json")], [], trace_id)
            if approvals:
                await execute_approvals(act, approvals, trace_id)
        finally:
            watch.status, watch.outcome = "closed", outcome
            self.store.close_incident(watch)

    def _on_percept(self, percept: Percept) -> None:
        """The forward models predict each environmental sensor from its history and report what does not fit."""
        if percept.value is None:
            return
        trusted = percept.verdict.status == VerdictStatus.TRUSTED
        self._estimate(percept, trusted)
        found = self.forward.observe(percept.reading, percept.value, trusted)
        if self.neighbours is not None:
            found = [*found, *self.neighbours.observe(percept.reading, percept.value, trusted)]
        for surprise in found:
            self.timeline.emit("brain.percept.surprise", percept.reading.reading_id, {
                "sensor_id": surprise.sensor_id, "field": surprise.field, "observed": surprise.observed,
                "expected": surprise.expected, "spread": surprise.spread, "z": surprise.z, "run": surprise.run,
                "doubted": surprise.doubted, "rebaselined": surprise.rebaselined, "verdict": percept.verdict.status.value,
                "threshold": surprise.threshold, "recovered": surprise.recovered, "explained": surprise.explained,
                "kind": surprise.kind, "neighbour": surprise.neighbour,
            }, percept.trace_id)

    def _casebook(self) -> Any:
        """What sleep kept of past desk decisions (the learned folder's cases.jsonl); None when the casebook or learned rules are off."""
        learned = self.partners.brain.learned_dir
        if not (self.policy.learning.casebook and self.policy.learning.use_learned and learned):
            return None
        from brain.mind.casebook import Casebook

        folder = Path(learned)
        return Casebook.load(folder if folder.is_absolute() else config.home() / folder)

    def _deliberation_request(self) -> Any:
        """The reflex graph asks the team through here: only an incident that holds a workspace slot gets a model."""
        if self.deliberations is None:
            return None
        request = self.deliberations.request
        if self.workspace is None:
            return request

        def gated(incident_id: str, *rest: Any) -> None:
            if self.workspace.is_lit(incident_id):
                request(incident_id, *rest)
            else:
                self.workspace.counts["suppressed"] += 1

        return gated

    # ------------------------------------------------------------------ state across restarts

    async def _restore(self) -> None:
        """Pick up the state saved by an earlier run of this Brain, if it is still the same session."""
        saved = self._state.load()
        if saved is None:
            return
        snapshot, journal = saved
        meta = snapshot["meta"]
        age_s = (utcnow() - datetime.fromisoformat(meta["saved_at"])).total_seconds()
        reason = None
        if meta.get("topology") != self._topology_hash:
            reason = "the Twin's city layout is not the one the state was saved for"
        elif age_s > self.partners.brain.state_max_age_s:
            reason = f"it was saved {age_s:.0f} s ago, more than state_max_age_s ({self.partners.brain.state_max_age_s:.0f} s)"
        elif meta.get("position") and hasattr(self.twin, "resume") and not await self.twin.resume(meta["position"]):
            reason = "the Twin has started a new stream since"
        if reason is not None:
            self._state.clear()
            self.timeline.emit("brain.state.discarded", None, {"reason": reason, "saved_at": meta["saved_at"]})
            return

        for kind, payload in journal:
            self.store.replay(kind, payload)
        self.store.restore(snapshot.get("store", {}))
        self.triage.restore(snapshot.get("triage", {}))
        self.perception.restore(snapshot.get("perception", {}))
        act = self._actuation
        act.gate.restore(snapshot.get("gate", {}))
        act.decisions = int(snapshot.get("actuation", {}).get("decisions", 0))
        act.plans = {(p["incident_id"], p["entity_id"]): p["plan"] for p in snapshot.get("actuation", {}).get("plans", [])}
        for incident_id, values in snapshot.get("reflex", {}).items():
            await self._graph.aupdate_state({"configurable": {"thread_id": incident_id}}, values, as_node="actuate")
        if self.deliberations is not None:
            self.deliberations.restore(snapshot.get("deliberations", {}))
        forward = snapshot.get("forward", {})
        if self.forward is not None:
            self.forward.restore(forward.get("models", {}))
        if self.neighbours is not None:
            self.neighbours.restore(forward.get("neighbours", {}))
        if forward.get("trackers"):
            from brain.engines.kalman import LevelTracker

            for sensor, values in forward["trackers"].items():
                tracker = self._trackers[sensor] = LevelTracker()
                tracker.__dict__.update({**values, "_kept": [tuple(kept) for kept in values["_kept"]]})
        self.forecasts.update(forward.get("forecasts", {}))
        self._warned.update(forward.get("warned", []))
        self._last_estimate.update(forward.get("last_estimate", {}))

        incidents = list(self.triage.incidents.values())
        self.timeline.emit("brain.state.restored", None, {
            "saved_at": meta["saved_at"], "age_s": round(age_s, 1),
            "incidents_open": [i.incident_id for i in incidents if i.status == "open"],
            "incidents_closed": len([i for i in incidents if i.status == "closed"]),
            "readings": sum(1 for kind, _ in journal if kind == "reading"),
            "decisions": act.decisions,
            "units_out": [unit["unit_id"] for unit in self.store.units_out()],
        })
        # A plan the team was still working on when the Brain stopped was lost with it: ask again.
        if self.deliberations is not None:
            for incident in incidents:
                pursued = snapshot.get("reflex", {}).get(incident.incident_id, {}).get("pursued", {})
                for entity_id in pursued if incident.status == "open" else []:
                    if not self.deliberations.finished(incident.incident_id, entity_id, "plan"):
                        assessment = assess(incident, entity_id, self.store, self.policy.scoring)
                        self.deliberations.request(incident.incident_id, entity_id, "plan", assessment.model_dump(mode="json"), None)

    async def _save(self) -> None:
        """Commit everything this Brain knows. Called once a reading has been handled in full."""
        if self._state is None:
            return
        act = self._actuation
        reflex = {}
        for incident in self.triage.incidents.values():
            if incident.status == "open":
                values = (await self._graph.aget_state({"configurable": {"thread_id": incident.incident_id}})).values
                reflex[incident.incident_id] = {key: values[key] for key in ("levels", "scores", "pursued", "blocked", "actions") if key in values}
        keep = self.partners.brain.journal_keep_rows
        if keep and self._state.rows > 2 * keep:
            kept = self.triage.kept()  # the incidents the snapshot keeps: their facts stay in the journal
            self._state.compact(keep, {r for i in kept for r in i.evidence}, {i.incident_id for i in kept})
        self._state.save({
            "meta": {"saved_at": utcnow().isoformat(), "topology": self._topology_hash,
                     "position": self.twin.position() if hasattr(self.twin, "position") else None, **self._state.note},
            "store": self.store.snapshot(),
            "triage": self.triage.snapshot(),
            "perception": self.perception.snapshot(),
            "gate": act.gate.snapshot(),
            "actuation": {"decisions": act.decisions, "plans": [
                {"incident_id": incident_id, "entity_id": entity_id, "plan": plan} for (incident_id, entity_id), plan in act.plans.items()
            ]},
            "reflex": reflex,
            "deliberations": self.deliberations.snapshot() if self.deliberations else {},
            "forward": {  # a tracker keeps its last KEPT trusted levels (engines/kalman.py), so this stays bounded
                "models": self.forward.snapshot() if self.forward else {}, "neighbours": self.neighbours.snapshot() if self.neighbours else {},
                "trackers": {sensor: vars(tracker) for sensor, tracker in self._trackers.items()}, "forecasts": self.forecasts,
                "warned": sorted(self._warned), "last_estimate": self._last_estimate,
            },
        })
        self._saved_at, self._unsaved = time.monotonic(), False
        if hasattr(self.twin, "committed"):  # the position just saved is safe: the adapter may let go of what it kept until then
            self.twin.committed()

    async def _team_finished(self) -> None:
        """A team finished between readings: save now. During a reading, that reading's own save covers it."""
        if not self._handling:
            await self._save()

    async def run(self) -> None:
        """Consume the Twin's stream until it ends (only a mock's stream ever does).

        A Twin that cannot be reached is reported once and asked again every `twin.retry_s`; the adapter resumes after the last reading it
        handed over, so nothing is read twice, and what the Brain holds (incidents, units out, the gate's record) is untouched meanwhile.
        However it ends (a stop, the stream's end, a cancelled task), routine readings not yet saved are saved then.
        """
        try:
            await self._consume()
        finally:
            await self._flush()

    async def _consume(self) -> None:
        retry = self.partners.twin.retry_s
        while True:
            try:
                async for raw in self.twin.stream_readings():
                    self._in_reading = True
                    try:
                        await self._twin_answered()
                        await self._handle_supervised(raw)
                        await self._recheck_capabilities()
                    finally:
                        self._in_reading = False
                    if self._stopping:
                        return
                await self._twin_answered()
                return
            except TwinError as error:
                if retry <= 0:
                    raise
                if not self._twin_down:
                    self._twin_down = True
                    self.timeline.emit("brain.degraded", None, {
                        "component": "twin", "backend": self.partners.twin.adapter, "reason": f"{type(error).__name__}: {str(error)[:120]}",
                        "answering_from": "nothing new: no readings until the Twin answers; state is kept and nothing is sent twice"})
                await self._wait_for_twin(retry)

    def stop(self) -> bool:
        """Ask `run` to end once the reading in hand is handled and saved (a SIGTERM). True when no reading is in hand, so the reading
        task can be cancelled now; False: wait for `run` to return, since cancelling it would drop the reading's save.
        Approved calls the actuation lane has not sent yet are not sent: they stay `pending` in the outbox for the next start."""
        self._stopping = True
        if self._actuation is not None and self._actuation.lane is not None:
            self._actuation.lane.closed = True
        return not self._in_reading

    async def _wait_for_twin(self, retry_s: float) -> None:
        while True:
            await asyncio.sleep(retry_s)
            try:
                await self.twin.get_topology()  # the cheapest question a Twin can answer
            except TwinError:
                continue
            # It answered: say so now. A snapshot Twin (the city's read_all) sends nothing until a value changes, so waiting for the
            # next reading could leave the timeline saying the Twin is down for as long as the city is quiet.
            await self._twin_answered()
            return

    async def _twin_answered(self) -> None:
        if self._twin_down:
            self._twin_down = False
            self.timeline.emit("brain.recovered", None, {"component": "twin", "backend": self.partners.twin.adapter})

    async def _recheck_capabilities(self) -> None:
        """A Twin that adds or drops an actuator tool mid-run is reported. The gate keeps the list it read at start: a new tool is never used."""
        now = clock.current().now()
        if clock.current().deterministic or (now - self._capabilities_checked).total_seconds() < 60:
            return
        self._capabilities_checked = now
        try:
            current = set(await self.twin.list_capabilities())
        except Exception:  # a Twin that cannot say is not a change  # noqa: BLE001
            return
        if current != self._reported_capabilities:
            self.timeline.emit("brain.twin.capabilities.changed", None, {
                "added": sorted(current - self._capabilities), "removed": sorted(self._capabilities - current),
                "note": "the gate keeps using the list read at start"})
            self._reported_capabilities = current  # say it once per change

    async def run_until_quiet(self) -> None:
        """For scenario runs: keep going until the stream has ended and no team is still deliberating."""
        while True:
            await self.run()
            drained = [await d.drain() for d in (self.desks, self.deliberations, self._actuation.lane) if d is not None]
            if not any(drained):
                return

    async def _team_started_pursuit(self, incident_id: str, entity_id: str, zone_id: str) -> None:
        """Tell the reflex graph a pursuit is under way, so it tracks instead of re-deciding."""
        if (incident := self.triage.incidents.get(incident_id)) is None or incident.status != "open":
            return  # the incident closed while its team planned: its thread is gone and nothing tracks a pursuit for it
        await self._graph.aupdate_state({"configurable": {"thread_id": incident_id}}, {"pursued": {entity_id: zone_id}})

    async def _handle_supervised(self, raw: Any) -> None:
        """One reading that makes a rule, a solver or a store raise must not end the reading task, and the Brain with it: it is set aside
        as a poison reading, said once on the timeline, and the next reading is handled. Its state is not saved; the next reading's save
        covers what was done before it failed. A TwinError still goes up: that is the Twin gone, not the reading."""
        try:
            await self.handle(raw)
        except (TwinError, Fenced):  # Fenced: another Brain leads, so this one stops, not just this reading
            raise
        except Exception as error:  # noqa: BLE001 - any failure of one reading
            self.poisoned += 1
            sensor = raw.get("sensor_id") if isinstance(raw, dict) else None
            if not (isinstance(sensor, str) and re.fullmatch(SAFE_ID, sensor)):
                sensor = None  # an id that failed the pattern is never echoed
            self.timeline.emit("brain.reading.poison", sensor, {
                "error": f"{type(error).__name__}: {str(error)[:200]}", "sequence_no": raw.get("sequence_no") if isinstance(raw, dict) else None,
                "poisoned_so_far": self.poisoned, "then": "set aside; the next reading is handled"})

    async def handle(self, raw: Any) -> None:
        started = time.perf_counter()
        before = self._milestones() if self._state is not None else None
        self._handling = True
        try:
            await self._handle(raw)
        finally:
            self._handling = False
        while self._ended:  # nothing reads a closed incident's reflex thread again: the graph runs only for open ones
            await self._graph.checkpointer.adelete_thread(self._ended.pop())
        self._prune_old()
        coalesce = 0.0 if clock.current().deterministic else self.partners.brain.save_coalesce_s
        if before is not None and coalesce > 0 and self._milestones() == before and time.monotonic() - self._saved_at < coalesce:
            # RPO: a crash loses at most `coalesce` s of routine readings; the saved Twin position and sequence numbers are as old, so a
            # resumable Twin sends them again (perception accepts them) and the city's read_all simply reports the newer values.
            self._unsaved = True
        else:
            await self._save()
        self.handling.observe(time.perf_counter() - started)

    def _prune_old(self) -> None:
        """About once a minute, let the memory graph forget readings nothing refers to (`brain.reading_retention_s`)."""
        brain, now = self.partners.brain, time.monotonic()
        if self.store.latest_at is None or now - self._pruned_at < 60:
            return
        self._pruned_at = now
        if brain.reading_retention_s > 0:
            self.store.prune(self.store.latest_at - timedelta(seconds=brain.reading_retention_s))
        if brain.incident_retention_s > 0:
            self._forget_closed(self.store.latest_at - timedelta(seconds=brain.incident_retention_s))

    def _forget_closed(self, before: datetime) -> list[str]:
        """Closed incidents that closed before `before` and hold no unit leave every register that only grew."""
        act, gone = self._actuation, self.triage.evict(before)
        for incident_id in gone:
            self.store.forget_incident(incident_id)
        act.gate.forget(gone)
        if self.deliberations is not None:
            self.deliberations.forget(gone)
        if act.lane is not None:
            act.lane.forget(gone)
        return gone

    def _milestones(self) -> tuple:
        """What a reading must never leave unsaved: incidents opened or closed, units out, decisions and the gate's record, finished
        deliberations. A reading that changed none of these is routine."""
        act = self._actuation
        # counters, not snapshots: this runs twice per reading, and the registers it used to copy only grow
        return (len(self.triage.incidents), self.triage.milestone(), self.store.snapshot(), act.decisions, list(act.plans),
                act.gate.milestone(), self.deliberations.milestone() if self.deliberations else None)

    async def _flush(self) -> None:
        """Save what routine readings left unsaved (on stop)."""
        if self._unsaved:
            await self._save()

    async def _handle(self, raw: Any) -> None:
        try:
            perceived = self.perception.ingest(raw)
        except ContractError as error:
            if self.journal is not None and isinstance(raw, dict):
                self.journal.append("reading", **reading_record(raw, []), rejected=error.code)
            sensor = raw.get("sensor_id") if isinstance(raw, dict) else None
            if not (isinstance(sensor, str) and re.fullmatch(SAFE_ID, sensor)):
                sensor = None  # an id that failed the pattern is never echoed into the log or onto a screen
            self.timeline.emit("brain.reading.rejected", sensor, {"code": error.code, "message": error.message})
            return

        reading, value = perceived.reading, perceived.value
        if self.journal is not None:
            self.journal.append("reading", **reading_record(raw, perceived.dropped_fields))
        trace_id = f"{reading.sensor_id}:{reading.sequence_no}"
        clock.current().observe(reading.timestamp)  # a repeatable run is as old as the newest reading it has seen
        self.timeline.emit("brain.reading.received", reading.reading_id, {
            "type": reading.type, "zone_id": reading.zone_id, "sensor_id": reading.sensor_id,
            "summary": _summary(value),
            **({"entity_id": value.citizen_id} if isinstance(value, CitizenActivity) else {}),
            **({"dropped_fields": perceived.dropped_fields} if perceived.dropped_fields else {}),
        }, trace_id)
        if isinstance(value, CaseStatus):  # not sensor evidence: no verdict is asked for, and it touches nothing but its case's incidents
            await self._case_closed(value, trace_id)
            return

        verdict = await self._verdict(reading, raw, trace_id)
        if verdict.status == VerdictStatus.TRUSTED:
            self._last_trusted = time.monotonic()  # readiness: the Guardian is vouching for readings (inline or asked)
        self.timeline.emit("brain.verdict.received", reading.reading_id, {
            "verdict_id": verdict.verdict_id, "status": verdict.status.value, "confidence": verdict.confidence, "reasons": verdict.reasons,
            **({"expires_at": verdict.expires_at.isoformat()} if verdict.expires_at else {}),  # lets `brain invariants` check expiry (I1, I4)
        }, trace_id)
        self.store.add_reading(reading, verdict)
        if self.recorder is not None:
            self.recorder.note_reading(reading)

        if isinstance(value, CitizenActivity):
            self.store.add_sighting(reading, value)
        if isinstance(value, UnitStatus):
            await self._unit_status(value, verdict, reading, trace_id)

        await self.bus.publish(Percept(reading, value, verdict, trace_id))
        await self._prewarn(reading, trace_id)

        incident_ids, opened = self.triage.on_reading(reading, value)
        if opened is not None:
            self.timeline.emit("brain.incident.opened", opened.incident_id, {
                "type": opened.type, "zone_id": opened.zone_id, "evidence": opened.evidence,
                "evidence_verdict": verdict.status.value, "departments": opened.departments,
                **self.store.twin_refs(opened.evidence),
            }, trace_id)
        if (back := self.triage.reopened) is not None:
            self._ended.discard(back.incident_id)
            self.store.reopen_incident(back)
            self.timeline.emit("brain.incident.reopened", back.incident_id, {"type": back.type, "zone_id": back.zone_id, "reading_id": reading.reading_id}, trace_id)
        await self._green(reading, value, verdict, trace_id)  # after triage, so a smog incident this very reading opened is already counted
        for incident_id in self.triage.cleared_by(reading, value):
            if verdict.status != VerdictStatus.TRUSTED:
                continue  # an unvouched "all clear" ends nothing
            closed = self.triage.close(incident_id, "cleared")
            if closed is not None:
                self.store.close_incident(closed)
                self.timeline.emit("brain.incident.closed", closed.incident_id, {
                    "outcome": "cleared", "reading_id": reading.reading_id,
                }, trace_id)
                await self.bus.publish(IncidentClosed(closed.incident_id, "cleared", trace_id))
        if not incident_ids and verdict.status == VerdictStatus.TRUSTED and (unknown := self.triage.unrecognised(reading, value)) is not None:
            self.timeline.emit("brain.human.needed", reading.reading_id, {
                "why": "unknown_type", "type": unknown, "zone_id": reading.zone_id,
                "detail": f"a trusted {unknown.replace(':', ' reading of ')} arrived and no department recognises it, so no incident was opened"}, trace_id)
        for stalled in self.triage.stalled(reading.timestamp):
            last = max((x.timestamp for rid in stalled.evidence if (x := self.store.reading(rid)) is not None), default=stalled.occurred_at)
            self.timeline.emit("brain.human.needed", stalled.incident_id, {
                "why": "stalled", "type": stalled.type, "zone_id": stalled.zone_id,
                "detail": f"no new evidence for {round((reading.timestamp - last).total_seconds())} s and the incident is still open"}, trace_id)
        await self.bus.publish(IncidentTouched(tuple(incident_ids), trace_id, reading.timestamp))
        if self.desks is not None:
            for incident_id in incident_ids:  # a desk reviews an incident when it opens and again whenever a new independent source joins it
                incident = self.triage.incidents.get(incident_id)
                if incident is not None and incident.type != "crime" and incident.status == "open" and self._desk_may_review(incident):
                    sources = sorted({r.split("#")[0] for r in incident.evidence})
                    self.desks.request(incident_id, incident_id, "desk", {"evidence_reading_ids": sources}, trace_id)
        lane = self._actuation.lane
        for incident_id in incident_ids:
            async with lane.lock(incident_id, "graph") if lane is not None else contextlib.nullcontext():
                await self._graph.ainvoke(
                    {"incident_id": incident_id, "trace_id": trace_id},
                    config={"configurable": {"thread_id": incident_id}},
                )
        head_start = self.partners.brain.head_start_s
        head_start = self.models.team.head_start_s if head_start is None else head_start
        if self.desks is not None:
            await self.desks.head_start(head_start)
        if self.deliberations is not None:
            await self.deliberations.head_start(head_start)

    async def reoffer(self, pending_id: str) -> list[dict[str, Any]]:
        """A person has answered a pending approval: put the held call back through the gate, which checks everything again."""
        proposal, trace_id = self.approvals.proposal(pending_id)
        act = self._actuation
        approved, _ = await gate_proposals(act, [proposal.model_dump(mode="json")], [], trace_id)
        return await execute_approvals(act, approved, trace_id)

    async def _verdict(self, reading: SensorReading, raw: dict[str, Any], trace_id: str) -> TrustVerdict:
        guardian = self.partners.guardian
        if reading.type in guardian.unjudged_types:
            return TrustVerdict(verdict_id=f"unjudged-{reading.reading_id}", reading_ref=ReadingRef(sensor_id=reading.sensor_id, sequence_no=reading.sequence_no),
                                status=VerdictStatus.UNAVAILABLE, confidence=0.0, reasons=["not_judged_by_guardian"], issued_at=utcnow())
        try:
            if guardian.mode == "inline" and reading.trust is not None:
                verdict = reading.trust
            else:
                verdict = await self.guardian.get_verdict(raw, guardian.verdict_deadline_ms / 1000)
            ref = verdict.reading_ref  # a verdict that answers another reading is no verdict for this one (a replayed or misrouted answer)
            if (ref.sensor_id, ref.sequence_no) != (reading.sensor_id, reading.sequence_no):
                raise GuardianUnavailable(f"the verdict answers {ref.sensor_id}#{ref.sequence_no}, not {reading.sensor_id}#{reading.sequence_no}")
        except GuardianUnavailable as error:
            if self._guardian_up:
                self._guardian_up = False
                self.timeline.emit("brain.guardian.unavailable", None, {
                    "error": str(error), "mode": "degraded: no medium- or high-impact action until verdicts return",
                }, trace_id)
            return TrustVerdict(
                verdict_id=f"unavailable-{reading.reading_id}",
                reading_ref=ReadingRef(sensor_id=reading.sensor_id, sequence_no=reading.sequence_no),
                status=VerdictStatus.UNAVAILABLE, confidence=0.0,
                reasons=["guardian_unavailable"], issued_at=utcnow(),
            )
        if not self._guardian_up:
            self._guardian_up = True
            self.timeline.emit("brain.guardian.recovered", None, {}, trace_id)
        return verdict

    async def _unit_returned(self, status: UnitStatus, reading: SensorReading, trace_id: str) -> None:
        """A unit says it has finished and is on its way back: it is no longer out. When it was the last unit out for a
        fire or an accident (which have no other way to end), the incident is over."""
        act = self._actuation
        unit = next((u for u in self.store.units_out() if u["unit_id"] == status.unit_id), None)
        if unit is None:
            return  # already home: it was recalled, or it finished a chase the incident's closing took care of
        released = self.store.release_unit(status.unit_id)
        if released is not None:
            act.gate.release(released.get("key"))
            self.timeline.emit("brain.units.released", status.incident_id, {
                "cause": f"{status.unit_id} reported returning ({reading.reading_id})",
                "units": [{**{k: released.get(k) for k in ("unit_id", "mode", "zone_id", "actuator_id")}, "recalled": False}],
            }, trace_id)
        incident = self.triage.incidents.get(status.incident_id)
        if incident is None or incident.status != "open" or incident.type == "crime" or self.store.units_out(status.incident_id):
            return
        closed = self.triage.close(status.incident_id, "returned")
        if closed is not None:
            self.store.close_incident(closed)
            self.timeline.emit("brain.incident.closed", closed.incident_id, {"outcome": "returned", "unit_id": status.unit_id}, trace_id)
            await self.bus.publish(IncidentClosed(closed.incident_id, "returned", trace_id))

    async def _case_closed(self, status: CaseStatus, trace_id: str) -> None:
        """The Twin closed one of its cases. Its Brain incidents with no Brain unit out (a lone caller held for evidence, a call left to
        the Twin's own dispatcher) have no unit to report them over, so without this they stay open for good. The close is taken on the
        Twin's word: it came over the Twin's own authenticated push (mutual TLS), not from a sensor, so no Guardian verdict is asked for
        (the Guardian never sees it). It opens, joins and backs nothing. An incident with a Brain unit out is left to that unit's report."""
        for incident in self.triage.open_incidents_of_case(status.case_id):
            if self.store.units_out(incident.incident_id):
                continue
            closed = self.triage.close(incident.incident_id, "twin_closed")
            if closed is None:
                continue
            self.store.close_incident(closed)
            self.timeline.emit("brain.incident.closed", closed.incident_id, {"outcome": "twin_closed", "case_id": status.case_id}, trace_id)
            await self.bus.publish(IncidentClosed(closed.incident_id, "twin_closed", trace_id))

    async def twin_reset(self, run: str) -> tuple[list[str], str | None]:
        """The Twin started a new city run: what was open belongs to the old city, so it is closed, not merged into.
        Returns (the incidents closed, why it was refused). One push can end every open incident, so it is rate-limited, held while a
        unit is out (a person decides) and always on the timeline."""
        now, open_ids = time.monotonic(), [i.incident_id for i in self.triage.incidents.values() if i.status == "open"]
        out = sorted({u["unit_id"] for i in open_ids for u in self.store.units_out(i)})
        refusal = "rate_limited" if now - self._reset_at < self.partners.brain.reset_min_interval_s else "actions_out" if out else None
        self._reset_at = now
        if refusal:
            self.timeline.emit("brain.human.needed", None, {"why": "twin_reset_" + refusal, "twin_run": run[:80], "units_out": out[:20],
                                                            "detail": f"a twin.live_reset was refused ({refusal}); {len(open_ids)} incidents stay open"})
            return [], refusal
        ended = []
        for incident_id in open_ids:
            closed = self.triage.close(incident_id, "twin_reset")
            if closed is None:
                continue
            self.store.close_incident(closed)
            self.timeline.emit("brain.incident.closed", closed.incident_id, {"outcome": "twin_reset", "twin_run": run}, None)
            await self.bus.publish(IncidentClosed(closed.incident_id, "twin_reset", None))
            ended.append(closed.incident_id)
        self.timeline.emit("brain.twin.reset", None, {"twin_run": run[:80], "closed": ended})
        return ended, None

    async def _unit_status(self, status: UnitStatus, verdict: TrustVerdict, reading: SensorReading, trace_id: str) -> None:
        self.timeline.emit("brain.unit.status", status.incident_id, {
            "unit_id": status.unit_id, "state": status.state, "zone_id": reading.zone_id, "verdict": verdict.status.value,
        }, trace_id)
        # A return the Guardian never judges is taken on the Twin's word, as a closed case is: it only frees a unit.
        if status.state == "returning" and (verdict.status == VerdictStatus.TRUSTED or reading.type in self.partners.guardian.unjudged_types):
            await self._unit_returned(status, reading, trace_id)
            return
        if status.state not in ("apprehended", "lost") or verdict.status != VerdictStatus.TRUSTED:
            return
        closed = self.triage.close(status.incident_id, status.state)
        if closed is None:
            return
        self.store.close_incident(closed)
        self.timeline.emit("brain.incident.closed", closed.incident_id, {
            "outcome": status.state, "unit_id": status.unit_id,
        }, trace_id)
        await self.bus.publish(IncidentClosed(closed.incident_id, status.state, trace_id))

        # Nothing is left to contain: bring back every unit still out for this incident.
        act = self._actuation
        for key in [key for key in act.plans if key[0] == closed.incident_id]:
            del act.plans[key]
        out = self.store.units_out(closed.incident_id)
        await stand_down(
            act, closed, [u for u in out if u["unit_id"] != status.unit_id], scope="closed", reading_id=reading.reading_id,
            cause=f"Incident {closed.incident_id} closed ({status.state.replace('_', ' ')}, {reading.reading_id})",
            trace_id=trace_id, returned=[u for u in out if u["unit_id"] == status.unit_id],
        )
