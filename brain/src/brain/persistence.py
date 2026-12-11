"""The Brain's working memory on disk, so a restart picks up where it stopped.

One SQLite file. The graph's append-only facts (readings with their verdicts, decisions,
actions) go to a journal as they happen. Everything small and mutable (incidents, units
out, what the gate and the replay check remember, the position in the Twin's stream) is
saved as a snapshot. Both are committed together after a handled reading (routine readings share
one save, `brain.save_coalesce_s`), so the file always describes the Brain as it was after some
reading and never half-way through one.

A call a partner pushes (the city Twin's `report_incident`) is different: the partner is told
`accepted` at once, so it is committed on its own (`push`) before that answer, and the adapter
hands it over again after a crash until a saved snapshot covers it.

After a crash the reading that was in flight is delivered again. The mock Twin answers a
dispatch it already holds as `duplicate`, recorded like a fresh one; the city Twin answers
none (its adapter lists the open requests first and answers only those still waiting).

Each approved actuator call also goes to the `outbox` (pending, then sent, then acked),
committed on its own the moment its state changes, so a restart knows which calls were
never sent (they go back through the gate) and which may have been (never sent blindly
again). That is why the journal is held in memory until `save`: an outbox commit must not
commit half a reading with it.

`brain.state_file: postgresql://...` keeps the same tables, with the same commits, in Postgres (`PgStateFile`, plan step S3.1), so a
standby can take over the state of a leader that died (brain.leader). The password is never in the config: libpq reads `PGPASSWORD`.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS journal (seq INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pushed (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (token TEXT PRIMARY KEY, key TEXT NOT NULL, state TEXT NOT NULL, expires_at TEXT NOT NULL, entry TEXT NOT NULL);
"""


class Fenced(RuntimeError):
    """Another Brain leads now (a newer epoch in the store): this one must stop acting. Its write was not committed."""


def is_dsn(spec: str | Path) -> bool:
    return str(spec).startswith(("postgresql://", "postgres://"))


class StateFile:
    epoch: int | None = None  # a SQLite file has one writer: no election, no epoch

    def __init__(self, path: Path) -> None:
        self.path = path
        self.plan_db = str(path.with_suffix(".plan.sqlite"))  # where the corridor planner keeps its checkpoints
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(SCHEMA)
        self._db.commit()
        # Saved with every snapshot under `meta`: whatever the caller wants to find again, such as its log file.
        self.note: dict[str, Any] = {}
        # Held in memory, not in an open transaction, so that a `push` committed mid-reading commits only itself.
        self._pending: list[tuple[str, str]] = []
        self.rows = self._count()  # journal rows, saved or not: the caller compacts when there are too many

    def _count(self) -> int:
        return self._db.execute("SELECT COUNT(*) FROM journal").fetchone()[0]

    def record(self, kind: str, payload: dict[str, Any]) -> None:
        """Append to the journal. Not durable until the next `save`."""
        self._pending.append((kind, json.dumps(payload, default=str)))
        self.rows += 1

    def compact(self, keep_rows: int, readings: set[str], incidents: set[str]) -> None:
        """Drop the graph's facts older than the newest `keep_rows` rows, except those about the given incidents (their decisions, those
        decisions' actions, scene marks) and readings (with their changed verdicts). Committed with the next `save`.

        shortcut: an old sighting no kept incident cites is dropped, so a crime open for longer than the kept rows scores its suspects on
        the sightings it has left after a restart; keep sightings by time if that matters."""
        self._db.executemany("INSERT INTO journal (kind, payload) VALUES (?, ?)", self._pending)  # the caller saves next, with no await between
        self._pending = []
        self._db.execute("""
            DELETE FROM journal WHERE seq <= (SELECT MAX(seq) FROM journal) - :keep
              AND kind IN ('reading', 'retract', 'reverdict', 'decision', 'action', 'at_scene')
              AND NOT (kind = 'reading' AND json_extract(payload, '$.reading.sensor_id') || '#' || json_extract(payload, '$.reading.sequence_no') IN (SELECT value FROM json_each(:readings))
                    OR kind IN ('retract', 'reverdict') AND json_extract(payload, '$.reading_id') IN (SELECT value FROM json_each(:readings))
                    OR kind = 'decision' AND json_extract(payload, '$.proposal.incident_id') IN (SELECT value FROM json_each(:incidents))
                    OR kind = 'at_scene' AND json_extract(payload, '$.incident_id') IN (SELECT value FROM json_each(:incidents))
                    OR kind = 'action' AND json_extract(payload, '$.decision_id') IN (SELECT json_extract(payload, '$.decision_id') FROM journal
                       WHERE kind = 'decision' AND json_extract(payload, '$.proposal.incident_id') IN (SELECT value FROM json_each(:incidents))))""",
            {"keep": keep_rows, "readings": json.dumps(sorted(readings)), "incidents": json.dumps(sorted(incidents))})
        self.rows = self._count()

    def save(self, snapshot: dict[str, Any]) -> None:
        """Replace the snapshot and commit it together with everything journalled since the last save."""
        self._db.executemany("INSERT INTO journal (kind, payload) VALUES (?, ?)", self._pending)
        self._pending = []
        self._db.executemany(
            "INSERT OR REPLACE INTO snapshot (key, value) VALUES (?, ?)",
            [(key, json.dumps(value, default=str)) for key, value in snapshot.items()],
        )
        self._db.commit()

    def meta(self) -> dict[str, Any] | None:
        row = self._db.execute("SELECT value FROM snapshot WHERE key = 'meta'").fetchone()
        return json.loads(row[0]) if row else None

    def load(self) -> tuple[dict[str, Any], list[tuple[str, dict[str, Any]]]] | None:
        """The last saved state as (snapshot, journal in order), or None if nothing was saved."""
        self._db.rollback()  # anything not saved is not part of the state
        self._pending = []
        self.rows = self._count()
        snapshot = {key: json.loads(value) for key, value in self._db.execute("SELECT key, value FROM snapshot")}
        if "meta" not in snapshot:
            return None
        journal = [(kind, json.loads(payload)) for kind, payload in self._db.execute("SELECT kind, payload FROM journal ORDER BY seq")]
        return snapshot, journal

    def clear(self) -> None:
        self._db.rollback()
        self._pending = []
        self._db.execute("DELETE FROM journal")
        self._db.execute("DELETE FROM snapshot")
        self._db.execute("DELETE FROM pushed")
        self._db.execute("DELETE FROM outbox")
        self._db.commit()
        self.rows = 0

    def push(self, payload: dict[str, Any], handled: int) -> int:
        """Commit one pushed call at once, before the partner is told it was accepted; forget those up to `handled`, which a saved
        snapshot covers. Returns its number."""
        self._db.execute("DELETE FROM pushed WHERE id <= ?", (handled,))
        row = self._db.execute("INSERT INTO pushed (payload) VALUES (?)", (json.dumps(payload, default=str),)).lastrowid
        self._db.commit()
        return int(row or 0)

    def pushes(self) -> list[tuple[int, dict[str, Any]]]:
        """The pushed calls kept, in the order they came."""
        return [(row, json.loads(payload)) for row, payload in self._db.execute("SELECT id, payload FROM pushed ORDER BY id")]

    def outbox_put(self, token: str, key: str, expires_at: str, entry: dict[str, Any]) -> None:
        """An approved call, `pending`: durable at once. A retry of the same call (same token) replaces its row."""
        self._db.execute("INSERT OR REPLACE INTO outbox (token, key, state, expires_at, entry) VALUES (?, ?, 'pending', ?, ?)",
                         (token, key, expires_at, json.dumps(entry, default=str)))
        self._db.commit()

    def outbox_mark(self, token: str, state: str) -> None:
        """`sent` before the call goes out, `acked` once the Twin answered; `expired` or `dropped` after a restart."""
        self._db.execute("UPDATE outbox SET state = ? WHERE token = ?", (state, token))
        self._db.commit()

    def outbox_open(self) -> list[dict[str, Any]]:
        """The calls a restart must deal with: never sent (`pending`) or sent with no answer (`sent`), oldest first."""
        rows = self._db.execute("SELECT token, key, state, expires_at, entry FROM outbox WHERE state IN ('pending', 'sent') ORDER BY rowid")
        return [{"token": t, "key": k, "state": s, "expires_at": e, "entry": json.loads(entry)} for t, k, s, e, entry in rows]

    def close(self) -> None:
        self._db.close()


PG_SCHEMA = """
SELECT pg_advisory_xact_lock(3405691583);
CREATE TABLE IF NOT EXISTS journal (seq BIGSERIAL PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshot (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pushed (id BIGSERIAL PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS outbox (n BIGSERIAL, token TEXT PRIMARY KEY, key TEXT NOT NULL, state TEXT NOT NULL, expires_at TEXT NOT NULL, entry TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS leader (id INTEGER PRIMARY KEY CHECK (id = 1), epoch BIGINT NOT NULL, holder TEXT);
INSERT INTO leader (id, epoch) VALUES (1, 0) ON CONFLICT DO NOTHING;
"""  # the lock serialises two Brains creating the tables at once; payloads stay TEXT so a restore reads back exactly what was written


class PgStateFile(StateFile):
    """The state in Postgres. Same interface, same commits. With a `leader` (brain.leader.Leadership), every write is fenced: it checks,
    in its own transaction, that the store's epoch is still this Brain's, and holds that row until it commits, so a promotion waits for
    the write or the write sees the promotion. A stale leader's write raises `Fenced` and tells its Leadership."""

    def __init__(self, dsn: str, leader: Any = None) -> None:
        import psycopg

        self.path = self.plan_db = dsn
        self._leader = leader
        self.epoch = leader.epoch if leader is not None else None
        self._db = psycopg.connect(dsn)
        self._db.execute(PG_SCHEMA)
        self._db.commit()
        self.note = {}
        self._pending = []
        self.rows = self._count()

    def _fence(self) -> None:
        if self._leader is None:
            return
        epoch = None if self._leader.lost.is_set() else self._db.execute("SELECT epoch FROM leader WHERE id = 1 FOR SHARE").fetchone()[0]
        if epoch != self.epoch:
            self._db.rollback()
            why = self._leader.why if epoch is None else f"the store's epoch is {epoch}, this Brain's {self.epoch}: another Brain leads"
            self._leader.lose(why)
            raise Fenced(why)

    def compact(self, keep_rows: int, readings: set[str], incidents: set[str]) -> None:
        with self._db.cursor() as cursor:
            cursor.executemany("INSERT INTO journal (kind, payload) VALUES (%s, %s)", self._pending)
        self._pending = []
        self._db.execute("""
            DELETE FROM journal WHERE seq <= (SELECT MAX(seq) FROM journal) - %(keep)s
              AND kind IN ('reading', 'retract', 'reverdict', 'decision', 'action', 'at_scene')
              AND NOT (kind = 'reading' AND (payload::jsonb #>> '{reading,sensor_id}') || '#' || (payload::jsonb #>> '{reading,sequence_no}') = ANY(%(readings)s)
                    OR kind IN ('retract', 'reverdict') AND payload::jsonb ->> 'reading_id' = ANY(%(readings)s)
                    OR kind = 'decision' AND payload::jsonb #>> '{proposal,incident_id}' = ANY(%(incidents)s)
                    OR kind = 'at_scene' AND payload::jsonb ->> 'incident_id' = ANY(%(incidents)s)
                    OR kind = 'action' AND payload::jsonb ->> 'decision_id' IN (SELECT payload::jsonb ->> 'decision_id' FROM journal
                       WHERE kind = 'decision' AND payload::jsonb #>> '{proposal,incident_id}' = ANY(%(incidents)s)))""",
            {"keep": keep_rows, "readings": sorted(readings), "incidents": sorted(incidents)})
        self.rows = self._count()

    def save(self, snapshot: dict[str, Any]) -> None:
        self._fence()
        with self._db.cursor() as cursor:
            cursor.executemany("INSERT INTO journal (kind, payload) VALUES (%s, %s)", self._pending)
            self._pending = []
            cursor.executemany("INSERT INTO snapshot (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                               [(key, json.dumps(value, default=str)) for key, value in snapshot.items()])
        self._db.commit()

    def clear(self) -> None:
        self._db.rollback()
        self._pending = []
        self._fence()
        self._db.execute("TRUNCATE journal, snapshot, pushed, outbox")
        self._db.commit()
        self.rows = 0

    def push(self, payload: dict[str, Any], handled: int) -> int:
        self._fence()
        self._db.execute("DELETE FROM pushed WHERE id <= %s", (handled,))
        row = self._db.execute("INSERT INTO pushed (payload) VALUES (%s) RETURNING id", (json.dumps(payload, default=str),)).fetchone()[0]
        self._db.commit()
        return int(row)

    def outbox_put(self, token: str, key: str, expires_at: str, entry: dict[str, Any]) -> None:
        self._fence()
        # A retry gets a new `n`, as SQLite's INSERT OR REPLACE gives it a new rowid: `outbox_open` lists it as the newest.
        self._db.execute("""INSERT INTO outbox (token, key, state, expires_at, entry) VALUES (%s, %s, 'pending', %s, %s)
                            ON CONFLICT (token) DO UPDATE SET key = EXCLUDED.key, state = 'pending', expires_at = EXCLUDED.expires_at,
                            entry = EXCLUDED.entry, n = EXCLUDED.n""", (token, key, expires_at, json.dumps(entry, default=str)))
        self._db.commit()

    def outbox_mark(self, token: str, state: str) -> None:
        self._fence()
        self._db.execute("UPDATE outbox SET state = %s WHERE token = %s", (state, token))
        self._db.commit()

    def outbox_open(self) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT token, key, state, expires_at, entry FROM outbox WHERE state IN ('pending', 'sent') ORDER BY n")
        return [{"token": t, "key": k, "state": s, "expires_at": e, "entry": json.loads(entry)} for t, k, s, e, entry in rows]


def open_state(spec: str | Path, leader: Any = None) -> StateFile:
    """A `postgresql://` DSN opens the state in Postgres, anything else is a SQLite file."""
    return PgStateFile(str(spec), leader) if is_dsn(spec) else StateFile(Path(spec))


def live_session(state_file: str, max_age_s: float, home: Path, log_dir: Path, fresh: bool,
                 leader: Any = None) -> tuple[StateFile | None, Path, bool]:
    """Open the state file for a live run and choose its log file.

    Returns (state or None when none is kept, log path, whether an earlier session is being
    continued). A continued session keeps writing to the same log, so the audit chain runs
    unbroken across the restart. `fresh` forgets whatever was saved.
    """
    now = datetime.now(UTC)
    new_log = log_dir / f"live-{now.strftime('%Y%m%dT%H%M%SZ')}.jsonl"
    if not state_file:
        return None, new_log, False
    path = Path(state_file)
    state = open_state(state_file if is_dsn(state_file) else path if path.is_absolute() else home / path, leader)
    if fresh:
        state.clear()
    meta = state.meta()
    log, resumed = new_log, False
    if meta and meta.get("log") and Path(meta["log"]).exists():
        if (now - datetime.fromisoformat(meta["saved_at"])).total_seconds() <= max_age_s:
            log, resumed = Path(meta["log"]), True
    state.note["log"] = str(log)
    return state, log, resumed
