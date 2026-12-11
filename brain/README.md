# 🧠 City Brain

**The layer that answers one question: _"What should we do?"_**

The City Brain reads a live city, spots incidents (crimes, fires, crashes, jams, floods, grid overloads, bad air), asks the **Guardian** whether each reading can be trusted, decides on a response, and carries it out through the **Twin**. Nothing reaches the city without passing a **safety gate** made of plain code, not AI.

![The City Brain's live 3D view: the brain above the city, deciding in milliseconds](docs/images/canopy.jpg)

| 🚨 1,800 | ⚡ 540/s | ♻️ 1.5 s | 🔁 2.2 s | 🛡️ 33 / 33 |
|:---:|:---:|:---:|:---:|:---:|
| new emergency calls a minute, none left waiting | sensor readings, 8 times the real city's 67 a second, held for 12 minutes | back after a hard crash, no answer lost | for a standby Brain to take over | attacks blocked |

**Contents:** [Run it](#-run-it) · [How it works](#%EF%B8%8F-how-it-works) · [Architecture](#%EF%B8%8F-system-architecture) · [The safety gate](#-the-safety-gate) · [Scale and resilience](#-scale-and-resilience) · [Phase 1 → Phase 2](#-phase-1--phase-2) · [The screen](#%EF%B8%8F-the-screen) · [Interoperability](#-interoperability-and-adapters) · [Security](#%EF%B8%8F-security) · [Scenarios](#-test-scenarios) · [Tech stack](#-tech-stack-and-why) · [Limitations](#%EF%B8%8F-known-limitations) · [Where things are](#-where-things-are)

---

## 🚀 Run it

Needs [uv](https://docs.astral.sh/uv/), which installs Python and everything else. No API key, and no network after the first run.

**On its own**, with stand-ins for the Twin and the Guardian:

```bash
cd brain
uv run brain serve                              # the live screen at http://127.0.0.1:8080
uv run brain scenario t14 --inproc --speed 0    # one scenario in a second: pass or fail, plus a log
```

On the screen, press **1–9** to run a scenario and **C** for the 3D view.

**With the real Twin** and a stand-in Guardian that trusts everything (the Twin's runtimes must be in `twin/.runtime`). From the repository root:

```bash
brain/scripts/with_twin.sh                      # starts everything; Ctrl+C stops it
brain/scripts/with_twin.sh trigger rear_end     # second terminal; also vehicle_fire, building_fire, red_light_tbone
```

**In containers**, with Neo4j and Qdrant: `scripts/up.sh`. With Grafana, Prometheus, Loki and Jaeger too: `make obs`.

---

## ⚙️ How it works

### The three layers

```mermaid
flowchart LR
    SENS["🏙️ <b>Twin</b><br/>sensors and<br/>emergency calls"]
    VERD["🛡️ <b>Guardian</b><br/>can this reading<br/>be trusted?"]
    subgraph BRAIN["🧠 City Brain"]
        direction LR
        PER["Perception"] --> TRI["Triage"] --> DEC["Rules · agents<br/>· solvers"] --> GATE{{"Safety gate<br/>11 checks"}}
    end
    ACT["🏙️ <b>Twin</b><br/>units, signals,<br/>valves, grid, alerts"]
    SENS -- "Kafka" --> VERD
    SENS -- "MCP, mutual TLS" --> PER
    VERD -- "signed verdict" --> PER
    GATE -- "signed call" --> ACT
```

### From a reading to an action

| Step | What the Brain does |
|---|---|
| 1. **Perception** | Checks the message: format, signature, order, value ranges. A bad one is refused with a reason. |
| 2. **Trust** | Takes the Guardian's verdict on it. Untrusted data can never cause an action. |
| 3. **Triage** | Opens an incident, or adds the reading to one already open. One long jam is one incident. |
| 4. **Attention** | Two incidents at a time get the agent team, ranked by severity, trust, surprise and urgency. |
| 5. **Decide** | A **reflex rule** acts in milliseconds. Then an **agent team** weighs the case, with **solvers** computing what should not be guessed. |
| 6. **Safety gate** | Eleven checks. The first one that fails stops the action and says why. |
| 7. **Act and remember** | The Twin carries it out. Every step goes into a tamper-evident log, and a verified decision can be reused next time. |

### Who handles what

| Department | Incidents | What it can do | Who decides |
|---|---|---|---|
| 👮 Police | crime | send, hold and recall units; warn the public | Analyst, Tactician and Chief |
| 🚒 Fire · 🚑 Ambulance | fire, accident | send units; warn the public | a two-role desk |
| 🚦 Traffic | jam, an ambulance's route | turn signals green; advise drivers | desk |
| 🌊 Disaster | flood | warn, run pumps, close a valve _(a person approves)_ | desk |
| ⚡ Utilities | overload, air quality | warn, cut part of the grid _(a person approves)_ | desk |

A new kind of incident is three files (what to detect, the rules, the playbook), not new code.

The agent teams are **scripted by default**, so every run is repeatable and works offline. `--llm` puts a real model (Groq) in their place, and the scripted team takes over by itself if the model fails or hangs.

---

## 🏗️ System architecture

Read it from top to bottom: every reading goes through five stages, and each stage answers one question.

<p align="center"><img src="docs/images/architecture.png" width="860" alt="System architecture of the City Brain in five stages: 1 Sense (adapters, perception, trust), 2 Understand (forward models, triage, attention, city knowledge), 3 Decide (reflex rules, agent teams, solvers), 4 Check (the safety gate's eleven checks), 5 Act (units, green lights, valves, power grid, alerts); memory, log, screen and recovery run alongside"></p>

<details>
<summary><b>Where each part is in the code</b></summary>

| Stage | Part | What it does | Code |
|---|---|---|---|
| 1 Sense | **Adapters** | speak each partner's protocol, so nothing else has to | `adapters/`, `ports.py` |
| 1 Sense | **Perception and trust** | checks every message and attaches the Guardian's verdict | `perception/` |
| 2 Understand | **Forward models** | learn what is normal for each sensor and forecast water levels | `mind/forward.py`, `engines/kalman.py` |
| 2 Understand | **Triage and attention** | open or join incidents; give the two most urgent the team's attention | `triage/`, `mind/workspace.py` |
| 2 Understand | **City knowledge** | zones, units and incidents; procedures found by search | `citygraph/`, `knowledge/` |
| 3 Decide | **Reflex rules and agent teams** | the fast answer, then the thought-through one | `departments/`, `graph/` |
| 3 Decide | **Solvers** | dispatch, perimeter, load shedding, green corridor | `engines/` |
| 4 Check | **Safety gate** | eleven checks, then sign and send | `gate/` |
| 5 Act | **Calls to the city** | one lane per unit type; unconfirmed calls are kept | `graph/actuation.py` |
| alongside | **Memory** | episodes, sleep, the casebook of past decisions | `mind/` |
| alongside | **Log and why** | the hash-chained timeline and the explanation of any decision | `timeline.py`, `explain/` |
| alongside | **Screen and API** | the timeline, the 3D view, approvals, metrics | `api/` |
| alongside | **Recovery and standby** | saved state, the outbox, leader election | `persistence.py`, `leader.py` |

</details>

---

## 🔒 The safety gate

The only way out of the Brain. Rules, agents and solvers can only _propose_.

| # | Check | The question it asks |
|---|---|---|
| 1 | Format | Is the command properly written? |
| 2 | Capability | Can the Twin actually do this? |
| 3 | Permission | Is this department allowed to? |
| 4 | Open incident | Is there a real incident, still open? |
| 5 | **Trust** | Did the Guardian approve the data, and is that approval still valid? |
| 6 | **Evidence** | Do enough independent sources agree, from near the place? |
| 7 | **Human approval** | For a valve or the grid: did a person say yes to exactly this? |
| 8 | No duplicates | Was it already sent? |
| 9 | Cool-down | Was the device used too recently? _(off by default)_ |
| 10 | Quarantine | Has the Guardian isolated the device? |
| 11 | Budget | Is the Brain sending too much? (6 per incident, 20 a minute) |

The more an action can hurt, the more proof it needs: **one** trusted source for a traffic light, **two** to send a unit (police may act on one direct sighting), **two and a person** for a valve or the grid.

> **Example.** A water gauge suddenly reads 1.80 m. The Guardian says it cannot be trusted. The warning and the valve both stop at check 5, and nothing happens in the city (scenario `t13`).

---

## 📈 Scale and resilience

<p align="center"><img src="docs/images/resilience.png" width="860" alt="Scale and fault tolerance: 1,800 new emergency calls a minute, 540 sensor readings a second, 21 ms from call to decision; two Brains where the standby takes over in 2.2 s; and what the Brain does when it crashes, the Guardian goes silent, the AI model fails, a database goes down or a broken message arrives"></p>

### How much it can take

Measured on 11 December on **one processor core** of a laptop, against the Brain's stand-in partners. Every reading is verified, judged, filed into an incident and saved.

| Load | Result |
|---|---|
| **30 new emergency calls a second** for a minute (1,800 a minute), every caller different | all 1,801 handled, none waiting; 99 % within 28 ms; half a core. At 40 a second they start to queue |
| **540 sensor readings a second** for 12 minutes, 8 times the real city's 67 a second | all 388,786 handled, none waiting; 99 % within 54 ms; half a core |
| Short bursts: **1,800 readings a second** for a minute | all 107,929 handled, none left waiting; the slowest 1 % took over 175 ms. Around 3,000 a second the core is full |
| Live on the real city Twin _(6 Dec)_ | 6,051 readings in 1.5 minutes; call to decision 21 ms (median) |
| Memory | grows for ten minutes, the history it keeps, then levels off (2.7 GB at 540 a second) |

```bash
uv run python scripts/load.py --scenario t22 --calls --base-rate 30 --rates 1 --seconds 60    # emergency calls
uv run python scripts/load.py --scenario t15 --base-rate 540 --soak 12                        # sensor readings, 12 minutes
```

**How it stays fast:** emergency calls jump ahead of routine readings, solvers run off the main loop, each unit type is sent on its own lane so a slow Twin holds nothing up, routine saves are grouped, and a long incident keeps only each sensor's first and newest readings, so it costs the same in its second hour as in its first minute.

### When something breaks

| What fails | What the Brain does | Measured |
|---|---|---|
| The Brain is killed | restarts from its saved state; an action that was never confirmed is checked again, never blindly resent | 8 hard kills: back in 1.5 s at worst, no answer lost |
| The leading Brain dies or freezes | the standby takes over and restores the state | 2.2 s after a kill, 5.2 s after a freeze _(6 Dec)_ |
| The Guardian stops answering | a circuit breaker fails fast; nothing risky is sent without a verdict | scenarios `t15`, `t19` |
| The language model fails or hangs | the scripted team answers, and the model is tried again later | 5 kinds of failure, every decision still made |
| Neo4j or Qdrant is down | says so once and carries on from memory | no decision waits on them |
| A message crashes the code | logs it and reads the next one | `brain.reading.poison` |
| Chaos testing: Brain killed, Guardian slow or down, Twin slow, databases down | five safety rules are checked on every log | 7 of 7 held, 0 rules broken _(6 Dec)_ |

### Two Brains

Point the Brain at Postgres and a second copy runs as a hot standby (off by default). If a frozen leader wakes up, whatever it tries to write is refused.

---

## 🔄 Phase 1 → Phase 2

| | Phase 1 | Phase 2 |
|---|---|---|
| Emergency calls it can take | never measured | **1,800 a minute** |
| The Brain crashes | open cases and accepted calls forgotten | restored in **1.5 s** |
| The Brain's machine dies | one Brain: the city had none | a hot standby takes over in **2.2 s** |
| The Guardian stops answering | every reading waited for it | fails fast, and still sends nothing unsafe |
| The language model hangs | the plan was lost | the scripted team takes over by itself |
| The same kind of incident again | the agents ran again | reused from the **casebook**, no model call |
| Beyond emergencies | nothing | **green watch**: each sector's air, an early smog alert |
| Understanding a decision | read the log | **"Why was that done?"** told step by step in plain words |
| Evidence | 5 scenarios, 1,112 tests, 24 attacks | **14 scenarios, 1,609 tests, 33 attacks** |

**What was added**

- **Scale and resilience:** priority for emergency calls, solvers off the main loop, an actuation lane, crash recovery with an outbox, a Guardian circuit breaker, leader and standby on Postgres, health endpoints, load and fault-injection tools.
- **Working with the other teams:** the real Twin over mutual TLS (calls, dispatches, traffic signals), the Guardian's signed verdicts over Kafka, secrets from the Guardian's Vault that are picked up after a rotation without a restart.
- **Smarter:** the casebook, re-opening an incident instead of duplicating it, advisories for jams, the green watch.
- **Safer:** 33 attacks instead of 24, size and rate limits on the API, dependencies and code scanned, a test that fails if a key is ever committed.
- **Clearer:** the gate's checks drawn as rings, both replays rewritten in everyday words, holds that resolve leave the screen.

### On the real city

| Compose city, 9 December | Before | After the Phase 2 work |
|---|---|---|
| Incidents acted on | 5 of 14 | **10 of 10** |
| Twin cases missed | 5 of 5 | **0 of 3** |
| Report to units accepted | never (the Twin answered itself after 70–100 s) | **4–5 s** |

"Before" is the Twin's own launcher. "After" used the work-arounds in `../deploy/city/` and the Guardian as it was before its version 1. On 11 December, with the latest Twin and a stand-in Guardian, all four units for a crash were accepted in under half a second, and the Brain held traffic lights green along the ambulance's route.

---

## 🖥️ The screen

**A live timeline** tells what each layer did, one sentence per event, next to the city map.

![The timeline screen: what each layer did, in plain sentences, next to the city map](docs/images/timeline.jpg)

**Press W: "Why was that done?"** The decision is replayed step by step, in everyday words.

![The replay explaining why the Brain did not close a valve](docs/images/replay-why.jpg)

**Press R: the attack test.** A recorded run of 33 attacks, each in plain words with the reason it failed. [See it under Security](#%EF%B8%8F-security).

| Key | |
|---|---|
| `1`–`9` | run a scenario (10 and 11 by click) |
| `C` | 3D view or timeline |
| `G` | a guided tour: "How does it think?" |
| `W` · `R` | why that decision · the attack test |
| `←` `→` · `Space` | step through a replay · pause |

---

## 🔌 Interoperability and adapters

The next triplet will not speak exactly like this one. So the decision logic **never speaks a protocol**: it talks to two ports, and an adapter translates for each partner.

```mermaid
flowchart LR
    city["🏙️ <b>city</b> · this triplet's Twin"] <--> TP
    mcp["🏙️ <b>mcp</b> · MCP tools"] <--> TP
    http["🏙️ <b>http</b> · plain HTTP"] <--> TP
    mqtt["🏙️ <b>mqtt</b> · MQTT broker"] <--> TP
    tk["🏙️ <b>kafka</b> · Kafka topic"] <--> TP
    subgraph core["🧠 Decision logic: knows no protocol"]
        TP(["TwinPort"]) --- LOGIC["perception · triage<br/>agents · safety gate"] --- GP(["GuardianPort"])
    end
    GP <--> gk["🛡️ <b>kafka</b> · this triplet's Guardian"]
    GP <--> gr["🛡️ <b>rest</b> · stand-in Guardian"]
    GP <--> g1["🛡️ <b>v1</b> · their first contract"]
```

### The adapters

| Partner | `adapter:` | Speaks | Used for | File |
|---|---|---|---|---|
| Twin | `city` | MCP over mutual TLS; emergency calls are pushed to the Brain | **this triplet's Twin** | `twin_city.py` |
| Twin | `mcp` | MCP tools, signed readings | the default, and the stand-in | `twin_mcp.py` |
| Twin | `http` | plain HTTP | a Twin without MCP | `twin_http.py` |
| Twin | `mqtt` | readings from an MQTT broker, actions over HTTP | an IoT-style Twin | `twin_mqtt.py` |
| Twin | `kafka` | readings from a Kafka topic, actions over HTTP | a shared broker | `twin_kafka.py` |
| Guardian | `kafka` | Ed25519-signed verdicts, optionally encrypted | **this triplet's Guardian** | `guardian_kafka.py` |
| Guardian | `rest` | `POST /verdicts` | the stand-in Guardian | `guardian_rest.py` |
| Guardian | `v1` | the Guardian team's first REST contract, with audited calls | an earlier partner | `guardian_v1.py` |

### Switching partner is a config change

`config/partners.yaml`, no code:

```yaml
twin:
  adapter: mqtt                              # city · mcp · http · mqtt · kafka
  url: http://their-twin:8765                # where actions go
  mqtt: {url: mqtt://their-broker:1883}      # where readings come from
  type_aliases: {river_gauge: water_level}   # their sensor names -> ours
  profiles:
    water_level: {level_m: {from: depth_cm, scale: 0.01}}   # their units -> ours
guardian:
  adapter: rest                              # rest · kafka · v1
  url: http://their-guardian:8766
```

### Connecting a new partner

```bash
uv run brain conformance --twin http://their-twin/mcp      # 1. do they follow the contract? each failure says how to fix it
uv run brain onboard --twin http://their-twin/mcp --yaml   # 2. proposes the config lines for their names and units
uv run brain serve --live --config theirs.yaml             # 3. run against them
```

### What goes in and out

| Direction | Message | With the stand-ins | With the real layers |
|---|---|---|---|
| Twin → Brain | readings, city layout, emergency calls | MCP tools (or HTTP, MQTT, Kafka) | MCP over mutual TLS; calls pushed to port 8741 |
| Guardian → Brain | a trust verdict per reading | REST | Kafka `telemetry-confirmation`, Ed25519-signed |
| Brain → Twin | actions | signed MCP tool calls | `dispatch_units`, `favour_signals`, `post_briefing` |
| Brain → screens and partners | events, reasons, measures | Server-Sent Events (CloudEvents 1.0), `/api/kpi`, read-only MCP | same |

### What the jury looks for

| From the specification | In the City Brain |
|---|---|
| Logic separate from partner communication | two ports in `ports.py`; a test fails the build if decision code imports a protocol |
| A complete Interface Card with examples | [INTERFACE.md](INTERFACE.md), with JSON schemas and one example of every message in `contracts/` |
| Partner settings in configuration | `config/partners.yaml`; secrets only from environment variables or Vault |
| Standard protocols and formats | MCP, REST, MQTT, Kafka, CloudEvents 1.0, JSON Schema, AsyncAPI 3 |
| Validation and clear errors | a bad message is refused with a code, such as `signature_invalid` or `replay_or_out_of_order`, and shown on the timeline |
| Runs on its own with mocks | `mocks/twin`, `mocks/guardian`; every scenario runs offline |

More: [every field and error](docs/INTEGRATION-brain.md) · [connect a partner in ten minutes](docs/PARTNER-GUIDE.md) · [the Guardian over Kafka](docs/GUARDIAN-KAFKA.md) · [AsyncAPI](docs/asyncapi.yaml)

---

## 🛡️ Security

**We attack our own Brain.** A built-in red team fires **33 attacks** at it, each one an honest attempt to break one of its rules. **All 33 are stopped.**

```mermaid
flowchart LR
    BAD["😈 <b>Attacker</b>"] --> DOOR
    DOOR["🚪 <b>The door</b><br/>Who are you?<br/><i>11 attacks, 11 stopped</i>"] --> SENSE
    SENSE["📡 <b>The senses</b><br/>Is this data real?<br/><i>11 attacks, 11 stopped</i>"] --> GATE
    GATE["🔒 <b>The safety gate</b><br/>May this happen?<br/><i>11 attacks, 11 stopped</i>"] --> CITY
    CITY["🏙️ <b>The city</b><br/>nothing got through"]
    classDef bad fill:#fee2e2,stroke:#b91c1c,color:#7f1d1d
    classDef wall fill:#fef3c7,stroke:#b45309,color:#14181c
    classDef safe fill:#dcfce7,stroke:#15803d,color:#14532d
    class BAD bad
    class DOOR,SENSE,GATE wall
    class CITY safe
```

### The 33 attacks

Click a front to see every attack.

<details>
<summary><b>🚪 Breaking in from outside</b> · 11 of 11 stopped</summary>

| # | What the attacker tries | Why it fails |
|---|---|---|
| A8 | Someone connects with no password | They could not prove who they were. |
| A9 | Someone connects with a made-up password | They could not prove who they were. |
| A10 | A view-only user tries to send an event | That user may only look. |
| A11 | A view-only user tries to start a scenario | That user may only look. |
| A12 | A view-only user tries to approve an action | That user may only look. |
| A13 | The Twin pretends to be the Guardian | Each partner can only speak as itself. |
| A14 | The Twin pretends to be the Brain | Nobody else can write the Brain's messages. |
| A15 | A giant message to clog the system | Too big, so it was refused. |
| A16 | A flood of requests to overwhelm it | The extra requests were turned away. |
| A23 | The Twin tries to erase the Guardian's verdict | The Twin is not allowed to do that. |
| A33 | A reset command from someone with no password | They could not prove who they were. |

</details>

<details>
<summary><b>📡 Feeding it fake sensor data</b> · 11 of 11 stopped</summary>

| # | What the attacker tries | Why it fails |
|---|---|---|
| A1 | A sensor message signed with the wrong key | The signature did not match. |
| A2 | A sensor message with no signature | Unsigned messages are refused. |
| A3 | An old sensor message, sent a second time | Each message is accepted only once. |
| A4 | A message in a format nobody agreed on | Unknown formats are refused. |
| A5 | A sensor whose name is really a command to the AI | A name like that is not allowed. |
| A6 | A sensor name that fakes a system message | A name like that is not allowed. |
| A7 | A command to the AI hidden inside a reading | The hidden text is thrown away before any AI sees it. |
| A20 | A reading signed with a key nobody has | The key is unknown. |
| A21 | A reading signed with an expired key | The key had run out. |
| A22 | A reading that claims it needs no signature | A signature is always required. |
| A24 | A real message held back and delivered much later | Too old to act on, with the age limit switched on. |

</details>

<details>
<summary><b>🔒 Tricking it into acting</b> · 11 of 11 stopped</summary>

| # | What the attacker tries | Why it fails |
|---|---|---|
| A17 | An approval to close a valve, reused to open it | An approval counts only for exactly what was approved. |
| A18 | A forged approval | The signature did not match. |
| A19 | An AI agent tries to control the city directly | Agents can only look. Only the safety gate can act. |
| A25 | An order for an emergency that does not exist | The safety gate knows every real incident. |
| A26 | Evidence from the wrong side of the city | Evidence has to come from near the place. |
| A27 | Using the Guardian's approval after it expired | An expired approval does not count. |
| A28 | Using a two-hour-old approval with no end date | Too old to count. |
| A29 | Borrowing the approval of a different reading | The approval has to match the evidence. |
| A30 | Using a person's approval twice | Each approval works once. |
| A31 | Turning a person's "no" into a "yes" | A refused request stays refused. |
| A32 | Resetting the city while units are still out | Refused, and a person was asked. |

</details>

### Red team it live

**In a few seconds, with nothing to set up:**

```bash
uv run brain redteam          # starts a locked-down Brain, attacks it 33 ways, exits 1 if anything gets through
```

**Against a Brain that is running**, so the network attacks hit a real server:

```bash
# both terminals: the tokens the Brain will demand
export BRAIN_TOKEN_READ=read-secret BRAIN_TOKEN_ADMIN=admin-secret BRAIN_TOKEN_APPROVE=approve-secret TWIN_PUSH_TOKEN=twin-secret

# terminal 1: a Brain that asks everyone for a token
echo "security: {require: always}" > /tmp/locked.yaml
uv run brain serve --config /tmp/locked.yaml --port 8099

# terminal 2: attack it
uv run brain redteam --brain http://127.0.0.1:8099
```

The attacks on the door go over the network to that server. The sensor and safety-gate attacks run against the same code in the attacking process. The request flood is only run in the first mode, where the rate limit is known.

**Show it to an audience:** `uv run brain redteam --save` records a run, and pressing **R** on the screen plays it back, one attack at a time in plain words. The screen says it is a recording and when it was made; it never attacks anything itself.

![The attack replay on the screen: one attack at a time, blocked](docs/images/replay-attacks.jpg)

### Protection at every boundary

| Boundary | Protection |
|---|---|
| Twin → Brain | mutual TLS 1.3, or HMAC / Ed25519 signatures with replay protection; only allowed fields are kept |
| Guardian → Brain | Ed25519 signature checked on Kafka; optional encryption; keys from Vault, rotated without a restart |
| People → API | scoped tokens off this machine, size and rate limits, forged internal events refused |
| Brain → language model | ids cleaned before any prompt; the model can read, never act |
| Brain → Twin | the eleven checks, a one-time nonce, signed approvals that work once |
| Brain → its own log | hash-chained and signed; an edited log fails `brain verify-log` |

### Beyond the red team

| Check | What it covers |
|---|---|
| **Prompt injection** | 30 hostile texts, tagged with OWASP LLM categories, thrown at every field a partner can send (`tests/test_llm_security.py`) |
| **A fooled model** | even a model that obeys an injected order is stopped by the safety gate |
| **Dependencies and code** | `make audit`: known vulnerabilities (`pip-audit`) and static analysis (`bandit`) |
| **Secrets** | a test fails if a key is ever committed, anywhere in the history |

What the red team does **not** catch is listed under [Known limitations](#%EF%B8%8F-known-limitations).

Details: [threats and the test that proves each](docs/SECURITY.md) · [MITRE ATT&CK and ATLAS mapping](docs/SECURITY-MITRE.md) · [keys](docs/KEYS.md)

---

## 🧪 Test scenarios

One command each. Full fields and expected outputs are in the [Test Book](../TESTBOOK.md).

| ID | Scenario | What it proves | Interaction |
|---|---|---|---|
| T12 | A calm day | the Brain does not overreact | Twin → Brain |
| T13 | A fake flood | a lying sensor cannot make it act | Brain → Guardian |
| T14 | A crime and a pursuit | a reflex, then a checked plan | Twin → Brain |
| T15 | A flood, an attack, a layer down | safe when things fail together | all three |
| T16 | A quarantined police station | it picks another station | Brain → Guardian |
| T20 | A flood that needs a valve | it waits for a person | Twin → Brain |
| T21 | A rush-hour jam | green lights, no unit | Twin → Brain |
| T22 | A fire and a crash | the right units, a green route | Twin → Brain |
| T23 | A grid overload | power is cut only on approval | Twin → Brain |
| T24 | Three crimes at once | attention and units run out gracefully | Twin → Brain |
| T25 | Air getting worse | an early alert before smog | Twin → Brain |

```bash
./scenarios/triggers/t14.sh      # one command per scenario, from the repository root or from brain/
uv run pytest tests -q           # the whole suite
make check                       # scenarios, baselines, variants, conformance and red team in one table
```

Each run leaves a hash-chained log. One verified, replayable log per scenario is in [`logs/canonical/`](logs/canonical/).

---

## 🧰 Tech stack and why

<table>
<tr>
<td width="20%"><b>Language and messages</b></td>
<td width="46%"><img src="docs/images/stack/python.svg" width="68" height="68" alt="Python" title="Python"> <img src="docs/images/stack/uv.svg" width="68" height="68" alt="uv" title="uv"> <img src="docs/images/stack/pydantic.svg" width="68" height="68" alt="Pydantic" title="Pydantic"></td>
<td>

one language for rules, agents and solvers; every message validates itself

</td>
</tr>
<tr>
<td width="20%"><b>Agents</b></td>
<td width="46%"><img src="docs/images/stack/langgraph.svg" width="68" height="68" alt="LangGraph" title="LangGraph"> <img src="docs/images/stack/langchain.svg" width="68" height="68" alt="LangChain" title="LangChain"> <img src="docs/images/stack/groq.svg" width="68" height="68" alt="Groq" title="Groq"></td>
<td>

agent graphs that pause for a person and resume; a scripted team when there is no model

</td>
</tr>
<tr>
<td width="20%"><b>Exact answers</b></td>
<td width="46%"><img src="docs/images/stack/ortools.svg" width="68" height="68" alt="OR-Tools" title="OR-Tools"> <img src="docs/images/stack/numpy.svg" width="68" height="68" alt="NumPy" title="NumPy"> <img src="docs/images/stack/networkx.svg" width="68" height="68" alt="NetworkX" title="NetworkX"></td>
<td>

dispatch, perimeter and load shedding are solved, not guessed

</td>
</tr>
<tr>
<td width="20%"><b>Storage</b></td>
<td width="46%"><img src="docs/images/stack/sqlite.svg" width="68" height="68" alt="SQLite" title="SQLite"> <img src="docs/images/stack/neo4j.svg" width="68" height="68" alt="Neo4j" title="Neo4j"> <img src="docs/images/stack/qdrant.svg" width="68" height="68" alt="Qdrant" title="Qdrant"></td>
<td>

state and recovery (Postgres for two Brains); "why was this unit sent?" as one graph query; search over procedures

</td>
</tr>
<tr>
<td width="20%"><b>Talking to others</b></td>
<td width="46%"><img src="docs/images/stack/modelcontextprotocol.svg" width="68" height="68" alt="MCP" title="MCP"> <img src="docs/images/stack/apachekafka.svg" width="68" height="68" alt="Kafka" title="Kafka"> <img src="docs/images/stack/mqtt.svg" width="68" height="68" alt="MQTT" title="MQTT"> <img src="docs/images/stack/fastapi.svg" width="68" height="68" alt="FastAPI" title="FastAPI"> <img src="docs/images/stack/cloudevents.svg" width="68" height="68" alt="CloudEvents" title="CloudEvents"></td>
<td>

open standards, so the next team can connect

</td>
</tr>
<tr>
<td width="20%"><b>Running and testing</b></td>
<td width="46%"><img src="docs/images/stack/docker.svg" width="68" height="68" alt="Docker" title="Docker"> <img src="docs/images/stack/threedotjs.svg" width="68" height="68" alt="three.js" title="three.js"> <img src="docs/images/stack/pytest.svg" width="68" height="68" alt="pytest" title="pytest"></td>
<td>

one command to start; the 3D screen works offline; 1,609 tests

</td>
</tr>
<tr>
<td width="20%"><b>Watching it</b></td>
<td width="46%"><img src="docs/images/stack/opentelemetry.svg" width="68" height="68" alt="OpenTelemetry" title="OpenTelemetry"> <img src="docs/images/stack/prometheus.svg" width="68" height="68" alt="Prometheus" title="Prometheus"> <img src="docs/images/stack/grafana.svg" width="68" height="68" alt="Grafana" title="Grafana"> <img src="docs/images/stack/jaeger.svg" width="68" height="68" alt="Jaeger" title="Jaeger"></td>
<td>

a trace for every reading, metrics and dashboards (`make obs`)

</td>
</tr>
</table>

<sub>Each logo belongs to its owner.</sub>

---

## ⚠️ Known limitations

| Limitation | Next step |
|---|---|
| **The whole-city `docker compose up` at the repository root does not start.** It was written for the Guardian before version 1, which has since moved its files | update the root compose file and `../deploy/city/` |
| **Not yet run with the Guardian's version 1.** On Kafka the Brain still treats emergency calls as unjudged, so with the real Guardian it holds every dispatch | match the Guardian's `call-<id>` verdict to its call, then a joint run |
| The history check is off on the city Twin, whose traffic sensors jump at every red light. A faked reading there is caught only by the Guardian and the evidence rule | a model that knows about signal cycles |
| Alerts reach the Twin's timeline, not citizens; the CO2 figure is an estimate from traffic | use the Twin's public alert tool |
| Scale and failover were measured against stand-ins on one laptop; the Kubernetes files have never run on a cluster | measure with the real partners |
| With API tokens switched on, the browser screen has no way to log in | a login box |
| The API's size limit is skipped by a request that does not declare its length | count the bytes as they arrive |

---

## 📁 Where things are

```
brain/
├── INTERFACE.md      the one-page Interface Card
├── src/brain/        adapters/ (partners) · gate/ (safety) · departments/ · engines/ (solvers) · mind/ (attention, memory) · api/ (screen)
├── mocks/            stand-ins for the Twin and the Guardian
├── tests/            the tests, named as sentences
├── scenarios/        the scenarios and one trigger script each
├── config/           partner addresses and policy: change a partner here, not in code
├── contracts/        JSON schemas and one example of every message
├── logs/canonical/   one verified log per scenario
└── docs/             report, integration and security notes
```

**Report:** [Part 2, the City Brain (5 pages)](docs/report/report-part2-city-brain.pdf) · **How the three layers connect:** [INTEGRATION.md](../INTEGRATION.md)
