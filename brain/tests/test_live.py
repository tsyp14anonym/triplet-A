"""The live run's composition root: it keeps the same log and input journal a scenario run does, so a live session can be replayed."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from brain import live
from brain.adapters import McpTwinAdapter, RestGuardianAdapter
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.journal import JournalWriter, read_journal
from brain.replay import ReplayRefused, compare, replay
from brain.scenario import DEV_SECRETS, inproc_partners, load_scenario
from brain.timeline import read_log

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


def test_a_journal_sits_beside_its_log_and_a_restart_gets_its_own():
    log = Path("logs/live-20261203T100000Z.jsonl")

    assert live.journal_path(log, "20261203T110000Z", resumed=False).name == "live-20261203T100000Z.inputs.jsonl"
    assert live.journal_path(log, "20261203T110000Z", resumed=True).name == "live-20261203T100000Z.20261203T110000Z.inputs.jsonl"


def test_the_header_keeps_what_a_replay_needs_and_no_secret(monkeypatch):
    monkeypatch.setenv("TWIN_HMAC_SECRET", "not-to-be-written")
    partners = PartnersConfig.model_validate({"twin": {"adapter": "city", "require_signature": False}})

    header = live.journal_header(partners, Policy(), MODELS, "live-x", resumed=False)

    assert header["scenario"] == "live" and header["clock"] == "system" and header["resumed"] is False
    assert header["partners"]["twin"]["adapter"] == "city" and header["partners"]["twin"]["hmac_secret_env"] == "TWIN_HMAC_SECRET"
    assert "not-to-be-written" not in str(header)


async def test_a_live_run_writes_a_journal_that_replays_to_the_same_decisions(tmp_path, monkeypatch):
    for name, value in DEV_SECRETS.items():
        monkeypatch.setenv(name, value)
    scenario = load_scenario("t14")
    partners = PartnersConfig.model_validate({"brain": {"state_file": ""}, "graph": {"backend": "memory"}})

    async with inproc_partners() as (twin_target, guardian_client):
        await guardian_client.post("/admin/config", json=scenario.get("guardian", {}))
        async with McpTwinAdapter(twin_target, 200, stop_when_done=True) as loader:
            playable = {key: scenario[key] for key in ("id", "topology", "events", "on_dispatch", "signing_keys") if key in scenario}
            await loader.call_tool("admin_load_scenario", {"scenario": playable, "speed": 0})

        @asynccontextmanager
        async def the_mock_guardian(url, tls):
            yield guardian_client

        monkeypatch.setattr(live, "open_twin", lambda config, **_: McpTwinAdapter(twin_target, config.poll_interval_ms, stop_when_done=True))
        monkeypatch.setattr(live, "guardian_client", the_mock_guardian)
        monkeypatch.setattr(live, "open_guardian", lambda config, client: RestGuardianAdapter("", client))
        # The perimeter critic solves under a 200 ms limit, so on a loaded machine the run and its replay can disagree on `feasible`:
        # that is solver timing, not the journal this test is about.
        policy = Policy.model_validate({"optimiser": {"perimeter": "off"}})
        await asyncio.wait_for(live.run_live(partners, policy, MODELS, log_dir=tmp_path), 60)

    [journal] = tmp_path.glob("live-*.inputs.jsonl")
    assert read_journal(journal, DEV_SECRETS["BRAIN_HMAC_SECRET"]).sealed
    recorded = [{k: v for k, v in r.items() if k not in ("hash", "prevhash")} for r in read_log(journal.with_name(journal.name.replace(".inputs.jsonl", ".jsonl")))]
    assert any(r["type"] == "brain.decision.made" for r in recorded)

    difference = compare(await replay(journal), recorded)

    assert difference.same, difference.first_difference


async def test_a_replay_refuses_the_journal_of_a_restored_session(tmp_path, monkeypatch):
    for name, value in DEV_SECRETS.items():
        monkeypatch.setenv(name, value)
    path = tmp_path / "live-x.y.inputs.jsonl"
    writer = JournalWriter(path, live.journal_header(PartnersConfig(), Policy(), MODELS, "live-x", resumed=True), DEV_SECRETS["BRAIN_HMAC_SECRET"])
    writer.close()

    with pytest.raises(ReplayRefused, match="restored"):
        await replay(path)


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="no loop signal handlers on Windows: Ctrl+C stays a KeyboardInterrupt")
async def test_sigterm_ends_brain_run_after_the_reading_in_hand_or_at_once_when_idle(monkeypatch):
    import signal
    from types import SimpleNamespace

    loop = asyncio.get_running_loop()
    handlers = {}
    monkeypatch.setattr(loop, "add_signal_handler", lambda sig, callback: handlers.__setitem__(sig, callback))
    monkeypatch.setattr(loop, "remove_signal_handler", handlers.pop)

    def fake_run_live(stop_says, seconds):
        async def run_live(*args, on_service, **kwargs):
            on_service(SimpleNamespace(stop=lambda: stop_says))
            await asyncio.sleep(seconds)
            done.append("saved")
        return run_live

    done = []
    monkeypatch.setattr(live, "run_live", fake_run_live(False, 0.2))  # SIGTERM arrives mid-reading: wait for it
    running = asyncio.create_task(live.run_until_signalled())
    await asyncio.sleep(0.05)
    handlers[signal.SIGTERM]()
    await running
    assert done == ["saved"] and handlers == {}  # handlers removed once the run ends

    monkeypatch.setattr(live, "run_live", fake_run_live(True, 60))  # Ctrl+C while waiting for the next reading: stop now
    started = loop.time()
    running = asyncio.create_task(live.run_until_signalled())
    await asyncio.sleep(0.05)
    handlers[signal.SIGINT]()
    await running
    assert done == ["saved"] and loop.time() - started < 1
