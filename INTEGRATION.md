# Integration

How the three layers connect, as built and run between 7 and 11 December 2026. Interfaces in detail: `twin/INTERFACE.md`, `brain/INTERFACE.md`, `guardian/README.md` (the Guardian has no one-page card yet).

## Diagram

```mermaid
flowchart LR
    T["Digital Twin<br/>(Godot + SUMO)"]
    G["Guardian<br/>(Kafka, Flink, scoring)"]
    B["City Brain<br/>(safety gate)"]
    T -- "signed readings and calls<br/>Kafka telemetry-ingest" --> G
    G -- "signed verdicts<br/>Kafka telemetry-confirmation" --> B
    G -- "verdicts; containment<br/>Kafka, MCP :8002" --> T
    T -- "readings, layout<br/>MCP over mutual TLS :8740" --> B
    T -- "emergency calls<br/>MCP over mutual TLS :8741" --> B
    B -- "actuator calls<br/>MCP over mutual TLS :8740" --> T
```

## Links

| Link | Message | Transport | Protection |
|---|---|---|---|
| Twin to Brain | sensor readings (`read_all`, polled), city layout (`list_sectors`, `list_emergency_units`) | MCP, Streamable HTTP, `:8740` | mutual TLS 1.3; readings are not signed on this link |
| Twin to Brain | emergency calls and closures (`report_incident`, `close_incident`) | MCP, the Brain listens on `:8741` | mutual TLS 1.3 |
| Twin to Guardian | one message per device metric per second, and one per emergency call (`call-<request id>`) | Kafka `telemetry-ingest` | SASL_SSL, user `twin`; Ed25519 signature per device |
| Guardian to Brain | trust verdict per device, and per call | Kafka `telemetry-confirmation` | SASL_SSL, user `brain`, read only; Ed25519-signed verdict, checked by the Brain; may be JWE-encrypted |
| Guardian to Twin | verdicts; isolate, quarantine, release, roll back | Kafka `telemetry-confirmation`; MCP over plain HTTP `:8002` | signed verdicts; the MCP endpoint is bound to loopback and the Docker bridge only |
| Brain to Twin | `dispatch_units`, `favour_signals`, `post_briefing` | MCP, `:8740` | mutual TLS 1.3; the Twin's allow-list per identity; the Brain's safety gate before any call |
| Brain to Guardian | none on this stack: the Brain reads verdicts, it does not ask for them | - | - |

The Brain also speaks a REST verdict request (`guardian.adapter: rest` or `v1`) for a Guardian that offers one: configuration, not code.

## Shared contract

- **Reading identity:** device id (for example `AIR-F.1`). `read_all` carries no sequence number, so the Brain numbers readings itself and uses the device's newest verdict, at most 60 s old.
- **Emergency calls:** a call is a signed reading of device `call-<request id>` (for example `call-INC-0001-R1`). The Guardian publishes a verdict for it; the Brain's gate cites that verdict as `trust_ref`.
- **Signing:** Ed25519 on both Kafka topics; mutual TLS between Twin and Brain.
- **Zones:** the Twin's sectors (11, `A` to `K`), read by the Brain at start-up.
- **Sensor families the Brain reads:** air, traffic, flood.
- **Actions the Twin lets the Brain take:** dispatch a unit, favour a sector's signals, post an alert note, set a valve, cut or restore a sector's power. The city layout the Brain reads names no valve or breaker, so valve and grid calls go unused on this city.

## Addresses and configuration

No address is hard-coded. Twin: `twin/twin.conf` and `twin/layers.conf`. Brain: `brain/config/partners*.yaml`, with `TWIN_URL` and `GUARDIAN_URL` overriding (`.env.example`). The Brain's production file is `brain/config/partners.prod.yaml`: the real Twin, and the Guardian's own Kafka and Vault, with every secret read from files the Vault Agent writes (`deploy/brain-vault/README.md`).

## Running it

| What | Command | Screen |
|---|---|---|
| The Twin and the Brain in containers, the Guardian remote | `docker compose up -d --build --wait` (Linux; Twin without its 3D window). Two Vault agents fetch this machine's secrets from the Guardian's Vault, and the Twin and the Brain use the Guardian's Kafka (`deploy/brain-vault/README.md`: the `.env` and the two AppRoles are needed) | Brain `http://127.0.0.1:8790`, Twin `http://127.0.0.1:8870` |
| The whole city on the host, with a local Guardian and the Twin's 3D control room | `./twin/run_control_room.sh` | Brain `http://127.0.0.1:8790`, Twin control room window |
| The Brain on the real Twin and the Guardian's own broker | `KAFKA_BRAIN_USERNAME=brain uv run --extra kafka brain serve --live --config config/partners.prod.yaml` (from `brain/`) | `http://127.0.0.1:8080` |
| The Brain with stand-ins, in containers | `cd brain && docker compose --profile core up -d --build --wait` | `http://127.0.0.1:8080` |
| Twin + Brain on the host, the Guardian remote | `brain/scripts/with_twin.sh --prod [--headless]`, then `brain/scripts/with_twin.sh trigger building_fire` | `http://127.0.0.1:8080` |
| Twin + Brain on the host with a mock Guardian | `brain/scripts/with_twin.sh`, then `brain/scripts/with_twin.sh trigger building_fire` | `http://127.0.0.1:8080` |
| One Test Book scenario | `./scenarios/triggers/t14.sh` (`t12` to `t25`; `j1`, `j2` on a running city) | log in `logs/` |

## Emergency calls and verdicts

The Guardian judges readings in 20 s windows, and the Twin gives up on the Brain's dispatch after 10 s. So a call needs its own, fast verdict.

- The Twin sends each call to the Guardian as a signed reading of `call-<request id>` (Twin commit `0c6a24a`, 10 December).
- The Guardian checks the signature, judges the call as it arrives and publishes a signed verdict on `telemetry-confirmation`.
- The Brain waits for it (8 s in `partners.prod.yaml`). With no verdict its gate refuses the dispatch and the Twin's own dispatcher answers after 10 s.

The verdict says that the Twin signed a call with this id in the last 30 s. It does not say the incident is real, and it does not cover the call's content (category, place), which reaches the Brain over mutual TLS.

Before this, on 7 December, no call had a verdict: the Brain refused every dispatch and the Twin's dispatcher answered 12 calls itself (J1, `logs/j1-*`).

## What the compose city adds

The root `docker-compose.yml` runs the Twin and the Brain on this machine with overrides that change none of the other teams' files. The Guardian is not part of it: its Kafka and its Vault are the Guardian team's own.

| Override (`deploy/city/`) | Why | Works around |
|---|---|---|
| `calls_to_guardian.py` | starts the Twin's gateway with the Brain's signal control. Its call bridge is off (`CITY_BRIDGE_CALLS=0`): the Twin sends each call to the Guardian itself since 10 December | Twin |
| `instrument_noise.py` | the Twin rounds readings to 0.1, so a quiet sensor sent one value for minutes and the Guardian called it stuck (`sensor_malfunction`). With +-0.1 of noise, trusted devices went from about half to 156 of 184 (off: `CITY_SENSOR_NOISE=0`) | Twin |
| `signal_control.py` | adds the Twin tool `favour_signals` for the Brain: a sector's junctions give queued approaches more green, keeping order and ambers, and leaving any junction held for a unit | Twin |
| `steady_city.py` | builds the `read_all` answer on the main thread: the Twin's worker-thread version crashed Godot (signal 11) three times on 8 December | Twin |
| `more_units.py` | eight extra patrol units: with 2 fire engines, one building fire takes both | Twin |
| `twin.sh` | makes the Twin's mutual-TLS keys, and points a copy of `twin.conf` at the Guardian's Vault and Kafka, as `with_twin.sh --prod` does | Twin |
| `run.py` | starts the Brain on `partners.prod.yaml`, with this Twin's keys instead of the Twin team's (valid for their machine only) | Brain |

The Twin team's certificates are valid for `localhost` only, so the Twin and the Brain run on the same machine.

## One scenario end to end

**A rear-end collision on the real city** (compose city, 9 December; Figure 2.5 of the report): the Twin reports four calls; the Guardian judges each; the Brain decides within 0.1 to 1 s; the gate checks the call against the verdict; the Twin accepts an ambulance, police and two tow trucks 4 to 5 s after the report. Without the Brain the Twin's own dispatcher answered after 70 to 100 s. Across the day: incidents acted on 10 of 10 (5 of 14 before), Twin cases missed 0 of 3 (5 of 5 before).

**With the real Twin and Brain, mock Guardian** (J2, `logs/j2-*`, 7 December). The chain ends in units on the road:

| Time | Who | What happened |
|---|---|---|
| 11:53:06.517 | Twin to Brain | reports a building fire with 4 calls |
| 11:53:06.697 | Brain to Twin | sends `FIRE-1`, holds the second fire call (rule `FIR-001`) |
| 11:53:06.855 | Twin to Brain | dispatch accepted |
| 11:53:07.371 | Twin to Brain | police and ambulance accepted too |

**With the Brain's mocks** (T14, `logs/t14-*.jsonl`). The full chain, when every reading is judged:

| After the robbery report | What happened |
|---|---|
| 0 ms | Twin sends a signed camera report of a robbery |
| 5 ms | Guardian verdict `trusted`; Brain opens a crime incident |
| 667 ms | Twin sends the sighting that completes the evidence: the suspect runs |
| 683 ms | Brain decides: send a police unit, citing the verdict |
| 690 ms | Twin answers: dispatched |

**In production** (11 December): the Brain ran on `config/partners.prod.yaml` with the real Twin and the Guardian's own Kafka and Vault, and acted on the signed verdicts.

## How the teams work together

- **Tools:** one repository, one folder per team, pull requests into `main`.
- **Sync schedule:** _to fill_ (when the teams meet or message).
- **A partner changed:** on 7 December the Twin moved from 16 sectors to 11. The Brain reads the sectors from the Twin at start-up and needed no code change. Its launcher also had to rebuild the Twin's cache (`brain/scripts/with_twin.sh`). On 9 December the Guardian moved to version 1, with Kafka over TLS and encrypted verdicts: the Brain changed one adapter and its configuration.
- **A partner failed:** with the Guardian silent (T15, T19), the Brain acts on nothing it has not been given a verdict for.
- **Joint runs:** 7 December, the three layers connected and the Guardian returned 920 verdicts (J1); with the Brain's mock Guardian the real Twin accepted the Brain's dispatches (J2). 9 December, all three real layers in the compose city dispatched units. 11 December, the production run above.
