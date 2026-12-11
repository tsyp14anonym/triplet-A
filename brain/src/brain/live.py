"""The live run: the Brain connected to the configured partners. One composition root for `brain run` and `brain serve --live`.

A live run keeps the same two files a scenario run does: the timeline log (what the Brain did) and, beside it, the input journal
(everything that came in, `brain.journal`), so a live session that went wrong can be played back with `brain replay`.

A session continued after a restart keeps writing its log, but its journal is a new file marked `resumed`: the journal holds only
what came in after the restart, and a replay starts from nothing, so it cannot rebuild the state the Brain restored. `brain replay`
refuses such a journal and says why.

With a Postgres state (`brain.state_file: postgresql://...`) two Brains share the store and elect a leader (brain.leader): until this
one wins the lock it is the standby, which opens nothing (no Twin, no push listener, no reading task). When it wins it restores the
state the last leader saved and runs; when it loses the lead it stops acting at once and stands by again.
"""

from __future__ import annotations

import asyncio
import signal
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from brain import config
from brain.adapters import open_event_sink, open_guardian, open_twin, with_gateway
from brain.adapters.tls import guardian_client
from brain.backends import open_backends
from brain.config import ModelsConfig, PartnersConfig, Policy, fingerprint
from brain.envprint import fingerprint_env
from brain.journal import JournalingGuardian, JournalingTwin, JournalWriter
from brain.persistence import Fenced, StateFile, is_dsn, live_session
from brain.runtime import BrainService
from brain.timeline import JsonlSink, Timeline

STOP_GRACE_S = 10.0  # how long a stop waits for the reading in hand before cancelling it


def journal_path(log_path: Path, stamp: str, resumed: bool) -> Path:
    """Beside the log: `live-<t>.inputs.jsonl`, or `live-<t>.<restart>.inputs.jsonl` for the part of a session after a restart."""
    return log_path.with_name(f"{log_path.stem}.{stamp}.inputs.jsonl" if resumed else f"{log_path.stem}.inputs.jsonl")


def journal_header(partners: PartnersConfig, policy: Policy, models: ModelsConfig, run_id: str, resumed: bool) -> dict[str, Any]:
    """What a replay needs besides the inputs. The partners config is kept because perception depends on it (signatures, type
    aliases, field profiles) and so do dispatch decisions (`twin.adapter`); it names secrets only by their variables."""
    return {
        "name": "live", "run_id": run_id, "scenario": "live", "clock": "system", "epoch": datetime.now(UTC).isoformat(), "speed": None,
        "policy": policy.model_dump(mode="json"), "models": models.model_dump(mode="json"), "config_hash": fingerprint(policy),
        "env": fingerprint_env(), "partners": partners.model_dump(mode="json"), "resumed": resumed,
    }


async def run_live(
    partners: PartnersConfig, policy: Policy, models: ModelsConfig, *,
    log_dir: Path | None, fresh: bool = False, sinks: Sequence[Any] = (), llm_health: Any = None,
    warn: Callable[[str], None] | None = None,
    on_resume: Callable[[StateFile | None, Path], None] | None = None,
    on_service: Callable[[BrainService], None] | None = None,
    on_role: Callable[[str], None] | None = None,
) -> None:
    """Connect to the partners and stay connected. With a `log_dir`, keep the state file, the timeline log and the input journal.
    With a Postgres state, first win the leader lock; `on_role` hears "standby" and "leader" as that changes."""
    run = dict(log_dir=log_dir, fresh=fresh, sinks=sinks, llm_health=llm_health, warn=warn, on_resume=on_resume, on_service=on_service)
    if log_dir is None or not is_dsn(partners.brain.state_file):
        return await _run(partners, policy, models, **run)  # one Brain: no election
    from brain.leader import Leadership

    leadership = Leadership(partners.brain.state_file, partners.brain.leader_lease_s)
    try:
        while True:
            if on_role is not None:
                on_role("standby")
            await leadership.acquire()
            if on_role is not None:
                on_role("leader")
            work = asyncio.ensure_future(_run(partners, policy, models, **run, leadership=leadership))
            lost = asyncio.ensure_future(leadership.lost.wait())
            try:
                await asyncio.wait({work, lost}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                if not work.done():  # the lead is lost (or this task cancelled): stop acting now, nothing more is sent or saved
                    work.cancel()
                    await asyncio.gather(work, return_exceptions=True)
                lost.cancel()
            try:
                if leadership.lost.is_set():
                    raise Fenced(leadership.why)
                return work.result()  # a fenced write ends the run with Fenced too
            except Fenced as error:
                if warn is not None:
                    warn(f"no longer the leader ({error}): standing by")
                await leadership.release()
                run["fresh"] = False  # forgetting the saved state is for a first start, never a takeover
    finally:
        await leadership.release()


async def _run(
    partners: PartnersConfig, policy: Policy, models: ModelsConfig, *,
    log_dir: Path | None, fresh: bool, sinks: Sequence[Any], llm_health: Any, warn: Callable[[str], None] | None,
    on_resume: Callable[[StateFile | None, Path], None] | None, on_service: Callable[[BrainService], None] | None, leadership: Any = None,
) -> None:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    state, log, journal = None, None, None
    timeline_sinks = list(sinks)
    if log_dir is not None:
        brain = partners.brain
        state, log_path, resumed = live_session(brain.state_file, brain.state_max_age_s, config.home(), log_dir, fresh, leadership)
        if resumed and on_resume is not None:
            on_resume(state, log_path)
        log = JsonlSink(log_path, resume=resumed, rotate_bytes=brain.log_rotate_bytes)
        timeline_sinks.insert(0, log)
        journal = JournalWriter(journal_path(log_path, stamp, resumed), journal_header(partners, policy, models, log_path.stem, resumed),
                                config.secret(partners.brain.signing_secret_env) or "")
    timeline = Timeline([*timeline_sinks, *filter(None, [open_event_sink(partners.guardian)])])
    try:
        async with open_backends(partners.graph, models, f"live-{stamp}", warn) as backends:
            if backends.note and warn is not None:
                warn(backends.note)
            async with guardian_client(partners.guardian.url, partners.guardian.tls) as client:
                async with open_twin(partners.twin, state=state, emit=timeline.emit) as twin:
                    guardian = open_guardian(partners.guardian, client)
                    opened = guardian
                    try:
                        if hasattr(guardian, "emit"):
                            guardian.emit = timeline.emit
                        brain_twin = with_gateway(twin, guardian, partners.guardian)
                        if journal is not None:
                            brain_twin, guardian = JournalingTwin(brain_twin, journal), JournalingGuardian(guardian, journal)
                        service = BrainService(partners, policy, brain_twin, guardian, timeline, models,
                                               store=backends.store, kb=backends.kb, state=state, llm_health=llm_health, journal=journal)
                        if fresh and service.approvals is not None:
                            service.approvals.forget()
                        await service.start()
                        if on_service is not None:
                            on_service(service)
                        try:
                            await service.run()
                        except asyncio.CancelledError:
                            service.stop()  # cancelled (a shutdown, or the lead lost): the actuation lane sends nothing it still holds
                            raise
                    finally:  # a run that ends takes its verdict reader with it, or each reconnect leaves one behind
                        if hasattr(opened, "aclose"):
                            await opened.aclose()
    finally:
        if log is not None:
            log.close()
        if journal is not None:
            journal.close()
        if state is not None and leadership is not None:
            state.close()  # a Brain that stands by again opens the store afresh when it next leads


async def stop_gracefully(task: asyncio.Task | None, service: Any, grace_s: float = STOP_GRACE_S) -> None:
    """Let the reading in hand finish and be saved, for up to `grace_s`, then cancel the reading task (a SIGTERM, or a server shutting down)."""
    if task is None or task.done():
        return
    if service is None or service.stop():
        task.cancel()
    await asyncio.wait({task}, timeout=grace_s)
    if not task.done():
        task.cancel()
        await asyncio.wait({task})


async def run_until_signalled(*args: Any, **kwargs: Any) -> None:
    """`run_live` for `brain run`: SIGTERM or Ctrl+C ends it as a server's shutdown does, the reading in hand finished and saved first.
    On Windows the loop takes no signal handlers: Ctrl+C stays a KeyboardInterrupt."""
    services: list[BrainService] = []
    task = asyncio.ensure_future(run_live(*args, on_service=services.append, **kwargs))
    loop = asyncio.get_running_loop()
    stopping: list[asyncio.Task] = []

    def stop() -> None:
        if not stopping:
            stopping.append(loop.create_task(stop_gracefully(task, services[-1] if services else None)))  # the latest: a Brain that led again has a new service

    signals = () if sys.platform == "win32" else (signal.SIGTERM, signal.SIGINT)
    for sig in signals:
        loop.add_signal_handler(sig, stop)
    try:
        await asyncio.wait({task})
        if stopping:
            await stopping[0]
        if not task.cancelled():
            task.result()
    finally:
        for sig in signals:
            loop.remove_signal_handler(sig)
