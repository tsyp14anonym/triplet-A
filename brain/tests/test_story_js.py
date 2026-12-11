"""The caption table the screen reads (`story.js`): every event of the four demo scenarios either gets one plain sentence or is left to the Details drawer."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RETIRED = ("forward model", "triage", "salience", "workspace", "reflex", "solver", "counterfactual", "undefined", "NaN", "[object")
node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

SCRIPT = """
const {storyOf, STEPS} = require(process.argv[1]);
const state = {zones: new Map([["zone-01", {name: "Harbour"}], ["zone-07", {name: "Downtown"}]])};
const out = [];
for (const file of process.argv.slice(2)) {
  for (const line of require("fs").readFileSync(file, "utf8").split("\\n").filter(Boolean)) {
    const e = JSON.parse(line);
    if (!e.type) continue;
    out.push({type: e.type, story: storyOf(e, state)});
  }
}
console.log(JSON.stringify({steps: STEPS, out}));
"""


def captions(*logs):
    run = subprocess.run(["node", "-e", SCRIPT, str(ROOT / "src/brain/api/static/story.js"), *map(str, logs)], capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


@node
def test_the_relay_has_five_steps_in_the_order_the_jury_is_told():
    assert captions(ROOT / "logs/canonical/t12.jsonl")["steps"] == ["Twin", "Guardian", "Brain", "Safety gate", "City"]


@node
def test_every_demo_event_gets_a_plain_sentence_or_nothing():
    logs = sorted((ROOT / "logs/canonical").glob("t??.jsonl"))
    out = captions(*logs)["out"]

    assert any(row["story"] for row in out)
    for row in out:
        story = row["story"]
        if story is None:
            continue
        assert story["layer"] in ("TWIN", "GUARDIAN", "BRAIN", "GATE", "CITY") and 0 <= story["step"] <= 4 and story["tone"] in ("go", "now", "hold")
        assert story["say"] and story["say"][0].isupper() and story["say"].endswith("."), story
        assert not any(word in story["say"].lower() for word in map(str.lower, RETIRED)), story
        assert story["why"] and story["why"][0].isupper() and story["why"].endswith("."), story
        assert not any(word in story["why"].lower() for word in map(str.lower, RETIRED)), story


@node
def test_a_held_call_reads_as_held_and_names_why():
    out = captions(ROOT / "logs/canonical/t13.jsonl")["out"]
    held = [row["story"] for row in out if row["type"] == "brain.action.blocked"]

    assert held and all(s["tone"] == "hold" and s["layer"] == "GATE" and s["step"] == 3 for s in held)
    said = [s["say"] for s in held]
    assert any("drainage pump" in s for s in said)  # no pump in this city
    assert any("the Guardian does not trust the water gauge in Harbour" in s for s in said)


@node
def test_a_guardian_that_goes_quiet_is_said_once_in_plain_words():
    out = captions(ROOT / "logs/canonical/t15.jsonl")["out"]
    quiet = [row["story"] for row in out if row["type"] == "brain.guardian.unavailable"]

    assert len(quiet) == 1 and quiet[0]["layer"] == "GUARDIAN" and quiet[0]["tone"] == "hold" and "stopped answering" in quiet[0]["say"]


@node
def test_an_event_nobody_wrote_a_caption_for_shows_nothing():
    out = captions(ROOT / "logs/canonical/t14.jsonl")["out"]

    assert next(row for row in out if row["type"] == "brain.workspace.released")["story"] is None


@node
def test_each_of_the_five_elements_has_a_job_the_screen_can_say():
    run = subprocess.run(["node", "-e", "const s = require(process.argv[1]); console.log(JSON.stringify({roles: s.ROLES, steps: s.STEPS}))", str(ROOT / "src/brain/api/static/story.js")], capture_output=True, text=True, check=True)
    data = json.loads(run.stdout)

    assert [r["name"] for r in data["roles"]] == data["steps"]
    assert all(len(r["job"]) <= 24 and r["long"].endswith(".") for r in data["roles"])


@node
def test_the_team_steps_each_say_who_does_what():
    out = captions(ROOT / "logs/canonical/t14.jsonl")["out"]
    said = {row["type"]: row["story"]["say"] for row in out if row["story"]}

    assert "Analyst" in said["brain.case.reviewed"] and "Tactician" in said["brain.options.prepared"] and "Chief" in said["brain.plan.verified"]
    assert "Code checks" in said["brain.perimeter.checked"]



def said(events, decisions=()):
    """What the screen says for these events, with the decisions it already holds."""
    script = """
    const {storyOf} = require(process.argv[1]);
    const [events, decisions] = JSON.parse(process.argv[2]);
    const state = {zones: new Map([["zone-01", {name: "Harbour"}]]), decisions: new Map(decisions.map(d => [d.id, d]))};
    console.log(JSON.stringify(events.map(([type, data]) => storyOf({type, data}, state).say)));
    """
    run = subprocess.run(["node", "-e", script, str(ROOT / "src/brain/api/static/story.js"), json.dumps([events, list(decisions)])], capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


@node
def test_units_coming_free_are_not_called_the_end_of_the_incident():
    out = said([["brain.units.released", {"units": [{"unit_id": "unit-f-01"}]}],
                ["brain.units.released", {"units": [{"unit_id": "unit-p-01", "recalled": True}, {"unit_id": "unit-p-02", "recalled": True}]}]])

    assert out == ["Fire engine 1 is free again.", "The Brain calls 2 units home."]


@node
def test_a_city_answer_names_what_changed():
    decisions = [{"id": "d1", "action": "set_valve_state", "params": {"state": "closed"}}, {"id": "d2", "action": "set_grid_connection", "params": {"state": "disconnected", "zone_id": "zone-01"}}]

    out = said([["brain.action.result", {"decision_id": "d1", "status": "set"}], ["brain.action.result", {"decision_id": "d2", "status": "set"}],
                ["brain.action.result", {"decision_id": "d3", "status": "set", "current_phase": "green"}]], decisions)

    assert out == ["The valve is closed.", "The power in Harbour is cut.", "The traffic signal turns green."]


@node
def test_a_refusal_is_said_without_message_ids():
    blocked = lambda check, reason: ["brain.action.blocked", {"check": check, "reason": reason, "would_have": "broadcast_alert", "params": {"zone_id": "zone-01"}}]

    out = said([blocked("trust_ref", "the Guardian judged wl-01-02#1 untrusted"), blocked("trust_ref", "the Guardian gave no verdict on call-INC-0001-R1#1796"),
                blocked("quarantine", "the Guardian has quarantined police-dispatch-05")])

    assert out == ["The Safety gate holds the order to warn Harbour: the Guardian does not trust the water gauge in Harbour.",
                   "The Safety gate holds the order to warn Harbour: the Guardian gave no verdict on the emergency call INC-0001-R1.",
                   "The Safety gate holds the order to warn Harbour: the Guardian has quarantined police station 5."]


@node
def test_an_ambulance_and_an_accident_take_an():
    out = said([["brain.incident.opened", {"type": "accident", "zone_id": "zone-01"}],
                ["brain.decision.made", {"action": "dispatch_unit", "params": {"unit_type": "ambulance", "zone_id": "zone-01"}}],
                ["brain.incident.opened", {"type": "flood", "zone_id": "zone-01"}]])

    assert out == ["The Brain opens an accident incident in Harbour.", "The Brain decides to send an ambulance to Harbour.", "The Brain opens a flood incident in Harbour."]


@node
def test_the_green_watch_is_told_in_plain_words(tmp_path):
    log = tmp_path / "green.jsonl"
    rows = [
        {"type": "brain.green.report", "data": {"sectors": [
            {"zone_id": "zone-01", "aqi": 118.0, "trend_aqi_per_min": 4.0, "seconds_to_smog": 480, "co2_index": 41},
            {"zone_id": "zone-07", "aqi": 64.0, "trend_aqi_per_min": None, "seconds_to_smog": None, "co2_index": None}]}},
        {"type": "brain.green.warned", "data": {"zone_id": "zone-01", "kind": "rising", "aqi": 80.0, "seconds_to_smog": 420}},
        {"type": "brain.green.warned", "data": {"zone_id": "zone-07", "kind": "level", "aqi": 105.0, "seconds_to_smog": None}},
    ]
    log.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")

    report, rising, level = (row["story"] for row in captions(log)["out"])

    for story in (report, rising, level):
        assert story["layer"] == "BRAIN" and story["say"][0].isupper() and story["say"].endswith(".") and story["why"].endswith("."), story
        assert not any(word in (story["say"] + story["why"]).lower() for word in [*map(str.lower, RETIRED), "nan", "undefined"]), story
    assert "Harbour" in report["say"] and "118" in report["say"] and "41" in report["say"] and "estimate" in report["say"]
    assert "Harbour" in rising["say"] and "7 minutes" in rising["say"]
    assert "Downtown" in level["say"] and "105" in level["say"] and "minute" not in level["say"]
