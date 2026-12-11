"""`brain verify-log` is offered as the check on a saved run: an edited log must not pass it."""

from pathlib import Path

from brain.cli import build_parser
from brain.contracts import TimelineEvent
from brain.timeline import JsonlSink, verify_head

CANONICAL = Path(__file__).resolve().parents[1] / "logs" / "canonical" / "t13.jsonl"


def verify(path) -> int:
    args = build_parser().parse_args(["verify-log", str(path)])
    return args.handler(args)


def test_a_log_edited_by_hand_fails_and_says_where(tmp_path, capsys):
    edited = tmp_path / "edited.jsonl"
    text = CANONICAL.read_text(encoding="utf-8")
    assert '"status": "untrusted"' in text
    edited.write_text(text.replace('"status": "untrusted"', '"status": "trusted"', 1), encoding="utf-8")

    assert verify(CANONICAL) == 0
    assert verify(edited) == 1 and "record was modified" in capsys.readouterr().out


def test_a_head_is_not_called_forged_just_because_no_key_was_given_to_check_it(tmp_path, monkeypatch):
    monkeypatch.setenv("BRAIN_HMAC_SECRET", "k")
    log = tmp_path / "run.jsonl"
    sink = JsonlSink(log)
    sink.write(TimelineEvent(type="brain.started"))
    sink.close()

    assert verify_head(log, None)[0] == "unchecked" and verify_head(log, "another")[0] == "invalid" and verify_head(log, "k")[0] == "ok"
