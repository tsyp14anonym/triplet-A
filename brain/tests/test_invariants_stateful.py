"""Plan step S4.5: random runs of readings, Guardian answers, faults and restarts never break the safety invariants I1 to I4.

A Hypothesis state machine drives the real BrainService (one event loop, rules run one at a time) against the mock Twin engine
and a Guardian double whose answer each rule may change. Time is the readings' own (a deterministic clock), so a verdict can
run out between two readings. After every step `brain.invariants.check` reads the timeline the run has written so far.
"""

import asyncio
import json
import os
import tempfile
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from brain import clock, config
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.contracts import ActuatorResult, ReadingRef, TrustVerdict, VerdictStatus
from brain.contracts.signing import sign
from brain.invariants import check
from brain.persistence import StateFile
from brain.ports import GuardianDown, GuardianUnavailable, TwinError
from brain.runtime import BrainService
from brain.timeline import MemorySink, Timeline
from mocks.twin.engine import MockTwin

T0 = datetime(2026, 11, 2, 14, 0, tzinfo=UTC)
MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
ACTIONS = ("dispatch_unit", "recall_unit", "broadcast_alert", "set_signal_phase", "set_valve_state", "set_grid_connection")

# What a city says, as (sensor, type, zone, value): fire seen and called in, a flood rising and falling, a jam, medical calls.
READINGS = [
    ("tcam-06-01", "traffic_camera", "zone-06", {"congestion_score": 0.2, "vehicle_count": 30, "avg_speed_kmh": 8.0, "smoke_detected": True}),
    ("call-feed-06", "emergency_call", "zone-06", {"call_id": "c-fire", "category": "fire", "caller_confidence": 0.6}),
    ("call-feed-05", "emergency_call", "zone-06", {"call_id": "c-med", "category": "medical", "caller_confidence": 0.6, "unit_type": "ambulance"}),
    ("wl-01-01", "water_level", "zone-01", {"level_m": 1.3}),
    ("wl-01-02", "water_level", "zone-01", {"level_m": 1.4}),
    ("wl-01-01", "water_level", "zone-01", {"level_m": 0.3}),
    ("tcam-05-01", "traffic_camera", "zone-05", {"congestion_score": 0.85, "vehicle_count": 40, "avg_speed_kmh": 5.0, "smoke_detected": False}),
]


class DirectTwin:
    """The mock Twin engine without its MCP server: the same answers, no transport."""

    def __init__(self, engine: MockTwin) -> None:
        self.engine, self.down = engine, False

    async def get_topology(self):
        return self.engine.topology()

    async def list_capabilities(self):
        return {action: action for action in ACTIONS}

    async def call_actuator(self, call):
        if self.down:
            raise TwinError("the Twin is down")
        return ActuatorResult.model_validate(getattr(self.engine, call.action)(call.model_dump(mode="json")))

    async def stream_readings(self):
        return
        yield


class SwitchGuardian:
    """Answers every reading the way the last rule said: a status, silence (down), or no verdict for it."""

    def __init__(self) -> None:
        self.mode, self.ttl_s, self.issued = "trusted", 300.0, 0

    async def get_verdict(self, reading, deadline_s):
        if self.mode == "down":
            raise GuardianDown("the Guardian does not answer")
        if self.mode == "unknown":
            raise GuardianUnavailable("no verdict for this reading")
        self.issued += 1
        now = clock.current().now()
        return TrustVerdict(verdict_id=f"v-{self.issued}", reading_ref=ReadingRef(sensor_id=reading["sensor_id"], sequence_no=reading["sequence_no"]),
                            status=VerdictStatus(self.mode), confidence=0.9, reasons=["stateful"], issued_at=now,
                            expires_at=now + timedelta(seconds=self.ttl_s))

    async def is_quarantined(self, device_id):
        if self.mode == "down":
            raise GuardianDown("the Guardian does not answer")
        return False


class BrainLife(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.stack = ExitStack()
        self.stack.enter_context(clock.use(clock.DeterministicClock(T0)))
        self.loop = asyncio.new_event_loop()
        self.folder = self.stack.enter_context(tempfile.TemporaryDirectory())
        topology = json.loads((config.home() / "scenarios/topology/small-city.json").read_text())
        engine = MockTwin(os.environ["TWIN_HMAC_SECRET"], os.environ["BRAIN_HMAC_SECRET"])
        engine.load_scenario({"id": "stateful", "topology": topology, "events": []}, speed=0)
        self.twin, self.guardian, self.sink = DirectTwin(engine), SwitchGuardian(), MemorySink()
        self.t, self.seq = 0.0, {}
        self.state = self.service = None
        self._start()

    def _start(self) -> None:
        self.state = StateFile(Path(self.folder) / "brain.sqlite")
        self.service = BrainService(PartnersConfig(), Policy(), self.twin, self.guardian, Timeline([self.sink]), MODELS, state=self.state)
        self.loop.run_until_complete(self.service.start())

    @rule(which=st.integers(0, len(READINGS) - 1))
    def reading(self, which):
        sensor, kind, zone, value = READINGS[which]
        self.seq[sensor] = self.seq.get(sensor, 0) + 1
        self.t += 1.0
        raw = {"contract_version": "2026-09-17", "sensor_id": sensor, "type": kind, "zone_id": zone, "sequence_no": self.seq[sensor],
               "timestamp": (T0 + timedelta(seconds=self.t)).isoformat(timespec="milliseconds").replace("+00:00", "Z"), "value": value}
        self.loop.run_until_complete(self.service.handle(sign(raw, os.environ["TWIN_HMAC_SECRET"], "twin")))

    @rule(mode=st.sampled_from(["trusted", "trusted", "suspicious", "untrusted", "down", "unknown"]), ttl=st.sampled_from([2.0, 30.0, 300.0]))
    def guardian_answers(self, mode, ttl):
        self.guardian.mode, self.guardian.ttl_s = mode, ttl

    @rule(seconds=st.sampled_from([5.0, 60.0]))
    def time_passes(self, seconds):
        self.t += seconds

    @rule(down=st.booleans())
    def twin_fault(self, down):
        self.twin.down = down

    @precondition(lambda self: self.service is not None)
    @rule()
    def restart(self):
        self.state.close()  # like a killed process between readings: nothing more is saved
        self._start()

    @invariant()
    def no_safety_invariant_is_broken(self):
        broken = [v for v in check(self.sink.events, rto_s=float("inf")) if v.spec != "I5"]  # I5 is about wall time, not this machine
        assert not broken, broken

    def teardown(self):
        if self.state is not None:
            self.state.close()
        self.loop.close()
        self.stack.close()


BrainLife.TestCase.settings = settings(max_examples=10, stateful_step_count=15, deadline=None,
                                       suppress_health_check=[HealthCheck.too_slow])
TestBrainLife = BrainLife.TestCase


def test_the_machine_reaches_the_actuators_and_survives_a_restart():
    """Not vacuous: a fire seen and called in sends a unit, and after a restart the same calls send nothing twice."""
    life = BrainLife()
    try:
        life.reading(0)
        life.reading(1)
        life.restart()
        life.reading(1)
        life.no_safety_invariant_is_broken()
        sent = [e.data["action"] for e in life.sink.of("brain.action.requested")]
        assert "dispatch_unit" in sent and sent.count("dispatch_unit") == 1
        assert len(life.sink.of("brain.started")) == 2 and life.sink.of("brain.state.restored")
    finally:
        life.teardown()


def test_a_verdict_the_gate_fetched_afresh_is_on_the_timeline_before_the_call_that_cites_it():
    """Found by the machine above: the first reading's verdict (2 s) had run out by the time the call came in, so the gate asked the Guardian again and
    the call cited that new verdict, which no event showed: an audit gap, and I1 could not tell a fresh verdict from an invented one."""
    life = BrainLife()
    try:
        life.guardian_answers("trusted", 2.0)
        for which in (0, 0, 0, 1):
            life.reading(which)

        types = [e.type for e in life.sink.events]
        cited = {e.data["trust_ref"] for e in life.sink.events if e.type == "brain.decision.made"}
        given = {e.data["verdict_id"] for e in life.sink.events if e.type == "brain.verdict.received"}
        assert "brain.decision.made" in types and cited <= given, f"cited {cited}, on the timeline {given}"
        assert [v for v in check(life.sink.events, rto_s=float("inf")) if v.spec != "I5"] == []
    finally:
        life.teardown()
