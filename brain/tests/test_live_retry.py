"""A partner that is not there yet, or that goes away, must not leave the Brain running with no connection and nothing said."""

import asyncio
import logging

import pytest

import brain.api
from brain.api import Hub
from brain.config import ModelsConfig, PartnersConfig, Policy


def live_hub(tmp_path, monkeypatch, run):
    monkeypatch.setattr("brain.live.run_live", run)
    monkeypatch.setattr(brain.api, "LIVE_RETRY_S", 0.01)
    return Hub(PartnersConfig(), Policy(), ModelsConfig(), mocks="none", log_dir=tmp_path, fresh=True)


async def test_whatever_ends_the_connection_it_is_made_again_and_said(tmp_path, monkeypatch, caplog):
    tries, hub = [], None

    async def a_twin_that_keeps_going_away(*args, **kwargs):
        tries.append(kwargs["fresh"])
        if len(tries) == 1:
            raise ConnectionError("connection refused")  # not up yet
        if len(tries) == 2:
            return  # the stream ended
        if len(tries) == 3:
            raise asyncio.CancelledError  # the partner's client library cancels from inside when the server vanishes
        hub.stopping = True

    hub = live_hub(tmp_path, monkeypatch, a_twin_that_keeps_going_away)
    with caplog.at_level(logging.WARNING, "brain.api"):
        await asyncio.wait_for(hub.run_live(), 5)

    assert tries == [True, False, False, False]  # a retry never forgets what an earlier try may have saved
    assert all(why in caplog.text for why in ("connection refused", "the stream ended", "cancelled from inside"))


async def test_a_shutdown_still_ends_it(tmp_path, monkeypatch):
    stopped = []

    async def connected(*args, **kwargs):
        try:
            await asyncio.sleep(60)
        finally:
            stopped.append(True)

    hub = live_hub(tmp_path, monkeypatch, connected)
    task = asyncio.create_task(hub.run_live())
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)

    assert task.cancelled() and stopped == [True]


async def test_a_run_that_ends_closes_its_guardian_so_no_old_reader_is_left_behind(monkeypatch):
    from contextlib import asynccontextmanager

    from brain import live

    closed = []

    class Guardian:
        async def aclose(self):
            closed.append(True)

    class Service:
        approvals = None

        def __init__(self, *args, **kwargs): ...
        async def start(self): ...
        async def run(self):
            raise ConnectionError("the Twin went away")

    @asynccontextmanager
    async def nothing(*args, **kwargs):
        yield type("Backends", (), {"note": None, "store": None, "kb": None})()

    monkeypatch.setattr(live, "open_backends", nothing)
    monkeypatch.setattr(live, "guardian_client", nothing)
    monkeypatch.setattr(live, "open_twin", nothing)
    monkeypatch.setattr(live, "open_guardian", lambda *a: Guardian())
    monkeypatch.setattr(live, "with_gateway", lambda twin, *a: twin)
    monkeypatch.setattr(live, "BrainService", Service)

    with pytest.raises(ConnectionError):
        await live.run_live(PartnersConfig(), Policy(), ModelsConfig(), log_dir=None)

    assert closed == [True]
