# TSYP Challenge Triplet

Phase 2 of City Brain Convergence. Three teams build one smart city:

| Layer | Folder | Question | Team |
|---|---|---|---|
| Digital Twin | [`twin/`](twin/) | What is happening in the city? | _to fill_ |
| City Brain | [`brain/`](brain/) | What should we do? | _to fill_ |
| Guardian | [`guardian/`](guardian/) | Is this data telling the truth? | _to fill_ |

## Members

| Name | Team | Role | GitHub |
|---|---|---|---|
| _to fill_ | | | |

## Start the whole city

```bash
docker compose up -d --build --wait          # all three real layers (Linux, Docker 26+; the first build is several GB)
docker compose run --rm trigger rear_end     # one incident; also vehicle_fire, building_fire, red_light_tbone
docker compose down                          # add -v to forget the generated keys and data
```

| Screen | Address |
|---|---|
| City Brain: decisions and refusals, live | `http://127.0.0.1:8790` |
| Digital Twin: city map, sensors, controls | `http://127.0.0.1:8870` |
| Guardian: its stream job (Flink) | `http://127.0.0.1:8081` |

**With the real Guardian the Brain holds every emergency dispatch** (the Guardian gives calls no verdict yet), and the Twin's own dispatcher answers after 10 s. To see the Brain dispatch, run it with its mock Guardian, and say so when showing it:

```bash
docker compose -f docker-compose.yml -f deploy/city/mock-guardian.yml up -d --build --wait
```

The compose stack runs a larger fleet than the Twin ships with (8 more units on patrol, `deploy/city/more_units.py`; `CITY_EXTRA_UNITS=0` and `--build` to turn it off), because a busy city ran out of units.

Keys and passwords are generated into Docker volumes on the first start; none is in the repository. The Twin runs without its 3D window here; for the window use `./twin/run_control_room.sh` instead (not both at once: same ports).

Without the other layers, the City Brain with its stand-ins: `cd brain && docker compose --profile core up -d --build --wait` (screen at `http://127.0.0.1:8080`; a demo setup, with API tokens off).

One Test Book scenario: `./scenarios/triggers/t14.sh` (log in `logs/`). Each layer also runs alone with mocks of the other two: see its own `README.md`.

## Layout

| Path | Content | Owner |
|---|---|---|
| `README.md` | this overview | all |
| `INTEGRATION.md` | how the three layers connect | all |
| `TESTBOOK.md` | test scenarios and expected outputs | all |
| `docker-compose.yml`, `deploy/city/` | start the whole city | all |
| `scenarios/triggers/` | one trigger per Test Book scenario (R2) | all |
| `logs/` | one log per scenario run (R2) | all |
| `docs/` | report, pitch, diagrams | all |
| `twin/`, `brain/`, `guardian/` | each team's layer: `README.md`, `INTERFACE.md`, `src/`, `mocks/`, `tests/` | that team |

## Rules

- Each team commits only inside its own folder (`.github/CODEOWNERS`). Root files are shared.
- R1: every layer runs on its own with mocks and has a one-page `INTERFACE.md`.
- R2: every scenario starts with one trigger and leaves a log in `logs/`.
- R3: a live timeline shows reading, verdict, decision and action with timestamps.
- Partner addresses and secrets live in configuration and `.env`, never in code. `.env` is never committed.
