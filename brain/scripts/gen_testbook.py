"""Writes the triplet's ../TESTBOOK.md from the scenario files, in the fields the challenge text asks for.

    uv run python scripts/gen_testbook.py

ID, name, layers involved, description, trigger, expected Twin, expected Guardian, expected Brain, how to verify. Generated, so it cannot
drift from `scenarios/`; a test compares this output with the committed file.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def scenarios() -> list[dict]:
    from brain.scenario import load_raw_scenario  # resolves a scenario that points at another (`same_as`)

    files = sorted((ROOT / "scenarios").glob("t*.json"), key=lambda p: int(p.stem[1:]))
    return [{**load_raw_scenario(p.stem), "topology": None} for p in files]


def twin_line(s: dict) -> str:
    events = s.get("events", [])
    sensors = sorted({e["sensor_id"] for e in events if "sensor_id" in e} | {st["sensor_id"] for st in s.get("streams", []) if "sensor_id" in st})
    kinds = sorted({e["type"] for e in events if "type" in e} | {st["type"] for st in s.get("streams", []) if "type" in st})
    return f"Streams signed readings from {len(sensors)} sensor{'s' if len(sensors) != 1 else ''} ({', '.join(kinds)}); answers each actuator call."


def guardian_line(s: dict) -> str:
    guardian = s.get("guardian", {})
    overrides = guardian.get("overrides", {})
    parts = [f"Judges every reading `{guardian.get('default', 'trusted')}` by default, each within the Brain's 2 s verdict deadline"]
    if overrides:
        parts.append("except " + ", ".join(f"{k}: `{v}`" for k, v in overrides.items()))
    if guardian.get("quarantined"):
        parts.append("and reports " + ", ".join(guardian["quarantined"]) + " as quarantined")
    if guardian.get("down") or guardian.get("unavailable"):
        parts.append("and goes silent")
    if "guardian" in s.get("faults", {}):
        parts.append(f"and goes silent after {s['faults']['guardian']['after_verdicts']} verdicts")
    return " ".join(parts) + "."


def sections(level: str = "##", items: list[dict] | None = None) -> list[str]:
    """The demo scenarios by default; `items` for others, which have no key on the screen and no canonical log."""
    out: list[str] = []
    for n, s in enumerate(items or scenarios(), 1):
        expect = s.get("expect", {})
        name = s["id"]
        verify = (f"log file `logs/{name}-*.jsonl`; `uv run brain scenario {name} --inproc --speed 0` in `brain/` prints each check; `brain/tests/test_extra_scenarios.py`" if items else
                  f"Timeline screen (key `{n}`); log file `logs/{name}-*.jsonl`; `uv run brain scenario {name} --inproc --speed 0` prints each check; `uv run brain replay logs/canonical/{name}.inputs.jsonl` reproduces it")
        out += [f"{level} {name.upper()}: {s['name']}", "",
                "| Field | |", "| --- | --- |",
                f"| ID | {name.upper()} |", f"| Name | {s['name']} |", f"| Layers involved | {', '.join(s.get('layers', []))} |",
                f"| Description | {s.get('description', '')} |",
                f"| Trigger | `./scenarios/triggers/{name}.sh`, or `uv run brain scenario {name}` |",
                f"| Expected: Twin | {twin_line(s)} |", f"| Expected: Guardian | {guardian_line(s)} |",
                f"| Expected: Brain | {s.get('expected_brain', '')} |",
                f"| How to verify | {verify} |", ""]
        if expect.get("dispatched") is not None:
            out += [f"Checked: dispatched units {expect['dispatched'] or 'none'}; forbidden events {expect.get('forbidden_events', [])}.", ""]
    return out


def extras() -> list[dict]:
    from brain.scenario import load_raw_scenario

    return [{**load_raw_scenario(p.stem), "topology": None} for p in sorted((ROOT / "scenarios" / "extra").glob("t*.json"))]


COVERAGE = [  # interaction, what it shows, Guardian-team scenarios, Brain scenarios
    ("Twin → Brain", "The city runs normally and the Brain reacts correctly to real events", "", "T12, T14, T17, T18, T20 to T23, J2"),
    ("Twin → Guardian", "The Guardian recognizes healthy and unhealthy data", "G1 to G12", "T13"),
    ("Brain → Guardian", "Trust verdicts change decisions, and decisions stay safe", "G1 to G12", "T13, T14, T16"),
    ("All three", "The whole city works as one system, including when something goes wrong", "", "T15, T19, J1"),
]
JOINT = [  # the real layers together, from the run of 7 December (INTEGRATION.md)
    "### J1: An emergency call the Guardian has not judged", "",
    "| Field | |", "| --- | --- |",
    "| ID | J1 |", "| Name | An emergency call the Guardian has not judged |", "| Layers involved | Twin, Guardian, City Brain (all real) |",
    "| Description | The whole city runs. One rear-end collision is raised, and its emergency calls reach the Brain. |",
    "| Trigger | `./scenarios/triggers/j1.sh`, with the city already started by `./twin/run_control_room.sh` |",
    "| Expected: Twin | Raises the incident, pushes its calls to the Brain, and after 10 s without a unit its own dispatcher answers. |",
    "| Expected: Guardian | Judges the sensor readings it receives. It never receives the calls, so they have no verdict. |",
    "| Expected: Brain | Opens the incident and refuses the dispatch with check `trust_ref`. The screen lists each call under \"Not trusted by the Guardian\". |",
    "| How to verify | Brain screen `http://127.0.0.1:8790`; the Twin's run log in `logs/`. Kept example: `logs/j1-2026-12-07_12-52-24_INC-0001_rear-end-collision.log` and, with the refusal and its reason, `logs/j1-brain-20261207T115050Z.extract.jsonl` |", "",
    "This is the run of 7 December, before emergency calls had a verdict. Since 10 December the Twin sends each call to the Guardian (`INTEGRATION.md`).", "",
    "### J2: Four incidents on the real Twin, answered by the Brain", "",
    "| Field | |", "| --- | --- |",
    "| ID | J2 |", "| Name | Four incidents on the real Twin, answered by the Brain |", "| Layers involved | Twin and City Brain (real), the Brain's mock Guardian |",
    "| Description | A rear-end collision, a vehicle fire, a red-light collision and a building fire are raised on the real city, 25 s apart. |",
    "| Trigger | `./scenarios/triggers/j2.sh`, with the city already started by `brain/scripts/with_twin.sh` |",
    "| Expected: Twin | Pushes each incident's calls to the Brain, applies the units it names, and logs `Dispatch accepted`. |",
    "| Expected: Guardian | Mock: every reading and call is `trusted`. |",
    "| Expected: Brain | Sends police, fire, ambulance and tow units, naming the rule in each reason; holds a call with no free unit and later asks for mutual aid. |",
    "| How to verify | Brain screen `http://127.0.0.1:8080`; the Twin's run logs. Kept example: `logs/j2-*_INC-*.log` and `logs/j2-brain-20261207T105123Z.extract.jsonl` |", "",
    "In the kept run the Twin accepted 12 of the Brain's 15 dispatch actions and refused 3 (`no open ... call`: the Brain asked again for a call that was already answered or held). No call fell back to the Twin's own dispatcher.", "",
]
ROOT_HEAD = "Generated by `brain/scripts/gen_testbook.py`; do not edit by hand: change the generator and run `uv run python scripts/gen_testbook.py` in `brain/`."


def coverage() -> list[str]:
    return ["| Interaction | What it shows | Guardian-team scenarios | Brain-team scenarios |", "| --- | --- | --- | --- |",
            *[f"| {a} | {b} | {c or '-'} | {d} |" for a, b, c, d in COVERAGE], ""]


def render_root() -> str:
    guardian = (ROOT.parent / "guardian" / "docs" / "TESTBOOK.md").read_text(encoding="utf-8").rstrip().splitlines()  # the Guardian team's own matrix, as they wrote it
    return "\n".join([
        "# Test Book", "",
        "Taken together the scenarios test all three layers and every interaction between them. **J** scenarios run real layers together (J1 all three, J2 Twin and Brain), **T12 to T25** are the Brain team's against its mocks, **G1 to G12** are the Guardian team's. Each J and T scenario has a one-command trigger in `scenarios/triggers/` and a log in `logs/`.", "",
        ROOT_HEAD, "", "## Coverage", "", *coverage(),
        "## Joint scenarios (real layers)", "", *JOINT,
        "## Brain scenarios (T12 to T25)", "",
        "The Twin and Guardian here are the Brain's scripted mocks (`brain/mocks`), so a verdict is exactly what the scenario says.", "",
        *sections("###"), *sections("###", extras()),
        *guardian, "",
        "## Twin scenarios", "",
        "_`twin/README.md` refers to `scenarios/T01_rear_end_collision.sh`, which is not in the repository._", "",
    ])


if __name__ == "__main__":
    (ROOT.parent / "TESTBOOK.md").write_text(render_root(), encoding="utf-8")
    print("wrote ../TESTBOOK.md")
