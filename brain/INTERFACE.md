# City Brain: Interface Card

Contract `2026-09-17`. Schemas: `contracts/schemas/` (also `GET /schemas`); examples: `contracts/examples/`. Full guide: `docs/INTEGRATION-brain.md`. The three layers together: `../INTEGRATION.md`.

## What the Brain receives

| From | Message | Default | With this triplet's city |
|---|---|---|---|
| Twin | sensor readings, city layout | MCP `list_readings`, `get_topology` | MCP `read_all`, `list_sectors`, `list_emergency_units` (mutual TLS) |
| Twin | emergency calls | as readings | the Brain listens on `:8741`: `report_incident`, `close_incident` |
| Guardian | trust verdicts | REST `POST /verdicts`, `GET /quarantine/{id}` | Kafka `telemetry-confirmation`, Ed25519-signed |
| Both | their own timeline events (optional) | `POST /api/events`, CloudEvents 1.0, `twin.*` or `guardian.*` | same |

```json
{"contract_version":"2026-09-17","sensor_id":"tcam-05-01","type":"traffic_camera","zone_id":"zone-05","timestamp":"2026-10-12T19:41:57Z","sequence_no":1,"value":{"congestion_score":0.82},"provenance":{"signed_by":"twin","hmac":"d53e70d8…"}}
```
```json
{"verdict_id":"verdict-000001","reading_ref":{"sensor_id":"cam-07-02","sequence_no":1},"status":"trusted","confidence":0.97,"reasons":["rate_ok"],"issued_at":"2026-10-12T19:41:56Z","expires_at":"2026-10-12T19:43:56Z"}
```

The city's messages (a device in `read_all`, a pushed call, a Kafka verdict, the Brain's answer), shortened:

```json
{"read_all_device":{"id":"AIR-F.1","kind":"sensor","family":"air","sector":"F","readings":{"pm2_5":{"value":7.5,"unit":"ug/m3"}}},
 "report_incident":{"incident":{"id":"INC-0004","category":"fire","block":"F.1"},"requests":[{"id":"INC-0004-R1","ask":1,"kind":"fire"}]},
 "verdict":{"verdict_id":"…","reading_id":"…","device_id":"AIR-F.1","state":"TRUSTED","trusted":true,"trust":0.97,"reasons":[],"issued_at":"…","expires_at":"…","sig":"…"},
 "dispatch_units":{"incident":"INC-0004","decisions":[{"request":"INC-0004-R1","ask":1,"action":"unit","unit":"FIRE-1","reason":"Rule FIR-001."}]}}
```

## What the Brain sends

Actuator calls, signed when a key is configured (`dispatch_unit`, `broadcast_alert`, `recall_unit`, `set_signal_phase`, `set_valve_state`, `set_grid_connection`, `set_pump_state`), only for tools the Twin lists. The city Twin gets `dispatch_units`, `set_valve` and `set_sector_service` over mutual TLS, and an alert as a `post_briefing` note on its timeline.

```json
{"contract_version":"2026-09-17","actuator_id":"police-dispatch-05","action":"dispatch_unit","params":{"unit_type":"police","zone_id":"zone-07","incident_id":"inc-0001","mode":"pursuit"},"requesting_layer":"city_brain","justification":"Rule POL-001.","trust_ref":"verdict-000004","provenance":{"signed_by":"city_brain","hmac":"846249a6…"}}
```
```json
{"status":"dispatched","unit_id":"unit-p-01","eta_minutes":3}
```

Also timeline events (`GET /events`, Server-Sent Events; the green watch's are `brain.green.report`, `brain.green.warned`, `brain.green.failed`; an incident that comes back is `brain.incident.reopened`), why a decision was made (`/api/decisions/{id}/explanation`) and run measures (`/api/kpi`).

```json
{"specversion":"1.0","id":"evt-000012","source":"city-brain","type":"brain.decision.made","time":"2026-10-12T20:28:33Z","subject":"inc-0001","data":{"decision_id":"dec-0002","trust_ref":"verdict-000004"}}
```

## What the Brain refuses from a partner

- A bad device, call or verdict (each says why on the timeline). A reading with a bad signature, a `sequence_no` that does not increase, an unknown `contract_version`, or an id outside letters, digits and `. _ : # -`.
- A verdict that answers another reading.
- To act on evidence that is untrusted, expired, undated and older than 15 minutes, or more than 2 zones from the target.
- A `twin.live_reset` while units are out (`409`), or repeated within 10 s (`429`).

Valve and grid calls also wait for a person's approval, which expires.

## Pointing the Brain at a different partner

A partner that speaks one of these: edit `config/partners.yaml`, no code. Another protocol needs one new adapter file; the decision logic does not change. `TWIN_URL` and `GUARDIAN_URL` override the addresses. `twin.adapter`: `mcp`, `http`, `mqtt`, `city`, `kafka`; `guardian.adapter`: `rest`, `v1`, `kafka`. `type_aliases` and `profiles` rename sensor types and fields (`brain onboard` proposes them).

```yaml
twin:     {adapter: mcp,  url: http://twin-host:8000/mcp}
guardian: {adapter: rest, url: http://guardian-host:8100}
```

Check a partner with `uv run brain conformance`; attack the Brain with `uv run brain redteam`.
## Authentication and integrity

- **Readings and calls:** HMAC-SHA256 or Ed25519 over canonical JSON, with key ids and rotation (`/.well-known/jwks.json`); calls carry `issued_at` and a one-time nonce. The city Twin signs no readings: mutual TLS protects that link.
- **The Brain's API:** off loopback every route needs a bearer token with a scope (`read`, `analyse`, `push`, `approve`, `admin`). The demo containers turn this off.
