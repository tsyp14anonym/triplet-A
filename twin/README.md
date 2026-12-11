# The Digital Twin layer

The twin is the city itself. It runs with either of two sets of partner layers:

- **the real City Brain and Guardian** (the default): the other teams' code, pulled from the triplet repository. The twin speaks to them in their own protocols: signed readings on **Kafka**, the Guardian's verdicts back on Kafka, a plain **MCP** endpoint for the Guardian's key lookup and containment calls, and mutual-TLS **MCP** with the Brain;
- **the stand-ins** (`--mock`): `mocks/` holds a stand-in Brain and Guardian. They are real processes with their own keys, MCP endpoints and configuration, so the twin's side of every exchange is what it would be with the real teams. Nothing needs Docker or a network.

## The map

The city is **Les Berges du Lac, Tunis**, built from OpenStreetMap (`twin/src/sumo/osm/map.osm`) by `twin/src/scripts/build_sumo_city.py`: 212 street segments, 16 signalised junctions, 4 entry and 5 exit gates, right-hand traffic. The same script writes `city_map.json` (street graph, signals, gates) and `city_geo.json` (footprints, parks, water). The land around it is made by `twin/src/scripts/build_terrain.py` with the Terrain3D addon: NASA SRTM relief plus the real land cover (the airport, the RN9 highway, the stepped quay, the Lac de Tunis with its causeway and island). Buildings are drawn by `shaders/facade.gdshader` from each lot; trees by `scripts/vegetation_meshes.gd`; the sky by `shaders/city_sky.gdshader`.

After a change to the streets or lots, re-bake in this order: `tools/compute_garbage_bins.gd`, `tools/compute_parking_lots.gd`, `tools/compute_emergency_depots.gd`. Frame cost of the look is measured with `tests/bench_city_visual.gd`; renders for comparison with the real map come from `tests/render_city_map.gd` and `tests/render_city_ortho.gd`. (Older parts of `docs/DETAILS.md` still describe the previous 9 x 9 grid city.)

## Run this layer

From this folder (`twin/`):

```bash
./run_control_room.sh --mock           # the control room with the stand-ins as the Brain and the Guardian (nothing else needed)
./run_control_room.sh                  # the control room with the real Brain and Guardian (needs Docker; see "The real layers")
../scenarios/T01_rear_end_collision.sh --mock   # one scenario, start to finish (leave --mock out for the real layers)
./run_control_room.sh --tests          # every test of this layer
```

The first run sets up what is missing, asking before it installs anything (see the root README).

## The real layers

`layers.conf` says where the Brain and the Guardian come from (the triplet repository, folders `brain/` and `guardian/`, read-only) and how they run on this machine. The launcher
pulls them into `.runtime/remote`, generates the credentials and the configuration it writes for them (`.runtime/layers`, never committed), builds their Python environments and
Docker images (several GB, the first time), then starts:

| What | Where | How the twin reaches it |
|---|---|---|
| the Guardian's Kafka cluster (3 brokers), database and stream job, key lookup and metadata services | Docker | Kafka, SASL user `twin`: write `telemetry-ingest`, read `telemetry-confirmation` |
| the Guardian's scoring service (verdicts) | a process | through Kafka |
| the City Brain | a process | MCP over mutual TLS (twin.conf `[partner:brain]`), the Brain's `city` adapter |

The twin sends the Guardian one Ed25519-signed message per reading and answers its MCP calls; it checks the signature of every verdict it reads. How, and the exact messages, are
in [INTERFACE.md](INTERFACE.md) ("The real Guardian"). Every address, credential path, topic and which sensors are sent is in `twin.conf` (`[kafka]`, `[guardian_mcp]`,
`[guardian_feed]`, `[guardian_ranges]`); nothing is written in the code.

Other layers on other machines: put their addresses in `twin.conf` and `layers.conf` (a hosted broker: `[kafka] bootstrap`, `password_file`, `guardian_public_key`).
`./run_control_room.sh --update-layers` pulls the Brain and the Guardian again.

## How it is put together

```
src/                    Godot 4.7.2 project (res:// is this folder)
  scenes/, scripts/     the city, its society, utilities, incidents (GDScript) and the control room
  scripts/sumo_bridge.py, incident_engine.py, incident_types.py
                        SUMO traffic over TraCI, and the incident and emergency engine
  scripts/sim_api.gd    the city's device interface (local JSON over TCP), used by the MCP server and the gateway
  tools/mcp/            the MCP tools (city_mcp_server.py), the partner gateway (twin_gateway.py), the secure
                        transport (mcp_https.py), keys (make_keys.py), the run-log reader (runlog.py)
  tools/guardian/       the link to the real Guardian: signed readings and verdicts on Kafka, its plain MCP endpoint, containment
  tools/layers/         layers.py: pulls and runs the real Brain and Guardian (Docker, uv)
  tools/scenario/       the Test Book runner behind scenarios/*.sh
  tools/dashboard/      the web dashboard (an MCP client)
mocks/                  brain_standin.py, guardian_standin.py and their standins.conf
deploy/                 guardian.override.yml: what differs from the Guardian team's own Compose files on this machine
run_control_room.sh     the one launcher (set up, repair, run; --mock for the stand-ins)
tests/                  run_tests.sh, the Godot tests (*.gd), tests/mcp (MCP server, terminal, dashboard), tests/layers
                        (secure transport, dispatch decisions, configuration, keys, run logs)
twin.conf               the whole link configuration (the Brain, the Guardian, Kafka)
layers.conf             where the real Brain and Guardian come from, and how they run here
keys/                   the PEM key pairs (created by the launcher, never committed)
.runtime/               Godot, Python and SUMO (installed by the launcher, never committed)
```

## A message's way through

1. The **twin detects** an incident: the drivers phone for help, and each call needs a responding unit.
2. The partner gateway reports it to the **City Brain** (`report_incident`).
3. The Brain asks the **Guardian** to verify the report. The Guardian reads the twin's live data itself (`read_vehicle`, `read_sector`) and returns a verdict.
4. The Brain reads the emergency fleet (`list_emergency_units`) and answers each call through the twin's actuator tool `dispatch_units`.
5. The twin carries out the decision: the caller phones that unit's facility, and the unit drives out when the call ends. It then reports the end (`close_incident`).

Every step is a line in the run log, in the control room's bottom window and on the Timeline. Messages between the Brain and the Guardian reach the twin's timeline as briefings (`post_briefing`).

If the Brain is unreachable or slow (no answer within 10 s), the twin's own dispatcher answers the call with the same rule: the closest free unit of the kind asked for. The city never waits on a missing partner.

See [INTERFACE.md](INTERFACE.md) for the messages, examples and how to connect a real partner.
