"""Load and soak (S4.3): the script runs at a tiny rate for a few seconds and reports what the plan asks for."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "load.py"


def run(*argv):
    done = subprocess.run([sys.executable, str(SCRIPT), "--scenario", "t14", "--base-rate", "5", "--json", *argv],
                          capture_output=True, text=True, timeout=180)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_a_fixed_rate_run_reports_handling_decisions_lag_and_the_host():
    report = run("--rates", "1,2", "--seconds", "2")

    assert report["host"]["cpus"] and len(report["host"]["loadavg"]) == 3
    slow, fast = report["rates"]
    assert (slow["rate_per_s"], fast["rate_per_s"]) == (5, 10)
    assert slow["arrived"] >= 8 and slow["rejected"] == 0
    # What is still in line when the window closes is the report's `backlog`, by design: a host that is starved leaves one or two. Half must be done.
    assert slow["backlog"] == slow["arrived"] - slow["handled"] and slow["handled"] >= slow["arrived"] // 2
    assert slow["handling"]["p99_ms"] >= slow["handling"]["p50_ms"] > 0
    assert slow["reading_to_decision"]["count"] + slow["call_to_decision"]["count"] > 0
    assert slow["loop_lag"]["count"] > 0 and "cpu_share_of_one_core" in slow


def test_a_soak_samples_memory_state_size_and_loop_lag_over_time():
    report = run("--soak", "0.05", "--sample", "1")

    samples = report["soak"]["samples"]
    assert len(samples) >= 2
    assert all(s["rss_mb"] > 0 and s["state_mb"] > 0 and s["loop_lag_p99_ms"] is not None for s in samples)
