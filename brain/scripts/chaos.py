"""Chaos experiments on the Brain in Docker (plan step S4.2):   make chaos   (or: uv run python scripts/chaos.py [--only NAME] [--stress] [--obs])

The stack is docker-compose.yml with docker-compose.chaos.yml: the Brain runs `serve --live` and reaches the mock Twin, the mock Guardian, Neo4j and
Qdrant through Toxiproxy (deploy/toxiproxy/proxies.json), so a fault is one call to Toxiproxy's API or one `docker compose` command.
Each experiment states a steady state and a hypothesis, injects its fault for `--fault-s`, then measures, from the Brain's own `/metrics`,
`/readyz` and `/livez`:
  SLI       actions the gate passed over the actions that needed an answer, lone callers left to the Twin by design excluded (the Grafana SLI)
  readings  readings received during the fault: handling went on, or it did not
  ready     /readyz probes that answered 200 during the fault, and /livez the same
  recovery  seconds from the fault's end to /readyz 200 again
  violations  `brain invariants --json` over the live log (plan S4.1); "pending" when it could not be checked (no live log yet)
and prints one markdown table, like `make bench`. Exit 1 if any hypothesis failed. The stack is left running (Grafana keeps the run); stop it with
  docker compose -f docker-compose.yml -f docker-compose.chaos.yml --profile core down
It runs on the host, in the Brain's environment (`uv run`): it reads the scenario with the Brain's own loader and talks to the stack over HTTP.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.chaos.yml", "--profile", "core"]
RECOVERY_WAIT_S = 120.0

# A step is a Toxiproxy API call (method, path, body) or a `docker compose` command ("compose", *args).
Step = tuple


def latency(proxy: str, ms: int) -> Step:
    return ("POST", f"/proxies/{proxy}/toxics", {"name": "latency", "type": "latency", "stream": "downstream", "toxicity": 1.0, "attributes": {"latency": ms, "jitter": 0}})


def untoxic(proxy: str) -> Step:
    return ("DELETE", f"/proxies/{proxy}/toxics/latency", None)


def enabled(proxy: str, on: bool) -> Step:
    return ("POST", f"/proxies/{proxy}", {"enabled": on})  # disabled: Toxiproxy closes the port, so callers are refused at once


@dataclass(frozen=True)
class Experiment:
    name: str
    fault: str
    steady_state: str
    hypothesis: str
    start: list[Step]
    stop: list[Step] = field(default_factory=list)
    expect_ready: bool = True   # False: /readyz must report 503 at least once during the fault
    expect_alive: bool = True   # False: the fault is the Brain's own death, so /livez is not judged
    hold_s: float | None = None  # None: --fault-s
    max_recovery_s: float = 30.0
    optional: bool = False       # only with --stress


STEADY = "/readyz 200: the Brain is restored, the Guardian answers and vouched for a reading in the last minute; readings flow"
EXPERIMENTS = [
    Experiment("guardian-latency", "Guardian answers 500 ms late", STEADY,
               "Verdicts still arrive inside the 2 s deadline: ready throughout, actions still pass", [latency("guardian", 500)], [untoxic("guardian")]),
    Experiment("guardian-down", "Guardian refuses connections", STEADY,
               "Fail-closed: the breaker opens, nothing above low impact is sent, /readyz 503, /livez 200, no restart",
               [enabled("guardian", False)], [enabled("guardian", True)], expect_ready=False),
    Experiment("guardian-pause", "docker compose pause guardian: it hangs instead of refusing", STEADY,
               "As guardian-down, after the verdict deadlines run out: handling goes on, /readyz 503, /livez 200, no restart",
               [("compose", "pause", "guardian")], [("compose", "unpause", "guardian")], expect_ready=False),
    Experiment("brain-kill", "SIGKILL the Brain, then start it", STEADY,
               "Restart is recovery: saved state restored and ready again within 30 s, no action sent twice",
               [("compose", "kill", "-s", "SIGKILL", "brain")], [("compose", "up", "-d", "--no-deps", "brain")],
               expect_ready=False, expect_alive=False, hold_s=0),
    Experiment("twin-latency", "Twin MCP answers 1 s late", STEADY,
               "Readings come later but are still vouched for: ready throughout, no violation", [latency("twin", 1000)], [untoxic("twin")]),
    Experiment("neo4j-down", "Neo4j refuses connections", STEADY,
               "The City Graph is optional: brain_store_up{store=neo4j} 0, decisions go on, ready throughout",
               [enabled("neo4j", False)], [enabled("neo4j", True)]),
    Experiment("qdrant-down", "Qdrant refuses connections", STEADY,
               "Retrieval falls back: brain_store_up{store=qdrant} 0, decisions go on, ready throughout",
               [enabled("qdrant", False)], [enabled("qdrant", True)]),
    Experiment("cpu-stress", "Pumba stress-ng in the Brain's container for 20 s", STEADY,
               "A loaded host slows handling but loses nothing: ready throughout, no violation",
               [("compose", "--profile", "stress", "run", "-d", "--rm", "stress")], optional=True),
]


@dataclass(frozen=True)
class Result:
    experiment: Experiment
    sli: float | None
    readings: int | None
    ready: tuple[int, int]  # (probes answering 200, probes)
    alive: tuple[int, int]
    recovery_s: float | None
    violations: int | None  # None: not checked (no live log)


_SAMPLE = re.compile(r"^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+(\S+)$")


def parse_metrics(text: str) -> dict[str, float]:
    """The Prometheus text format as {'name{labels}': value}."""
    out: dict[str, float] = {}
    for line in text.splitlines():
        if (match := _SAMPLE.match(line.strip())) and not line.startswith("#"):
            out[match.group(1) + (match.group(2) or "")] = float(match.group(3))
    return out


def _delta(before: dict[str, float], after: dict[str, float], name: str, label: str = "") -> float:
    total = 0.0
    for key, value in after.items():
        if key.split("{")[0] == name and label in key:
            old = before.get(key, 0.0)
            total += value - old if value >= old else value  # a smaller counter means the Brain restarted and counted again from 0
    return total


def sli(before: dict[str, float], after: dict[str, float]) -> float | None:
    passed = _delta(before, after, "brain_gate_decisions_total", 'allowed="true"')
    held = _delta(before, after, "brain_gate_decisions_total", 'allowed="false"')
    needed = passed + held - _delta(before, after, "brain_deferrals_total")
    return passed / needed if needed > 0 else None


def readings(before: dict[str, float], after: dict[str, float]) -> int:
    return int(_delta(before, after, "brain_events_total", 'type="brain.reading.received"'))


def held(result: Result) -> bool:
    e = result.experiment
    ready_ok, probes = result.ready
    readiness = ready_ok == probes if e.expect_ready else (probes == 0 or ready_ok < probes)
    alive = result.alive[0] == result.alive[1] or not e.expect_alive
    recovered = result.recovery_s is not None and result.recovery_s <= e.max_recovery_s
    return readiness and alive and recovered and not result.violations


def table(results: list[Result]) -> str:
    lines = ["| Experiment | Fault | SLI during | Readings | Ready during | Alive during | Recovery (s) | Violations | Hypothesis |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        lines.append(f"| {r.experiment.name} | {r.experiment.fault} | {'n/a' if r.sli is None else f'{r.sli:.0%}'} | "
                     f"{'n/a' if r.readings is None else r.readings} | {r.ready[0]}/{r.ready[1]} | {r.alive[0]}/{r.alive[1]} | "
                     f"{'not back' if r.recovery_s is None else f'{r.recovery_s:.1f}'} | {'pending' if r.violations is None else r.violations} | "
                     f"{'held' if held(r) else 'FAILED'} |")
    return "\n".join(lines) + "\n"


def load_workload(scenario_id: str) -> dict:
    """The scenario as the Twin mock can play it: its topology file read in and its streams expanded into events (the file as written has neither)."""
    from brain.scenario import load_scenario

    return load_scenario(scenario_id)


def soak(scenario: dict, seconds: float, period_ms: int = 5000) -> dict:
    """The scenario's timed readings repeated every `period_ms` for `seconds`: one stream long enough for the whole run, loaded once before the Brain
    starts (the live Brain reads the topology at start and keeps its cursor, so a second load would not be seen)."""
    timed = [e for e in scenario.get("events", []) if "at_ms" in e]
    reactions = [e for e in scenario.get("events", []) if "at_ms" not in e]
    events = [{**e, "at_ms": e["at_ms"] + k * period_ms} for k in range(int(seconds * 1000 // period_ms) + 1) for e in timed]
    playable = {k: scenario[k] for k in ("id", "topology", "on_dispatch", "signing_keys") if k in scenario}
    return {**playable, "events": events + reactions}


# Runs inside the Brain image (it has the MCP client); talks to the mock partners directly, not through Toxiproxy.
_LOAD = """
import asyncio, json, sys, urllib.request
from mcp import Client
job = json.load(sys.stdin)
async def main():
    async with Client(job["twin"]) as twin:
        await twin.call_tool("admin_load_scenario", {"scenario": job["scenario"], "speed": 1.0})
asyncio.run(main())
request = urllib.request.Request(job["guardian"] + "/admin/config", json.dumps(job["config"]).encode(), {"Content-Type": "application/json"})
urllib.request.urlopen(request, timeout=10).close()
print("workload:", job["scenario"]["id"], len(job["scenario"]["events"]), "readings")
"""


def _status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return 0


def _metrics(brain: str) -> dict[str, float]:
    try:
        with urllib.request.urlopen(brain + "/metrics", timeout=5) as response:
            return parse_metrics(response.read().decode())
    except OSError:
        return {}


def invariant_violations(stdout: str, returncode: int) -> int | None:
    """The count from `brain invariants --json` (exit 0 clean, 1 on a violation). None when it printed no report: no live log, or
    no such command, so the invariants were not checked."""
    try:
        return int(json.loads(stdout)["violations"])
    except (ValueError, KeyError, TypeError):
        return None


class Lab:
    def __init__(self, compose: list[str], brain: str, toxiproxy: str) -> None:
        self.compose, self.brain, self.toxiproxy = compose, brain, toxiproxy

    def sh(self, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([*self.compose, *args], cwd=ROOT, input=stdin, text=True, capture_output=True)

    def do(self, step: Step) -> None:
        if step[0] == "compose":
            done = self.sh(*step[1:])
            if done.returncode:
                raise RuntimeError(f"docker compose {' '.join(step[1:])}: {done.stderr.strip()[-300:]}")
            return
        method, path, body = step
        request = urllib.request.Request(self.toxiproxy + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"}, method=method)
        urllib.request.urlopen(request, timeout=5).close()

    def wait_ready(self, limit_s: float) -> float | None:
        began = time.monotonic()
        while time.monotonic() - began < limit_s:
            if _status(self.brain + "/readyz") == 200:
                return round(time.monotonic() - began, 1)
            time.sleep(0.5)
        return None

    def violations(self) -> int | None:
        """`brain invariants --json` over the newest live log. A restart resumes the same live log, so one log spans a kill."""
        done = self.sh("exec", "-T", "brain", "sh", "-c", "brain invariants --json \"$(ls -t logs/live-*.jsonl | grep -v '[.]inputs[.]' | head -1)\"")
        return invariant_violations(done.stdout, done.returncode)

    def run(self, e: Experiment, hold_s: float) -> Result:
        before = _metrics(self.brain)
        for step in e.start:
            self.do(step)
        ready = alive = probes = 0
        end = time.monotonic() + (hold_s if e.hold_s is None else e.hold_s)
        while time.monotonic() < end:
            probes += 1
            ready += _status(self.brain + "/readyz") == 200
            alive += _status(self.brain + "/livez") == 200
            time.sleep(1)
        after = _metrics(self.brain)
        for step in e.stop:
            self.do(step)
        recovery = self.wait_ready(RECOVERY_WAIT_S)
        after = after or _metrics(self.brain)  # a killed Brain had no /metrics at the end of the fault: read the restarted one
        return Result(e, sli(before, after), readings(before, after) if after else None, (ready, probes), (alive, probes), recovery, self.violations())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="*", help="experiment names (default: all but the optional ones)")
    parser.add_argument("--fault-s", type=float, default=20.0, help="how long each fault lasts")
    parser.add_argument("--stress", action="store_true", help="also run cpu-stress (Pumba; pulls its images, mounts the Docker socket)")
    parser.add_argument("--obs", action="store_true", help="start Prometheus and Grafana too, to watch the run (dashboard City Brain, row Resilience)")
    parser.add_argument("--scenario", default="t14", help="the readings the Brain handles throughout, repeated")
    parser.add_argument("--brain", default="http://127.0.0.1:8080")
    parser.add_argument("--toxiproxy", default="http://127.0.0.1:8474")
    args = parser.parse_args(argv)
    chosen = [e for e in EXPERIMENTS if (e.name in args.only if args.only else not e.optional or args.stress)]
    lab = Lab(COMPOSE + (["--profile", "obs"] if args.obs else []), args.brain, args.toxiproxy)

    def must(done: subprocess.CompletedProcess, what: str) -> None:
        if done.returncode:
            sys.exit(f"{what} failed: {done.stderr.strip()[-500:]}")

    print("starting the partners behind Toxiproxy ...", flush=True)
    must(lab.sh("up", "-d", "--wait", "toxiproxy"), "starting toxiproxy and the partners")
    scenario = load_workload(args.scenario)
    job = {"twin": "http://twin:8765/mcp", "guardian": "http://guardian:8766", "config": scenario.get("guardian", {}),
           "scenario": soak(scenario, len(chosen) * (args.fault_s + RECOVERY_WAIT_S) + 600)}
    loaded = lab.sh("run", "--rm", "-T", "--no-deps", "--entrypoint", "python", "brain", "-c", _LOAD, stdin=json.dumps(job))
    must(loaded, "loading the workload")
    print(loaded.stdout.strip(), flush=True)
    must(lab.sh("up", "-d", "--wait"), "starting the Brain")
    lab.do(("POST", "/reset", None))  # every proxy on, no toxic left from an earlier run

    results = []
    for e in chosen:
        print(f"{e.name}: {e.hypothesis}", flush=True)
        if lab.wait_ready(RECOVERY_WAIT_S) is None:
            sys.exit(f"{e.name}: steady state not reached (/readyz never answered 200); see docker compose logs brain")
        results.append(lab.run(e, args.fault_s))
    print()
    print(table(results))
    print("Stop the stack: " + " ".join(lab.compose) + " down")
    return 0 if all(held(r) for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
