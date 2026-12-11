"""Writes docs/asyncapi.yaml: the event feed (`GET /events`) as an AsyncAPI 3 description, one message per timeline event type.

    uv run python scripts/gen_asyncapi.py

The types are read from the source: `emit("brain.x.y", ...)`, the approval store's `_say("brain.x.y", ...)`, the sleep module's `_emit("kind")` (which
makes `brain.sleep.<kind>`), a `TimelineEvent(type="brain.x")`, the log-rotation constant and a conditional of two names. Anything else that is
emitted needs its pattern here, and tests/test_agent_card.py fails until it has one.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NAME = r"(brain\.[a-z_]+(?:\.[a-z_]+)+)"
PATTERNS = [
    rf'(?:\bemit|\b_say)\(\s*"{NAME}"',
    rf'TimelineEvent\(type="{NAME}"',
    rf'^ROTATED = "{NAME}"',
    rf'"{NAME}" if [^"\n]+ else "{NAME}"',  # a conditional of two names (plan verified or rejected)
]


def emitted_types() -> set[str]:
    types = set()
    for path in (ROOT / "src" / "brain").rglob("*.py"):
        text = path.read_text()
        for pattern in PATTERNS:
            for found in re.findall(pattern, text, re.M):
                types |= set(found) if isinstance(found, tuple) else {found}
        if path.name == "sleep.py":
            types |= {f"brain.sleep.{kind}" for kind in re.findall(r'\b_emit\("([a-z_.]+)"', text)}
    return types


def main() -> None:
    types = emitted_types() | {"brain.session.reset"}  # the last is made by the API, not through emit()
    spec = {
        "asyncapi": "3.0.0",
        "info": {"title": "City Brain event feed", "version": "2026-09-17", "description": "CloudEvents 1.0 over Server-Sent Events. Replays the run so far, then follows. Each event carries `traceid = <sensor_id>:<sequence_no>` of the reading that caused it."},
        "servers": {"brain": {"host": "localhost:8080", "protocol": "http", "description": "GET /events (text/event-stream)"}},
        "channels": {"events": {"address": "/events", "messages": {t: {"$ref": f"#/components/messages/{t}"} for t in sorted(types)}}},
        "operations": {"receiveEvents": {"action": "receive", "channel": {"$ref": "#/channels/events"}}},
        "components": {"messages": {t: {"name": t, "contentType": "application/json", "payload": {"$ref": "../contracts/schemas/TimelineEvent.schema.json"}} for t in sorted(types)}},
    }
    (ROOT / "docs" / "asyncapi.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
    print(f"wrote docs/asyncapi.yaml with {len(types)} event types")


if __name__ == "__main__":
    main()
