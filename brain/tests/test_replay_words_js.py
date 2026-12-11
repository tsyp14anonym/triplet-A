"""The words the 3D view's two replays show: a decision told as a few plain scenes (`story.js`), and each recorded attack in
plain words (`gaterings.js`). Read by Node from the same files the page loads."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from brain.explain import explain_decision, explain_held

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "src/brain/api/static"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

JARGON = re.compile(r"salience|\bdec-\d|\binc-\d|verdict-\d|\bcit-\d|#\d|scripted:|inputs [0-9a-f]|\bPOL-\d")


def node(file: str, expression: str, value):
    script = f"const m = require(process.argv[1]); const v = JSON.parse(require('fs').readFileSync(0, 'utf8')); console.log(JSON.stringify({expression}));"
    done = subprocess.run(["node", "-e", script, str(STATIC / file)], input=json.dumps(value), capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def events(name):
    return [json.loads(line) for line in (ROOT / f"logs/canonical/{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


def steps(explanation):
    return [s.model_dump(mode="json") for s in explanation.steps]


def test_a_police_decision_is_told_as_a_short_story_in_plain_words():
    scenes = node("story.js", "m.scenes(v)", steps(explain_decision(events("t14"), "dec-0002")))
    titles = [s["title"] for s in scenes]

    assert titles == ["A report came in", "The Brain opened a case", "It chose who handles it", "More evidence came in", "It sized up a suspect",
                      "A team of agents made a plan", "The decision", "The safety gate checked it", "The city did it"]
    assert all(s["short"] and s["say"] and s["region"] for s in scenes)
    assert not [s["say"] for s in scenes if JARGON.search(s["say"])]
    assert "security camera" in scenes[0]["say"] and "can be trusted" in scenes[0]["say"]


def test_every_recorded_decision_and_hold_tells_in_plain_words():
    told = []
    for path in sorted((ROOT / "logs/canonical").glob("t??.jsonl")):
        log = events(path.stem)
        told += [steps(explain_decision(log, e["data"]["decision_id"])) for e in log if e["type"] == "brain.decision.made"]
        told += [steps(explain_held(log, e["id"])) for e in log if e["type"] == "brain.action.blocked"]
    scenes = [s for story in node("story.js", "v.map(m.scenes)", told) for s in story]

    assert len(told) > 20 and all(s["title"] and s["say"] for s in scenes)
    assert not sorted({s["say"] for s in scenes if JARGON.search(s["say"])})


def test_every_recorded_attack_has_plain_words():
    rows = json.loads((ROOT / "docs/baseline/redteam-replay.json").read_text(encoding="utf-8"))["rows"]
    told = node("gaterings.js", "v.map(r => m.plainAttack(m.attackOf(r)))", rows)

    assert [r["id"] for r, t in zip(rows, told) if not (t["title"] and t["why"]) or t["title"] == r["title"]] == []


def test_an_attack_that_got_through_is_never_described_as_blocked():
    told = node("gaterings.js", "m.plainAttack(m.attackOf(v))", {"id": "A1", "layer": "reading", "status": "fail", "title": "x", "detail": "it was accepted"})

    assert told["why"] == "It got through: it was accepted"
