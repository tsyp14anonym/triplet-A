"""Restart-is-recovery, measured (plan step S3.0): SIGKILL the Brain at random points and time how fast it is back.

The mock Twin and Guardian run as their own processes and outlive the Brain. The Brain runs as a child process on the
same composition root as `brain run` (`brain.live.run_live`), with one state file and one log dir for all its lives.
Each life is killed with SIGKILL a random time after it judged its first reading, then started again at once.

Per life it reports: seconds from spawn to `brain.started`, to `brain.state.restored`, and to the first reading judged
(`brain.verdict.received`): that last one is the RTO (target < 30 s). At the end it runs `brain invariants` (I1 to I5)
over the whole log and compares the Twin's own actuator log with the results the Brain logged (calls whose answer a
kill lost). Exit 1 on any violation or an RTO over the target.

    uv run python scripts/kill_loop.py --kills 10                     # t15 at a tenth of its speed
    uv run python scripts/kill_loop.py --scenario t14 --speed 1 --kills 3 --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from brain import invariants
from brain.adapters import McpTwinAdapter
from brain.config import ModelsConfig, PartnersConfig, Policy
from brain.contracts import TimelineEvent
from brain.scenario import DEV_SECRETS, load_scenario, spawned_partners
from brain.timeline import read_log

FAILED = {"rejected", "error"}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _records(log_dir: Path) -> list[dict]:
    return [r for path in sorted(log_dir.glob("live-*.jsonl")) if not path.name.endswith(".inputs.jsonl") for r in read_log(path)]


def _child(config_path: str) -> None:
    """One life of the Brain: `brain run` (SIGTERM ends it gracefully) with the partners in `config_path`, no Neo4j, hashing embeddings."""
    from brain.live import run_until_signalled

    partners = PartnersConfig.model_validate(json.loads(Path(config_path).read_text()))
    models = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
    asyncio.run(run_until_signalled(partners, Policy(), models, log_dir=Path(partners.brain.log_dir)))


async def _wait_for(log_dir: Path, offset: int, kind: str, after: str | None, deadline: float) -> float | None:
    """Wall time when an event of `kind` (after the first `after`) shows up past `offset` records, or None by the deadline."""
    while time.monotonic() < deadline:
        new = _records(log_dir)[offset:]
        start = next((i for i, r in enumerate(new) if r["type"] == after), None) if after else 0
        if start is not None and any(r["type"] == kind for r in new[start:]):
            return time.monotonic()
        await asyncio.sleep(0.05)
    return None


async def _scenario_done(twin_url: str) -> bool:
    async with McpTwinAdapter(twin_url) as twin:
        return bool((await twin.call_tool("list_readings", {"cursor": 10**9, "limit": 0})).get("scenario_done"))


async def kill_loop(scenario_id: str, speed: float, kills: int, seed: int, min_s: float, max_s: float, rto_s: float, workdir: Path) -> dict:
    rng = random.Random(seed)
    partners = PartnersConfig()
    partners.twin.url = f"http://127.0.0.1:{_free_port()}/mcp"
    partners.guardian.url = f"http://127.0.0.1:{_free_port()}"
    partners.graph.backend = "memory"
    partners.brain.state_file = str(workdir / "brain.sqlite")
    partners.brain.log_dir = str(workdir / "logs")
    log_dir = Path(partners.brain.log_dir)
    config_path = workdir / "partners.json"
    config_path.write_text(partners.model_dump_json())
    env = {**os.environ, **{k: os.environ.get(k, v) for k, v in DEV_SECRETS.items()}}
    os.environ.update(env)  # the mocks are spawned with this process's environment

    lives: list[dict] = []
    async with spawned_partners(partners) as (twin_url, guardian_client):
        scenario = load_scenario(scenario_id)
        await guardian_client.post("/admin/config", json=scenario.get("guardian", {}))
        async with McpTwinAdapter(twin_url) as admin:
            playable = {key: scenario[key] for key in ("id", "topology", "events", "on_dispatch", "signing_keys") if key in scenario}
            await admin.call_tool("admin_load_scenario", {"scenario": playable, "speed": speed})

        for life in range(kills + 1):
            offset = len(_records(log_dir))
            spawned = time.monotonic()
            child = subprocess.Popen([sys.executable, __file__, "--child", str(config_path)], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = spawned + rto_s * 2
            judged = await _wait_for(log_dir, offset, "brain.verdict.received", "brain.started", deadline)
            done = await _scenario_done(twin_url)
            row = {"life": life, "rto_s": round(judged - spawned, 2) if judged else None,
                   "restored": any(r["type"] == "brain.state.restored" for r in _records(log_dir)[offset:])}
            if judged is None:  # an RTO is only missed if there was a reading to judge
                row["missed"] = not done
            if life < kills and judged is not None and not done:
                await asyncio.sleep(rng.uniform(min_s, max_s))
                child.send_signal(signal.SIGKILL)
                row["killed_after_s"] = round(time.monotonic() - spawned, 2)
                child.wait()
                lives.append(row)
                continue
            lives.append(row)
            # The last life: let the scenario play out, then stop the Brain as an operator would.
            quiet_since, seen = time.monotonic(), len(_records(log_dir))
            while time.monotonic() - quiet_since < 3 and time.monotonic() < deadline + 120:
                await asyncio.sleep(0.5)
                now_seen = len(_records(log_dir))
                if now_seen != seen or not await _scenario_done(twin_url):
                    quiet_since, seen = time.monotonic(), now_seen
            child.send_signal(signal.SIGTERM)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
            break

        async with McpTwinAdapter(twin_url) as admin:
            twin_calls = (await admin.call_tool("admin_actuator_log"))["calls"]

    records = _records(log_dir)
    events = [TimelineEvent.model_validate(r) for r in records]
    violations = invariants.check(events, rto_s)
    logged = sum(1 for r in records if r["type"] == "brain.action.result" and r.get("data", {}).get("status") not in FAILED)
    twin_ok = sum(1 for c in twin_calls if c["result"].get("status") not in FAILED)
    rtos = [row["rto_s"] for row in lives if row["rto_s"] is not None]
    return {
        "scenario": scenario_id, "speed": speed, "seed": seed, "kills": sum(1 for row in lives if "killed_after_s" in row),
        "lives": lives, "rto_max_s": max(rtos) if rtos else None, "rto_target_s": rto_s,
        "missed_rto": sum(1 for row in lives if row.get("missed") or (row["rto_s"] or 0) > rto_s),
        "invariants": invariants.summary(events, violations),
        "twin_successes": twin_ok, "logged_successes": logged, "unlogged_successes": twin_ok - logged,
        "log_dir": str(log_dir),
    }


def render(report: dict) -> str:
    lines = [f"kill loop: {report['scenario']} at speed {report['speed']}, seed {report['seed']}, {report['kills']} SIGKILLs"]
    for row in report["lives"]:
        lines.append(f"  life {row['life']}: {'restored' if row['restored'] else 'fresh   '}  "
                     f"RTO {row['rto_s'] if row['rto_s'] is not None else 'none (no reading left)' if not row.get('missed') else 'MISSED'} s"
                     + (f"  killed after {row['killed_after_s']} s" if "killed_after_s" in row else "  (last, stopped)"))
    lines.append(f"RTO max {report['rto_max_s']} s (target < {report['rto_target_s']:.0f} s), {report['missed_rto']} lives missed it")
    lines.append(f"Twin successes {report['twin_successes']}, logged {report['logged_successes']}: {report['unlogged_successes']} answers lost to a kill")
    lines.append(invariants.render(report["invariants"]))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--child", help=argparse.SUPPRESS)
    parser.add_argument("--scenario", default="t15")
    parser.add_argument("--speed", type=float, default=0.1, help="playback speed of the mock Twin (0.1: t15's 9 s last 90 s)")
    parser.add_argument("--kills", type=int, default=10)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--min", type=float, default=0.5, help="shortest life after the first reading, seconds")
    parser.add_argument("--max", type=float, default=6.0, help="longest life after the first reading, seconds")
    parser.add_argument("--rto", type=float, default=30.0)
    parser.add_argument("--workdir", help="keep the state, logs and config here (default: a temporary folder)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if args.child:
        _child(args.child)
        return 0
    with tempfile.TemporaryDirectory(prefix="kill-loop-") as scratch:
        workdir = Path(args.workdir or scratch)
        workdir.mkdir(parents=True, exist_ok=True)
        report = asyncio.run(kill_loop(args.scenario, args.speed, args.kills, args.seed, args.min, args.max, args.rto, workdir))
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 1 if report["invariants"]["violations"] or report["missed_rto"] else 0


if __name__ == "__main__":
    sys.exit(main())
