"""The two pictures in the README: the system architecture (five stages read top to bottom, each answering one question), and
how it scales and survives failures. The measured numbers on the second one are those of the README's tables.

    uv run python docs/diagrams/readme_architecture.py        # writes docs/images/architecture.png and resilience.png (needs Chromium)
"""

from __future__ import annotations

import base64
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
IMAGES = HERE.parent / "images"
sys.path.insert(0, str(HERE))
import simple_diagrams  # noqa: E402,F401  (adds the extra icons to GLYPHS)
from logo_architecture import GLYPHS, logo_uri  # noqa: E402

WIDTH = 1200  # CSS pixels; the pictures are saved at twice that, so they stay sharp


def icon(name: str, size: int = 30) -> str:
    return (f"<svg width='{size}' height='{size}' viewBox='0 0 48 48' fill='none' stroke='currentColor' stroke-width='3' "
            f"stroke-linecap='round' stroke-linejoin='round'>{GLYPHS[name]}</svg>")


def logos(*names: str) -> str:
    return "<span class='logos'>" + "".join(f"<img src='{logo_uri(n)[0]}' alt=''>" for n in names) + "</span>"


def card(glyph: str, title: str, text: str, extra: str = "") -> str:
    return f"<div class='card'><div class='head'>{icon(glyph)}<b>{title}</b></div><p>{text}</p>{extra}</div>"


def stage(n: int, tone: str, name: str, question: str, body: str) -> str:
    return (f"<section class='stage {tone}'><div class='label'><span class='num'>{n}</span><b>{name}</b><i>{question}</i></div>"
            f"<div class='body'>{body}</div></section>")


def down(text: str = "") -> str:
    return f"<div class='down'><svg width='34' height='30' viewBox='0 0 34 30'><path d='M11 0h12v13h9L17 30 2 13h9z'/></svg><span>{text}</span></div>"


def document(body: str, css: str, height: int) -> str:
    faces = "".join(
        f"@font-face{{font-family:Inter;font-weight:{w};src:url(data:font/woff2;base64,{base64.b64encode((HERE.parent / 'report/fonts' / f'inter-latin-{w}-normal.woff2').read_bytes()).decode()})}}"
        for w in (400, 600, 700))
    base = f"""{faces}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{width:{WIDTH}px;height:{height}px;background:#fff;color:#14181c;font:400 16px/1.38 Inter,Arial,sans-serif;padding:24px}}
.card{{flex:1;background:#fff;border-radius:11px;padding:11px 13px;box-shadow:0 1px 3px rgba(15,23,42,.14);display:flex;flex-direction:column;gap:5px}}
.head{{display:flex;align-items:center;gap:9px;color:var(--tone,#334155)}} .head b{{color:#14181c;font-size:17px;line-height:1.2}} .head svg{{flex:none}}
.card p{{color:#454d54;font-size:15px}} .card em{{font-style:normal;font-weight:700;color:var(--tone)}}
.logos{{display:flex;gap:8px;align-items:center;margin-top:auto}} .logos img{{height:22px;max-width:70px}}
"""
    return f"<!doctype html><meta charset='utf-8'><style>{base}{css}</style><body>{body}</body>"


def architecture(height: int) -> str:
    checks = ["Format", "Capability", "Permission", "Open incident", "Trusted", "Enough sources", "Person approves", "Not a repeat", "Cool-down", "Not quarantined", "Within budget"]
    chips = "".join(f"<li><span>{i}</span>{c}</li>" for i, c in enumerate(checks, 1))
    actions = "".join(f"<li>{icon(g, 26)}{t}</li>" for g, t in (("unit", "Send units"), ("signal", "Green lights"), ("drop", "Valves, pumps"), ("bolt", "Power grid"), ("alert", "Public alerts")))
    body = f"""
<div class='partners'>
  <div class='partner twin'>{icon('city', 46)}<div><b>Digital Twin</b><p>The simulated city: cameras, water levels, air, power, <strong>emergency calls</strong></p></div>{logos('modelcontextprotocol')}</div>
  <div class='partner guard'>{icon('shield', 46)}<div><b>Guardian</b><p>Says whether each reading can be <strong>trusted</strong>, with a signed verdict</p></div>{logos('apachekafka')}</div>
</div>
<div class='arrows'>{down('readings and calls')}{down('trust verdicts')}</div>
<div class='brain'>
  <h1>{icon('brain', 40)} City Brain</h1>
  {stage(1, 'sense', 'Sense', 'Can I believe this?',
         card('plug', 'Adapters', 'Translate each partner&rsquo;s protocol, so nothing else has to')
         + card('eye', 'Perception', 'Checks format, signature, order and value ranges')
         + card('shield', 'Trust', 'Attaches the Guardian&rsquo;s verdict. Untrusted data can never cause an action'))}
  {down()}
  {stage(2, 'understand', 'Understand', 'What is happening?',
         card('chart', 'Forward models', 'Is this normal for this sensor? Forecasts floods')
         + card('route', 'Triage', 'Opens an incident, or adds the reading to one already open')
         + card('target', 'Attention', 'Picks the two most urgent incidents')
         + card('db', 'City knowledge', 'Zones, units and written procedures', logos('neo4j', 'qdrant')))}
  {down()}
  {stage(3, 'decide', 'Decide', 'What should we do?',
         card('bolt', 'Reflex rules', '<em>In milliseconds.</em> Written rules, no AI')
         + card('agents', 'Agent teams', '<em>Thinks it through.</em> Police has three agents, other departments two', logos('langgraph', 'groq'))
         + card('scale', 'Solvers', '<em>Exact maths.</em> Who to send, where to block, what to switch off', logos('ortools')))}
  {down('every proposal goes through here')}
  <section class='stage gate'><div class='label'><span class='num'>4</span><b>Check</b><i>Is it safe?</i></div>
    <div class='body'><div class='gatehead'>{icon('lock', 36)}<div><b>Safety gate: the only way out</b><p>Eleven checks in order. Fail one and the action is blocked, with the reason.</p></div></div><ol class='checks'>{chips}</ol></div></section>
  {down('passed: signed and sent')}
  <section class='stage act'><div class='label'><span class='num'>5</span><b>Act</b><i>Do it.</i></div><div class='body'><ul class='actions'>{actions}</ul></div></section>
</div>
<div class='support'>
  <h2>Running alongside every stage</h2>
  <div class='row'>
    {card('loop', 'Memory', 'Reuses verified decisions and turns them into new reflex rules')}
    {card('chain', 'Log and &ldquo;why&rdquo;', 'A tamper-evident record that can explain any decision')}
    {card('monitor', 'Screen and API', 'Live timeline, 3D view, approval buttons', logos('fastapi'))}
    {card('stamp', 'Recovery', 'Restarts in 1.5 s. A standby Brain takes over if it dies', logos('sqlite'))}
  </div>
</div>"""
    css = """
.partners,.arrows{display:grid;grid-template-columns:1fr 1fr;gap:20px}
.partner{display:flex;align-items:center;gap:16px;padding:16px 20px;border-radius:16px;border:2px dashed}
.partner b{font-size:22px} .partner p{color:#454d54} .partner .logos{margin-left:auto}
.partner svg{flex:none}
.twin{border-color:#64748b;background:#f5f7fa;color:#14181c} .twin>svg{color:#475569}
.guard{border-color:#15803d;background:#f1faf4} .guard>svg{color:#15803d}
.down{display:flex;justify-content:center;align-items:center;gap:10px;height:40px;fill:#94a3b8;font-size:14px;font-weight:600;color:#64748b}
.down span:empty{display:none}
.brain{background:#0f172a;border-radius:22px;padding:16px 18px 18px}
.brain h1{display:flex;align-items:center;gap:12px;color:#fff;font-size:26px;margin:0 4px 12px}
.brain .down{height:34px;fill:#64748b;color:#cbd5e1}
.stage{display:flex;border-radius:14px;overflow:hidden;background:var(--wash)}
.label{width:156px;flex:none;background:var(--tone);color:#fff;padding:12px 14px;display:flex;flex-direction:column;justify-content:center;gap:3px}
.num{width:30px;height:30px;border-radius:50%;background:#fff;color:var(--tone);font-weight:700;display:grid;place-items:center;font-size:17px}
.label b{font-size:21px;margin-top:3px} .label i{font-style:normal;font-size:14px;opacity:.94}
.body{flex:1;display:flex;gap:12px;padding:12px;align-items:stretch}
.sense{--tone:#0f766e;--wash:#e6f4f2} .understand{--tone:#1d4ed8;--wash:#e8eefc} .decide{--tone:#6d28d9;--wash:#f0eafc}
.gate{--tone:#b45309;--wash:#fdf3e3} .act{--tone:#15803d;--wash:#e9f6ed}
.gate .body{flex-direction:column;gap:10px}
.gatehead{display:flex;gap:14px;align-items:center;color:var(--tone)} .gatehead b{font-size:20px;color:#14181c} .gatehead p{color:#454d54;font-size:15px}
.checks{list-style:none;display:flex;flex-wrap:wrap;gap:8px}
.checks li{display:flex;align-items:center;gap:7px;background:#fff;border:1.5px solid #f0c98a;border-radius:20px;padding:5px 12px 5px 6px;font-size:14.5px;font-weight:600}
.checks span{width:21px;height:21px;border-radius:50%;background:var(--tone);color:#fff;font-size:12px;display:grid;place-items:center}
.actions{flex:1;list-style:none;display:flex;gap:10px}
.actions li{flex:1;display:flex;align-items:center;justify-content:center;gap:9px;background:#fff;border-radius:11px;padding:12px 6px;font-weight:600;font-size:15px;box-shadow:0 1px 3px rgba(15,23,42,.14)}
.actions svg{color:var(--tone);flex:none}
.support{margin-top:18px;border:2px solid #cbd5e1;border-radius:16px;padding:12px 14px 14px}
.support h2{font-size:15px;text-transform:uppercase;letter-spacing:.07em;color:#64748b;margin-bottom:10px}
.support .row{display:flex;gap:12px} .support .card{background:#f8fafc;box-shadow:none;border:1px solid #e2e8f0}
"""
    return document(body, css, height)


def resilience(height: int) -> str:
    stats = "".join(f"<div class='stat'><b>{n}</b><span>{what}</span><i>{how}</i></div>" for n, what, how in (
        ("1,800", "new emergency calls a minute", "on one processor core, none left waiting"),
        ("540/s", "sensor readings", "30 times the city&rsquo;s rate, held for 12 minutes"),
        ("21 ms", "from a call to a decision", "median, on the live city Twin")))
    arrow = "<div class='go'>&#10132;</div>"
    lanes = "".join(f"<li>{icon('unit', 22)}{t}</li>" for t in ("Police", "Fire", "Ambulance"))
    flow = (f"<div class='box in'><div class='tag hot'>{icon('phone', 24)}Emergency calls <small>1st</small></div><div class='tag'>{icon('waves', 24)}Sensor readings</div></div>{arrow}"
            + card("route", "Priority inbox", "A call jumps ahead of routine readings") + arrow
            + card("brain", "Brain", "Heavy maths runs on the side; saves are grouped") + arrow
            + f"<div class='box'><ol class='lanes'>{lanes}</ol><p>One lane per unit, so a slow Twin holds nothing up</p></div>")
    fork = "<svg class='wire' width='64' height='230' viewBox='0 0 64 230'><path class='on' d='M0 115H26V52H62'/><path class='off' d='M0 115H26V178H62'/></svg>"
    join = "<svg class='wire' width='64' height='230' viewBox='0 0 64 230'><path class='on' d='M0 52H38V115H62'/><path class='off' d='M0 178H38V115'/></svg>"
    twins = (f"<div class='node'>{icon('city', 40)}<b>Twin</b><p>sends each call</p></div><div class='go'>&#10132;</div>"
             f"<div class='node'>{icon('route', 40)}<b>Router</b><p>sends it to whoever leads</p></div>{fork}"
             f"<div class='pair'><div class='brainbox lead'>{icon('brain', 34)}<div><b>Brain A &middot; leader</b><p>reads, decides, acts</p></div></div>"
             "<div class='takeover'>A dies &rarr; B takes over in <strong>2.2 s</strong></div>"
             f"<div class='brainbox wait'>{icon('brain', 34)}<div><b>Brain B &middot; hot standby</b><p>ready, acting on nothing</p></div></div></div>{join}"
             f"<div class='node store'>{icon('db', 40)}<b>Postgres</b><p>state, calls, unsent actions, who leads</p></div>")
    rows = "".join(
        f"<div class='fail'><div class='bad'>{icon(g, 28)}<b>{what}</b></div><div class='go'>&#10132;</div><div class='fix'>{does}</div><div class='proof'>{proof}</div></div>"
        for g, what, does, proof in (
            ("cross", "The Brain crashes", "Restarts from its saved state. An unconfirmed action is checked again, never blindly resent", "back in <b>1.5 s</b>, nothing lost"),
            ("shield", "The Guardian goes silent", "Stops waiting after three misses. Nothing risky is sent without a verdict", "<b>fails safe</b>"),
            ("agents", "The AI model fails or hangs", "The scripted team takes over by itself, and the model is tried again later", "<b>every decision</b> still made"),
            ("db", "A database goes down", "Says so once and carries on from memory", "<b>no decision</b> waits"),
            ("alert", "A broken message arrives", "It is logged and skipped, and the next one is read", "the loop <b>never stops</b>")))
    body = f"""
<section class='part scale'><h1><span>1</span>Scale <i>keeping up with a busy city</i></h1><div class='stats'>{stats}</div><div class='flow'>{flow}</div></section>
<section class='part two'><h1><span>2</span>Two Brains <i>if one dies, the city still has one</i></h1><div class='cluster'>{twins}</div>
  <p class='note'>A frozen leader is replaced in 5.2 s, and anything it tries to write after waking is refused.</p></section>
<section class='part faults'><h1><span>3</span>Fault tolerance <i>when a part fails, the Brain keeps going</i></h1>{rows}
  <p class='note'>Chaos testing (Brain killed, Guardian slow or down, Twin slow, databases down): <strong>7 of 7 held, 0 safety rules broken.</strong></p></section>"""
    css = """
.part{border-radius:18px;padding:16px 18px 18px;background:var(--wash);margin-bottom:16px}
.part h1{display:flex;align-items:center;gap:11px;font-size:23px;margin-bottom:13px}
.part h1 span{width:34px;height:34px;border-radius:50%;background:var(--tone);color:#fff;display:grid;place-items:center;font-size:18px}
.part h1 i{font-style:normal;font-weight:400;font-size:16px;color:#55606a}
.scale{--tone:#1d4ed8;--wash:#e8eefc} .two{--tone:#6d28d9;--wash:#f0eafc} .faults{--tone:#15803d;--wash:#e9f6ed}
.stats{display:flex;gap:12px;margin-bottom:13px}
.stat{flex:1;background:var(--tone);color:#fff;border-radius:13px;padding:12px 16px 13px;text-align:center;display:flex;flex-direction:column}
.stat b{font-size:42px;line-height:1.1} .stat span{font-size:16px;font-weight:600} .stat i{font-style:normal;font-size:13.5px;opacity:.88;margin-top:2px}
.flow{display:flex;align-items:stretch;gap:8px}
.go{display:flex;align-items:center;color:#8794a3;font-size:24px}
.box{background:#fff;border-radius:11px;padding:10px 12px;box-shadow:0 1px 3px rgba(15,23,42,.14);width:215px;display:flex;flex-direction:column;justify-content:center;gap:7px}
.box p{font-size:14px;color:#454d54}
.tag{display:flex;align-items:center;gap:8px;border-radius:9px;padding:6px 9px;background:#eef2f7;font-weight:600;font-size:14.5px}
.tag.hot{background:#fee2e2;color:#991b1b} .tag small{margin-left:auto;font-size:11.5px;text-transform:uppercase}
.lanes{list-style:none;display:flex;flex-direction:column;gap:4px}
.lanes li{display:flex;align-items:center;gap:8px;font-weight:600;font-size:14px;color:var(--tone);border-bottom:3px solid #c7d5f7;padding-bottom:2px}
.cluster{display:flex;align-items:center;gap:6px}
.node{width:150px;flex:none;background:#fff;border-radius:13px;box-shadow:0 1px 3px rgba(15,23,42,.14);padding:14px 10px;text-align:center;display:flex;flex-direction:column;align-items:center;gap:3px;color:var(--tone)}
.node b{color:#14181c;font-size:18px} .node p{font-size:13.5px;color:#454d54}
.node.store{width:170px}
.wire{flex:none} .wire path{fill:none;stroke-width:3.5} .wire .on{stroke:#15803d} .wire .off{stroke:#8794a3;stroke-dasharray:7 5}
.pair{flex:1;height:230px;display:flex;flex-direction:column;justify-content:space-between;padding:8px 0}
.brainbox{display:flex;align-items:center;gap:12px;border-radius:13px;padding:14px 16px;background:#fff;border:3px solid}
.brainbox b{font-size:17px} .brainbox p{font-size:14px;color:#454d54} .brainbox svg{flex:none}
.lead{border-color:#15803d;color:#15803d} .lead b{color:#14181c}
.wait{border-color:#8794a3;border-style:dashed;color:#64748b} .wait b{color:#14181c}
.takeover{text-align:center;font-size:15px;font-weight:600;color:#9a3412;background:#ffedd5;border-radius:20px;padding:5px 12px}
.note{margin-top:11px;font-size:15px;color:#3d474f;text-align:center}
.fail{display:flex;gap:10px;align-items:stretch;margin-bottom:8px}
.bad{width:268px;flex:none;display:flex;align-items:center;gap:10px;background:#fee2e2;color:#991b1b;border-radius:11px;padding:9px 12px}
.bad b{font-size:15.5px;color:#7f1d1d} .bad svg{flex:none}
.fix{flex:1;display:flex;align-items:center;background:#fff;border-left:5px solid #15803d;border-radius:9px;padding:8px 13px;font-size:15px}
.proof{width:215px;flex:none;display:flex;align-items:center;justify-content:center;text-align:center;font-size:14.5px;color:#14532d;background:#d3eedb;border-radius:11px;padding:6px 10px}
.proof{display:block;align-content:center}
"""
    return document(body, css, height)


def main() -> int:
    browser = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
    if browser is None:
        print("error: needs Chromium", file=sys.stderr)
        return 1
    with tempfile.TemporaryDirectory() as work:
        for name, draw, height in (("architecture", architecture, 1338), ("resilience", resilience, 1170)):
            source, out = Path(work) / f"{name}.html", IMAGES / f"{name}.png"
            source.write_text(draw(height), encoding="utf-8")
            subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2", f"--window-size={WIDTH},{height}",
                            f"--user-data-dir={work}/{name}", f"--screenshot={out}", source.as_uri()], check=True, capture_output=True, timeout=120)
            print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
