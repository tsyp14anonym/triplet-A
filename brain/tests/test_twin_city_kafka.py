"""S1.7: the city Twin's routine readings from the Guardian's Kafka (`telemetry-validated`), its calls and every action still over its MCP."""
import asyncio
import json

import pytest

from brain.adapters import CityTwinAdapter, open_twin, twin_kafka
from brain.adapters.twin_kafka import CityKafkaTwinAdapter
from brain.config import KafkaConfig, ModelsConfig, PartnersConfig, Policy, TwinConfig
from brain.persistence import StateFile
from brain.runtime import BrainService
from brain.timeline import MemorySink, Timeline
from tests.test_push_journal import SilentGuardian
from tests.test_twin_city import SECTORS, UNITS
from tests.test_twin_kafka import sensor

CALL = ({"id": "INC-0009", "category": "collision", "block": "B.2"}, [{"id": "INC-0009-R1", "kind": "ambulance"}])


class Broker:
    """One partition of `telemetry-validated` and the Brain group's committed offset; it outlives every consumer."""

    def __init__(self, count=0):
        self.log = [json.dumps(sensor(n, device=f"wl-{n}")).encode() for n in range(1, count + 1)]
        self.committed: int | None = None
        self.up = True
        self.read = 0  # how far the consumer has fetched

    def consumer(self):
        return Consumer(self)


class Consumer:
    def __init__(self, broker):
        self.broker = broker

    async def __aenter__(self):
        if not self.broker.up:
            raise ConnectionError("no broker")
        return self

    async def __aexit__(self, *exc):
        return None

    async def records(self):
        offset = self.broker.committed or 0
        while True:
            if not self.broker.up:
                raise ConnectionError("the broker went away")
            if offset < len(self.broker.log):
                self.broker.read = offset + 1
                yield 0, offset, self.broker.log[offset]
                offset += 1
            else:
                await asyncio.sleep(0.005)

    async def commit(self, offsets):
        self.broker.committed = offsets[0]


def city(broker, events=None):
    twin = CityKafkaTwinAdapter(None, KafkaConfig(reorder_ms=0), poll_interval_ms=1, transport=broker.consumer)
    if events is not None:
        twin.emit = lambda kind, subject=None, data=None: events.append((kind, data))
    return twin


async def settle():
    for _ in range(5):
        await asyncio.sleep(0.01)


async def test_pushed_calls_go_before_the_brokers_readings():
    twin = city(Broker(3))
    await twin.report_incident(*CALL)
    stream = twin.stream_readings()

    first, second = await anext(stream), await anext(stream)
    await twin.report_incident({**CALL[0], "id": "INC-0010"}, [{"id": "INC-0010-R1", "kind": "police"}])  # while wl-1 is handled
    rest = [(await anext(stream))["sensor_id"] for _ in range(3)]
    await stream.aclose()

    assert [first["sensor_id"], second["sensor_id"], *rest] == ["call-INC-0009-R1", "wl-1", "call-INC-0010-R1", "wl-2", "wl-3"]
    assert second["type"] == "water_level" and second["sequence_no"] == 1  # the Guardian's Sensor as the Brain's envelope


async def test_an_offset_is_committed_only_after_the_snapshot_holding_its_reading_is_saved():
    broker = Broker(3)
    twin = city(broker)
    stream = twin.stream_readings()
    await anext(stream)
    await anext(stream)

    twin.position()  # the Brain is saving
    await settle()
    assert broker.committed is None  # not saved yet: a crash now must read them again

    twin.committed()  # saved
    await settle()
    assert broker.committed == 2  # the next one to read
    await stream.aclose()


async def test_a_brain_killed_before_saving_reads_again_from_the_last_committed_offset():
    broker = Broker(4)
    first = city(broker)
    stream = first.stream_readings()
    await anext(stream)
    first.position()
    first.committed()
    await anext(stream)  # handled, then killed before its save
    await settle()
    await stream.aclose()

    second = city(broker).stream_readings()
    assert [(await anext(second))["sensor_id"] for _ in range(3)] == ["wl-2", "wl-3", "wl-4"]  # no reading lost
    await second.aclose()


async def test_a_broker_that_goes_away_leaves_the_calls_flowing_and_says_so(monkeypatch):
    monkeypatch.setattr(twin_kafka, "RETRY_S", 0.01)
    broker, events = Broker(1), []
    broker.up = False
    twin = city(broker, events)
    stream = twin.stream_readings()
    await twin.report_incident(*CALL)

    assert (await anext(stream))["sensor_id"] == "call-INC-0009-R1"  # calls only
    await settle()  # a few failed tries, said once
    degraded = [data for kind, data in events if kind == "brain.degraded"]
    assert len(degraded) == 1 and degraded[0]["component"] == "twin_kafka"

    broker.up = True
    assert (await anext(stream))["sensor_id"] == "wl-1"
    assert [kind for kind, _ in events] == ["brain.degraded", "brain.recovered"]
    await stream.aclose()


async def test_the_consumer_reads_only_a_bounded_way_ahead_of_the_brain():
    broker = Broker(twin_kafka.QUEUE_MAX * 3)
    stream = city(broker).stream_readings()
    await anext(stream)
    await settle()
    assert broker.read <= twin_kafka.QUEUE_MAX + 2  # the broker keeps the rest
    await stream.aclose()


def test_kafka_readings_are_off_unless_asked_for(monkeypatch):
    assert TwinConfig().city.readings == "poll"
    assert type(open_twin(TwinConfig(adapter="city", url="http://twin:8740/mcp", require_signature=False))) is CityTwinAdapter
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setenv("KAFKA_BRAIN_PASSWORD", "x")
    config = TwinConfig(adapter="city", url="http://twin:8740/mcp", require_signature=False, city={"readings": "kafka"})
    assert isinstance(open_twin(config), CityKafkaTwinAdapter)
    with pytest.raises(ValueError, match="require_signature: false"):
        TwinConfig(adapter="city", city={"readings": "kafka"})  # the Twin's signature does not survive the Guardian's transform


async def test_the_brain_commits_the_offset_of_a_reading_once_it_has_saved_it(tmp_path):
    class Twin(CityKafkaTwinAdapter):
        async def call_tool(self, name, arguments=None):
            return {"list_sectors": SECTORS, "list_emergency_units": UNITS}.get(name, {"devices": []})

        async def list_capabilities(self):
            return {}

    broker, state = Broker(2), StateFile(tmp_path / "brain.sqlite")
    twin = Twin(None, KafkaConfig(reorder_ms=0), transport=broker.consumer)
    # Every reading saved (no coalescing), so each one's save is where its offset may be committed.
    service = BrainService(PartnersConfig.model_validate({"twin": {"require_signature": False}, "brain": {"save_coalesce_s": 0}}), Policy(), twin,
                           SilentGuardian(), Timeline([MemorySink()]), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), state=state)
    await service.start()
    stream = twin.stream_readings()
    await service.handle(await anext(stream))
    await settle()
    assert broker.committed == 1

    async def killed_before_saving():
        raise SystemExit

    service._save = killed_before_saving
    with pytest.raises(SystemExit):
        await service.handle(await anext(stream))
    await settle()
    assert broker.committed == 1  # the second reading is read again after the restart
    await stream.aclose()
    state.close()


async def test_a_routine_reading_left_for_a_later_save_has_its_offset_committed_only_by_that_save(tmp_path):
    class Twin(CityKafkaTwinAdapter):
        async def call_tool(self, name, arguments=None):
            return {"list_sectors": SECTORS, "list_emergency_units": UNITS}.get(name, {"devices": []})

        async def list_capabilities(self):
            return {}

    broker, state = Broker(3), StateFile(tmp_path / "brain.sqlite")
    twin = Twin(None, KafkaConfig(reorder_ms=0), transport=broker.consumer)
    service = BrainService(PartnersConfig.model_validate({"twin": {"require_signature": False}, "brain": {"save_coalesce_s": 60}}), Policy(), twin,
                           SilentGuardian(), Timeline([MemorySink()]), ModelsConfig.model_validate({"embeddings": {"provider": "hashing"}}), state=state)
    await service.start()
    stream = twin.stream_readings()
    for _ in range(3):
        await service.handle(await anext(stream))
    await settle()
    assert broker.committed is None  # the new session saved at start: the routine readings after it wait for the next save

    await service._flush()  # the stop's save
    await settle()
    assert broker.committed == 3
