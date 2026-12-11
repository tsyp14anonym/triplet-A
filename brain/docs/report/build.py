"""Part 2 of the Phase 2 report (the City Brain, five pages in the book's six subheadings), as a vector PDF.

    uv run python docs/report/build.py        # docs/report/report-part2-city-brain.pdf

Every figure is drawn here as SVG with the repository's icon set and the technology logos in docs/diagrams/logos/ (each logo belongs to its owner; none
implies endorsement). The numbers come from the repository: the Test Book, the suite, the load and kill scripts, real runs of t14 (timings), t13 and t15, and
the compose-city run of 9 December. Text marked with NEW is what changed since the Phase 1 edition.
"""

from __future__ import annotations

import base64
import html
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "docs" / "diagrams"))
import simple_diagrams  # noqa: E402,F401  (adds the extra icons to GLYPHS)
from logo_architecture import GLYPHS, incident_flow, logo_uri  # noqa: E402

FONTS = HERE / "fonts"  # Source Serif 4, Inter, IBM Plex Mono (OFL), see fonts/README.md
PART2 = HERE / "report-part2-city-brain.pdf"  # Part 2 alone, five pages, for the triplet's merged report

INK, INK2, MUTED, RULE, BOARD, STRIP = "#111417", "#3F464A", "#636B6F", "#AEB5AF", "#E6E9E4", "#FFFFFF"
BLUE, GOOD, WARN, BAD = "#1B49CF", "#18794A", "#A85F00", "#C0311E"
WASH = {BLUE: "#EEF2FC", GOOD: "#EAF4EE", WARN: "#FBF1E2", BAD: "#FBECE9", INK: "#F2F4F1", MUTED: "#F2F4F1"}
SANS, MONO = "Inter, sans-serif", "'IBM Plex Mono', monospace"


TRIPLET = "Triplet A"
TESTS = "1,609"  # 11 Dec: `pytest --collect-only`; 12 of them are skipped without a store or a broker


NEW = "<span class='pill new'>Phase 2</span>"  # marks what changed since the Phase 1 edition


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def T(x, y, s, size=11, weight=400, fill=INK, anchor="start", family=SANS, rotate=None) -> str:
    turn = f" transform='rotate({rotate} {x} {y})'" if rotate is not None else ""
    return f"<text x='{x}' y='{y}' font-size='{size}' font-weight='{weight}' fill='{fill}' text-anchor='{anchor}' font-family=\"{family}\"{turn}>{esc(s)}</text>"


def LINES(x, y, rows, size=10.5, gap=13.5, fill=INK2, anchor="start", weight=400, family=SANS) -> str:
    return "".join(T(x, y + i * gap, r, size, weight, fill, anchor, family) for i, r in enumerate(rows))


def R(x, y, w, h, fill=STRIP, stroke=INK, sw=1, r=7, dash=None) -> str:
    d = f" stroke-dasharray='{dash}'" if dash else ""
    return f"<rect x='{x}' y='{y}' width='{w}' height='{h}' rx='{r}' fill='{fill}' stroke='{stroke}' stroke-width='{sw}'{d}/>"


def ICON(name, cx, cy, size=24, color=BLUE, sw=2.6) -> str:
    k = size / 48
    return (f"<g transform='translate({cx - size / 2:.1f} {cy - size / 2:.1f}) scale({k:.3f})' fill='none' stroke='{color}' stroke-width='{sw}' "
            f"stroke-linecap='round' stroke-linejoin='round'>{GLYPHS[name]}</g>")


def BADGE(name, cx, cy, size=34, color=BLUE) -> str:
    return f"<circle cx='{cx}' cy='{cy}' r='{size / 2}' fill='{WASH.get(color, '#F2F4F1')}' stroke='{color}' stroke-width='1.3'/>" + ICON(name, cx, cy, size * 0.62, color)


def LOGO(name, x, y, h=18) -> tuple[str, float]:
    uri, ratio = logo_uri(name)
    w = h * ratio
    tile = R(x, y, w + 8, h + 8, STRIP, "#D5DCE1", 1, 4)
    return tile + f"<image href='{uri}' x='{x + 4}' y='{y + 4}' width='{w:.1f}' height='{h}' preserveAspectRatio='xMidYMid meet'/>", w + 8


def LOGOS(names, x, y, h=16, gap=4) -> str:
    out, cx = [], x
    for n in names:
        s, w = LOGO(n, cx, y, h)
        out.append(s)
        cx += w + gap
    return "".join(out)


def NODE(x, y, w, h, title, sub=(), icon=None, tone=BLUE, logos=(), accent=False, dashed=False) -> str:
    out = [R(x, y, w, h, WASH.get(tone, STRIP) if accent else STRIP, tone, 2 if accent else 1.2, 7, "4 3" if dashed else None)]
    tx = x + 10
    if icon:
        out.append(ICON(icon, x + 20, y + 20, 20, tone))
        tx = x + 36
    out.append(T(tx, y + 24, title, 11, 700, tone if accent else INK))
    out.append(LINES(x + 10, y + 42, sub, 9.3, 12, INK2))
    if logos:
        total = sum(logo_uri(n)[1] * 14 + 12 for n in logos)
        out.append(LOGOS(logos, x + w - 8 - total, y + 8, 14, 4) if w >= 300 else LOGOS(logos, x + 10, y + h - 26, 14, 4))
    return "".join(out)


_MARK: set[str] = set()


def ARROW(points, tone=INK, label=None, lx=None, ly=None, dash=None, width=1.4, both=False, anchor="middle", size=9.5) -> str:
    _MARK.add(tone)
    d = "M" + "L".join(f"{x} {y}" for x, y in points)
    ends = f" marker-end='url(#m{tone[1:]})'" + (f" marker-start='url(#m{tone[1:]})'" if both else "")
    dd = f" stroke-dasharray='{dash}'" if dash else ""
    out = f"<path d='{d}' fill='none' stroke='{tone}' stroke-width='{width}'{dd}{ends}/>"
    if label:
        out += T(lx, ly, label, size, 400, tone, anchor)
    return out


def SVG(w, h, body, label) -> str:
    tones = [BLUE, GOOD, WARN, BAD, INK, MUTED]
    defs = "".join(f"<marker id='m{t[1:]}' viewBox='0 0 10 10' refX='9' refY='5' markerWidth='6.5' markerHeight='6.5' orient='auto-start-reverse'>"
                   f"<path d='M0 0L10 5L0 10z' fill='{t}'/></marker>" for t in tones)
    return f"<svg viewBox='0 0 {w} {h}' role='img' aria-label='{esc(label)}' xmlns='http://www.w3.org/2000/svg'><defs>{defs}</defs>{body}</svg>"


# --------------------------------------------------------------------------------------------------- figure 1


def fig_architecture() -> str:
    b = []
    # Twin
    b.append(R(0, 30, 150, 624, STRIP, INK, 1.4, 9, "5 3"))
    b.append(BADGE("city", 75, 64, 38, MUTED) + T(75, 100, "Twin", 13, 700, INK, "middle") + T(75, 113, "a simulated city", 9.5, 400, MUTED, "middle"))
    b.append(T(14, 150, "sends, signed", 9.5, 700, MUTED))
    for i, (ic, t) in enumerate((("camera", "traffic camera"), ("drop", "water level"), ("bolt", "power load"), ("waves", "air quality"), ("phone", "emergency call"), ("person", "citizen activity"), ("unit", "unit status"))):
        b.append(ICON(ic, 24, 172 + i * 28, 18, MUTED, 2.4) + T(40, 176 + i * 28, t, 10, 400, INK2))
    b.append(T(14, 394, "offers actuators", 9.5, 700, MUTED))
    for i, (ic, t) in enumerate((("unit", "dispatch_unit"), ("alert", "broadcast_alert"), ("signal", "set_signal_phase"), ("drop", "set_valve_state"), ("bolt", "set_grid_connection"))):
        b.append(ICON(ic, 24, 416 + i * 28, 18, BLUE, 2.4) + T(40, 420 + i * 28, t, 9.5, 400, INK2, family=MONO))
    # Guardian
    b.append(R(630, 130, 150, 262, STRIP, INK, 1.4, 9, "5 3"))
    b.append(BADGE("shield", 705, 164, 38, GOOD) + T(705, 200, "Guardian", 13, 700, INK, "middle") + T(705, 213, "trust and security", 9.5, 400, MUTED, "middle"))
    b.append(LINES(705, 246, ["a verdict on the", "readings it gets", "", "signed, on Kafka", "in this triplet", "", "REST for the", "mocks and other", "Guardians"], 10, 14, INK2, "middle"))
    # Brain frame
    b.append(R(190, 14, 420, 656, BOARD, INK, 2, 12))
    b.append(T(204, 34, "City Brain layer", 13, 700) + T(594, 34, "every arrow is an event on the timeline", 9, 400, MUTED, "end"))
    X1, X2, X3, W3, WF = 204, 332, 460, 126, 382
    y1, y2, y3, y4, yg, y6 = 46, 124, 232, 320, 436, 512
    b.append(NODE(X1, y1, WF, 62, "Ports and adapters", ["Twin: MCP over mutual TLS, HTTP, MQTT, Kafka. Guardian: Kafka or REST"], "plug", BLUE, ("modelcontextprotocol", "mqtt")))
    b.append(NODE(X1, y2, 120, 92, "Knowledge", ["39 procedures", "hybrid search"], "book", MUTED, ("qdrant",)))
    b.append(NODE(X2, y2, 120, 92, "City graph", ["zones, units,", "incidents"], "db", MUTED, ("neo4j", "networkx")))
    b.append(NODE(X3, y2, W3, 92, "Perception", ["signature, replay,", "demographics dropped"], "shield", GOOD))
    b.append(NODE(X1, y3, 120, 70, "Workspace", ["two incidents at a time;", "departments bid"], "eye", INK))
    b.append(NODE(X2, y3, 120, 70, "Triage", ["detectors open", "an incident"], "route", INK))
    b.append(NODE(X3, y3, W3, 70, "Forward models", ["prediction error,", "level forecast"], "dial", GOOD))
    b.append(NODE(X1, y4, 120, 100, "Reflex rules", ["milliseconds,", "no model"], "bolt", INK))
    b.append(NODE(X2, y4, 120, 100, "Teams", ["Police: 3 agents", "5 desks of two"], "agents", INK, ("langgraph", "groq")))
    b.append(NODE(X3, y4, W3, 100, "Solvers", ["dispatch, perimeter,", "shed, forecast,", "corridor"], "scale", WARN, ("ortools",)))
    b.append(NODE(X1, yg, WF, 62, "Safety gate: the only way out", ["11 checks, a person approves a valve or the grid"], "lock", BLUE, accent=True))
    b.append(NODE(X1, y6, 120, 82, "Memory", ["episodes, sleep,", "learned reflexes, tuning"], "loop", GOOD))
    b.append(NODE(X2, y6, 120, 82, "Log and why", ["hash-chained log,", "explanations"], "chain", MUTED, ("cloudevents",)))
    b.append(NODE(X3, y6, W3, 82, "Screen and API", ["timeline, 3D view,", "approvals, alerts"], "monitor", MUTED, ("fastapi",)))
    b.append(T(204, 626, "Model health: a rejected key or spent quota sends the teams to", 9.3, 400, INK2) + T(204, 639, "their scripted stand-ins at once. A person is asked when no playbook", 9.3, 400, INK2) + T(204, 652, "fits, an alarm is unknown, or an incident stalls.", 9.3, 400, INK2))
    # arrows
    b.append(ARROW([(150, 77), (204, 77)], INK, "readings", 170, 70, size=8.8))
    b.append(ARROW([(523, 108), (523, y2)], INK))
    b.append(ARROW([(586, 168), (630, 168)], GOOD, "verdict", 608, 161, both=True, size=8.8))
    b.append(ARROW([(460, 170), (452, 170)], INK))
    b.append(ARROW([(523, y2 + 92), (523, y3)], INK))
    b.append(ARROW([(460, y3 + 35), (452, y3 + 35)], GOOD))
    b.append(ARROW([(332, y3 + 35), (324, y3 + 35)], INK))
    b.append(ARROW([(264, y3 + 70), (264, y4)], INK))
    b.append(ARROW([(380, y3 + 70), (380, y4)], INK))
    b.append(ARROW([(523, y3 + 70), (523, y4)], WARN, dash="4 3"))
    b.append(ARROW([(460, y4 + 50), (452, y4 + 50)], WARN, dash="4 3"))
    b.append(ARROW([(264, y4 + 100), (264, yg)], BLUE, width=1.8))
    b.append(ARROW([(392, y4 + 100), (392, yg)], BLUE, width=1.8))
    b.append(ARROW([(392, yg + 62), (392, y6)], INK))
    b.append(ARROW([(332, y6 + 41), (324, y6 + 41)], GOOD, dash="4 3"))
    b.append(ARROW([(452, y6 + 41), (460, y6 + 41)], INK))
    b.append(ARROW([(204, yg + 31), (150, yg + 31)], BLUE, None, width=2) + T(170, yg + 16, "signed", 8.8, 400, BLUE, "middle") + T(170, yg + 26, "call", 8.8, 400, BLUE, "middle"))
    b.append(ARROW([(586, yg + 31), (705, yg + 31), (705, 392)], GOOD, "quarantined?", 646, yg + 24, both=True, size=8.8))
    b.append(ARROW([(204, y6 + 41), (197, y6 + 41), (197, y4 + 50), (204, y4 + 50)], GOOD, dash="4 3"))
    # legend
    ly = 686
    b.append(ARROW([(0, ly), (30, ly)], BLUE, width=2) + T(36, ly + 4, "signed calls", 10.5, 400, INK2))
    b.append(ARROW([(120, ly), (150, ly)], WARN, dash="4 3") + T(156, ly + 4, "solver answers go into the team's brief", 10.5, 400, INK2))
    b.append(ARROW([(380, ly), (410, ly)], GOOD, dash="4 3") + T(416, ly + 4, "learning and trust", 10.5, 400, INK2))
    b.append(ARROW([(540, ly), (570, ly)], INK) + T(576, ly + 4, "data", 10.5, 400, INK2))
    return SVG(780, 700, "".join(b), "Global architecture: Twin, City Brain and Guardian")



# --------------------------------------------------------------------------------------------------- Phase 2 figures: a call across the layers, secrets from Vault


def fig_call() -> str:
    """An emergency call through the three real layers, as measured in the compose city on 9 December."""
    b = []
    w, h, y1, y2, h2 = 160, 84, 18, 124, 64
    xs = (0, 206, 412, 620)
    b.append(NODE(xs[0], y1, w, h, "1  Twin: a call", ["a caller reports a crash;", "a signed reading call-<id>"], "phone", MUTED, ("modelcontextprotocol",)))
    b.append(NODE(xs[1], y1, w, h, "2  Guardian judges", ["stream jobs; one signed", "verdict per reading"], "shield", GOOD, ("apachekafka",)))
    b.append(NODE(xs[2], y1, w, h, "3  Brain: perception", ["signature checked; the", "verdict bound to the call"], "eye", BLUE, ("pydantic",)))
    b.append(NODE(xs[3], y1, w, h, "4  Brain: decide", ["triage, rules, team and", "solver; or a saved case"], "agents", BLUE, ("langgraph", "ortools")))
    b.append(NODE(xs[3], y2, w, h2, "5  Safety gate", ["eleven checks; trust_ref", "names the call's verdict"], "lock", WARN, accent=True))
    b.append(NODE(250, y2, 310, h2, "6  Actuation lane", ["each unit type sent at once, off the reading path;", "an advisory does not use the incident's budget"], "bolt", BLUE))
    b.append(NODE(xs[0], y2, w, h2, "7  Twin: units roll", ["ambulance, police and", "two tow trucks accepted"], "unit", MUTED, accent=True))
    for x0, tone, topic in ((xs[0] + w, INK, "telemetry-ingest"), (xs[1] + w, GOOD, "telemetry-confirmation")):
        b.append(ARROW([(x0, y1 + 30), (x0 + 46, y1 + 30)], tone) + T(x0 + 23, 10, f"Kafka {topic}, SASL_SSL", 8.4, 400, tone, "middle", MONO))
    b.append(ARROW([(xs[2] + w, y1 + 30), (xs[3], y1 + 30)], BLUE))
    b.append(ARROW([(xs[3] + w / 2, y1 + h), (xs[3] + w / 2, y2)], WARN, width=1.8))
    b.append(ARROW([(xs[3], y2 + 32), (560, y2 + 32)], WARN, width=1.8))
    b.append(ARROW([(250, y2 + 32), (xs[0] + w, y2 + 32)], BLUE, "dispatch_units", 205, y2 + 26, size=8.6) + T(205, y2 + 48, "MCP, mTLS", 8.4, 400, MUTED, "middle", MONO))
    # the time line, to scale: 0 to 11 s
    y0, x0, k = 226, 14, 68
    b.append(f"<path d='M{x0} {y0}H{x0 + 11 * k}' stroke='{INK}' stroke-width='1.2'/>")
    for t in range(12):
        b.append(f"<path d='M{x0 + t * k} {y0 - 3}V{y0 + 3}' stroke='{INK}' stroke-width='1'/>" + T(x0 + t * k, y0 + 15, f"{t} s", 8.4, 400, MUTED, "middle", MONO))
    b.append(R(x0 + 0.1 * k, y0 - 7, 0.9 * k, 14, WASH[BLUE], BLUE, 1, 3) + T(x0 + 0.1 * k, y0 - 12, "Brain decides, 0.1 to 1 s", 8.8, 700, BLUE))
    b.append(R(x0 + 4 * k, y0 - 7, 1 * k, 14, WASH[GOOD], GOOD, 1, 3) + T(x0 + 4.5 * k, y0 - 12, "units accepted, 4 to 5 s", 8.8, 700, GOOD, "middle"))
    b.append(f"<path d='M{x0 + 10 * k} {y0 - 18}V{y0 + 3}' stroke='{BAD}' stroke-width='1.6' stroke-dasharray='3 2'/>" + T(x0 + 10 * k - 4, y0 - 12, "the Twin would answer itself", 8.8, 700, BAD, "end"))
    return SVG(780, 246, "".join(b), "An emergency call across the Twin, the Guardian and the Brain, with measured times")


def fig_vault() -> str:
    b = []
    b.append(NODE(0, 0, 200, 86, "Guardian's Vault", ["holds the triplet's secrets;", "its rotator replaces them"], "key", GOOD, dashed=True))
    b.append(NODE(270, 0, 220, 86, "Brain's Vault Agent", ["logs in as brain-app; writes", "deploy/brain-vault/secrets/"], "key", BLUE))
    b.append(NODE(560, 0, 220, 86, "Brain's Kafka adapter", ["reads the files at each connection;", "keeps the previous JWE key"], "plug", BLUE, accent=True))
    b.append(ARROW([(200, 43), (270, 43)], GOOD, "AppRole", 235, 37, size=8.6) + T(235, 57, "≤ 30 s", 8.4, 400, MUTED, "middle", MONO))
    b.append(ARROW([(490, 43), (560, 43)], BLUE, "files", 525, 37, size=8.6) + T(525, 57, "0600", 8.4, 400, MUTED, "middle", MONO))
    return SVG(780, 90, "".join(b), "The Brain's secrets from Vault, used again after a rotation without a restart")


# --------------------------------------------------------------------------------------------------- figure 2




# --------------------------------------------------------------------------------------------------- the safety gate


def fig_gate() -> str:
    """The safety gate's eleven checks in the order gate/__init__.py runs them."""
    checks = [("schema", "not the contract"), ("capability", "Twin lacks the action"), ("allowlist", "wrong department"),
              ("incident open", "incident closed"), ("trust_ref", "no trusted verdict"), ("evidence", "too few sources"),
              ("approval", "valve or grid, unsigned"), ("idempotency", "already sent"), ("cooling gap", "driven too recently"),
              ("quarantine", "device quarantined"), ("budget", "too many actions")]
    b, w, step = [], 118, 132.4
    for i, (name, why) in enumerate(checks):
        x, y = (i % 6) * step, (i // 6) * 52
        b.append(R(x, y, w, 40, STRIP, WARN, 1.1, 6) + T(x + 8, y + 17, f"{i + 1}  {name}", 10.2, 700) + T(x + 8, y + 31, why, 9, 400, INK2))
        if i % 6 < 5:
            b.append(ARROW([(x + w, y + 20), (x + step, y + 20)], WARN))
    b.append(R(5 * step, 52, w, 40, WASH[GOOD], GOOD, 1.8, 6) + T(5 * step + w / 2, 69, "all pass:", 9.6, 400, INK2, "middle") + T(5 * step + w / 2, 83, "sign and send", 10.4, 700, GOOD, "middle"))
    return SVG(780, 94, "".join(b), "The safety gate's eleven checks")


# --------------------------------------------------------------------------------------------------- Phase 2: headline numbers, two Brains


def fig_highlights() -> str:
    """Measured on 11 December (scripts/load.py, scripts/kill_loop.py), 6 December (two Brains) and 9 December (real city)."""
    tiles = [("1,800", "new emergency calls", "a minute, none waiting"), ("540/s", "sensor readings,", "for 12 minutes"),
             ("1.5 s", "back after a crash,", "no answer lost"), ("2.2 s", "for a standby Brain", "to take over"),
             ("4–5 s", "from a call to units", "rolling in the real city")]
    b = []
    for i, (big, one, two) in enumerate(tiles):
        x = i * 158
        b.append(R(x, 1, 148, 66, WASH[BLUE], BLUE, 1.2, 8) + T(x + 74, 30, big, 22, 700, BLUE, "middle") + T(x + 74, 47, one, 9.6, 400, INK2, "middle") + T(x + 74, 59, two, 9.6, 400, INK2, "middle"))
    return SVG(780, 68, "".join(b), "Phase 2 in five numbers")


def fig_ha() -> str:
    b = []
    b.append(NODE(0, 44, 150, 66, "Twin", ["pushes each call;", "it is saved first"], "city", MUTED, dashed=True))
    b.append(NODE(200, 44, 150, 66, "Router", ["Traefik: to the", "Brain that leads"], "route", BLUE))
    b.append(NODE(410, 0, 170, 66, "Brain A: leader", ["reads, decides, acts;", "holds the leader lock"], "brain", GOOD, accent=True))
    b.append(NODE(410, 88, 170, 66, "Brain B: hot standby", ["acts on nothing until", "it gets the lock"], "brain", MUTED, dashed=True))
    b.append(NODE(630, 44, 150, 66, "Postgres", ["state, calls, unsent", "actions, the lock"], "db", BLUE))
    b.append(ARROW([(150, 77), (200, 77)], INK) + ARROW([(350, 66), (380, 66), (380, 33), (410, 33)], GOOD, width=1.8) + ARROW([(350, 88), (380, 88), (380, 121), (410, 121)], MUTED, dash="4 3"))
    b.append(ARROW([(580, 33), (605, 33), (605, 66), (630, 66)], GOOD, both=True) + ARROW([(580, 121), (605, 121), (605, 88), (630, 88)], MUTED, dash="4 3", both=True))
    b.append(T(495, 81, "A dies: B leads in 2.2 s", 9.6, 700, WARN, "middle"))
    return SVG(780, 156, "".join(b), "Two Brains: a leader and a hot standby over one state")


# --------------------------------------------------------------------------------------------------- figure 9 stack


def stack_table() -> str:
    """The stack grouped by job, each group with its logos and the reason for the choice."""
    rows = [
        (("python", "uv", "pydantic"), "Language and contracts", "Python 3.12, uv, Pydantic",
         "One language for rules, agents and solvers; locked builds; every message a typed model that validates itself."),
        (("langgraph", "langchain", "groq"), "Agents", "LangGraph, LangChain, Groq",
         "Graphs that pause, resume and checkpoint, as the agents and human approval need; a scripted team answers when no model is reachable."),
        (("ortools", "numpy", "networkx"), "Solvers", "OR-Tools, NumPy, NetworkX",
         "Proven solvers with a certificate for answers that must be exact; the Kalman forecast; the city graph in memory."),
        (("neo4j", "qdrant", "sqlite"), "Storage", "Neo4j, Qdrant, SQLite",
         "&ldquo;Why was this unit sent?&rdquo; in one graph query; hybrid search over 39 procedures; approvals and checkpoints. No decision waits on them."),
        (("modelcontextprotocol", "apachekafka", "fastapi", "cloudevents"), "Interfaces", "MCP, Kafka, FastAPI, CloudEvents",
         "MCP gives the Twin&rsquo;s tools schemas and discovery; Kafka is the triplet&rsquo;s shared broker for signed verdicts; SSE is one-way, replayable, library-free."),
        (("docker", "opentelemetry", "threedotjs", "pytest"), "Operations", "Docker, OpenTelemetry, three.js, pytest",
         f"One command starts the Brain and its stand-ins; spans follow a reading through every step; the screen works offline; {TESTS} tests."),
    ]
    out = []
    for logos, job, names, why in rows:
        imgs = "".join(f"<img src='{logo_uri(name)[0]}' alt='' style='height:4mm;width:{4 * min(logo_uri(name)[1], 3.2):.1f}mm'>" for name in logos)
        out.append(f"<tr><td><span class='logos'>{imgs}</span></td><td><b>{job}</b><br>{names}</td><td>{why}</td></tr>")
    return ("<table class='stack'><tr><th style='width:16%'></th><th style='width:24%'>Job and technology</th><th>Why</th></tr>"
            + "".join(out) + "</table>")




# --------------------------------------------------------------------------------------------------- the pages

CSS = """
@page{size:A4;margin:0}
*{box-sizing:border-box}
html,body{margin:0;background:#fff;color:#16191B;font:400 9.1pt/1.38 'Source Serif 4',Georgia,serif;font-kerning:normal}
.page{width:210mm;height:297mm;padding:12mm 15mm 13mm;position:relative;break-after:page;overflow:hidden}
.page:last-child{break-after:auto}
.top,.foot,h1,h2,h3,table,.cap,.meta{font-family:Inter,Arial,sans-serif}
.top{display:flex;justify-content:space-between;align-items:baseline;border-bottom:.5pt solid #16191B;padding-bottom:1.6mm;margin-bottom:5mm;font-size:7.4pt;color:#4A5156}
.top b{font-weight:600;color:#16191B}
.foot{position:absolute;left:15mm;right:15mm;bottom:6.5mm;display:flex;justify-content:space-between;font-size:7.4pt;color:#4A5156}
h1{font-size:17pt;font-weight:600;letter-spacing:-.01em;margin:0 0 1.2mm;line-height:1.15}
h2{font-size:11.5pt;font-weight:600;margin:5mm 0 1.6mm;line-height:1.2}
h3{font-size:9.6pt;font-weight:600;margin:3.4mm 0 1mm;line-height:1.25}
h4{font:600 8.6pt/1.25 Inter,Arial,sans-serif;color:#2B3134;margin:3mm 0 .8mm}
h1+h2,.top+h2{margin-top:0}
.meta{font-size:7.8pt;color:#4A5156;margin:0 0 4mm;line-height:1.45}
p{margin:0 0 2mm;hyphens:auto}
.lede{font-size:inherit}
svg{width:100%;height:auto;display:block;margin:2.5mm 0 1.5mm}
.cap{font-size:7.6pt;line-height:1.4;color:#3A4045;margin:0 0 3.5mm}
.cap b{font-weight:600;color:#16191B}
table{border-collapse:collapse;width:100%;font-size:7.7pt;line-height:1.38;margin:1.5mm 0 3mm;font-variant-numeric:tabular-nums;border-top:1pt solid #16191B;border-bottom:1pt solid #16191B}
th{text-align:left;font-weight:600;padding:1.2mm 1.6mm 1mm;border-bottom:.5pt solid #16191B;vertical-align:bottom}
td{padding:1mm 1.6mm;vertical-align:top;border-bottom:.4pt solid #DADDD9}
tr:last-child td{border-bottom:0}
code{font-family:'IBM Plex Mono',monospace;font-size:.86em;color:#2B3134}
table code{font-size:.92em}
.stack td{vertical-align:middle}.stack .logos{display:flex;gap:1.6mm;align-items:center}
pre.log{font:400 6.9pt/1.45 'IBM Plex Mono',monospace;color:#2B3134;margin:1.2mm 0 3mm;padding:1.8mm 2.4mm;border-left:.5pt solid #16191B;border-top:.5pt solid #DADDD9;border-bottom:.5pt solid #DADDD9;white-space:pre}
.gate,.goals{font-size:7.3pt}.goals td{padding:.8mm 1.6mm}.gate{font-size:7.3pt}.gate td{padding:.8mm 1.6mm}.gate td:first-child{color:#4A5156}.gate td:nth-child(2){font-weight:600;white-space:nowrap}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:6mm}
.rule{display:grid;grid-template-columns:7mm 1fr;gap:2mm;align-items:start;margin-bottom:1.6mm}
.rule svg{width:7mm;margin:0}.rule p{margin:0}
ol.items,ul.items{margin:1mm 0 2.5mm;padding-left:5mm}ol.items li,ul.items li{margin:0 0 1.2mm;padding-left:1mm}
@media screen{html,body{background:#CFD3D0}.page{margin:8mm auto;box-shadow:0 1px 6px rgba(17,20,23,.2);background:#fff}}
.pill{display:inline-block;font-size:7.4pt;font-weight:600;border:.5pt solid currentColor;padding:0 1.4mm;margin-right:1mm}
.pill.new{font:600 6.2pt/1.5 Inter,Arial,sans-serif;color:#1B49CF;background:#EEF2FC;border-color:#1B49CF;border-radius:1mm;padding:0 1mm;margin:0 0 0 1mm;vertical-align:.4mm;letter-spacing:.02em}
"""


def page(n: int, part: str, body: str, team: str = "City Brain team") -> str:
    return (f"<section class='page'><div class='top'><span><b>{TRIPLET}</b> · TSYP14 City Brain Convergence, Phase 2</span><span>{part}</span></div>{body}"
            f"<div class='foot'><span>{team}</span><span>{n}</span></div></section>")


LOGO_CSS = """
.lg{--panel:#fff;--fg:#111417;--muted:#3F464A;--line:#AEB5AF;--steel:#1B49CF;--ember:#A85F00;--wash:#F2F4F1;--body:Inter,Arial,sans-serif;--mono:'IBM Plex Mono',monospace}
.lg .card,.lg .card.new{fill:var(--panel);stroke:var(--line);stroke-width:1.4}.lg .card.partner{stroke-dasharray:6 4;stroke:var(--muted);fill:var(--wash)}
.lg .card.gate{stroke:var(--ember);stroke-width:2.6;fill:#FBF1E2}.lg .tile{fill:#fff;stroke:#D5DCE1;stroke-width:1}
.lg .glyph{fill:none;stroke:var(--steel);stroke-width:2.6;stroke-linecap:round;stroke-linejoin:round}.lg .frame{fill:none;stroke:var(--line);stroke-width:1.2;stroke-dasharray:2 5}
.lg .arrow{fill:none;stroke:var(--steel);stroke-width:1.8}.lg .arrow.ember{stroke:var(--ember)}.lg .headfill{fill:var(--steel)}.lg .headember{fill:var(--ember)}
.lg .t{font:700 17px var(--body);fill:var(--fg)}.lg .s{font:400 14px var(--body);fill:var(--muted)}.lg .an{font:400 11px var(--mono);fill:var(--steel)}
.lg .k{font:400 11.5px var(--mono);fill:var(--muted);letter-spacing:.04em}
"""


def logo_fig(svg: str, height: int, size: str = "") -> str:
    """One of docs/diagrams/logo_architecture.py's drawings, cut to its content (the drawings are 1240 wide with room to spare below)."""
    import re
    svg = re.sub(r'viewBox="[^"]*" width="\d+" height="\d+"', f'viewBox="0 0 1240 {height}"', svg, count=1)
    return f"<div class='lg {size}'>{svg}</div>"


def part2(n: int) -> list[str]:
    """Part 2, five pages in the six subheadings the book asks of every layer. n is the first page number."""
    p = []
    p.append(page(n, "Part 2 · The City Brain", f"""
<h1>2. The City Brain</h1>
<p class='meta'>Written by the City Brain team · repository folder <code>brain/</code> · key question: &ldquo;What should we do?&rdquo; · Phase 2 edition: what is new since Phase 1 is marked {NEW}</p>
<h2>2.1 Role and goals</h2>
<p>The Brain reads the Twin&rsquo;s live sensor readings and emergency calls, detects incidents (crimes, fires, accidents, jams, floods, grid overloads, poor air), checks the Guardian&rsquo;s verdict on whether each reading can be trusted, chooses a response and carries it out. Its goals: <b>act only on trusted data</b>, with one way out (the safety gate); <b>keep up with a busy city</b>; <b>keep running when a part fails</b>; and <b>ask a person</b> for the big calls. In Phase 2 it ran with the real Twin and Guardian (Figure 2.5), and was made to scale and to survive faults.</p>
{fig_highlights()}
<div style='width:64%;margin:0 auto'>{fig_architecture()}</div>
<p class='cap'><b>Figure 2.1.</b> The Brain&rsquo;s components. Readings enter through the adapters at the top and actions leave only through the gate. Amber dashes: a solver&rsquo;s answer enters a team&rsquo;s brief; green dashes: learning.</p>
<h3>What Phase 2 changed</h3>
<table class='goals'><tr><th style='width:24%'></th><th style='width:32%'>Phase 1</th><th>Phase 2</th></tr>
<tr><td>Emergency calls it can take</td><td>never measured</td><td><b>30 new calls a second</b> on one processor core (Table 2.2)</td></tr>
<tr><td>The Brain crashes</td><td>open cases and accepted calls forgotten</td><td>restored in <b>1.5 s</b>; no answer lost</td></tr>
<tr><td>The Brain&rsquo;s machine dies</td><td>the city had no Brain</td><td>a hot standby takes over in <b>2.2 s</b></td></tr>
<tr><td>The Guardian stops answering</td><td>every reading waited for it</td><td>a circuit breaker fails at once; still nothing unsafe is sent</td></tr>
<tr><td>The language model hangs</td><td>the plan was lost</td><td>the scripted team takes over by itself</td></tr>
<tr><td>The same incident again</td><td>the agents ran again</td><td>answered from the casebook, with <b>no model call</b></td></tr>
<tr><td>Beyond emergencies</td><td>none</td><td>a green watch: each sector&rsquo;s air, an early smog alert</td></tr>
<tr><td>Evidence</td><td>5 scenarios, 1,112 tests, 24 attacks refused</td><td><b>14 scenarios, {TESTS} tests, 33 attacks refused</b></td></tr></table>
<p>Every row can be run again. <code>scenarios/triggers/t14.sh</code> plays a scenario and leaves a log in <code>logs/</code>; <code>uv run brain redteam</code> and <code>uv run brain conformance</code> run the attacks and a partner check; <code>scripts/load.py</code> reproduces Table 2.2.</p>
"""))
    p.append(page(n + 1, "Part 2 · The City Brain", f"""
<h2>2.2 Architecture</h2>
<p>Figure 2.2 follows one reading through the components of Figure 2.1, from the Twin to an action and its explanation. Each card names the component, the technology that runs it and, in blue, the brain function that inspired it; the analogy guides the design, the Brain does not model a brain.</p>
<div style='width:86%;margin:0 auto'>{logo_fig(incident_flow(), 596)}</div>
<p class='cap'><b>Figure 2.2.</b> From a reading to a decision. Amber arrows lead to the gate: reflex proposals reach it at once, and the team&rsquo;s plan follows through the same gate. A plan the team makes the same way twice returns as a reflex after the sleep phase.</p>
<div class='cols'><div>
<h3>2.2.1 Incident detection</h3>
<p><b>Perception</b> checks the contract version, the signature where the link carries one, the sequence number and the value ranges, and refuses a bad reading with a code. <b>The Guardian&rsquo;s verdict</b> decides whether the reading may count. <b>Forward models</b> learn each sensor&rsquo;s normal range from trusted readings only; a reading far outside it waits for a second source, and a Kalman tracker forecasts when a river will reach the flood line. <b>Triage</b> opens, joins, closes and re-opens incidents (one long jam is one incident), and the <b>workspace</b> gives two at a time the team&rsquo;s attention, ranked by severity, trust, surprise and urgency.</p>
<p><b>The green watch</b>{NEW} reads each sector&rsquo;s air from trusted readings every minute, with its trend and a CO2 index estimated from traffic, and sends one early alert when a sector is heading for smog within 15 minutes. An alarm no department matches asks a person (<code>brain.human.needed</code>).</p>
</div><div>
<h3>2.2.2 Decision method</h3>
<p><b>Rules</b> (21, in seven packs) answer in milliseconds with no model. <b>Agent teams</b> weigh the case: for Police an Analyst, a Tactician and a Chief on LangGraph; the other departments use a two-role desk. By default the teams are scripted stand-ins; Groq models take their place with <code>--llm</code>, and the scripted team returns when a model fails. <b>Solvers</b> compute what should not be guessed: OR-Tools min-cost flow for dispatch, CP-SAT for a perimeter and for load shedding, Dijkstra for a green corridor, Kalman for floods. Their answers go into the agents&rsquo; brief.</p>
<p><b>The casebook</b>{NEW}: the sleep phase keeps each verified decision as a case; a close repeat (likeness 0.93 or more) reuses it without the agents, through the gate as usual, and says so on the timeline. Code verifies every plan (<code>verify_case</code>, <code>verify_plan</code>, <code>verify_desk</code>) before the gate.</p>
</div></div>
<h4>Departments</h4>
<table><tr><th style='width:16%'>Department</th><th style='width:14%'>Incidents</th><th>Acts through</th><th style='width:21%'>Reasoning</th></tr>
<tr><td>Police</td><td>crime</td><td><code>dispatch_unit</code> (pursuit, contain), <code>broadcast_alert</code>, <code>recall_unit</code></td><td>Analyst, Tactician, Chief</td></tr>
<tr><td>Fire, Ambulance</td><td>fire, accident</td><td><code>dispatch_unit</code>, <code>broadcast_alert</code></td><td>desk: Analyst, Chief</td></tr>
<tr><td>Traffic control</td><td>jam</td><td><code>set_signal_phase</code> (green; on the city Twin <code>favour_signals</code>); an advisory once a jam lasts</td><td>desk</td></tr>
<tr><td>Disaster response</td><td>flood</td><td><code>broadcast_alert</code>, <code>set_pump_state</code>, <code>set_valve_state</code> (approved)</td><td>desk</td></tr>
<tr><td>Utilities</td><td>overload, air</td><td><code>broadcast_alert</code> (also the air alert), <code>set_grid_connection</code> (approved)</td><td>desk</td></tr></table>
<p>A department is three files (detectors and actuators, reflex rules, a playbook): a new kind of incident is a new pack.</p>
"""))
    p.append(page(n + 2, "Part 2 · The City Brain", f"""
<h3 style='margin-top:0'>2.2.3 Choosing an actuator</h3>
<p>The incident type decides which department may act and with which actuator. A solver, or the nearest free station, picks the device (never a quarantined or reserved one; planning two incidents together costs 17% less than nearest-first on 100 random cities). Then the gate decides whether the call goes out. No other code path calls the Twin, and an approved valve or grid call runs every check again.</p>
{fig_gate()}
<p class='cap'><b>Figure 2.3.</b> The safety gate. The first check that fails stops the call and its reason goes to the timeline.</p>
<h3>2.2.4 Scale and fault tolerance {NEW}</h3>
<p><b>Staying fast:</b> emergency calls jump ahead of routine readings; solvers run off the main loop; each unit type is sent from its own lane, so a slow Twin holds nothing up; routine saves are grouped. <b>Surviving:</b> every call the Twin pushes is on disk before the Brain says &ldquo;accepted&rdquo;, and an action that was not confirmed before a crash is checked again, never blindly resent. With a Postgres address, two Brains run as leader and standby.</p>
{fig_ha()}
<p class='cap'><b>Figure 2.4.</b> Two Brains over one state. A frozen leader is replaced in 5.2 s, and what it writes after waking is refused.</p>
<p class='cap' style='margin:2mm 0 0'><b>Table 2.1.</b> What fails, what the Brain does, and what we measured (with the Brain&rsquo;s own mocks as partners).</p>
<table class='goals'><tr><th style='width:21%'>What fails</th><th style='width:45%'>What the Brain does</th><th>Measured</th></tr>
<tr><td>The Brain is killed</td><td>restarts from its saved state, with its calls and unsent actions</td><td>8 hard kills: back in 1.5 s at worst, 0 answers lost</td></tr>
<tr><td>The leader dies or freezes</td><td>the standby takes the lock and restores the state</td><td>leads in 2.2 s, or 5.2 s</td></tr>
<tr><td>The Guardian is down</td><td>after 3 misses, asks fail at once; above low impact the gate stays shut</td><td>shown by scenarios T15 and T19</td></tr>
<tr><td>The language model fails or hangs</td><td>the scripted team answers, then the model is probed again</td><td>5 kinds of failure, every decision still made</td></tr>
<tr><td>Neo4j or Qdrant is down</td><td>says so once and runs from memory</td><td>no decision waits on them</td></tr>
<tr><td>A reading breaks the code</td><td>logs it and reads the next one</td><td>logged as <code>brain.reading.poison</code></td></tr>
<tr><td>Chaos testing: kills, slow or dead partners</td><td>five safety rules checked on every log (<code>brain invariants</code>)</td><td>chaos run: 7 of 7 held, 0 rules broken</td></tr></table>
<p class='cap' style='margin:2mm 0 0'><b>Table 2.2.</b> How much it can take, on one processor core of a laptop. Each reading is verified, judged, filed into an incident and saved.</p>
<table class='goals'><tr><th style='width:40%'>Load</th><th>Result</th></tr>
<tr><td><b>30 new emergency calls a second</b> for a minute (1,800 a minute)</td><td>all 1,801 handled, none waiting; 99% within 28 ms; half a core. At 40 a second they start to queue</td></tr>
<tr><td><b>540 sensor readings a second</b> for 12 minutes, 8 times the real city&rsquo;s 67 a second</td><td>all 388,786 handled; 99% within 54 ms; half a core. Bursts of 1,800 a second leave nothing waiting</td></tr>
<tr><td>The real city Twin, live (6 Dec)</td><td>6,051 readings in 1.5 minutes (67 a second); call to decision 21 ms (median)</td></tr>
<tr><td>A long incident</td><td>keeps each sensor&rsquo;s first and newest readings, so it costs no more in its second hour</td></tr></table>
"""))
    p.append(page(n + 3, "Part 2 · The City Brain", f"""
<h2>2.3 Tech stack and why</h2>
<p class='cap' style='margin:2mm 0 0'><b>Table 2.3.</b> The stack by job. It all runs offline on one laptop. Each logo belongs to its owner.</p>
{stack_table()}
<h2>2.4 Interfaces in/out</h2>
<p>The logic reaches partners only through two ports (<code>ports.py</code>, enforced by a test): when the Guardian moved to Kafka, and again at v1, one adapter changed and no decision code. <b>A new partner is configuration</b> (<code>config/partners.yaml</code>): <code>brain onboard</code> proposes how its sensor names map to ours, and <code>brain conformance</code> checks it and says how to fix each failure. Bad input is refused with the reason on the timeline. <code>INTERFACE.md</code> shows each message; <code>contracts/</code> holds the schemas.</p>
<table><tr><th style='width:15%'>Direction</th><th style='width:50%'>With this triplet</th><th>Alone, with the mocks</th></tr>
<tr><td>In, from the Twin</td><td>MCP over mutual TLS: <code>read_all</code>, <code>list_sectors</code>; calls pushed (<code>report_incident</code>, <code>:8741</code>)</td><td><code>list_readings</code>, <code>get_topology</code>; HTTP, MQTT</td></tr>
<tr><td>In, from the Guardian</td><td>Kafka <code>telemetry-confirmation</code> over SASL_SSL{NEW}: one Ed25519-signed verdict per reading, a call&rsquo;s too (run live 11 Dec)</td><td><code>POST /verdicts</code>, <code>GET /quarantine/{{id}}</code></td></tr>
<tr><td>Out, to the Twin</td><td><code>dispatch_units</code>; <code>favour_signals</code>{NEW}, green along an ambulance&rsquo;s route (run live 11 Dec); an alert as a timeline note</td><td>six actuator tools, signed</td></tr>
<tr><td>Out, to the screen</td><td colspan='2'>SSE <code>GET /events</code> (CloudEvents 1.0, AsyncAPI); <code>/api/decisions/{{id}}/explanation</code>; <code>/api/kpi</code>; read-only MCP at <code>/mcp</code></td></tr></table>
<div style='width:90%;margin:0 auto'>{fig_call()}</div>
<p class='cap'><b>Figure 2.5.</b>{NEW} One emergency call (a rear-end collision) across the three real layers, measured in the compose city on 9 December; the axis is to scale. The Twin, busy with three incidents, took 2 to 5 s per dispatch call.</p>
<p class='cap' style='margin:1mm 0 0'><b>Table 2.4.</b>{NEW} The Brain on the real city, from its log (<code>brain kpi</code>), before and after the Phase 2 interoperability work.</p>
<table><tr><th style='width:38%'></th><th style='width:31%'>9 Dec, Twin&rsquo;s launcher</th><th>9 Dec, compose city</th></tr>
<tr><td>Twin cases missed</td><td>5 of 5</td><td><b>0</b> of 3</td></tr>
<tr><td>Incidents acted on</td><td>5 of 14</td><td><b>10 of 10</b></td></tr>
<tr><td>Dispatch after the report</td><td>none (the Twin&rsquo;s own, 70 to 100 s)</td><td><b>4 to 5 s</b>, every unit</td></tr></table>
"""))
    p.append(page(n + 4, "Part 2 · The City Brain", f"""
<h2>2.5 Security measures</h2>
<p>The Brain treats every input as untrusted until it passes its checks, and every model answer as a proposal that code must verify. Valve and grid calls also need a person&rsquo;s signed approval. Threats are mapped to MITRE ATT&amp;CK for ICS and MITRE ATLAS (<code>docs/SECURITY-MITRE.md</code>).</p>
<p class='cap' style='margin:2mm 0 0'><b>Listing 2.1.</b> T13, a fake flood, from <code>logs/canonical/t13.jsonl</code> (abridged, on a simulated clock, with the Brain&rsquo;s mock Guardian). The gauge reads 1.80 m, the Guardian says untrusted, and the gate refuses both the warning and the valve.</p>
<pre class='log'>00:00:02.500  brain.reading.received  wl-01-02  level 1.80 m
00:00:02.500  brain.verdict.received  verdict-000004  untrusted
00:00:02.500  brain.incident.opened   flood, zone-01, evidence untrusted
00:00:02.500  brain.action.blocked    broadcast_alert  trust_ref: the Guardian judged wl-01-02#1 untrusted
00:00:02.500  brain.action.blocked    set_valve_state  trust_ref: the Guardian judged wl-01-02#1 untrusted
00:00:03.000  brain.incident.closed   cleared: wl-01-01 still reads 0.30 m</pre>
<table><tr><th style='width:20%'>Boundary</th><th>Control</th></tr>
<tr><td>Twin to Brain</td><td>mutual TLS 1.3 to the city Twin; on the contract link HMAC-SHA256 or Ed25519, a rising sequence number, schema and ranges; only allowlisted fields are kept</td></tr>
<tr><td>Guardian to Brain</td><td>Kafka over SASL_SSL{NEW}; the Ed25519 signature is checked and nothing unsigned is kept; verdicts may be JWE-encrypted; the password and the key come from Vault (Figure 2.6)</td></tr>
<tr><td>People and partners to the API</td><td>scoped bearer tokens off loopback, body and rate limits, a forged <code>brain.*</code> event refused. The demo containers turn tokens off and publish on this machine only</td></tr>
<tr><td>Brain to the language model</td><td>ids limited to safe characters before any prompt; read-only tools; code verifies the plan, then the gate checks it</td></tr>
<tr><td>Brain to Twin</td><td>eleven gate checks; a one-time nonce; a valve or grid call needs a signed approval bound to its exact parameters, used once, expiring</td></tr>
<tr><td>Brain to its own disk and code</td><td>hash-chained log with a signed head (<code>brain verify-log</code>); locked dependencies with an SBOM; <code>pip-audit</code> and <code>bandit</code> clean{NEW}; a test fails on a key anywhere in the history</td></tr></table>
{fig_vault()}
<p class='cap'><b>Figure 2.6.</b>{NEW} Secrets without a restart. The Guardian&rsquo;s rotator replaces a secret; within 30 s the Brain&rsquo;s agent rewrites the file, and the adapter reconnects with the new password and keeps the previous JWE key for verdicts sent during the overlap (<code>deploy/brain-vault/test.sh</code>).</p>
<p><code>brain redteam</code> runs 33 attacks (readings, tokens, floods of requests, evidence, approvals) and all are refused; thirty prompt-injection strings are a separate test. Reproduce: <code>uv run brain scenario t13 --inproc --speed 0</code>, <code>uv run brain redteam</code>, <code>uv run brain verify-log --scenarios</code>.</p>
<h2>2.6 Known limitations</h2>
<div class='cols'><div><ul class='items'>
<li><b>Timings come from the compose city.</b> Table 2.4 and Figure 2.5 were measured there on 9 December, where <code>deploy/city/</code> bridged calls to the Guardian and kept its verdicts current, as the Guardian then worked. The production run of 11 December, on <code>config/partners.prod.yaml</code> with the Guardian&rsquo;s own Kafka and Vault, is not timed in them.</li>
<li><b>The Twin keeps its own dispatcher.</b> It answers a call the Brain has not answered after 10 s, so a loaded city can still send a unit first: one vehicle fire went that way.</li>
<li><b>Scale was measured on one laptop</b> with the Brain&rsquo;s own mocks as partners. Two-Brain mode is opt-in and its Kubernetes files have not run on a cluster.</li>
</ul></div><div><ul class='items'>
<li><b>Alerts stay on the Twin&rsquo;s timeline.</b> They do not reach citizens: the Twin&rsquo;s public alerts, recalls and pumps are not mapped yet, and the CO2 figure is an estimate from traffic.</li>
<li><b>Trust is the Guardian&rsquo;s job.</b> The Brain checks signatures, sequence numbers and ranges, then acts on the Guardian&rsquo;s verdict instead of judging a sensor&rsquo;s health itself.</li>
<li><b>Big calls wait for a person.</b> A valve or the grid is never moved at machine speed: it needs a signed approval, which expires.</li>
</ul></div></div>
"""))
    return p


def document(embed_fonts: bool, body: list[str], title: str = "City Brain: report, Part 2") -> str:
    import re
    faces = ""
    for family, weight, style, file in (("Source Serif 4", 400, "normal", "source-serif-4-latin-400-normal"), ("Source Serif 4", 400, "italic", "source-serif-4-latin-400-italic"),
                                        ("Source Serif 4", 600, "normal", "source-serif-4-latin-600-normal"), ("Inter", 400, "normal", "inter-latin-400-normal"),
                                        ("Inter", 600, "normal", "inter-latin-600-normal"), ("Inter", 700, "normal", "inter-latin-700-normal"),
                                        ("IBM Plex Mono", 400, "normal", "ibm-plex-mono-latin-400-normal")):
        path = FONTS / f"{file}.woff2"
        src = "data:font/woff2;base64," + base64.b64encode(path.read_bytes()).decode() if embed_fonts else path.as_uri()
        faces += f"@font-face{{font-family:'{family}';font-weight:{weight};font-style:{style};src:url('{src}') format('woff2')}}"
    html_body = "".join(body)
    return re.sub(r"\s+\n", "\n", f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{title}</title><style>{faces}{CSS}{LOGO_CSS}</style></head><body>{html_body}</body></html>")


def print_pdfs(jobs: list[tuple[Path, str]]) -> bool:
    """Print each (output, HTML) pair with headless Chromium; False when no Chromium is installed."""
    browser = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if browser is None:
        print("error: needs Chromium to print the PDF", file=sys.stderr)
        return False
    with tempfile.TemporaryDirectory() as work:
        for out, html_text in jobs:
            src = Path(work) / "report.html"
            src.write_text(html_text, encoding="utf-8")
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--allow-file-access-from-files",
                            f"--user-data-dir={work}/profile", f"--print-to-pdf={out}", src.as_uri()], check=True, capture_output=True, timeout=180)
    return True


def main() -> int:
    if not print_pdfs([(PART2, document(False, part2(1)))]):
        return 1
    print(f"wrote {PART2.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
