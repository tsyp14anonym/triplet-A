""""Why was that done?": explanations of a decision, a held action or an incident, built from the run's own events."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from brain.explain import Explanation, explain_decision, explain_held, explain_incident
from brain.explain.render import narrate, to_markdown, to_sentence
from brain.runtime import BrainService
from brain.timeline import read_log

if TYPE_CHECKING:
    from brain.api import Hub


def current_run(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The events since the Brain last started. A restarted Brain gives the screen back its earlier log, and numbers its
    incidents and decisions from 0001 again, so an id is only one thing inside one run."""
    start = max((i for i, e in enumerate(events) if e["type"] == "brain.started"), default=0)
    return events[start:]


def active_log(hub: Hub) -> list[dict[str, Any]]:
    """The newest live log on disk: the screen's buffer is capped, the file is not."""
    logs = [p for p in (hub.log_dir.glob("live-*.jsonl") if hub.log_dir else []) if ".inputs." not in p.name]
    return read_log(max(logs, key=lambda p: p.stat().st_mtime)) if logs else []


def register(app: FastAPI, hub: Hub, service: Callable[[], BrainService]) -> None:
    async def explanation(build: Any, key: str, format: str) -> Any:
        """Explain from the events of the current run. The same log always gives the same text; nothing here asks a model unless
        `explain.narrate` is `llm`, and then only for the one-line version."""
        kb = service().kb
        events = current_run(list(hub.broadcaster.buffer))
        try:
            try:
                built: Explanation = build(events, key, policy=hub.policy, kb=kb)
            except KeyError:  # rolled out of the screen's buffer: the log file still has it
                built = build(current_run(await asyncio.to_thread(active_log, hub)), key, policy=hub.policy, kb=kb)
        except KeyError:
            raise HTTPException(404, f"nothing in this run to explain for {key}") from None
        if format == "md":
            return PlainTextResponse(to_markdown(built), media_type="text/markdown; charset=utf-8")
        narration = None
        if hub.models.explain.narrate == "llm":
            text, mode = await asyncio.to_thread(narrate, built, hub.narrator())
            narration = {"text": text, "mode": mode}
        return {**built.model_dump(mode="json"), "sentence": to_sentence(built), "narration": narration}

    @app.get("/api/decisions/{decision_id}/explanation")
    async def decision_explanation(decision_id: str, format: str = Query("json", pattern="^(json|md)$")) -> Any:
        return await explanation(explain_decision, decision_id, format)

    @app.get("/api/decisions/{decision_id}/prov")
    async def decision_prov(decision_id: str) -> Any:
        """The decision's explanation as W3C PROV-JSON."""
        from brain.explain.prov import to_prov

        events = current_run(list(hub.broadcaster.buffer))
        try:
            return to_prov(explain_decision(events, decision_id, policy=hub.policy, kb=service().kb))
        except KeyError:
            raise HTTPException(404, f"nothing in this run to explain for {decision_id}") from None

    @app.get("/api/held/{event_id}/explanation")
    async def held_explanation(event_id: str, format: str = Query("json", pattern="^(json|md)$")) -> Any:
        return await explanation(explain_held, event_id, format)

    @app.get("/api/incidents/{incident_id}/explanation")
    async def incident_explanation(incident_id: str, format: str = Query("json", pattern="^(json|md)$")) -> Any:
        return await explanation(explain_incident, incident_id, format)
