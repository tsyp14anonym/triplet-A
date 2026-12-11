"""Restart-is-recovery, measured (S3.0): a Brain killed with SIGKILL twice comes back within the RTO and breaks no invariant."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "kill_loop.py"


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL")
def test_two_sigkills_recover_within_the_rto_with_no_violation(tmp_path):
    run = subprocess.run([sys.executable, str(SCRIPT), "--scenario", "t15", "--speed", "0.3", "--kills", "2", "--min", "0.3", "--max", "1.5",
                          "--workdir", str(tmp_path), "--json"], capture_output=True, text=True, timeout=240)
    report = json.loads(run.stdout)

    assert report["kills"] == 2 and [row["restored"] for row in report["lives"]][1:] == [True, True]
    assert report["missed_rto"] == 0 and report["rto_max_s"] < 30
    assert report["invariants"]["violations"] == 0, report["invariants"]["first"]
    assert run.returncode == 0
