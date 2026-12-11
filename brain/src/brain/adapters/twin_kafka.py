"""Readings from the Guardian's `telemetry-validated` topic, as the Twin's stream (`twin.adapter: kafka`).

The topic carries the Guardian's `Sensor` JSON, readings it has already verified (a per-device Ed25519 signature, checked against the Twin's keys).
Each is turned into the Brain's envelope here; the rest (reordering per sensor, the scenario end, actions, topology, capabilities) is `MqttTwinAdapter`'s,
and actions go to `twin.url` over HTTP.

- **Names.** `cluster_id` (their device type) is the `type`, `metadata.packet_order` the `sequence_no`, `metadata.zone_id` the `zone_id`. `value` is
  `{"value": <float>, "unit": <unit>}`: build the fields a type needs with `twin.profiles` (`water_level: {level_m: {from: value}}`), and rename types with
  `twin.type_aliases`.
- **Trust.** The envelope is unsigned: the Twin's HMAC does not survive the Guardian's transform. Run with `twin.require_signature: false`; what keeps
  the link honest is that only the Guardian may write this topic (its ACLs) and that it has validated what it wrote.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from collections.abc import AsyncIterator, Callable
from typing import Any, Protocol

import httpx

from brain.adapters.guardian_kafka import AioKafkaTransport
from brain.adapters.twin_city import CityTwinAdapter
from brain.adapters.twin_mqtt import MqttTransport, MqttTwinAdapter, ReorderBuffer
from brain.config import KafkaConfig, MqttConfig, TlsConfig
from brain.contracts import CONTRACT_VERSION

log = logging.getLogger("brain.twin_kafka")


def to_envelope(sensor: dict[str, Any]) -> dict[str, Any] | None:
    """The Guardian's `Sensor` as a Brain reading, or None when it lacks what a reading needs (an id, a type, an order)."""
    meta = sensor.get("metadata") or {}
    try:
        return {
            "contract_version": CONTRACT_VERSION, "sensor_id": sensor["sensor_id"], "type": meta.get("type") or sensor["cluster_id"],
            "zone_id": meta.get("zone_id") or "unknown", "timestamp": sensor["timestamp"], "sequence_no": meta["packet_order"],
            "value": {"value": sensor["value"], "unit": sensor.get("unit")}, "status": sensor.get("status"),
        }
    except KeyError:
        return None


class AioKafkaReadings(AioKafkaTransport):
    """The consumer on the readings topic, shaped as the `(topic, payload)` pairs the MQTT adapter reads."""

    def __init__(self, config: KafkaConfig) -> None:
        super().__init__(config, config.readings_topic)

    async def subscribe(self, topic_filter: str, qos: int) -> None:
        return None  # `AIOKafkaConsumer` subscribed when it started

    async def messages(self) -> AsyncIterator[tuple[str, bytes]]:  # type: ignore[override]
        async for value in super().messages():
            yield "", value


class KafkaTwinAdapter(MqttTwinAdapter):
    def __init__(self, target: str | httpx.AsyncClient, kafka: KafkaConfig | None = None, poll_interval_ms: int = 200, stop_when_done: bool = False,
                 tls: TlsConfig | None = None, transport: Callable[[], MqttTransport] | None = None) -> None:
        kafka = kafka or KafkaConfig()
        super().__init__(target, MqttConfig(reorder_ms=kafka.reorder_ms), poll_interval_ms, stop_when_done, tls, transport or (lambda: AioKafkaReadings(kafka)))

    def _decode(self, payload: bytes) -> dict[str, Any] | None:
        sensor = super()._decode(payload)
        if sensor is None:
            return None
        reading = to_envelope(sensor)
        if reading is None:
            self.dropped += 1
            log.warning("reading dropped: no sensor_id, type or packet_order")
        return reading


QUEUE_MAX = 256  # records fetched ahead of the Brain; past that the consumer waits and the broker keeps the rest
RETRY_S = 1.0  # the first wait before asking a broker that went away again; doubled up to 30 s


class RecordTransport(Protocol):
    """The readings consumer as the city composite needs it: (partition, offset, value) records, and a commit of the next offsets to read."""

    async def __aenter__(self) -> RecordTransport: ...
    async def __aexit__(self, *exc: object) -> None: ...
    def records(self) -> AsyncIterator[tuple[int, int, bytes]]: ...
    async def commit(self, offsets: dict[int, int]) -> None: ...


class AioKafkaRecords(AioKafkaTransport):
    """The real consumer on the readings topic, committing by hand: with no committed offset yet it starts at the end."""

    def __init__(self, config: KafkaConfig) -> None:
        super().__init__(config, config.readings_topic, enable_auto_commit=False)

    async def records(self) -> AsyncIterator[tuple[int, int, bytes]]:
        async for message in self._consumer:
            yield message.partition, message.offset, message.value or b""

    async def commit(self, offsets: dict[int, int]) -> None:
        from aiokafka.structs import TopicPartition

        await self._consumer.commit({TopicPartition(self._topic, partition): offset for partition, offset in offsets.items()})


class CityKafkaTwinAdapter(CityTwinAdapter):
    """The city Twin (`twin.adapter: city`, `twin.city.readings: kafka`): routine readings from the Guardian's `telemetry-validated`, decoded as
    `KafkaTwinAdapter` does, and the Twin's pushed calls and closes and every action over its MCP, as `CityTwinAdapter` has them.

    - **Calls first.** A pushed call goes before any reading the broker sent, and at most `QUEUE_MAX` records wait in memory.
    - **No reading lost.** An offset is committed only once the Brain has saved the snapshot that holds its reading (`position`, then
      `committed`), so a Brain killed before that reads it again from the broker; perception refuses one it had already handled.
    - **A broker that goes away** leaves the calls flowing: said once on the timeline (`brain.degraded`, component `twin_kafka`), asked again
      less often each time, and `brain.recovered` once it is back.
    - **Trust** is the topic's ACL, as for `KafkaTwinAdapter`: the Twin's HMAC does not survive the Guardian's transform.
    shortcut: one consumer, so partitions never move between Brains; handle a rebalance before a second Brain joins the group.
    """

    def __init__(self, target: Any, kafka: KafkaConfig, *args: Any, transport: Callable[[], RecordTransport] | None = None, **kwargs: Any) -> None:
        super().__init__(target, *args, **kwargs)
        self._kafka = kafka
        self._open_records = transport or (lambda: AioKafkaRecords(kafka))
        self.emit: Callable[..., Any] | None = None  # the timeline's, set by the live run
        self._held: dict[int, set[int]] = {}  # per partition, offsets fetched but not handed to the Brain yet
        self._next: dict[int, int] = {}  # per partition, the offset after the last one fetched
        self._reported_offsets: dict[int, int] = {}
        self._to_commit: dict[int, int] = {}
        self._commit_due = asyncio.Event()
        self._broker_down = False

    def position(self) -> dict[str, Any]:
        self._reported_offsets = {p: min(held, default=self._next[p]) for p, held in self._held.items()}
        return super().position()

    def committed(self) -> None:
        super().committed()
        if self._reported_offsets:  # a save before any record was fetched (a new session's first) has nothing to commit
            self._to_commit = self._reported_offsets
            self._commit_due.set()

    def _say(self, kind: str, data: dict[str, Any]) -> None:
        log.warning("%s: %s", kind, data)
        if self.emit is not None:
            self.emit(kind, None, {"component": "twin_kafka", **data})

    async def _consume(self, records: asyncio.Queue[tuple[int, int, bytes]]) -> None:
        wait = RETRY_S
        while True:
            try:
                async with self._open_records() as transport:
                    if self._broker_down:
                        self._broker_down = False
                        self._say("brain.recovered", {"topic": self._kafka.readings_topic})
                    wait = RETRY_S
                    committer = asyncio.create_task(self._commit(transport))
                    try:
                        async for record in transport.records():
                            await records.put(record)
                    finally:
                        committer.cancel()
                        await asyncio.gather(committer, return_exceptions=True)
                raise ConnectionError("the readings stream ended")
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - a broker that is down means calls only, not a crash
                if not self._broker_down:
                    self._broker_down = True
                    self._say("brain.degraded", {"topic": self._kafka.readings_topic, "reason": f"{type(error).__name__}: {str(error)[:120]}",
                                                 "answering_from": "the Twin's pushed calls only, until the broker is back"})
                await asyncio.sleep(wait)
                wait = min(wait * 2, 30.0)

    async def _commit(self, transport: RecordTransport) -> None:
        while True:
            await self._commit_due.wait()
            self._commit_due.clear()
            try:
                await transport.commit(self._to_commit)
            except Exception as error:  # noqa: BLE001 - the next save commits again, further on
                log.warning("offset commit failed (%s: %s)", type(error).__name__, error)

    def _fetched(self, buffer: ReorderBuffer, record: tuple[int, int, bytes], now: float) -> None:
        partition, offset, payload = record
        self._next[partition] = max(self._next.get(partition, 0), offset + 1)
        self._held.setdefault(partition, set())
        try:
            sensor = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            sensor = None
        reading = to_envelope(sensor) if isinstance(sensor, dict) else None
        if reading is None:
            log.warning("reading dropped: not the Guardian's Sensor JSON")
            return
        self._held[partition].add(offset)
        buffer.add({**reading, "_offset": (partition, offset)}, now)

    def _from_broker(self, reading: dict[str, Any]) -> dict[str, Any]:
        partition, offset = reading.pop("_offset")
        self._held[partition].discard(offset)
        return reading

    async def stream_readings(self) -> AsyncIterator[dict[str, Any]]:
        loop = asyncio.get_running_loop()
        buffer, ready = ReorderBuffer(self._kafka.reorder_ms / 1000), deque[dict[str, Any]]()
        records: asyncio.Queue[tuple[int, int, bytes]] = asyncio.Queue(QUEUE_MAX)
        consumer = asyncio.create_task(self._consume(records))
        call: asyncio.Future[dict[str, Any]] | None = None
        fetch: asyncio.Future[tuple[int, int, bytes]] | None = None
        try:
            while True:
                if not self._inbox.empty():  # a pushed call goes before any reading the broker sent
                    yield self._hand_over(self._inbox.get_nowait())
                    continue
                ready.extend(buffer.release(loop.time()))
                if ready:
                    yield self._from_broker(ready.popleft())
                    continue
                call, fetch = asyncio.ensure_future(self._inbox.get()), asyncio.ensure_future(records.get())
                deadline = buffer.next_deadline()
                await asyncio.wait({call, fetch}, timeout=None if deadline is None else max(deadline - loop.time(), 0), return_when=asyncio.FIRST_COMPLETED)
                for waiting in (call, fetch):
                    if not waiting.done():
                        waiting.cancel()  # an item a cancelled get was woken for stays in its queue
                if fetch.done() and not fetch.cancelled():
                    self._fetched(buffer, fetch.result(), loop.time())
                if call.done() and not call.cancelled():
                    yield self._hand_over(call.result())
        finally:
            for waiting in (call, fetch, consumer):
                if waiting is not None:
                    waiting.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
