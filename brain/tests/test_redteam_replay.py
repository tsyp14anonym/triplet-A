"""The red team on the screen is a recording played back: `brain redteam --save` records a run with its time, and one read only route
serves it. The serving Brain never runs an attack (a run in process rewrites the token variables of its own process while it lasts)."""

import json
from pathlib import Path

import httpx
import pytest

from brain import redteam
from brain.api import Hub, create_app
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.conformance import Result

ROOT = Path(__file__).resolve().parent.parent
MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


@pytest.fixture
async def api(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIN_HOME", str(tmp_path))
    hub = Hub(PartnersConfig(), Policy(), MODELS, mocks="inproc", log_dir=tmp_path / "logs")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        yield client, tmp_path


def test_a_record_keeps_the_attacks_and_the_time_and_leaves_the_setting_warnings_out():
    results = [Result("A1", "reading", "a reading signed with the wrong key", "pass", "refused: signature_invalid"),
               Result("A8", "edge", "a request with no token", "fail", "answered 200", "require a token"),
               Result("A16", "edge", "a flood of requests", "skip", "run in process"),
               Result("W1", "config", "TLS is off", "warn", "not an attack: a setting")]

    record = redteam.replay_record(results, "2026-12-10T09:00:00+00:00", "brain redteam, run in process")

    assert record["ran_at"] == "2026-12-10T09:00:00+00:00" and record["how"] == "brain redteam, run in process"
    assert [r["id"] for r in record["rows"]] == ["A1", "A8", "A16"]
    assert record["counts"] == {"total": 3, "refused": 1, "through": 1, "not_run": 1}


async def test_the_route_serves_the_recording_read_only_and_without_the_warnings(api):
    client, home = api
    (home / "docs/baseline").mkdir(parents=True)
    rows = [{"id": "A1", "layer": "reading", "title": "t", "status": "pass", "detail": "refused: signature_invalid", "fix": ""},
            {"id": "W2", "layer": "config", "title": "twin.max_age_s is off", "status": "warn", "detail": "not an attack: a setting", "fix": ""}]
    (home / redteam.REPLAY).write_text(json.dumps({"ran_at": "2026-12-10T09:00:00+00:00", "how": "x", "rows": rows}), encoding="utf-8")

    answer = await client.get("/api/redteam/replay")

    assert answer.status_code == 200
    body = answer.json()
    assert body["recorded"] is True and body["ran_at"] == "2026-12-10T09:00:00+00:00" and [r["id"] for r in body["rows"]] == ["A1"]
    assert (await client.post("/api/redteam/replay")).status_code in (404, 405)  # nothing can start a run from here
    assert json.loads((home / redteam.REPLAY).read_text(encoding="utf-8"))["rows"] == rows  # reading it changed nothing


async def test_with_no_recording_the_route_says_how_to_make_one(api):
    client, _ = api

    answer = await client.get("/api/redteam/replay")

    assert answer.status_code == 404 and answer.json()["fix"] == "uv run brain redteam --save"


async def test_the_screen_loads_the_rings_and_r_plays_the_recording(api):
    import re

    client, _ = api
    page = (await client.get("/")).text
    module = (await client.get("/canopy3d.js")).text
    rings = await client.get("/gaterings.js")

    assert rings.status_code == 200 and "javascript" in rings.headers["content-type"] and re.findall(r"https?://[^\s\"')]+", rings.text) == []
    assert '<script src="/gaterings.js"></script>' in page and "window.canopy3d.toggleRedTeam()" in page
    assert "window.GATERINGS" in module and "function paintGate(" in module and 'fetch("/api/redteam/replay")' in module
    assert "a recorded run, played back" in module and "recorded ${" in module  # the panel never passes a recording off as live


def test_the_route_needs_only_the_read_scope():
    from brain.security import PUBLIC, scope_for

    assert scope_for("GET", "/api/redteam/replay") == "read" and "/api/redteam/replay" not in PUBLIC


def test_the_route_never_runs_the_attacks():
    source = (ROOT / "src/brain/api/routes/pages.py").read_text(encoding="utf-8")

    assert "run_in_process" not in source and "redteam.run(" not in source


def test_the_shipped_recording_is_a_full_run_with_its_time():
    record = json.loads((ROOT / redteam.REPLAY).read_text(encoding="utf-8"))

    assert record["ran_at"] and "run in process" in record["how"]
    assert [r["id"] for r in record["rows"]] == [f"A{n}" for n in range(1, 34)]
    assert {r["layer"] for r in record["rows"]} <= {"edge", "reading", "gate"}
    assert record["counts"]["total"] == 33 and record["counts"]["refused"] == sum(r["status"] == "pass" for r in record["rows"])


def test_save_records_the_run_where_the_route_reads_it(tmp_path, monkeypatch):
    from brain.cli import build_parser
    from brain.commands import trust

    monkeypatch.setenv("BRAIN_HOME", str(tmp_path))

    async def fake_run_in_process():
        return [Result("A1", "reading", "a reading signed with the wrong key", "pass", "refused: signature_invalid")]

    monkeypatch.setattr(redteam, "run_in_process", fake_run_in_process)
    args = build_parser().parse_args(["redteam", "--save"])

    assert trust.cmd_redteam(args) == 0
    record = json.loads((tmp_path / redteam.REPLAY).read_text(encoding="utf-8"))
    assert [r["id"] for r in record["rows"]] == ["A1"] and record["ran_at"].endswith("+00:00")
