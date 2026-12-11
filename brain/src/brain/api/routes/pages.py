"""The page, its scripts, and the discovery routes: the agent card, the keys, the metrics and the health check."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from brain.contracts import CONTRACT_VERSION
from brain.observability import store_status
from brain.runtime import BrainService

if TYPE_CHECKING:
    from brain.api import Hub

STATIC = Path(__file__).resolve().parent.parent / "static"


def register(app: FastAPI, hub: Hub, service: Callable[[], BrainService], tool_registry: Any) -> None:
    if (STATIC / "index.html").exists():

        @app.get("/", include_in_schema=False)
        def dashboard() -> FileResponse:
            return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    @app.get("/canopy3d.js", include_in_schema=False)
    def canopy_module() -> FileResponse:
        return FileResponse(STATIC / "canopy3d.js", media_type="text/javascript", headers={"Cache-Control": "no-store"})

    @app.get("/story.js", include_in_schema=False)
    def story_js() -> FileResponse:
        return FileResponse(STATIC / "story.js", media_type="text/javascript", headers={"Cache-Control": "no-store"})

    @app.get("/gaterings.js", include_in_schema=False)
    def gate_rings_js() -> FileResponse:
        return FileResponse(STATIC / "gaterings.js", media_type="text/javascript", headers={"Cache-Control": "no-store"})

    @app.get("/api/redteam/replay")
    def redteam_replay() -> Any:
        """The last recorded red team run (`brain redteam --save`), for the screen to play back with R. Read only: the attacks are never
        run here, since a run in process changes the tokens in this process's environment while it lasts."""
        import json

        from brain import config
        from brain.redteam import REPLAY

        path = config.home() / REPLAY
        if not path.is_file():
            return JSONResponse({"error": "no_recording", "fix": "uv run brain redteam --save"}, status_code=404)
        record = json.loads(path.read_text(encoding="utf-8"))
        rows = [r for r in record.get("rows", []) if r.get("layer") != "config" and str(r.get("id", "")).startswith("A")]
        return {"ran_at": record.get("ran_at"), "how": record.get("how", ""), "recorded": True, "rows": rows}

    @app.get("/brainshell.js", include_in_schema=False)
    def brain_shell_module() -> FileResponse:
        return FileResponse(STATIC / "brainshell.js", media_type="text/javascript", headers={"Cache-Control": "no-store"})

    # The 3D canopy's library (three.js, MIT) is a pinned copy kept in the repo: the screen must work with no network.
    if (STATIC / "vendor").is_dir():
        app.mount("/vendor", StaticFiles(directory=STATIC / "vendor"), name="vendor")

    @app.get("/.well-known/agent-card.json")
    def agent_card() -> dict[str, Any]:
        """Discovery for other agents: what this Brain offers, how to call it, how to authenticate."""
        tools = [t for t in (tool_registry.list() if tool_registry else []) if t.source == "server"]
        return {
            "name": "City Brain", "version": app.version, "contract_version": CONTRACT_VERSION,
            "description": "The decision layer of a smart-city triplet. Brain-inspired: it models functions of a brain as engineering and is never described as conscious. These skills only read; only its gate can act.",
            "skills": [{"id": t.name, "description": t.doc, "scope": t.scope, "input_schema": t.input_schema} for t in tools],
            "endpoints": {"mcp": "/mcp" if tool_registry else None, "events": "/events", "schemas": "/schemas", "openapi": "/openapi.json", "interface_card": "INTERFACE.md"},
            "authentication": {"schemes": ["bearer"], "scopes": ["read", "analyse", "push", "approve", "admin"], "note": "required off loopback"},
            "status": "agreed",
        }

    @app.get("/.well-known/jwks.json")
    def jwks() -> dict[str, Any]:
        """The Brain's public signing keys (EdDSA), so a partner can verify its calls without a shared secret."""
        from brain.contracts.keyring import KeyRing

        return KeyRing.from_config(hub.partners.security.keys).jwks("brain")

    @app.get("/metrics", response_class=PlainTextResponse)
    def metrics() -> PlainTextResponse:
        """Prometheus text format, computed from the timeline (needs the read scope off loopback). The two gauges of what is open now are
        read from the running Brain, so they are right after a restart too."""
        live: dict[str, float] = {"loop_lag": hub.loop_lag.seconds()} if hub.loop_lag.samples else {}
        if (service := hub.service) is not None:
            live.update(open_incidents=sum(1 for i in service.triage.incidents.values() if i.status == "open"), units_out=len(service.store.units_out()))
            if callable(depth := getattr(service.twin, "inbox_depth", None)):
                live["twin_inbox"] = depth()
        handling = getattr(hub.service, "handling", None)
        return PlainTextResponse(hub.broadcaster.metrics.render(store_status(hub.partners.graph), live, handling), media_type="text/plain; version=0.0.4; charset=utf-8")

    @app.get("/livez")
    def livez() -> Any:
        """Liveness, for a container health check: the process answers and, in live mode, its reading task is still running. No partner
        is asked: a Guardian that is down makes the Brain not ready (`/readyz`), never not alive, since restarting it would not help."""
        task = hub.live_task
        if task is not None and task.done():
            failure = None if task.cancelled() else task.exception()
            why = "the reading task ended" + (f" with {type(failure).__name__}: {str(failure)[:200]}" if failure else "")
            return JSONResponse({"status": "dead", "why": why}, status_code=503)
        return {"status": "alive"}

    @app.get("/readyz")
    def readyz() -> Any:
        """Readiness, in live mode: the Brain has started (its saved state restored), the Guardian answers, and it vouched for a reading
        within `brain.ready_window_s`. With mock partners the Brain is ready as soon as it answers."""
        if hub.mocks != "none":
            return {"status": "ready", "mode": f"standalone ({hub.mocks} mocks)"}
        if hub.role == "standby":
            return JSONResponse({"status": "standby", "why": ["standby: another Brain leads; this one takes over if that one stops renewing its lock"]},
                                status_code=503)
        service, window = hub.service, hub.partners.brain.ready_window_s
        why = []
        if service is None or not service.started:
            why.append("not started: connecting to the partners or restoring the saved state")
        else:
            if not service.guardian_up:
                why.append("the Guardian is not answering: nothing medium or high impact can be sent")
            age = service.seconds_since_trusted()
            if age is None or age > window:
                why.append(f"no trusted verdict in the last {window:.0f} s")
        if why:
            return JSONResponse({"status": "not ready", "why": why}, status_code=503)
        return {"status": "ready"}

    @app.get("/leader")
    def leader() -> Any:
        """For a load balancer in front of a leader and a standby (Traefik, deploy/traefik/ha.yml): 200 on the Brain that acts, whatever
        the Guardian's state, so the Twin's pushes and the screen still reach it while it is not ready; 503 on the standby."""
        if hub.role == "standby":
            return JSONResponse({"status": "standby"}, status_code=503)
        return {"status": hub.role}

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok", "mode": "live" if hub.mocks == "none" else f"standalone ({hub.mocks} mocks)",
            "running": hub.running, "default_view": hub.partners.brain.default_view, "graph_backend": hub.partners.graph.backend,
            "team": "llm" if hub.models.team.llm else ("scripted" if hub.models.team.enabled else "off"),
            "departments": hub.models.team.departments,  # on: Fire, Ambulance and medical, Traffic control, Disaster response and Utilities have agent desks (Police has its own team)
            "events_buffered": len(hub.broadcaster.buffer), "dashboard": hub.partners.observability.dashboard_url,
        }
