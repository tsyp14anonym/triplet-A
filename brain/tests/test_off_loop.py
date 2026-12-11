"""Plan step S1.4: solvers, embedding and Qdrant's blocking client run off the event loop, so a slow solve does not hold up a pushed call.

Each test runs a deliberately slow piece of work through the Brain's own async call site while another task ticks every 10 ms, and checks
the ticker was never kept waiting. On the loop, the 0.3 s of work would hold it up for the whole 0.3 s."""

import asyncio
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

from brain import clock
from brain.config import KnowledgeConfig
from brain.cpu import off_loop
from brain.knowledge import load_playbook
from brain.knowledge.embedding import HashingEmbedder
from brain.knowledge.memory import MemoryKnowledgeBase
from tests.test_team import desk  # noqa: F401  (a fixture)
from tests.test_team_tools import graph_box

SLOW_S = 0.3
STARVED_S = 0.15  # a ticker that waited this long was held up by the work, not by a busy machine


async def longest_wait_while(work):
    """Run `work` while another task ticks every 10 ms; the longest the ticker waited between two ticks, and the work's result."""
    waits, done = [], False

    async def tick() -> None:
        last = time.perf_counter()
        while not done:
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            waits.append(now - last)
            last = now

    ticker = asyncio.create_task(tick())
    await asyncio.sleep(0.03)
    result = await work
    done = True
    await ticker
    return max(waits), result


def slow(result):
    def stub(*args, **kwargs):
        time.sleep(SLOW_S)  # holds whichever thread runs it, as a solve at its time limit would
        return result
    return stub


class SlowEmbedder(HashingEmbedder):
    def embed(self, texts):
        time.sleep(SLOW_S)
        return super().embed(texts)


async def test_a_perimeter_solve_leaves_the_loop_free(desk, monkeypatch):
    from brain.engines import perimeter as module

    world, incident, _ = desk
    tools = await graph_box(world, incident)
    monkeypatch.setattr(module, "perimeter", slow(module.Perimeter([], {}, {}, reason="stub")))

    waited, result = await longest_wait_while(tools.solver_perimeter("zone-07"))

    assert result["reason"] == "stub" and waited < STARVED_S


async def test_a_dispatch_solve_leaves_the_loop_free(desk, monkeypatch):
    from brain.engines import dispatch as module

    world, incident, _ = desk
    tools = await graph_box(world, incident)
    monkeypatch.setattr(module, "solve_dispatch", slow(module.solve_dispatch([], [], world.store.hop_distance)))

    waited, result = await longest_wait_while(tools.solver_plan_allocation("police"))

    assert result["status"] == "optimal" and waited < STARVED_S


async def test_a_shed_solve_leaves_the_loop_free(monkeypatch):
    from brain.engines import cascade as cascade_module
    from brain.engines import shed as module

    reading = SimpleNamespace(type="power_load", zone_id="H", value={"load_kw": 400.0}, timestamp=datetime(2026, 12, 5, tzinfo=UTC), reading_id="pl-H#1")
    store = SimpleNamespace(g=SimpleNamespace(nodes=lambda data=False: [(("reading", "pl-H#1"), {"reading": reading})]),
                            verdict_of=lambda reading_id: SimpleNamespace(status=SimpleNamespace(value="trusted")))
    monkeypatch.setattr(cascade_module, "load_feeders", lambda store: {"north": {"capacity_kw": 100.0, "zones": ["H"]}})
    monkeypatch.setattr(cascade_module, "load_dependencies", lambda store: {})
    monkeypatch.setattr(cascade_module, "cascade", lambda store, deps, zones: SimpleNamespace(weight=1.0, by_kind={}))
    monkeypatch.setattr(module, "shed", slow("stub"))

    waited, planned = await longest_wait_while(module.FeederShedder(0.8).plan(store, "H"))

    assert planned[1] == "stub" and waited < STARVED_S


async def test_embedding_a_query_leaves_the_loop_free():
    kb = MemoryKnowledgeBase(HashingEmbedder())
    await kb.sync(load_playbook("POLICE"))
    kb.embedder = SlowEmbedder()

    waited, hits = await longest_wait_while(kb.search("seal the suspect in"))

    assert hits and waited < STARVED_S


async def test_qdrant_sync_and_search_leave_the_loop_free():
    from brain.knowledge.qdrant import QdrantKnowledgeBase

    kb = QdrantKnowledgeBase(SlowEmbedder(), KnowledgeConfig(), fusion="server")

    synced, _ = await longest_wait_while(kb.sync(load_playbook("POLICE")))
    searched, hits = await longest_wait_while(kb.search("seal the suspect in"))

    assert hits and synced < STARVED_S and searched < STARVED_S


async def test_a_deterministic_run_does_its_cpu_work_in_place():
    with clock.use(clock.DeterministicClock(datetime(2020, 1, 2, tzinfo=UTC))):
        assert await off_loop(threading.get_ident) == threading.get_ident()  # nothing else may run while it works: the order of events repeats
    assert await off_loop(threading.get_ident) != threading.get_ident()
