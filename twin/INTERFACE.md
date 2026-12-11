# Interface Card: City Ground Zero Digital Twin

The twin is the city: traffic (SUMO), incidents and the emergency fleet, 200 citizens, utilities, air, parking, earthquakes and 555 sensors and actuators. It says **what is happening**. It does not decide the response (the **City Brain** does) and does not judge whether data can be trusted (the **Guardian** does).

## Transport and security

| | |
|---|---|
| Protocol | **MCP** (Model Context Protocol), JSON-RPC 2.0, protocol version `2025-06-18` |
| Transport | MCP **Streamable HTTP**: one endpoint, `POST https://<host>:8740/mcp`, one JSON-RPC message per request. A streamed tool call answers as Server-Sent Events. |
| Encryption | **TLS 1.3** on every link. There is no plain-HTTP port. |
| Authentication | **Mutual TLS**: each side presents a certificate with its private key (PEM files, like an SSH key pair). The certificate must be signed by an authority listed in `trusted_ca`, and its common name is the caller's **identity**. A peer without a valid certificate is refused during the handshake. |
| Authorisation | Each identity has an allow-list in `twin.conf`. The Brain may call every read-only tool plus `dispatch_units`, `post_briefing`, `set_valve` and `set_sector_service` (its valve and grid actuation). The Guardian may call every read-only tool plus `post_briefing`. Anything else is refused, and the refusal is logged. |
| Sessions | `initialize` returns an `Mcp-Session-Id` header that later requests must send back. An unknown session gets HTTP 404, so initialize again. A request resent with the same JSON-RPC `id` gets the original answer and is not run twice. |
| Correlation | Put `"_meta": {"correlationId": "INC-0003"}` in `tools/call`, and the call is filed in that incident's run log. |

## What the twin sends

| To | Tool on the partner | When |
|---|---|---|
| City Brain | `report_incident {incident, requests}` | An incident has emergency calls waiting for a unit: once with the first calls, and again if a call must be re-decided. A scheduled service round is reported with `requests: []`. |
| City Brain | `close_incident {incident, outcome, resolved_at_s, units}` | The scene is cleared and every unit is released. |
| Both | MCP `ping` | Every 3 s, to keep the link status. |

Example: twin → Brain (the `params` of the `tools/call` request).
```json
{"name": "report_incident", "_meta": {"correlationId": "INC-0001"},
 "arguments": {
  "incident": {"id": "INC-0001", "kind": "rear_end", "title": "Rear-end collision", "category": "collision", "severity": "moderate",
               "location": {"edge": "E_r3c4_r3c5", "pos": 46.9, "x": -39.54, "z": -192.15}, "point": {"x": -39.543, "z": -192.153}, "block": "B.4",
               "participants": ["civ_087", "civ_081"], "injuries": ["civ_087", "civ_081"], "units": [], "label": "T01 Rear-end collision"},
  "requests": [{"id": "INC-0001-R1", "ask": 1, "kind": "police", "role": "traffic_control", "aid_allowed": false, "location": {"x": -39.543, "z": -192.153}},
               {"id": "INC-0001-R2", "ask": 1, "kind": "ambulance", "role": "medical", "aid_allowed": false, "location": {"x": -39.543, "z": -192.153}}]}}
```
The expected reply is any object, for example `{"accepted": true, "case": "CASE-INC-0001"}`. The decision comes afterwards through `dispatch_units`.

**Supply crises** (`power_crisis`, `water_crisis`, category `utility`; Test Book T11 and T12). A source fails: the power plant loses
generation (it still delivers half the load it had; the grid's storage covers the rest until it runs out, then the grid sheds whole
sectors itself, least critical first), or the pump station of the reservoir feeding the most sectors stops (the reservoir runs down
and its sectors go dry as it empties). The report carries what failed and who depends on it, and the utility crew's call:
```json
"incident": {"id": "INC-0003", "kind": "water_crisis", "category": "utility", "severity": "severe", "block": "D.2",
             "crisis": {"kind": "water", "source": "Reservoir_B_4", "site": "Reservoir D.2", "sectors": ["C", "D", "E"], "active": true}, ...}
```
The partner layers act on it with the shared tools: `set_sector_service` (shed or ration a sector), `broadcast_alert`, valves and
pumps; `read_sensor GRID-01` / `RSV-<block>` show the source, `read_sensor SEC-<sector>` each sector's real supply
(`power_supplied`, `water_supplied`: 0 whatever the reason, a cut, the grid shedding it or a dry reservoir), its demand
(`sector_power_demand`) and `state.criticality`. The crisis ends when the crew has repaired the source (`close_incident` follows);
what a layer cut stays cut until it restores it. The stand-ins show one way to react: the Guardian checks the source's meter, the
Brain sheds or rations the least critical sectors (never one with a hospital or an emergency station), alerts them, and restores
them with an all-clear when the incident closes.

**Sectors.** Places are named on the city's 11 sectors A-K (`sumo/city_sectors.json`, the same lookup in the twin and the gateway);
a block label is a sector quarter, `A.1` ... `K.4`. Power and water are supplied per sector (all the buildings inside it), so a
sector's consumption, what a cut switches off and what the map highlights are the same buildings.

**What a sector uses**, hour by hour (`read_sensor SEC-<sector>`, graphed in the control room's sensor panel with the
reservoirs and the grid): its buildings' fixed load (industry, hospital, offices, shops, homes; `state.services` counts them),
the people there now (`people_present`: residents at home by night, workers and visitors by day, a hospital staffed round the
clock; `state.residents`, `state.jobs`) and its public ground (`state.land_m2`: street lighting by night, watering morning and
evening). A change of the clock glides the use over a few seconds. Each sector draws its water from the nearest reservoir
(`state.reservoir`, `reservoir_level`), which drains by what its sectors draw (`RSV-<block>`: `water_draw`, `hours_left`), so a
dry reservoir cuts only its own sectors. `state.power_out` / `state.water_out` say why a sector has no supply: `cut` (a layer or
the operator), `shed` (the grid shedding it), `dry` (its reservoir is empty); the control room's sector buttons show the same.

## What the twin receives

Every partner layer gets the same tools: the Brain and the Guardian share one broker and one contract, so `twin.conf` gives `[partner:brain]` and
`[partner:guardian]` the same `allow` list. The operator's controls (incidents, clock, weather, camera, pause) are not on it.

| From | Tool on the twin | Effect |
|---|---|---|
| any partner | `get_topology {}` | The layout in one answer: `zones` (sectors A-K), `adjacency`, and `facilities`, each `{id, type, zone_id, actuator_id, location}`: emergency depots (`police_station`, `hospital`, `fire_station`, `tow_yard`), `signal_controller` (`SIG-<sector>`), `drainage_pump` (`PMP-<sector>`), `grid_breaker` (`SEC-<sector>`), `valve` (`VLV-...`); and the sensors by zone. |
| any partner | `favour_signals {sector, seconds}` | The sector's signalised junctions give their queued approaches more green (only phase lengths change; order and ambers stay). |
| any partner | `set_signal_phase {intersection_id, phase, duration_s}` | `SIG-<sector>`: `green` favours the queues, `red` holds every approach, `yellow`/`flashing` flashes amber (give way). Back to each junction's plan afterwards, or at once with `restore_signals {sector}`. A junction an emergency unit or a scene holds is left alone. `read_sensor SIG-<sector>` shows the mode and what SUMO reports. |
| any partner | `set_pump_state {pump_id, state: on\|off}` | A sector's drainage pump: running, it lowers the surface water its flood gauges read (about 0.3 mm/s); stopped, the water flows back. |
| any partner | `recall_unit {unit_id, incident_id}` | The unit stands down and drives home; the call it answered opens again (another unit is sought, or the deciding layer is asked again). |
| any partner | `broadcast_alert {message, channel: sms\|siren\|app, zone_id}` | A public alert to one sector (or `ALL`): on the control room's event log and in `list_alerts`, with the people it reached. |
| any partner | `set_valve {id, state}`, `set_sector_service {id, service, state}` | A water valve; a sector's power or water (the grid breaker). |
| any partner | `isolate_device`, `quarantine_device`, `reinstate_device`, `release_device {device_id}`, `rollback_reading {reading_id}`, and `get_device_key`, `get_device_state`, `get_readings` | Device containment on the readings published to Kafka (real layers). |
| City Brain | `dispatch_units {incident, decisions[]}` | Answers emergency calls. Each decision gives a `request` and an `ask`, plus an `action`: `unit` (with a `unit` id), `mutual_aid` (only once `aid_allowed` is true), `hold` (wait), or `decline` (with a `reason`). The caller then phones that unit's facility, and the unit leaves when the call ends. |
| Brain, Guardian | any read-only tool, for example `read_vehicle`, `list_vehicles`, `list_emergency_units`, `list_incidents`, `list_dispatch_requests`, `read_sensor`, `read_all`, `read_sector`, `read_city`, `read_timeline` | Live data. Units are SI and every answer is time-stamped. Data tools can stream every 100 ms (`_meta.progressToken`). |
| Brain, Guardian | `post_briefing {to, summary, incident?, payload?}` | Puts one of the partner's own steps on the twin's timeline and run log, for example a question sent to the other partner or a verdict. |

Example: Brain → twin.
```json
{"name": "dispatch_units", "_meta": {"correlationId": "INC-0001"},
 "arguments": {"incident": "INC-0001", "decisions": [
   {"request": "INC-0001-R1", "ask": 1, "action": "unit", "unit": "POL-4", "reason": "closest free police unit (in station 48 m away)"},
   {"request": "INC-0001-R2", "ask": 1, "action": "unit", "unit": "AMB-1", "reason": "closest free ambulance unit (in station 179 m away)"}]}}
```
Reply (`structuredContent`):
`{"source": "city_ground_zero", "tool": "dispatch_units", "timestamp": "2026-11-08T12:45:06.739Z", "incident": "INC-0001", "applied": "INC-0001-R1: POL-4; INC-0001-R2: AMB-1"}`

Example: Guardian → twin. Call `read_vehicle {"id": "civ_087"}`. Reply: `{"id": "civ_087", "class": "car", "location": {"x": -42.18, "y": 0.0, "z": -192.25}, "sector": "B", "speed_mps": 0.0, "stopped": true, "road": "E_r3c4_r3c5", "incident": "INC-0001", ...}`

Example briefing, Guardian → twin: `post_briefing {"to": "brain", "incident": "INC-0001", "summary": "Verdict on INC-0001: trusted (civ_087 is at the scene ...)", "payload": {"verdict": "trusted", "confidence": 0.99, "evidence": [...]}}`

**On Kafka.** With the real layers each emergency call is also published to `telemetry-ingest` the moment it is raised, signed like a reading, as
the device `call-<request id>` (`reading_id` `r-call-<request id>-1`, `seq` 1); `get_device_key` answers its key. `read_all` gives each device's
last published `seq`, so a reading here can be matched to the verdict on it. Incidents carry the city's own `sector` and `block` (A.1 ... K.4).

If the Brain is unreachable, or a call goes 10 s without an answer, the twin's own dispatcher answers that call. The city keeps running, and the timeline records it.

## Kafka data streams (the twin pushes its data by itself)

The data tools are also published **without being called**: from the moment the city answers, the gateway calls each configured data tool again and again and puts every answer on a Kafka topic, so a layer only
consumes it. This adds to the MCP tools, it does not replace them. Address = topic (`twin.stream.<tool>` by default); `rate_hz` = readings per second. Configuration, message format, permissions and the
tools that change streams while the city runs (`start_stream`, `stop_stream`, `list_streams`, `publish_to` and `rate_hz` on every live data tool, all also in the MCP terminal) are in [deploy/streams.md](deploy/streams.md).

## The real Guardian (Kafka and a plain MCP endpoint)

The Guardian team's layer is not an MCP peer of the twin: it reads the twin's data from **Kafka**, answers on Kafka, and calls a few twin tools over **MCP**. The twin follows its contract
(`guardian/` in the triplet repository). Run with `--mock` the stand-in Guardian is used instead and none of this is active. Settings: `twin.conf` `[kafka]`, `[guardian_mcp]`, `[guardian_feed]`, `[guardian_ranges]`.

| Direction | Channel | What |
|---|---|---|
| twin → Guardian | Kafka `telemetry-ingest`, SASL/PLAIN user `twin` (Write) | one signed reading per device per second |
| Guardian → twin | Kafka `telemetry-confirmation`, group `twin-processor` (Read) | a signed verdict per device and window |
| Guardian → twin | MCP over plain HTTP, `GET /sse` (SSE) or `POST /mcp` (Streamable HTTP), port 8002 | key lookup, device list, containment |
| Guardian → twin | MCP over mutual TLS, `POST https://<twin-host>:8740/mcp`, certificate identity `guardian` | the same tools, containment included (`isolate_device`, `quarantine_device`, `reinstate_device`, `release_device`, `rollback_reading`), plus the twin's read tools |
| Guardian → Kafka `devices-metadata` | (its own service, from the twin's `list_devices`) | each device's place, unit and physical range |

**Readings.** Each metric the twin sends is a device for the Guardian, which judges one number per device. The first metric of a family keeps the sensor's id (`AIR-F.1`), the others
become `<sensor>.<metric>` (`AIR-F.1.pm2_5`); `twin.conf` lists them per family. The message (a flat JSON object, key = `device_id`):

```json
{"device_id": "AIR-F.1", "device_type": "air_air_quality_index", "reading_id": "r-AIR-F.1-1796137101", "value": 45.3, "unit": "AQI",
 "ts": "2026-12-01T16:20:01.512Z", "seq": 1796137101, "status": "ok", "location": {"lat": 36.806962, "lon": 10.179968},
 "device_metadata": {"device_type": "air_air_quality_index", "unit": "AQI", "lat": 36.806962, "lon": 10.179968, "min_val": 0.0, "max_val": 500.0, "zone_id": "F"},
 "sig": "<base64 Ed25519>"}
```

`sig` is the Ed25519 signature, base64, over the message without `sig` written as `json.dumps(body, sort_keys=True, separators=(",", ":"))`. Each device has its own key, derived
(HKDF-SHA256) from one secret seed (`keys/guardian-device-seed.bin`, created on first use, never committed). `seq` rises by one per message and starts at the epoch second, so a
restart is not read as a replay. `zone_id` is the sector letter (`A` to `P`), as in the Brain's topology; the latitude and longitude lay the city's metres around the origin in `twin.conf`.

**Verdicts.** The Guardian signs each verdict with its Ed25519 key over the text of the verdict body dumped twice (once to JSON text, then that text as a JSON string). The twin checks it against
`[kafka] guardian_public_key`. A verdict that does not verify is refused and reported on the timeline; a verified one updates the device's trust (`get_device_state`, `list_containment`).

**MCP tools offered to the Guardian** (only these; the Brain keeps using the mutual-TLS endpoint, whose Guardian-facing tools are unchanged):

| Tool | Answer |
|---|---|
| `get_device_key {device_id}` | the device's Ed25519 public key (base64, 32 bytes); `null` if unknown |
| `list_devices {zone_id?}` | each device's `device_id`, `zone_id`, `device_type`, `unit`, `lat`, `lon`, `min_val`, `max_val`, `status` |
| `get_city_state` | `{sim_time, total_devices, zones: {sector: {devices: [...]}}}` |
| `get_device_state {device_id}` | latest value, `seq`, `status`, and the latest verdict |
| `get_reading`, `get_readings` | recently sent readings |
| `isolate_device`, `quarantine_device`, `reinstate_device`, `release_device {device_id}` | `{"status": "ok", "device_id", "new_status"}` or `{"status": "error", "message"}` |
| `rollback_reading {reading_id}` | marks a sent reading `rolled_back` |

Answers carry both `content` (one text block per list element) and `structuredContent`, as the Guardian's own clients read them. A contained device keeps reporting, marked `isolated` or
`quarantined` in `status`, and the Guardian drops what it says. This endpoint cannot ask for a certificate (the Guardian's clients have none), so it is plain HTTP and bound to the addresses in
`[guardian_mcp] listen` (loopback and the Docker bridge); keep it off other networks. Every containment call is a line on the timeline.

**Checking it.** `list_containment` (read-only, on the mutual-TLS endpoint) shows the link: connected or not, devices sent, contained devices, verdict counts. The timeline shows `TWIN → GUARDIAN` publish
summaries every 30 s and each `GUARDIAN → TWIN` verdict that is not trusted.

## Production secrets (Vault) and encryption (JWE)

With the real layers and twin.conf `[vault]` set (an address, and the `twin-app` AppRole's role_id and secret_id in `twin/keys/vault`), the
launcher starts the twin's **Vault Agent** (HashiCorp's `hashicorp/vault` image, `deploy/vault/agent.hcl`). The agent logs in with AppRole and
writes every secret the `twin-app` policy grants, as Vault returns it, into `twin/.runtime/vault/secrets`. It reads Vault again every 30 s.

| Vault path (KV v2, mount `secret`) | Used for |
| :--- | :--- |
| `comm/guardian/twin/public` | encrypting what goes to the Guardian (`telemetry-ingest`) |
| `comm/brain/twin/public` | encrypting the `twin.stream.*` data streams for the Brain |
| `comm/twin/guardian/private`, `comm/twin/brain/private` | opening anything the Guardian or the Brain encrypts for the twin |
| `broker/kafka/twin` | the twin's broker user: Kafka over **SASL_SSL** (`username`/`password`; `mechanism` and `bootstrap` if present) |
| `broker/kafka/ca` | the broker's certificate authority (TLS) |

**Encryption.** Every Kafka message the twin sends is an RFC 7516 compact JWE with A256GCM content encryption, made with the reader's public
key. X25519 and EC keys use `ECDH-ES+A256KW` and RSA keys use `RSA-OAEP-256`. The header carries the key's `kid` from Vault. This is the
construction the Guardian's `jobs/jwe.py` and the Brain's `decrypt_jwe` open; `tests/layers/test_vault_jwe.py` checks both. A reading is
still signed per device (Ed25519) inside the JWE, so the Guardian decrypts, then verifies as before. With encryption on and a key missing,
nothing is sent, never the clear text. `[encryption]` chooses who each kind of message is for (`telemetry = guardian`, `streams = brain`, or
`none`).

**Rotation.** The twin watches the rendered files: a rotated broker password is given to the running Kafka clients without reconnecting. A
peer's new public key (checked against its `fingerprint`) is used 60 s after it appears, so its owner's agent has the matching private key
first. The twin's previous private keys keep opening messages for an hour. The rotator may also POST `{"rotation": true}` to the twin's
trigger, `http://<twin host>:8743/rotation` (`TWIN_ROTATION_URL`). That restarts the agent so it reads Vault at once.

**MCP authentication keys.** `python src/tools/mcp/export_partner_keys.py` writes `keys/export/brain`, `keys/export/guardian` (the triplet
authority's certificate, that layer's own certificate and private key, the twin's certificate) and `keys/export/public` (certificates only).

## Errors

- **JSON-RPC errors:**
  - `-32700`: the body is not JSON.
  - `-32600`: not a JSON-RPC 2.0 object.
  - `-32601`: unknown method.
  - `-32602`: unknown tool or missing parameter.
  - `-32001`: unknown session or identity.
  - `-32003`: tool not allowed for this identity.
- **Tool errors:** the response carries `"isError": true` and `structuredContent.error = {code, message}`. The codes are `invalid_arguments`, `bad_value`, `unknown_incident`, `unknown_vehicle`, `unknown_device`, `city_unreachable` and so on. A refused request changes nothing.

## Connecting a partner (nothing is hard-coded)

Everything is in `twin/twin.conf`. Paths are relative to that file.

1. **Exchange authorities.** Give the partner `twin/keys/triplet-ca.cert.pem`, the twin's endpoint (`https://<twin-host>:8740/mcp`) and the twin's identity (`city-twin`). Add the partner's CA certificate to `trusted_ca` (comma separated). If you want one authority for the whole triplet instead, sign the partner's certificate with `triplet-ca`, using `twin/src/tools/mcp/make_keys.py`.
2. **Point at them.** In `[partner:brain]` (or `[partner:guardian]`), set `url` to their endpoint, `identity` to the common name of their certificate, and `standin = no` so the bundled stand-in is not started. If their tools have other names, set `report_tool` and `close_tool`.
3. **Open the twin to the network** if they run on another machine. Set `listen_host = 0.0.0.0` and add the machine's address to `hostnames`. With `manage_keys = yes`, the launcher re-issues the twin's certificate for the new names.
4. **Run** `./run_control_room.sh`. The timeline header shows each link as connected and verified, and the first line of each run log names the layers.

Check a link by hand with a client certificate the twin trusts:
```bash
curl --cacert twin/keys/triplet-ca.cert.pem --cert twin/keys/city-brain.cert.pem --key twin/keys/city-brain.key.pem -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl"}}}' https://127.0.0.1:8740/mcp
```
