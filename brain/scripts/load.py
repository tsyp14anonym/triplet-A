"""Load and soak (plan step S4.3): play a run's input journal into the Brain at fixed arrival rates and measure it.

Open arrival model: readings arrive on a timer whether or not the Brain kept up, so a slow Brain shows as queueing delay
instead of slowing the generator (no coordinated omission). The journal is a `*.inputs.jsonl` (a live run's, or a scenario's:
with `--scenario` it is recorded first). It is looped as often as needed: each pass shifts sequence numbers, stamps readings
and their recorded verdicts with the time of arrival, and signs the copy again with the Twin secret (the development one by default).
Actuator calls are answered with the journal's recorded answers, in turn.

Per rate (multiples of `--base-rate`, 18 readings/s by default, the live rate in the plan) it reports: per-reading handling
p50/p99 (arrival to handled, so it includes waiting in line) and service time, reading-to-decision and call-to-decision p50/p99,
event-loop lag (100 ms probe), what was left unhandled, process CPU and the host's load average and core count.
`--soak MINUTES` runs at one rate and samples RSS, the state file's size and loop lag over time.

    uv run python scripts/load.py --scenario t15 --rates 1,3,10 --seconds 20
    uv run python scripts/load.py --scenario t22 --calls --base-rate 25 --rates 1,2,4,6,8     # emergency calls a second
    uv run python scripts/load.py --journal logs/live-....inputs.jsonl --soak 60
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import resource
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from brain.config import ModelsConfig, PartnersConfig, Policy, secret
from brain.contracts import ActuatorCall, ActuatorResult, TrustVerdict
from brain.contracts.signing import sign
from brain.journal import Journal, read_journal
from brain.persistence import StateFile
from brain.ports import GuardianUnavailable, TwinError
from brain.replay import JournalTwin
from brain.runtime import BrainService
from brain.scenario import DEV_SECRETS, inproc_partners, load_scenario, run_scenario
from brain.timeline import Timeline


def _iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


class LoadTwin(JournalTwin):
    """The journal's Twin, but its readings come from a queue that the arrival timer fills."""

    def __init__(self, journal: Journal, twin_secret: str) -> None:
        super().__init__(journal, twin_secret)
        self.queue: asyncio.Queue[tuple[float, dict[str, Any]]] = asyncio.Queue()
        self.arrived: dict[str, float] = {}  # trace id -> arrival time
        self.handled: list[tuple[float, float]] = []  # (arrival to handled, service time), seconds
        self.stopping = False

    async def stream_readings(self) -> AsyncIterator[dict[str, Any]]:
        while not self.stopping:
            try:
                arrived, raw = await asyncio.wait_for(self.queue.get(), 0.2)
            except TimeoutError:
                continue
            started = time.perf_counter()
            yield raw
            done = time.perf_counter()  # the Brain asks for the next reading only once this one is handled and saved
            self.handled.append((done - arrived, done - started))

    async def call_actuator(self, call: ActuatorCall) -> ActuatorResult:
        queue = self._answers[(call.action, call.actuator_id)]
        if not queue:
            raise TwinError(f"no recorded answer for {call.action} on {call.actuator_id}")
        kind, payload = queue[0]
        queue.rotate(-1)  # answers are reused on every pass
        if kind == "error":
            raise TwinError(payload)
        return ActuatorResult.model_validate(payload)


class LoadGuardian:
    """The journal's verdicts, given for each pass's copy of a reading and dated from when it arrived."""

    def __init__(self, journal: Journal, ttl_s: float = 120.0) -> None:
        self._verdicts = {(r["sensor_id"], r["sequence_no"]): r.get("verdict") for r in journal.inputs if r["kind"] in ("verdict", "verdict_unavailable")}
        self.original: dict[tuple[str, int], tuple[str, int, int]] = {}  # (sensor, shifted seq) -> (sensor, recorded seq, pass)
        self._ttl = timedelta(seconds=ttl_s)

    async def get_verdict(self, reading: dict[str, Any], deadline_s: float) -> TrustVerdict:
        sensor, seq, run = self.original.get((reading.get("sensor_id"), reading.get("sequence_no")), (None, None, 0))
        recorded = self._verdicts.get((sensor, seq))
        if recorded is None:
            raise GuardianUnavailable(f"no verdict for {sensor}#{seq} in the journal")
        now = datetime.now(UTC)
        return TrustVerdict.model_validate({**recorded, "verdict_id": f"{recorded['verdict_id']}-p{run}",
                                            "reading_ref": {"sensor_id": reading["sensor_id"], "sequence_no": reading["sequence_no"]},
                                            "issued_at": _iso(now), "expires_at": _iso(now + self._ttl)})

    async def is_quarantined(self, device_id: str) -> bool:
        return False


def _record_journal(scenario_id: str, folder: Path) -> Path:
    """Run the scenario once in process and return the input journal it wrote."""
    models = ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}})
    result = asyncio.run(run_scenario(load_scenario(scenario_id), inproc_partners(), speed=0, timeout_s=60, models=models, log_dir=folder))
    return result.log_path.with_name(result.log_path.stem + ".inputs.jsonl")


def _spread(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    pick = lambda q: round(ordered[min(len(ordered) - 1, int(q * len(ordered)))] * 1000, 1)  # noqa: E731
    return {"count": len(values), "p50_ms": pick(0.5), "p99_ms": pick(0.99), "max_ms": round(ordered[-1] * 1000, 1)}


def _rss_mb() -> float:
    with open("/proc/self/status") as status:  # current RSS; ru_maxrss is only the peak
        for line in status:
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _file_mb(path: Path) -> float:
    return round(sum(p.stat().st_size for p in path.parent.glob(path.name + "*")) / 1e6, 2)


def host() -> dict[str, Any]:
    return {"cpus": os.cpu_count(), "loadavg": [round(x, 2) for x in os.getloadavg()], "machine": platform.machine(),
            "processor": platform.processor() or platform.machine(), "python": platform.python_version()}


async def play(journal: Journal, rate: float, seconds: float, state_path: Path | None = None,
               sample_s: float = 0.0, samples: list[dict[str, Any]] | None = None, calls_only: bool = False) -> dict[str, Any]:
    """Play the journal into a fresh Brain at `rate` readings a second for `seconds`, and measure it."""
    twin_secret = secret(PartnersConfig().twin.hmac_secret_env) or DEV_SECRETS["TWIN_HMAC_SECRET"]
    header = journal.header
    partners = PartnersConfig.model_validate(header["partners"]) if "partners" in header else PartnersConfig()
    partners.brain.episodes_dir = None
    twin, guardian = LoadTwin(journal, twin_secret), LoadGuardian(journal)
    events: list[tuple[float, Any]] = []

    class Clocked:  # every event with the moment it was emitted
        def write(self, event: Any) -> None:
            if event.type in ("brain.decision.made", "brain.action.blocked", "brain.reading.poison", "brain.reading.rejected"):
                events.append((time.perf_counter(), event))

    state = StateFile(state_path) if state_path is not None else None
    service = BrainService(partners, Policy.model_validate(header["policy"]), twin, guardian, Timeline([Clocked()]),
                           ModelsConfig.model_validate(header["models"]), state=state)
    await service.start()
    readings = [twin._envelope(r, twin_secret) for r in journal.inputs if r["kind"] == "reading"]
    if calls_only:
        readings = [r for r in readings if r.get("type") == "emergency_call"]
        if not readings:
            raise SystemExit("--calls: this journal has no emergency call (t22 has two)")
    span = max((r["sequence_no"] for r in readings), default=0) + 1
    calls: set[str] = set()
    lags: list[float] = []
    loop = asyncio.get_running_loop()
    stop_at = loop.time() + seconds

    async def probe() -> None:
        while True:
            before = loop.time()
            await asyncio.sleep(0.1)
            lags.append(loop.time() - before - 0.1)

    async def arrivals() -> None:
        start, n = time.perf_counter(), 0
        while loop.time() < stop_at:
            due = start + n / rate
            if (wait := due - time.perf_counter()) > 0:
                await asyncio.sleep(wait)
            run, original = divmod(n, len(readings))
            raw = readings[original]
            seq = raw["sequence_no"] + run * span
            guardian.original[(raw["sensor_id"], seq)] = (raw["sensor_id"], raw["sequence_no"], run)
            fresh = {"sequence_no": seq, "timestamp": _iso(datetime.now(UTC))}
            if calls_only:  # every arrival is a new caller, not the same call again
                fresh["value"] = {**raw["value"], "call_id": f"{raw['value']['call_id']}-{run}"}
            if calls_only:  # as on the city Twin, where each caller is a sensor of its own
                fresh["sensor_id"] = f"{raw['sensor_id']}-{run}"
                guardian.original[(fresh["sensor_id"], seq)] = (raw["sensor_id"], raw["sequence_no"], run)
            copy = sign({k: v for k, v in raw.items() if k != "provenance"} | fresh, twin_secret, "twin")
            sensor = fresh.get("sensor_id", raw["sensor_id"])
            arrived = time.perf_counter()
            twin.arrived[f"{sensor}:{seq}"] = arrived
            if raw.get("type") == "emergency_call":
                calls.add(f"{sensor}:{seq}")
            twin.queue.put_nowait((arrived, copy))
            n += 1
        twin.stopping = True

    async def sampler() -> None:
        while samples is not None and sample_s:
            await asyncio.sleep(sample_s)
            recent = lags[-int(sample_s * 10):]
            samples.append({"t_s": round(loop.time() - (stop_at - seconds)), "rss_mb": _rss_mb(),
                            "state_mb": _file_mb(state_path) if state_path else None, "handled": len(twin.handled),
                            "backlog": twin.queue.qsize(), "loop_lag_p99_ms": _spread(recent).get("p99_ms")})

    cpu_before, wall_before, load_before = time.process_time(), time.perf_counter(), os.getloadavg()[0]
    helpers = [asyncio.create_task(probe()), asyncio.create_task(sampler())]
    feeder = asyncio.create_task(arrivals())
    await service.run()
    await feeder
    for task in helpers:
        task.cancel()
    cpu, wall = time.process_time() - cpu_before, time.perf_counter() - wall_before
    if state is not None:
        state.close()

    first_outcome: dict[str, float] = {}
    for at, event in events:
        if event.type in ("brain.decision.made", "brain.action.blocked") and event.traceid in twin.arrived:
            first_outcome.setdefault(event.traceid, at)
    to_decision = {trace: at - twin.arrived[trace] for trace, at in first_outcome.items()}
    arrived = len(twin.arrived)
    return {
        "rate_per_s": rate, "seconds": seconds, "arrived": arrived, "handled": len(twin.handled), "backlog": arrived - len(twin.handled),
        "handling": _spread([h[0] for h in twin.handled]), "service": _spread([h[1] for h in twin.handled]),
        "reading_to_decision": _spread([v for k, v in to_decision.items() if k not in calls]),
        "call_to_decision": _spread([v for k, v in to_decision.items() if k in calls]),
        "loop_lag": {**_spread(lags), "late_share": round(sum(1 for x in lags if x > 0.05) / len(lags), 4) if lags else None},
        "poisoned": sum(1 for _, e in events if e.type == "brain.reading.poison"),
        "rejected": sum(1 for _, e in events if e.type == "brain.reading.rejected"),
        "cpu_share_of_one_core": round(cpu / wall, 2), "loadavg_1m": [round(load_before, 2), round(os.getloadavg()[0], 2)],
    }


def render(report: dict[str, Any]) -> str:
    h = report["host"]
    lines = [f"host: {h['cpus']} cores ({h['processor']}), load average {h['loadavg']}, Python {h['python']}; journal {report['journal']}"]
    if report.get("rates"):
        lines.append(f"{'rate/s':>7} {'arrived':>8} {'handled':>8} {'backlog':>8} {'p50 ms':>8} {'p99 ms':>8} {'svc p99':>8} "
                     f"{'dec p50':>8} {'dec p99':>8} {'lag p99':>8} {'cpu':>5}")
        for r in report["rates"]:
            dec = r["call_to_decision"] if r["call_to_decision"]["count"] else r["reading_to_decision"]
            lines.append(f"{r['rate_per_s']:>7.0f} {r['arrived']:>8} {r['handled']:>8} {r['backlog']:>8} {r['handling'].get('p50_ms', '-'):>8} "
                         f"{r['handling'].get('p99_ms', '-'):>8} {r['service'].get('p99_ms', '-'):>8} {dec.get('p50_ms', '-'):>8} "
                         f"{dec.get('p99_ms', '-'):>8} {r['loop_lag'].get('p99_ms', '-'):>8} {r['cpu_share_of_one_core']:>5}")
        if report.get("breakpoint") is not None:
            lines.append(f"breakpoint: handling p99 first passes 100 ms (or a backlog builds) at {report['breakpoint']} readings/s")
        else:
            lines.append("breakpoint: not reached at these rates (handling p99 < 100 ms, no backlog)")
    for s in report.get("soak", {}).get("samples", []):
        lines.append(f"  t={s['t_s']:>5} s  RSS {s['rss_mb']} MB  state {s['state_mb']} MB  handled {s['handled']}  backlog {s['backlog']}  loop lag p99 {s['loop_lag_p99_ms']} ms")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--journal", help="a *.inputs.jsonl input journal")
    source.add_argument("--scenario", default="t15", help="record this scenario's journal first and play that (default t15)")
    parser.add_argument("--base-rate", type=float, default=18.0, help="readings a second at 1x")
    parser.add_argument("--rates", default="1,3,10", help="multiples of the base rate")
    parser.add_argument("--seconds", type=float, default=20.0, help="how long each rate runs")
    parser.add_argument("--soak", type=float, metavar="MINUTES", help="instead: run at the base rate this long, sampling RSS, state size and loop lag")
    parser.add_argument("--sample", type=float, default=30.0, help="seconds between soak samples")
    parser.add_argument("--calls", action="store_true", help="play only the journal's emergency calls, each from a caller of its own")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    for name, value in DEV_SECRETS.items():
        os.environ.setdefault(name, value)

    with tempfile.TemporaryDirectory(prefix="brain-load-") as scratch:
        folder = Path(scratch)
        path = Path(args.journal) if args.journal else _record_journal(args.scenario, folder)
        journal = read_journal(path)
        report: dict[str, Any] = {"journal": str(path) if args.journal else f"scenario {args.scenario}", "host": host()}
        if args.soak:
            samples: list[dict[str, Any]] = []
            result = asyncio.run(play(journal, args.base_rate, args.soak * 60, folder / "state.sqlite", args.sample, samples, args.calls))
            report["soak"] = {"result": result, "samples": samples}
        else:
            report["rates"] = [asyncio.run(play(journal, args.base_rate * float(m), args.seconds, folder / f"state-{m}.sqlite", calls_only=args.calls))
                               for m in args.rates.split(",")]
            over = [r["rate_per_s"] for r in report["rates"] if r["handling"].get("p99_ms", 0) >= 100 or r["backlog"] > r["rate_per_s"]]
            report["breakpoint"] = over[0] if over else None
        report["host"]["loadavg_after"] = [round(x, 2) for x in os.getloadavg()]
    print(json.dumps(report, indent=2) if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
