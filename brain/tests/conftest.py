from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from brain.citygraph import MemoryGraphStore
from brain.contracts import (
    CONTRACT_VERSION,
    CitizenActivity,
    Incident,
    ReadingRef,
    SensorReading,
    TrustVerdict,
    VerdictStatus,
    utcnow,
)

ROOT = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 11, 2, 14, 0, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _environment(monkeypatch):
    monkeypatch.setenv("BRAIN_HOME", str(ROOT))
    monkeypatch.setenv("TWIN_HMAC_SECRET", "test-twin-secret")
    monkeypatch.setenv("BRAIN_HMAC_SECRET", "test-brain-secret")
    monkeypatch.setenv("BRAIN_APPROVAL_SECRET", "test-approval-secret")


@pytest.fixture(autouse=True)
def _memory_graph_unless_chosen(monkeypatch):
    """A test that leaves the graph store at its default runs in memory: never the developer's Neo4j, never the repo's state/qdrant,
    which one process at a time may open. A test that sets its own GraphConfig (the Neo4j and Qdrant tests) keeps it."""
    import brain.api
    import brain.commands.run
    from brain.backends import open_backends
    from brain.config import GraphConfig

    def chosen(graph, *args, **kwargs):
        return open_backends(GraphConfig(backend="memory") if graph == GraphConfig() else graph, *args, **kwargs)

    for module in (brain.api, brain.commands.run):
        monkeypatch.setattr(module, "open_backends", chosen)


class World:
    """A small city graph that tests fill with readings and verdicts."""

    def __init__(self) -> None:
        self.store = MemoryGraphStore()
        self.store.load_topology(json.loads((ROOT / "scenarios/topology/small-city.json").read_text()))
        self._seq: dict[str, int] = {}
        self._verdicts = 0

    def reading(self, sensor_id: str, type: str, zone_id: str, value: dict, at_s: float,
                status: str = "trusted", expires_in_s: float = 120, confidence: float = 1.0) -> str:
        self._seq[sensor_id] = self._seq.get(sensor_id, 0) + 1
        self._verdicts += 1
        reading = SensorReading(
            contract_version=CONTRACT_VERSION, sensor_id=sensor_id, type=type, zone_id=zone_id,
            timestamp=T0 + timedelta(seconds=at_s), sequence_no=self._seq[sensor_id], value=value,
        )
        verdict = TrustVerdict(
            verdict_id=f"verdict-{self._verdicts:04d}",
            reading_ref=ReadingRef(sensor_id=sensor_id, sequence_no=reading.sequence_no),
            status=VerdictStatus(status), confidence=confidence, issued_at=utcnow(),
            expires_at=utcnow() + timedelta(seconds=expires_in_s),
        )
        self.store.add_reading(reading, verdict)
        if type == "citizen_activity":
            self.store.add_sighting(reading, CitizenActivity.model_validate(value))
        return reading.reading_id

    def crime(self, at_s: float = 10, status: str = "trusted", entity_id: str | None = None) -> Incident:
        value = {"anomaly_type": "robbery", "confidence": 0.9, **({"entity_id": entity_id} if entity_id else {})}
        reading_id = self.reading("cam-07-02", "cctv_anomaly", "zone-07", value, at_s, status)
        incident = Incident(incident_id="inc-0001", type="crime", zone_id="zone-07",
                            occurred_at=T0 + timedelta(seconds=at_s), evidence=[reading_id], departments=["POLICE"])
        self.store.add_incident(incident)
        self.store.link_evidence(reading_id, incident.incident_id)
        return incident

    def sighting(self, citizen_id: str, zone_id: str, at_s: float, speed: float = 4.0, activity: str = "walking",
                 heading: str | None = None, status: str = "trusted") -> str:
        value = {"citizen_id": citizen_id, "activity": activity, "speed_kmh": speed, "heading_zone_id": heading}
        return self.reading(f"cit-feed-{zone_id[-2:]}", "citizen_activity", zone_id, value, at_s, status)


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture(scope="session")
def pg_server(tmp_path_factory):
    """An admin DSN for a Postgres server: `BRAIN_TEST_PG_DSN` if set, else a throwaway cluster when the server binaries are installed
    (stopped and deleted at the end); the test is skipped when there is neither, or no psycopg (`uv sync --extra ha`)."""
    pytest.importorskip("psycopg")
    if dsn := os.environ.get("BRAIN_TEST_PG_DSN"):
        yield dsn
        return
    initdb, pg_ctl = shutil.which("initdb"), shutil.which("pg_ctl")
    if not (initdb and pg_ctl):
        pytest.skip("no Postgres: set BRAIN_TEST_PG_DSN or install the server binaries (initdb, pg_ctl)")
    data = tmp_path_factory.mktemp("pg")
    subprocess.run([initdb, "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8", "--no-sync"], check=True, capture_output=True)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    options = f"-p {port} -c listen_addresses=127.0.0.1 -c unix_socket_directories='' -c fsync=off -c max_connections=200"
    subprocess.run([pg_ctl, "-D", str(data), "-l", str(data / "server.log"), "-o", options, "-w", "start"], check=True, capture_output=True)
    try:
        yield f"postgresql://postgres@127.0.0.1:{port}/postgres"
    finally:
        subprocess.run([pg_ctl, "-D", str(data), "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(data, ignore_errors=True)


class PgDatabases:
    """Fresh databases on the test server, one per name, dropped after the test."""

    def __init__(self, admin: str) -> None:
        import psycopg

        self._admin, self._made = psycopg.connect(admin, autocommit=True), {}
        self._base = admin.rsplit("/", 1)[0]

    def __call__(self, name: str, template: str | None = None) -> str:
        if name not in self._made:
            self._made[name] = f"t_{uuid.uuid4().hex[:12]}"
            self._admin.execute(f"CREATE DATABASE {self._made[name]}" + (f" TEMPLATE {self._made[template]}" if template else ""))
        return f"{self._base}/{self._made[name]}"

    def close(self) -> None:
        for db in self._made.values():
            self._admin.execute(f"DROP DATABASE IF EXISTS {db} WITH (FORCE)")
        self._admin.close()


@pytest.fixture
def pg_db(pg_server):
    """`pg_db("x")`: the DSN of a fresh database for this test (the same name, the same database)."""
    databases = PgDatabases(pg_server)
    yield databases
    databases.close()


class StateAt:
    """Where a test keeps the Brain's state: `state_at("brain.sqlite")` is a file in tmp_path, or a Postgres database of that name."""

    def __init__(self, backend: str, tmp_path: Path, databases: PgDatabases | None) -> None:
        self.backend, self._tmp, self._dbs = backend, tmp_path, databases

    def __call__(self, name: str):
        return self._dbs(name) if self._dbs is not None else self._tmp / name

    def copy(self, source: str, target: str):
        if self._dbs is None:
            shutil.copy(self._tmp / source, self._tmp / target)
        else:
            self._dbs(target, template=source)
        return self(target)


@pytest.fixture(params=["sqlite", "postgres"])
def state_at(request, tmp_path):
    """The restart tests run on both state backends (plan step S3.1)."""
    if request.param == "sqlite":
        yield StateAt("sqlite", tmp_path, None)
        return
    databases = PgDatabases(request.getfixturevalue("pg_server"))
    yield StateAt("postgres", tmp_path, databases)
    databases.close()
