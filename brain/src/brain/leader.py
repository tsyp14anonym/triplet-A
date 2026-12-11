"""Which of two Brains acts (plan step S3.2): a Postgres session advisory lock, held on a connection of its own, plus an epoch.

The Brain that takes the lock bumps `leader.epoch` and is the leader; the other waits, polling, as the standby. The lock lives as long
as its session, and the session is the lease: `idle_session_timeout` makes the server end a session that says nothing for `lease_s`,
so a leader that dies or is paused loses the lock that long after its last heartbeat. A lease alone is not mutual exclusion (a paused
leader can wake and write), so every write to the state checks the epoch in its own transaction (`PgStateFile._fence`): a stale
leader's write raises `Fenced`. The leader also demotes itself when its heartbeat stalls, before the server could free the lock.

What only the Twin can add: refusing an actuator call from a lower epoch than the highest it has seen (a cross-team ask). The epoch is
kept Brain-side (each `ActuatorCall`, its outbox row, `brain.action.requested`), never sent: the partners' schemas do not have it.
"""

from __future__ import annotations

import asyncio
from typing import Any

LOCK = 3405691582  # the advisory lock key of the leader, one per database
SCHEMA = """
SELECT pg_advisory_xact_lock(3405691583);
CREATE TABLE IF NOT EXISTS leader (id INTEGER PRIMARY KEY CHECK (id = 1), epoch BIGINT NOT NULL, holder TEXT);
INSERT INTO leader (id, epoch) VALUES (1, 0) ON CONFLICT DO NOTHING;
"""  # the same table and lock as brain.persistence.PG_SCHEMA


class Leadership:
    def __init__(self, dsn: str, lease_s: float) -> None:
        self.dsn, self.lease_s = dsn, lease_s
        self.epoch: int | None = None
        self.lost = asyncio.Event()  # set when this Brain must stop acting: the run is cancelled and it stands by again
        self.why = ""
        self._conn: Any = None
        self._beat: asyncio.Task[None] | None = None

    async def acquire(self) -> int:
        """Wait as the standby until the lock is this Brain's, then take the next epoch and keep the lease."""
        import psycopg

        while True:
            try:
                if self._conn is None:
                    self._conn = await psycopg.AsyncConnection.connect(self.dsn, autocommit=True)
                    await self._conn.execute(f"SET idle_session_timeout = {int(self.lease_s * 1000)}")
                    await self._conn.execute(SCHEMA)
                won = await (await self._conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK,))).fetchone()
                if won[0]:
                    row = await (await self._conn.execute("UPDATE leader SET epoch = epoch + 1 WHERE id = 1 RETURNING epoch")).fetchone()
                    self.epoch, self.why = int(row[0]), ""
                    self.lost.clear()
                    self._beat = asyncio.create_task(self._heartbeat())
                    return self.epoch
            except psycopg.Error:
                await self._drop()  # the server ended the session or is not there yet: connect again
            await asyncio.sleep(self.lease_s / 3)

    async def _ping(self) -> int:
        return int((await (await self._conn.execute("SELECT epoch FROM leader WHERE id = 1")).fetchone())[0])

    async def _heartbeat(self) -> None:
        """Every third of the lease: still connected and still this epoch? A stalled or failed answer demotes, well within the lease."""
        every = self.lease_s / 3
        while True:
            await asyncio.sleep(every)
            try:
                epoch = await asyncio.wait_for(self._ping(), every)
            except Exception as error:  # noqa: BLE001 - any failure of the lock connection
                self.lose(f"the lock connection stalled or failed ({type(error).__name__}): the lease may be gone")
                return
            if epoch != self.epoch:
                self.lose(f"the store's epoch is {epoch}, this Brain's {self.epoch}: another Brain leads")
                return

    def lose(self, why: str) -> None:
        if not self.lost.is_set():
            self.why = why
            self.lost.set()

    async def release(self) -> None:
        """Stop leading (or waiting): the session ends, and with it the lock, so the standby can take it at once."""
        if self._beat is not None:
            self._beat.cancel()
            self._beat = None
        await self._drop()

    async def _drop(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                await asyncio.wait_for(conn.close(), self.lease_s)
            except Exception:  # noqa: BLE001 - a dead connection: the server ends the session after the lease anyway
                pass
