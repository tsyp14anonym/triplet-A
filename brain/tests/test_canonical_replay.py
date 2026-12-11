"""The Test Book offers `brain replay logs/canonical/tNN.inputs.jsonl` as proof: every one of those commands has to say the same."""

from pathlib import Path

import pytest

from brain import replay as replaying
from brain.scenario import DEV_SECRETS
from brain.timeline import read_log

CANONICAL = Path(__file__).resolve().parents[1] / "logs" / "canonical"


@pytest.mark.parametrize("journal", sorted(CANONICAL.glob("t*.inputs.jsonl")), ids=lambda p: p.name.split(".")[0])
async def test_the_committed_log_replays_to_the_same_decisions_and_events(journal, monkeypatch):
    for name, value in DEV_SECRETS.items():
        monkeypatch.setenv(name, value)  # the committed logs are sealed with the development secrets

    events = await replaying.replay(journal)

    recorded = [{k: v for k, v in r.items() if k not in ("hash", "prevhash")} for r in read_log(journal.with_name(journal.name.replace(".inputs", "")))]
    difference = replaying.compare(events, recorded)
    assert difference.same, difference.first_difference
