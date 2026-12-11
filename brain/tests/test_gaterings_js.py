"""The Gate's rings on the 3D screen (`gaterings.js`): eleven rings in the order the gate runs its checks, and a ring is lit only when the
event names it. Read by Node from the same file the page loads, over the canonical logs and the recorded red team run."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
GATERINGS = ROOT / "src/brain/api/static/gaterings.js"
node = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")

SCRIPT = """
const G = require(process.argv[1]);
const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify({
  checks: G.CHECKS.map(c => ({id: c.id, conditional: !!c.conditional})),
  paths: input.events.map(e => G.gatePath(e)),
  attacks: input.rows.map(r => G.attackOf(r)),
  tally: G.tally(input.rows),
}));
"""


def run(events=(), rows=()):
    done = subprocess.run(["node", "-e", SCRIPT, str(GATERINGS)], input=json.dumps({"events": list(events), "rows": list(rows)}),
                          capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def canonical(*names):
    files = [ROOT / f"logs/canonical/{n}.jsonl" for n in names] if names else sorted((ROOT / "logs/canonical").glob("t??.jsonl"))
    return [json.loads(line) for f in files for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]


def states(path):
    return [r["state"] for r in path["rings"]]


@node
def test_the_rings_are_the_gates_checks_in_the_order_the_gate_runs_them():
    source = (ROOT / "src/brain/gate/__init__.py").read_text(encoding="utf-8")
    order = re.findall(r'passed\.append\("(\w+)"\)', source)
    out = run()

    assert [c["id"] for c in out["checks"]] == order
    assert len(order) == 11
    # The two checks that run only when they apply are the ones the gate guards with a condition.
    assert [c["id"] for c in out["checks"] if c["conditional"]] == ["human_approval", "cooling"]


@node
def test_t13_lights_four_rings_and_stops_at_the_guardians_verdict():
    events = [e for e in canonical("t13") if e["type"] in ("brain.action.blocked", "brain.decision.made")]
    paths = run(events)["paths"]
    gate = [p for p in paths if p["stage"] == "gate"]

    assert gate and all(p["check"] == "trust_ref" and p["stop"] == 4 for p in gate)
    assert all(states(p) == ["pass"] * 4 + ["fail"] + ["unreached"] * 6 for p in gate)
    assert all("untrusted" in p["reason"] for p in gate)
    # The reflex found no pump: that hold is drawn at the reflex, short of the Gate, and lights no ring.
    reflex = [p for p in paths if p["stage"] == "reflex"]
    assert reflex and all(p["rings"] == [] and p["from"] == "reflex" and p["check"] == "resources" for p in reflex)


@node
def test_t15_passes_the_verdict_and_stops_at_the_evidence_ring():
    paths = run([e for e in canonical("t15") if e["type"] == "brain.action.blocked"])["paths"]
    held = [p for p in paths if p["stage"] == "gate"]

    assert [p["check"] for p in held] == ["evidence"]
    assert states(held[0]) == ["pass"] * 5 + ["fail"] + ["unreached"] * 5
    assert "needs 2 independent trusted sources, found 1" in held[0]["reason"]


@node
def test_every_ring_lit_in_every_demo_log_is_one_the_event_names():
    events = [e for e in canonical() if e["type"] in ("brain.action.blocked", "brain.decision.made")]
    paths = run(events)["paths"]
    order = [c["id"] for c in run()["checks"]]

    assert len(paths) == len(events) and any(p["outcome"] == "allowed" for p in paths) and any(p["stage"] != "gate" for p in paths)
    for event, path in zip(events, paths, strict=True):
        data = event["data"]
        listed = (data.get("gate") or {}).get("checks")
        if path["stage"] != "gate":  # a hold before the gate never reaches a ring
            assert data["stage"] in ("reflex", "team") and path["rings"] == []
            continue
        lit = [order[i] for i, s in enumerate(states(path)) if s == "pass"]
        assert lit == [c for c in order if c in listed]
        if event["type"] == "brain.decision.made":
            assert path["stop"] == -1 and "fail" not in states(path) and "wait" not in states(path)
            for ring in path["rings"]:  # a check that applies only sometimes and did not run is dim and says so
                if ring["id"] in ("human_approval", "cooling") and ring["id"] not in listed:
                    assert ring["state"] == "skip" and ring["note"] == "not needed"
        else:
            assert order[path["stop"]] == data["check"] and states(path)[path["stop"]] in ("fail", "wait")
    # An allowed call in these logs lists nine checks: the approval and the cooling gap did not apply.
    allowed = [p for p in paths if p["outcome"] == "allowed"]
    assert all(states(p).count("pass") == 9 and states(p).count("skip") == 2 for p in allowed)


@node
def test_a_call_waiting_for_a_person_waits_on_the_approval_ring():
    hold = next(e for e in canonical("t20") if e["type"] == "brain.action.blocked" and e["data"].get("check") == "human_approval")
    path = run([hold])["paths"][0]

    assert path["outcome"] == "waiting" and path["pending"] == hold["data"]["gate"]["pending_id"]
    assert states(path) == ["pass"] * 6 + ["wait"] + ["unreached"] * 4


@node
def test_an_old_event_with_no_list_lights_only_the_ring_that_refused():
    old = {"type": "brain.action.blocked", "data": {"stage": "gate", "check": "quarantine", "reason": "valve-01 is quarantined"}}
    no_stage = {"type": "brain.action.blocked", "data": {"check": "budget", "reason": "limit"}}
    allowed = {"type": "brain.decision.made", "data": {"action": "dispatch_unit", "tier": "reflex"}}
    paths = run([old, no_stage, allowed])["paths"]

    assert states(paths[0]) == ["unknown"] * 9 + ["fail", "unreached"]
    assert paths[1]["stage"] == "gate" and states(paths[1]) == ["unknown"] * 10 + ["fail"]
    assert paths[2]["outcome"] == "allowed" and set(states(paths[2])) == {"unknown"}  # allowed, but no ring is claimed


@node
def test_the_recorded_red_team_run_maps_each_attack_to_the_layer_that_refused_it():
    record = json.loads((ROOT / "docs/baseline/redteam-replay.json").read_text(encoding="utf-8"))
    rows = record["rows"] + [{"id": "W1", "layer": "config", "title": "TLS is off", "status": "warn", "detail": "not an attack: a setting"}]
    out = run(rows=rows)
    attacks = [a for a in out["attacks"] if a]

    assert [a["id"] for a in attacks] == [f"A{n}" for n in range(1, 34)]  # the warning is not drawn
    assert out["tally"] == {"total": 33, "refused": sum(r["status"] == "pass" for r in record["rows"]),
                            "through": sum(r["status"] == "fail" for r in record["rows"]), "notRun": sum(r["status"] == "skip" for r in record["rows"])}
    where = {"edge": "dome", "reading": "senses", "gate": "gate"}
    for row, attack in zip(record["rows"], attacks, strict=True):
        assert attack["at"] == where[row["layer"]]
        named = re.search(r"refused by (\w+)", row["detail"])
        assert attack["ring"] == (named.group(1) if row["layer"] == "gate" and named else None)


@node
def test_an_attack_that_got_through_or_did_not_run_is_counted_as_such():
    rows = [{"id": "A1", "layer": "reading", "title": "t", "status": "pass", "detail": "refused: signature_invalid"},
            {"id": "A8", "layer": "edge", "title": "t", "status": "fail", "detail": "answered 200"},
            {"id": "A16", "layer": "edge", "title": "t", "status": "skip", "detail": "needs the read token"},
            {"id": "A26", "layer": "gate", "title": "t", "status": "pass", "detail": "refused by evidence: no trusted cited reading"}]
    out = run(rows=rows)

    assert [a["outcome"] for a in out["attacks"]] == ["refused", "through", "not_run", "refused"]
    assert out["attacks"][3]["ring"] == "evidence"
    assert out["tally"] == {"total": 4, "refused": 2, "through": 1, "notRun": 1}
