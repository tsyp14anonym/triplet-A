"""Leader election and epoch fencing (plan step S3.2): one of two Brains acts, a stale one cannot write, and the standby takes over."""

import asyncio

import httpx
import pytest

from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.persistence import Fenced, open_state
from tests.test_gate import RecordingTwin, make_gate, setup  # noqa: F401 - `setup` is a fixture used below

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
LEASE_S = 1.0


@pytest.fixture
async def electors(pg_db):
    """Two Brains' electors on one store, released at the end."""
    from brain.leader import Leadership

    made = [Leadership(pg_db("store"), LEASE_S), Leadership(pg_db("store"), LEASE_S)]
    yield made
    for leadership in made:
        await leadership.release()


async def test_only_one_brain_leads_and_each_new_leader_has_a_higher_epoch(electors):
    a, b = electors
    first = await a.acquire()
    waiting = asyncio.create_task(b.acquire())
    await asyncio.sleep(3 * LEASE_S)  # the leader renews its lease: the standby keeps waiting
    assert not waiting.done() and not a.lost.is_set()

    await a.release()  # the leader stops (or dies): its session ends and the lock with it
    second = await asyncio.wait_for(waiting, 5)
    assert second > first

    await b.release()
    assert await asyncio.wait_for(a.acquire(), 5) > second  # a Brain that stood down may lead again, with a newer epoch still


async def test_a_paused_leader_is_replaced_after_its_lease_and_its_next_write_is_fenced(electors, pg_db):
    a, b = electors
    await a.acquire()
    state = open_state(pg_db("store"), leader=a)
    state.save({"meta": {"saved_at": "a"}})
    a._beat.cancel()  # paused (docker compose pause): it says nothing on its lock connection, so the server ends its session

    epoch_b = await asyncio.wait_for(b.acquire(), 5 * LEASE_S)
    assert epoch_b == a.epoch + 1

    state.record("reading", {"id": "r-1"})
    with pytest.raises(Fenced, match="another Brain leads"):
        state.save({"meta": {"saved_at": "stale"}})  # the stale leader wakes and writes: rejected
    assert a.lost.is_set()
    for write in (lambda: state.outbox_put("tok", "key", "2999-01-01T00:00:00+00:00", {}), lambda: state.outbox_mark("tok", "sent"),
                  lambda: state.push({"readings": []}, 0), state.clear):
        with pytest.raises(Fenced):
            write()  # nothing it does after that reaches the store: no call is marked sent, so none goes out

    taken_over = open_state(pg_db("store"), leader=b)
    snapshot, journal = taken_over.load()
    assert snapshot["meta"]["saved_at"] == "a" and journal == []  # the new leader restores what the old one committed, nothing after
    taken_over.save({"meta": {"saved_at": "b"}})
    state.close()
    taken_over.close()


async def test_a_leader_whose_lock_connection_stalls_demotes_itself(electors):
    a, _ = electors
    await a.acquire()

    async def stalls():
        await asyncio.sleep(60)
    a._ping = stalls
    await asyncio.wait_for(a.lost.wait(), 3 * LEASE_S)
    assert "stalled" in a.why


async def test_a_standby_does_not_start_until_it_wins_the_lock_then_does(electors, pg_db, tmp_path, monkeypatch):
    import brain.live
    from brain.live import run_live

    holder, _ = electors
    await holder.acquire()
    started = []

    class Reached(Exception):
        pass

    def backends(*args, **kwargs):  # the first thing a Brain that leads opens, before the Twin, the push listener and the reading task
        started.append(True)
        raise Reached
    monkeypatch.setattr(brain.live, "open_backends", backends)
    partners = PartnersConfig.model_validate({"brain": {"state_file": pg_db("store"), "leader_lease_s": LEASE_S}})
    roles = []
    live = asyncio.create_task(run_live(partners, Policy(), MODELS, log_dir=tmp_path, on_role=roles.append))

    await asyncio.sleep(2 * LEASE_S)
    assert roles == ["standby"] and started == []  # not reading, not listening

    await holder.release()
    with pytest.raises(Reached):
        await asyncio.wait_for(live, 5)
    assert roles == ["standby", "leader"] and started == [True]


async def test_a_brain_that_loses_the_lead_stops_acting_and_stands_by_again(pg_db, tmp_path, monkeypatch):
    import contextlib

    import psycopg

    import brain.live
    from brain.live import run_live

    acting = []

    @contextlib.asynccontextmanager
    async def backends(*args, **kwargs):
        acting.append("started")
        try:
            await asyncio.sleep(60)  # the Brain at work
        except asyncio.CancelledError:
            acting.append("stopped")
            raise
        yield
    monkeypatch.setattr(brain.live, "open_backends", backends)
    partners = PartnersConfig.model_validate({"brain": {"state_file": pg_db("store"), "leader_lease_s": LEASE_S}})
    roles = []
    live = asyncio.create_task(run_live(partners, Policy(), MODELS, log_dir=tmp_path, on_role=roles.append, warn=lambda m: None))
    while roles != ["standby", "leader"]:
        await asyncio.sleep(0.05)

    with psycopg.connect(pg_db("store"), autocommit=True) as other:
        other.execute("UPDATE leader SET epoch = epoch + 1")  # another Brain was elected meanwhile
    while len(roles) < 3:
        await asyncio.sleep(0.05)
    live.cancel()
    await asyncio.gather(live, return_exceptions=True)

    assert roles[:3] == ["standby", "leader", "standby"] and acting[:2] == ["started", "stopped"]


async def test_every_call_carries_the_epoch_brain_side_and_never_on_the_wire(setup, tmp_path):
    from brain.departments import load_manifest
    from brain.graph.actuation import Actuation, execute_approvals, gate_proposals
    from brain.persistence import StateFile
    from brain.timeline import MemorySink, Timeline

    world, _, _, proposal = setup
    twin, sink, state = RecordingTwin(), MemorySink(), StateFile(tmp_path / "s.sqlite")
    gate = make_gate(world, twin)
    gate.epoch = 7
    police = load_manifest("police")
    act = Actuation(world.store, gate, Timeline([sink]), police, "hash", manifests={"POLICE": police}, outbox=state)
    approvals, _ = await gate_proposals(act, [proposal.model_dump(mode="json")], [], "t")
    entry = state.outbox_open()[0]["entry"]
    await execute_approvals(act, approvals, "t")

    call = twin.calls[0]
    assert call.epoch == 7 and entry["epoch"] == 7 and sink.of("brain.action.requested")[0].data["epoch"] == 7
    assert "epoch" not in call.model_dump(mode="json")  # what the MCP Twin is sent (twin_mcp), and what was signed
    from brain.adapters.guardian_v1 import to_guardian_call
    assert "epoch" not in str(to_guardian_call(call))


async def test_without_an_election_nothing_says_epoch(setup):
    from brain.departments import load_manifest
    from brain.graph.actuation import Actuation, execute_approvals, gate_proposals
    from brain.timeline import MemorySink, Timeline

    world, _, _, proposal = setup
    twin, sink = RecordingTwin(), MemorySink()
    police = load_manifest("police")
    act = Actuation(world.store, make_gate(world, twin), Timeline([sink]), police, "hash", manifests={"POLICE": police})
    approvals, _ = await gate_proposals(act, [proposal.model_dump(mode="json")], [], "t")
    await execute_approvals(act, approvals, "t")
    assert twin.calls[0].epoch is None and "epoch" not in sink.of("brain.action.requested")[0].data


async def test_a_fenced_save_ends_the_reading_task_instead_of_setting_the_reading_aside(tmp_path):
    from brain.scenario import inproc_partners, load_scenario
    from tests.test_restart import Life, start_scenario

    async with inproc_partners() as (twin_server, guardian_client):
        await start_scenario(twin_server, guardian_client, load_scenario("t14"))
        async with Life(twin_server, guardian_client, tmp_path / "brain.sqlite") as life:
            def fenced(snapshot):
                raise Fenced("another Brain leads")
            life.state.save = fenced
            with pytest.raises(Fenced):
                await life.service.run()
            assert life.service.poisoned == 0


async def test_a_standby_is_alive_but_not_ready_and_only_the_leader_answers_the_leader_probe(tmp_path):
    from types import SimpleNamespace

    from brain.api import Hub, create_app

    partners = PartnersConfig.model_validate({"brain": {"state_file": "postgresql://brain@db/brain"}})
    hub = Hub(partners, Policy(), MODELS, mocks="none", log_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        hub.live_task = asyncio.create_task(asyncio.sleep(60))  # waiting for the lock
        standby = [await client.get(path) for path in ("/livez", "/readyz", "/leader")]
        hub._role("leader")
        hub.service = SimpleNamespace(started=True, guardian_up=False, seconds_since_trusted=lambda: None)  # the Guardian is out
        leader = [await client.get(path) for path in ("/readyz", "/leader")]
        hub._role("standby")
        demoted = await client.get("/leader")
        hub.live_task.cancel()
    single = Hub(PartnersConfig(), Policy(), MODELS, mocks="inproc")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(single)), base_url="http://brain") as client:
        alone = await client.get("/leader")

    assert [r.status_code for r in standby] == [200, 503, 503]
    assert standby[1].json()["status"] == "standby"
    assert [r.status_code for r in leader] == [503, 200]  # not ready (fail-closed), still the one to route to
    assert demoted.status_code == 503 and hub.service is None
    assert alone.status_code == 200  # one Brain, no election: it is the leader


def test_the_ha_stack_points_both_brains_at_one_store_by_environment(monkeypatch):
    from brain import config

    monkeypatch.setenv("BRAIN_STATE_FILE", "postgresql://brain@postgres:5432/brain")
    assert config.load(PartnersConfig, "partners").brain.state_file == "postgresql://brain@postgres:5432/brain"
    monkeypatch.setenv("BRAIN_STATE_FILE", "postgresql://brain:hunter2@postgres:5432/brain")
    with pytest.raises(ValueError, match="PGPASSWORD"):
        config.load(PartnersConfig, "partners")
