"""The operator's view of results: KPIs over the API, per-incident impact, `kpi --compare`, and explanations that outlive the screen's buffer."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest

from brain import config, kpi
from brain.api import Broadcaster, Hub, create_app
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.explain import explain_incident
from brain.explain.render import to_markdown
from tests.test_kpi import LOG, rec

MODELS = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})


@pytest.fixture
async def api(tmp_path):
    hub = Hub(PartnersConfig(), Policy(), MODELS, mocks="inproc", log_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(hub)), base_url="http://brain") as client:
        yield client, hub


def test_outcomes_count_what_was_sent_and_held_per_incident():
    got = kpi.outcomes(LOG + [rec(41.5, "brain.action.result", "inc-0001", decision_id="d", status="mutual_aid")])

    assert got["inc-0001"] == {"first_action_s": 1.2, "units": 1, "mutual_aid": 1, "held": 0, "deferred": False}
    assert got["inc-0002"]["deferred"] is True and got["inc-0002"]["held"] == 0 and got["inc-0002"]["first_action_s"] is None
    assert got["inc-0003"]["first_action_s"] == 12.0


async def test_the_api_serves_kpis_and_joins_the_outcome_to_each_incident_and_survives_buffer_rollover(api):
    client, hub = api
    await client.post("/api/scenarios/t14/run", params={"speed": 0})
    await hub.wait()

    numbers = (await client.get("/api/kpi")).json()
    assert numbers["counts"]["incidents_acted_on"] >= 1 and numbers["action_success"] == 1.0
    row = (await client.get("/api/incidents")).json()["incidents"][0]
    assert row["response"]["units"] >= 1 and row["response"]["first_action_s"] is not None

    live = hub.log_dir / "live-20261207T000000Z.jsonl"
    live.write_text("".join(json.dumps(e) + "\n" for e in hub.broadcaster.buffer))
    hub.broadcaster.buffer.clear()
    gone = (await client.get("/api/incidents/inc-0001/explanation")).json()
    assert gone["impact"]["baseline_s"] == 10 and gone["impact"]["units"] >= 1 and "lives" in gone["impact"]["baseline"]
    live.unlink()
    assert (await client.get("/api/incidents/inc-0001/explanation")).status_code == 404


async def test_the_impact_block_reports_time_to_first_action_and_labels_its_baseline(api):
    client, hub = api
    await client.post("/api/scenarios/t14/run", params={"speed": 0})
    await hub.wait()

    built = explain_incident(list(hub.broadcaster.buffer), "inc-0001")

    assert built.impact.minutes_to_first_action is not None and built.impact.units >= 1
    assert "## Impact" in to_markdown(built) and "Baseline: the Twin's own dispatcher answers a call after 10 s" in to_markdown(built)


FALLBACK = """\
12:00:00.000  TWIN → BRAIN        Reported INC-0001: fire
12:00:10.000  TWIN                INC-0001: No answer from the City Brain in 10 s: the twin's own dispatcher answers this call
12:00:25.000  TWIN                INC-0001: FIRE-1 dispatched (fire_suppression)
12:00:26.000  BRAIN → TWIN        Dispatch decision for INC-0001: FIRE-2 for INC-0001-R1
12:00:27.000  TWIN → BRAIN        Dispatch accepted: INC-0001-R1: already answered
"""


def test_compare_says_so_when_the_twin_logs_hold_too_little(tmp_path):
    (tmp_path / "a_INC-0001.log").write_text(FALLBACK)
    twin = kpi.twin_fallback(tmp_path)

    assert twin["fallback_answers"] == 1 and twin["first_action_s"] == [25.0] and (twin["brain_dispatches"], twin["too_late"]) == (1, 1)
    assert "not enough data" in "\n".join(kpi.compare(kpi.measure(LOG), twin))


def test_compare_sets_the_brain_against_enough_twin_answers(tmp_path):
    for n in range(3):
        (tmp_path / f"{n}_INC-000{n}.log").write_text(FALLBACK)

    text = "\n".join(kpi.compare(kpi.measure(LOG), kpi.twin_fallback(tmp_path)))

    assert "not enough" not in text and "K3 first action: Brain p50" in text and "3 of 3 Brain dispatches" in text


def test_routine_readings_do_not_push_the_outcomes_out_of_the_kpi_history():
    screen = Broadcaster(capacity=5)
    screen.publish({"type": "brain.action.result", "data": {}})
    screen.publish({"type": "brain.reading.received", "data": {"type": "emergency_call"}})
    for _ in range(50):
        screen.publish({"type": "brain.reading.received", "data": {"type": "traffic"}})
        screen.publish({"type": "brain.verdict.received", "data": {}})

    assert [r["type"] for r in screen.history] == ["brain.action.result", "brain.reading.received"]


def test_a_screen_opened_late_still_gets_the_city_layout():
    screen = Broadcaster(capacity=3)
    screen.publish({"type": "brain.started", "data": {"topology": {"zones": []}}})
    for _ in range(10):
        screen.publish({"type": "brain.reading.received", "data": {"type": "traffic"}})

    async def replayed():
        return [line async for line in screen.stream(follow=False)]

    sent = asyncio.run(replayed())
    assert "brain.started" in sent[0] and len(sent) == 4


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the screen's functions")
def test_the_screen_lists_what_the_guardian_did_not_trust():
    page = (Path(config.__file__).parent / "api" / "static" / "index.html").read_text()
    functions = page.split("/* doubt: begin */")[1].split("/* doubt: end */")[0]
    script = functions + """
    const d = { calls: new Map(), readings: new Map() };
    const call = { type: "emergency_call", sensor: "call-INC-0001-R1", zone: "Sector F" }, flood = { type: "water_level", sensor: "FLOOD-A.1", zone: "Sector A" };
    if (doubtText(d, {}) !== null) throw new Error("nothing doubted yet");
    doubted(d, call, { status: "unavailable", reasons: ["not_judged_by_guardian"] });
    for (let i = 0; i < 3; i++) doubted(d, flood, { status: "untrusted", reasons: ["sensor_malfunction", "standing_verdict"] });
    doubted(d, { type: "traffic", sensor: "TRAF-1" }, { status: "trusted", reasons: [] });
    console.log(JSON.stringify(doubtText(d, { water_level: "Water level" })));
    """
    said = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)

    assert said["summary"] == "Not trusted by the Guardian: 1 emergency call, 3 sensor readings"
    assert said["lines"] == ["Emergency call INC-0001-R1 in Sector F: the Guardian never judged it, so it cannot justify a dispatch", "Water level: 3 readings, sensor malfunction"]


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the screen's functions")
def test_the_end_of_a_run_gives_the_real_reason_something_was_not_done():
    page = (Path(config.__file__).parent / "api" / "static" / "index.html").read_text()
    functions = page.split("/* outcome: begin */")[1].split("/* outcome: end */")[0]
    cut = {"action": "set_grid_connection", "actuator_id": "grid-04", "params": {"state": "disconnected", "zone_id": "zone-04"}}
    early = {"type": "brain.action.blocked", "data": {"would_have": cut["action"], "actuator_id": "grid-04", "params": cut["params"], "check": "evidence"}}
    asked = {"type": "brain.approval.requested", "data": {"pending_id": "p1", **cut}}
    sent = [{"type": "brain.decision.made", "data": {"decision_id": "d1", **cut}}, {"type": "brain.action.result", "data": {"decision_id": "d1", "status": "set"}}]
    runs = {"denied": [early, asked, {"type": "brain.approval.denied", "data": {"pending_id": "p1"}}],
            "unanswered": [early, asked, {"type": "brain.approval.expired", "data": {"pending_id": "p1"}}],
            "approved": [early, asked, {"type": "brain.approval.granted", "data": {"pending_id": "p1"}}, *sent]}
    script = functions + """
    const words = { phrase: a => a, why: d => d.check, plural: (n, w) => `${n} ${w}${n === 1 ? "" : "s"}` };
    console.log(JSON.stringify(Object.fromEntries(Object.entries(JSON.parse(process.argv[1])).map(([k, v]) => [k, outcomeOf(v, words)]))));
    """
    out = json.loads(subprocess.run(["node", "-e", script, json.dumps(runs)], capture_output=True, text=True, check=True).stdout)

    assert out["denied"] == {"refused": 1, "text": "The Brain sent nothing to the city. Held back: set_grid_connection, because a person said no."}
    assert out["unanswered"]["text"].endswith("because nobody answered in time.")
    assert out["approved"] == {"refused": 0, "text": "The Brain cut power."}


@pytest.mark.skipif(shutil.which("node") is None, reason="node runs the screen's functions")
def test_a_call_held_until_the_second_caller_rang_is_not_still_shown_as_held():
    """The first call of an incident is one source; the next arrives milliseconds later and the unit is sent."""
    page = (Path(config.__file__).parent / "api" / "static" / "index.html").read_text()
    functions = page.split("/* hold: begin */")[1].split("/* hold: end */")[0]
    police = {"incident": "inc-0008", "action": "dispatch_unit", "actuator": "police-dispatch-POLICE-HQ"}
    held = {"kind": "held", "at": 1, **police}
    runs = {"sent_later": [held, {"kind": "decision", "at": 2, **police}],
            "another_incident": [held, {"kind": "decision", "at": 2, **police, "incident": "inc-0009"}]}
    script = functions + "console.log(JSON.stringify(Object.fromEntries(Object.entries(JSON.parse(process.argv[1])).map(([k, v]) => [k, openHold(v) || null]))));"
    out = json.loads(subprocess.run(["node", "-e", script, json.dumps(runs)], capture_output=True, text=True, check=True).stdout)

    assert out == {"sent_later": None, "another_incident": held}
