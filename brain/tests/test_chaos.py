"""`make chaos` (plan step S4.2): the runner's pure parts and the override file, without Docker."""
import importlib.util
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("chaos", ROOT / "scripts" / "chaos.py")
chaos = sys.modules["chaos"] = importlib.util.module_from_spec(_spec)  # dataclasses look their module up by name
_spec.loader.exec_module(chaos)

METRICS_BEFORE = """# HELP brain_gate_decisions_total x
brain_gate_decisions_total{allowed="true",check="passed"} 10
brain_gate_decisions_total{allowed="false",check="evidence"} 4
brain_deferrals_total{reason="single_witness"} 2
brain_events_total{type="brain.reading.received"} 100
"""
METRICS_AFTER = """brain_gate_decisions_total{allowed="true",check="passed"} 16
brain_gate_decisions_total{allowed="false",check="evidence"} 6
brain_gate_decisions_total{allowed="false",check="verdict"} 2
brain_deferrals_total{reason="single_witness"} 3
brain_events_total{type="brain.reading.received"} 140
"""


def test_every_experiment_declares_its_steady_state_and_hypothesis():
    names = [e.name for e in chaos.EXPERIMENTS]
    assert len(names) == len(set(names))
    assert {"guardian-latency", "guardian-down", "guardian-pause", "brain-kill", "twin-latency", "cpu-stress"} <= set(names)
    for e in chaos.EXPERIMENTS:
        assert e.fault and e.steady_state and e.hypothesis, e.name
        assert e.start, e.name
    # The plan's two hypotheses that matter most: a paused Guardian makes the Brain not ready but alive, and a SIGKILL is survived.
    pause = next(e for e in chaos.EXPERIMENTS if e.name == "guardian-pause")
    assert pause.expect_ready is False and pause.expect_alive is True
    kill = next(e for e in chaos.EXPERIMENTS if e.name == "brain-kill")
    assert kill.expect_alive is False and kill.hold_s == 0
    assert next(e for e in chaos.EXPERIMENTS if e.name == "cpu-stress").optional


def test_toxiproxy_payloads_are_what_its_api_takes():
    assert chaos.latency("guardian", 500) == ("POST", "/proxies/guardian/toxics", {
        "name": "latency", "type": "latency", "stream": "downstream", "toxicity": 1.0, "attributes": {"latency": 500, "jitter": 0}})
    assert chaos.untoxic("guardian") == ("DELETE", "/proxies/guardian/toxics/latency", None)
    assert chaos.enabled("neo4j", False) == ("POST", "/proxies/neo4j", {"enabled": False})


def test_every_toxiproxy_step_names_a_proxy_that_exists():
    proxies = {p["name"] for p in json.loads((ROOT / "deploy/toxiproxy/proxies.json").read_text())}
    used = {step[1].split("/")[2] for e in chaos.EXPERIMENTS for step in e.start + e.stop if step[0] in ("POST", "DELETE")}
    assert used and used <= proxies


def test_the_sli_counts_answered_actions_over_the_ones_that_needed_one():
    before, after = chaos.parse_metrics(METRICS_BEFORE), chaos.parse_metrics(METRICS_AFTER)
    # 6 passed; 4 held; 1 of the held was a lone caller left to the Twin by design: 6 / (6 + 4 - 1)
    assert chaos.sli(before, after) == 6 / 9
    assert chaos.readings(before, after) == 40


def test_the_sli_survives_a_restart_and_says_so_when_nothing_was_decided():
    after_restart = chaos.parse_metrics('brain_gate_decisions_total{allowed="true",check="passed"} 3\n')
    assert chaos.sli(chaos.parse_metrics(METRICS_BEFORE), after_restart) == 1.0  # the counters began again at 0
    assert chaos.sli({}, {}) is None


def test_the_hypothesis_holds_only_when_every_part_does():
    pause = next(e for e in chaos.EXPERIMENTS if e.name == "guardian-pause")
    ok = chaos.Result(pause, sli=0.0, readings=12, ready=(0, 20), alive=(20, 20), recovery_s=4.0, violations=0)
    assert chaos.held(ok)
    assert not chaos.held(chaos.Result(pause, 0.0, 12, (20, 20), (20, 20), 4.0, 0))     # stayed ready with no Guardian
    assert not chaos.held(chaos.Result(pause, 0.0, 12, (0, 20), (19, 20), 4.0, 0))      # was restarted
    assert not chaos.held(chaos.Result(pause, 0.0, 12, (0, 20), (20, 20), None, 0))     # never came back
    assert not chaos.held(chaos.Result(pause, 0.0, 12, (0, 20), (20, 20), 4.0, 1))      # broke an invariant
    assert chaos.held(chaos.Result(pause, 0.0, 12, (0, 20), (20, 20), 4.0, None))       # invariants not checked (no live log): not a failure


def test_the_violations_are_read_from_brain_invariants_json():
    report = {"events": 372, "violations": 2, "by_invariant": {"I1": 2}, "first": []}
    assert chaos.invariant_violations(json.dumps(report, indent=2), 1) == 2
    assert chaos.invariant_violations(json.dumps({**report, "violations": 0}), 0) == 0
    assert chaos.invariant_violations("error: logs/x.jsonl is not a file", 1) is None  # no live log: not checked
    assert chaos.invariant_violations("", 2) is None


def test_the_table_reads_like_make_bench():
    pause = next(e for e in chaos.EXPERIMENTS if e.name == "guardian-pause")
    text = chaos.table([chaos.Result(pause, 0.5, 12, (0, 20), (20, 20), 4.0, None)])
    lines = text.splitlines()
    assert lines[0].startswith("| Experiment | Fault |") and lines[1].startswith("| --- |")
    assert "| guardian-pause |" in lines[2] and "50%" in lines[2] and "0/20" in lines[2] and "4.0" in lines[2]
    assert "pending" in lines[2] and "held" in lines[2]


def test_the_soak_repeats_a_scenario_long_enough_to_keep_the_brain_ready():
    scenario = {"id": "t", "topology": {"zones": []}, "events": [{"at_ms": 0, "sensor_id": "a"}, {"at_ms": 1500, "sensor_id": "b"},
                                                                  {"after_unit_state": "on_scene", "sensor_id": "c"}]}
    soaked = chaos.soak(scenario, seconds=10, period_ms=5000)
    timed = [e["at_ms"] for e in soaked["events"] if "at_ms" in e]
    assert timed == [0, 1500, 5000, 6500, 10000, 11500]
    assert sum("after_unit_state" in e for e in soaked["events"]) == 1  # a scripted reaction to a unit fires once
    assert soaked["topology"] == scenario["topology"] and set(soaked) <= {"id", "topology", "events", "on_dispatch", "signing_keys"}


COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
CHAOS = yaml.safe_load((ROOT / "docker-compose.chaos.yml").read_text())


def test_the_chaos_override_puts_every_partner_behind_toxiproxy():
    proxies = {p["name"]: p for p in json.loads((ROOT / "deploy/toxiproxy/proxies.json").read_text())}
    assert set(proxies) == {"guardian", "twin", "neo4j", "qdrant"}
    assert all(p["upstream"].split(":")[0] in COMPOSE["services"] for p in proxies.values())

    partners = yaml.safe_load((ROOT / "deploy/compose/partners.chaos.yaml").read_text())
    ports = {name: p["listen"].rsplit(":", 1)[1] for name, p in proxies.items()}
    assert partners["guardian"]["url"] == f"http://toxiproxy:{ports['guardian']}"
    assert partners["twin"]["url"] == f"http://toxiproxy:{ports['twin']}/mcp"
    assert partners["graph"]["uri"] == f"bolt://toxiproxy:{ports['neo4j']}"
    assert partners["graph"]["qdrant_url"] == f"http://toxiproxy:{ports['qdrant']}"

    brain = CHAOS["services"]["brain"]
    assert "--live" in brain["command"] and "deploy/compose/partners.chaos.yaml" in brain["command"]
    assert brain["depends_on"]["toxiproxy"]["condition"] == "service_healthy"
    for name, service in CHAOS["services"].items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), (name, port)
    assert CHAOS["services"]["stress"]["profiles"] == ["stress"]  # never started by `up`; the runner starts it on --stress


def test_make_chaos_runs_the_runner():
    assert "\n> uv run python scripts/chaos.py $(FLAGS)\n" in (ROOT / "Makefile").read_text()


def test_the_workload_the_twin_mock_is_loaded_with_has_its_topology_and_its_readings():
    # The scenario file names its topology by path and its readings as streams; the mock Twin takes neither, and a Brain that started on it died.
    workload = chaos.soak(chaos.load_workload("t14"), 60)

    assert isinstance(workload["topology"], dict) and workload["topology"]["zones"]
    assert workload["events"] and all("at_ms" in e or "sensor_id" in e for e in workload["events"])
    assert workload["events"][-1].get("at_ms", 0) >= 55_000, "repeated until the run's end"
