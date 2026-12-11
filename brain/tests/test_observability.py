"""Metrics from the timeline: counted by type and check, no ids or secrets in a label, readable only with the read scope."""

import httpx

from brain.api import Hub, create_app
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.contracts import TimelineEvent
from brain.observability import Metrics


def event(type, **data):
    return TimelineEvent(type=type, subject="sensor-secret-id", data=data)


def test_events_are_counted_by_type_and_a_held_action_by_its_check():
    metrics = Metrics()
    for e in (event("brain.reading.received"), event("brain.reading.received"), event("brain.action.blocked", check="evidence"), event("brain.decision.made")):
        metrics.write(e)
    text = metrics.render()

    assert 'brain_events_total{type="brain.reading.received"} 2' in text
    assert 'brain_gate_decisions_total{allowed="false",check="evidence"} 1' in text and 'brain_gate_decisions_total{allowed="true",check="passed"} 1' in text


def test_a_lone_caller_left_to_the_twins_dispatcher_is_counted_as_a_deferral_by_design():
    # One trusted witness cannot back a dispatch (two are needed), so the Twin's own dispatcher answers after its 10 s wait.
    metrics = Metrics()
    holds = [
        {"check": "evidence", "would_have": "dispatch_unit", "gate": {"needed_sources": 2, "witnesses": ["call-INC-0004-R1"]}},  # a lone caller
        {"check": "evidence", "would_have": "dispatch_unit", "gate": {"needed_sources": 2, "witnesses": []}},  # nothing trusted: not a deferral
        {"check": "evidence", "would_have": "set_valve_state", "gate": {"needed_sources": 2, "witnesses": ["wl-01"]}},  # not a call
        {"check": "trust_ref", "would_have": "dispatch_unit", "gate": {}},
    ]
    for data in holds:
        metrics.write(event("brain.action.blocked", **data))
    text = metrics.render()

    assert 'brain_deferrals_total{reason="single_witness"} 1' in text
    assert 'brain_deferrals_total{reason="single_witness"} 0' in Metrics().render()  # present from the start, so a panel shows 0


def test_time_spent_on_actuator_calls_is_summed_by_status():
    # The twin waits 10 s for an answer: what the Brain's own calls to it cost must be visible, not only that they happened.
    metrics = Metrics()
    for ms, status in ((1500.0, "dispatched"), (500.0, "dispatched"), (8000.0, "error")):
        metrics.write(TimelineEvent(type="brain.action.result", subject="inc-1", data={"status": status}, timing={"elapsed_ms": ms}))
    text = metrics.render()

    assert 'brain_action_seconds_sum{status="dispatched"} 2.0' in text and 'brain_action_seconds_count{status="dispatched"} 2' in text
    assert 'brain_action_seconds_sum{status="error"} 8.0' in text


async def test_an_actuator_result_carries_how_long_the_call_took():
    from brain.contracts import ActuatorResult
    from brain.graph import actuation
    from brain.timeline import MemorySink, Timeline

    class Gate:
        async def execute(self, approval_id):
            return {}, ActuatorResult(status="rejected", reason="no")

    class Act:
        gate, timeline, on_dispatch, outbox, lane = Gate(), Timeline([MemorySink()]), None, None, None

        class store:
            @staticmethod
            def add_action(*args):
                pass

    proposal = {"incident_id": "inc-1", "actuator_id": "x", "action": "set_valve_state", "params": {}, "trust_ref": None}
    await actuation.execute_approvals(Act, [{"proposal": proposal, "decision_id": "d1", "approval_id": "a1"}], None)
    result = next(e for e in Act.timeline.sinks[0].events if e.type == "brain.action.result")
    assert result.timing is not None and result.timing["elapsed_ms"] >= 0


def test_open_incidents_units_and_degraded_components_move_both_ways():
    metrics = Metrics()
    metrics.write(event("brain.incident.opened"))
    metrics.write(event("brain.action.result", status="dispatched"))
    metrics.write(event("brain.degraded", component="knowledge"))
    assert "brain_open_incidents 1" in metrics.render() and "brain_units_out 1" in metrics.render() and 'brain_degraded{component="knowledge"} 1' in metrics.render()
    metrics.write(event("brain.incident.closed"))
    metrics.write(event("brain.recovered", component="knowledge"))
    assert "brain_open_incidents 0" in metrics.render() and 'brain_degraded{component="knowledge"} 0' in metrics.render()


def test_no_id_or_secret_appears_in_a_metric_label():
    metrics = Metrics()
    metrics.write(event("brain.action.blocked", check="evidence", reason="token abc123 for sensor-secret-id"))

    assert "sensor-secret-id" not in metrics.render() and "abc123" not in metrics.render()


async def test_the_metrics_endpoint_requires_the_read_scope_off_loopback(monkeypatch, tmp_path):
    monkeypatch.setenv("BRAIN_TOKEN_READ", "read-token")
    hub = Hub(PartnersConfig.model_validate({"security": {"require": "always"}}), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="inproc", log_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        assert (await client.get("/metrics")).status_code == 401
        ok = await client.get("/metrics", headers={"Authorization": "Bearer read-token"})

    assert ok.status_code == 200 and "# TYPE brain_events_total counter" in ok.text


def test_store_health_is_one_for_an_embedded_qdrant_and_zero_for_an_unreachable_neo4j():
    from brain.config import GraphConfig
    from brain.observability import Metrics, store_status

    status = store_status(GraphConfig(backend="neo4j", uri="bolt://127.0.0.1:1", qdrant_location="state/qdrant"))

    assert status == {"neo4j": 0, "qdrant": 1}
    assert 'brain_store_up{store="neo4j"} 0' in Metrics().render(status)


async def test_after_a_restart_the_gauges_read_what_the_running_brain_holds_not_what_its_events_counted(tmp_path):
    # A resumed session restores its incidents and units without replaying their events: counted gauges would start at 0.
    from types import SimpleNamespace

    hub = Hub(PartnersConfig(), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="inproc", log_dir=tmp_path)
    open_, closed = SimpleNamespace(status="open"), SimpleNamespace(status="closed")
    hub.service = SimpleNamespace(triage=SimpleNamespace(incidents={"inc-1": open_, "inc-2": open_, "inc-3": closed}),
                                  store=SimpleNamespace(units_out=lambda: [{"unit_id": "amb1"}]), twin=SimpleNamespace(inbox_depth=lambda: 3))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        text = (await client.get("/metrics")).text

    assert "brain_open_incidents 2" in text and "brain_units_out 1" in text
    assert "brain_twin_inbox 3" in text  # pushed calls waiting to be read
    assert not any(line.startswith("brain_twin_inbox") for line in Metrics().render().splitlines())  # a Twin with no push inbox has no such gauge
    assert "brain_open_incidents 0" in Metrics().render() and "brain_units_out 0" in Metrics().render()  # no Brain running: what was counted


async def test_livez_fails_only_when_the_reading_task_has_ended_and_readyz_says_why_it_is_not_ready(tmp_path):
    import asyncio
    from types import SimpleNamespace

    hub = Hub(PartnersConfig(), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="none", log_dir=tmp_path)

    async def crashes():
        raise RuntimeError("boom")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        hub.live_task = asyncio.create_task(asyncio.sleep(60))
        alive = await client.get("/livez")
        not_started = await client.get("/readyz")
        hub.service = SimpleNamespace(started=True, guardian_up=False, seconds_since_trusted=lambda: None)
        no_guardian = await client.get("/readyz")
        hub.service = SimpleNamespace(started=True, guardian_up=True, seconds_since_trusted=lambda: 3.0)
        ready = await client.get("/readyz")
        hub.live_task.cancel()
        hub.live_task = asyncio.create_task(crashes())
        await asyncio.sleep(0)
        dead = await client.get("/livez")

    assert alive.status_code == 200 and ready.status_code == 200
    assert not_started.status_code == 503 and "not started" in " ".join(not_started.json()["why"])
    assert no_guardian.status_code == 503 and "Guardian" in " ".join(no_guardian.json()["why"])
    assert dead.status_code == 503 and "RuntimeError" in dead.json()["why"]


async def test_on_shutdown_the_reading_in_hand_is_waited_for_but_an_idle_or_stuck_reader_is_cancelled(tmp_path):
    import asyncio
    from types import SimpleNamespace

    hub = Hub(PartnersConfig(), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="none", log_dir=tmp_path)

    async def reading(seconds):
        await asyncio.sleep(seconds)
        return "saved"

    hub.service, hub.live_task = SimpleNamespace(stop=lambda: False), asyncio.create_task(reading(0.1))  # mid-reading
    await hub.stop_live(grace_s=5)
    assert hub.live_task.result() == "saved"

    hub.service, hub.live_task = SimpleNamespace(stop=lambda: True), asyncio.create_task(reading(60))  # waiting for the next reading
    started = asyncio.get_running_loop().time()
    await hub.stop_live(grace_s=5)
    assert hub.live_task.cancelled() and asyncio.get_running_loop().time() - started < 1

    hub.service, hub.live_task = SimpleNamespace(stop=lambda: False), asyncio.create_task(reading(60))  # a reading that never ends
    await hub.stop_live(grace_s=0.1)
    assert hub.live_task.cancelled()


async def test_the_loop_lag_probe_sees_a_call_that_blocks_the_loop():
    import asyncio
    import time

    from brain.observability import LoopLag

    lag = LoopLag()
    probe = asyncio.create_task(lag.run())
    await asyncio.sleep(0.25)
    quiet = lag.seconds()
    time.sleep(0.3)  # a solve left on the loop
    await asyncio.sleep(0.15)
    probe.cancel()

    assert quiet < 0.2 and lag.seconds() >= 0.25
    assert f"brain_loop_lag_seconds {lag.seconds()}" in Metrics().render(live={"loop_lag": lag.seconds()})
    assert not any(line.startswith("brain_loop_lag_seconds") for line in Metrics().render().splitlines())  # no probe running, no gauge


async def test_a_served_brain_measures_its_loop_lag_and_reports_it(tmp_path):
    import asyncio

    hub = Hub(PartnersConfig(), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="inproc", log_dir=tmp_path)
    app = create_app(hub)
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.25)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://brain") as client:
            text = (await client.get("/metrics")).text

    assert "# TYPE brain_loop_lag_seconds gauge" in text and any(line.startswith("brain_loop_lag_seconds ") for line in text.splitlines())


def test_handling_time_is_a_prometheus_histogram():
    from brain.observability import Histogram

    handling = Histogram()
    for seconds in (0.003, 0.2, 20.0):
        handling.observe(seconds)
    text = Metrics().render(handling=handling)

    assert "# TYPE brain_handling_seconds histogram" in text
    assert 'brain_handling_seconds_bucket{le="0.005"} 1' in text and 'brain_handling_seconds_bucket{le="0.25"} 2' in text
    assert 'brain_handling_seconds_bucket{le="10.0"} 2' in text and 'brain_handling_seconds_bucket{le="+Inf"} 3' in text
    assert "brain_handling_seconds_sum 20.203" in text and "brain_handling_seconds_count 3" in text
    assert "brain_handling_seconds" not in Metrics().render()  # no Brain running, no histogram


async def test_a_served_brain_times_each_reading_from_taking_it_to_its_save(tmp_path):
    from tests.test_restart import Life, inproc_partners, load_scenario, start_scenario

    hub = Hub(PartnersConfig(), Policy(), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), mocks="none", log_dir=tmp_path)
    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        async with Life(twin_server, guardian_client, tmp_path / "brain.sqlite") as life:
            await life.handle(5)  # saved or coalesced, each is timed
            hub.service = life.service
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
                text = (await client.get("/metrics")).text

    assert "brain_handling_seconds_count 5" in text and 'brain_handling_seconds_bucket{le="+Inf"} 5' in text
