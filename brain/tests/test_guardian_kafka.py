"""The Guardian's Kafka verdicts: messages built the way their `Orchestrator.publish_confirmation` builds them (and, for JWE, by their own `encrypt_jwe`)."""
import asyncio
import base64
import hashlib
import importlib.util
import json
import sys
import time
import types
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa, x25519
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from brain.adapters import KafkaEventSink, KafkaGuardianAdapter, open_event_sink, open_guardian
from brain.adapters.guardian_kafka import load_public_key, parse_confirmation
from brain.config import GuardianConfig
from brain.contracts import TimelineEvent
from brain.ports import GuardianUnavailable

PRIVATE = Ed25519PrivateKey.generate()
FMT = "%Y-%m-%dT%H:%M:%SZ"


def confirm(device="z1-wl-01", seq=42, state="TRUSTED", trust=None, ttl=30, key=PRIVATE, reading_id=None) -> dict:
    """`publish_confirmation` from guardian/src/guardian_layer/orchestrator.py, line for line."""
    trusted = state == "TRUSTED"
    trust = 0.97 if trust is None and trusted else 0.02 if trust is None else trust
    now = datetime.now(UTC)
    r_id = reading_id or f"r-{device}-{seq}"
    body = {"device_id": device, "expires_at": (now + timedelta(seconds=ttl)).strftime(FMT), "issued_at": now.strftime(FMT), "reading_id": r_id,
            "reasons": [] if trusted else ["out_of_range"], "state": state, "trust": round(float(trust), 2), "verdict_id": f"v-{uuid.uuid4().hex[:6]}"}
    canonical_body = json.dumps(body, sort_keys=True)
    sig = base64.b64encode(key.sign(json.dumps(canonical_body, sort_keys=True, separators=(",", ":")).encode())).decode()
    return {**body, "sig_hash": hashlib.sha256(sig.encode()).hexdigest()[:16], "trusted": trusted, "sig": sig}


def wire(message: dict) -> bytes:
    return json.dumps(message).encode()


class Feed:
    """A broker that sends what it is given (a number is a pause in seconds), then stays connected."""

    def __init__(self, *items):
        self.items = items

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def messages(self):
        for item in self.items:
            if isinstance(item, float):
                await asyncio.sleep(item)
            else:
                yield item
        await asyncio.sleep(3600)


def adapter(*items, **kw) -> KafkaGuardianAdapter:
    return KafkaGuardianAdapter(PRIVATE.public_key(), lambda: Feed(*items), **kw)


def reading(seq=42, sensor="z1-wl-01") -> dict:
    return {"sensor_id": sensor, "sequence_no": seq}


async def test_a_signed_verdict_becomes_ours_for_the_reading_that_was_asked_about():
    guardian = adapter(wire(confirm(seq=45, trust=0.91)))
    try:
        verdict = await guardian.get_verdict(reading(43), 1.0)
    finally:
        await guardian.aclose()

    assert verdict.status == "trusted" and verdict.confidence == 0.91 and verdict.expires_at is not None
    assert verdict.reading_ref.reading_id == "z1-wl-01#43"  # the gate matches evidence by this id, not by the batch's last one
    assert verdict.model_extra["guardian_reading_id"] == "r-z1-wl-01-45"


async def test_an_untrusted_verdict_keeps_its_reasons():
    guardian = adapter(wire(confirm(state="UNTRUSTED")))
    try:
        verdict = await guardian.get_verdict(reading(), 1.0)
        assert verdict.status == "untrusted" and verdict.reasons == ["out_of_range"] and verdict.confidence == 0.02
        assert await guardian.is_quarantined("z1-wl-01") and not await guardian.is_quarantined("other")
    finally:
        await guardian.aclose()


async def test_a_verdict_covers_only_the_readings_up_to_its_own_and_the_next_one_is_waited_for():
    guardian = adapter(wire(confirm(seq=10)), 0.15, wire(confirm(seq=20, state="UNTRUSTED")))
    try:
        assert (await guardian.get_verdict(reading(7), 1.0)).status == "trusted"
        later = await guardian.get_verdict(reading(11), 2.0)  # the batch with 11 has not been judged yet: its verdict arrives 0.15 s on
        assert later.status == "untrusted" and later.reading_ref.sequence_no == 11
        assert (await guardian.get_verdict(reading(7), 1.0)).status == "trusted"  # still the batch that held 7, not the later one
    finally:
        await guardian.aclose()


async def test_no_verdict_before_the_deadline_is_guardian_unavailable():
    guardian = adapter(wire(confirm(seq=10)))
    try:
        with pytest.raises(GuardianUnavailable, match="no verdict"):
            await guardian.get_verdict(reading(11), 0.1)
    finally:
        await guardian.aclose()


async def test_a_verdict_for_an_unknown_seq_says_how_the_device_is_now():
    guardian = adapter(wire(confirm(reading_id="r-z1-wl-01-unknown")))
    try:
        assert (await guardian.get_verdict(reading(999), 1.0)).status == "trusted"
    finally:
        await guardian.aclose()


@pytest.mark.parametrize("make", [
    lambda: confirm(key=Ed25519PrivateKey.generate()),  # signed by someone else
    lambda: {**confirm(state="UNTRUSTED"), "state": "TRUSTED", "trusted": True},  # tampered after signing
    lambda: {**confirm(), "reading_id": "r-z1-wl-01-1"},  # a different reading under the same signature
    lambda: {**confirm(), "sig": base64.b64encode(hashlib.sha256(b"x").digest()).decode()},  # the digest their old fallback put in `sig`
    lambda: {k: v for k, v in confirm().items() if k != "sig"},
    lambda: {**confirm(), "trust": 1.5},
    lambda: {**confirm(state="UNTRUSTED"), "trusted": True},
    lambda: confirm(ttl=-5),  # expired
])
async def test_a_message_that_is_not_believed_is_dropped_and_counted(make):
    guardian = adapter()
    assert not await guardian.feed(wire(make()))
    assert guardian.dropped == 1
    assert not guardian._verdicts


async def test_garbage_is_dropped():
    guardian = adapter()
    for raw in (b"not json", b"[]", b"\xff\xfe"):
        assert not await guardian.feed(raw)
    assert guardian.dropped == 3


def test_the_signature_is_over_the_json_string_of_the_body():
    message = confirm()
    assert parse_confirmation(wire(message), PRIVATE.public_key()).verdict_id == message["verdict_id"]
    with pytest.raises(ValueError, match="signature"):
        parse_confirmation(wire({**message, "verdict_id": "v-forged"}), PRIVATE.public_key())


def load_guardian_jwe():
    path = Path(__file__).resolve().parents[2] / "guardian/src/guardian_layer/consumer_producer/kafka_consumer/jobs/jwe.py"
    if not path.exists():
        pytest.skip("the Guardian's code is not beside the Brain")
    stub = types.ModuleType("guardian_layer.utils.logger")
    stub.get_logger = lambda name: types.SimpleNamespace(error=print, warning=print, info=print, debug=print, exception=print)
    for name in ("guardian_layer", "guardian_layer.utils"):
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["guardian_layer.utils.logger"] = stub
    spec = importlib.util.spec_from_file_location("guardian_jwe", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["guardian_jwe"] = module  # its dataclasses look themselves up here
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("private", [x25519.X25519PrivateKey.generate(), rsa.generate_private_key(65537, 2048)], ids=["x25519", "rsa"])
async def test_a_verdict_encrypted_by_the_guardians_own_code_is_read(private):
    wrapped = load_guardian_jwe().encrypt_jwe(wire(confirm(state="UNTRUSTED")), private.public_key(), kid="bg-1")
    assert len(wrapped.split(".")) == 5

    guardian = adapter(wrapped.encode(), jwe_key=private)
    try:
        assert (await guardian.get_verdict(reading(), 1.0)).status == "untrusted"
    finally:
        await guardian.aclose()

    other = adapter(jwe_key=x25519.X25519PrivateKey.generate() if isinstance(private, rsa.RSAPrivateKey) else rsa.generate_private_key(65537, 2048))
    assert not await other.feed(wrapped) and not await adapter().feed(wrapped)  # the wrong key, and no key


def test_open_guardian_reads_the_config(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setenv("KAFKA_BRAIN_PASSWORD", "x")
    config = GuardianConfig(adapter="kafka")
    with pytest.raises(SystemExit, match="public_key_file"):
        open_guardian(config, None)

    pem = tmp_path / "guardian.pub"
    pem.write_bytes(PRIVATE.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    config.kafka.public_key_file = str(pem)
    assert isinstance(open_guardian(config, None), KafkaGuardianAdapter)

    raw = PRIVATE.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    assert load_public_key(base64.b64encode(raw).decode()).public_bytes_raw() == raw


async def test_the_timeline_is_published_to_brain_events_only_when_asked(monkeypatch):
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setenv("KAFKA_BRAIN_PASSWORD", "x")
    sent = []

    class Producer:
        async def start(self): ...
        async def stop(self): ...
        async def send(self, topic, value, key=None):
            sent.append((topic, key, json.loads(value)))

    assert open_event_sink(GuardianConfig()) is None
    config = GuardianConfig(adapter="kafka")
    config.kafka.events_topic = "brain.events"
    sink = KafkaEventSink(config.kafka, Producer())
    try:
        sink.write(TimelineEvent(type="brain.decision.made", subject="inc-1", data={"a": 1}))
        for _ in range(50):
            if sent:
                break
            await asyncio.sleep(0.01)
    finally:
        await sink.aclose()

    assert sent[0][:2] == ("brain.events", b"inc-1") and sent[0][2]["type"] == "brain.decision.made"
    assert isinstance(open_event_sink(config), KafkaEventSink)


def test_a_broker_that_could_never_be_reached_stops_the_brain_at_start(monkeypatch):
    from brain.adapters.guardian_kafka import check_kafka
    from brain.config import KafkaConfig

    monkeypatch.delenv("KAFKA_BRAIN_PASSWORD", raising=False)
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    with pytest.raises(SystemExit, match="KAFKA_BRAIN_PASSWORD"):
        check_kafka(KafkaConfig())
    check_kafka(KafkaConfig(security_protocol="PLAINTEXT"))  # no credentials needed

    def missing():
        raise RuntimeError("the kafka adapter needs the optional package: uv sync --extra kafka")

    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", missing)
    with pytest.raises(SystemExit, match="--extra kafka"):
        check_kafka(KafkaConfig(security_protocol="PLAINTEXT"))


async def test_strict_by_default_but_a_standing_verdict_can_stand_in_while_the_batch_is_judged():
    old = confirm(seq=10, state="UNTRUSTED")
    strict = adapter(wire(old))
    standing = adapter(wire(old), standing_trust_s=60)
    try:
        with pytest.raises(GuardianUnavailable):
            await strict.get_verdict(reading(11), 0.1)  # nothing covers 11 yet
        verdict = await standing.get_verdict(reading(11), 0.1)
    finally:
        await strict.aclose()
        await standing.aclose()

    assert verdict.status == "untrusted" and verdict.model_extra["standing"] is True and "standing_verdict" in verdict.reasons
    assert verdict.reading_ref.reading_id == "z1-wl-01#11"


async def test_a_covering_verdict_is_preferred_to_a_standing_one():
    guardian = adapter(wire(confirm(seq=10)), wire(confirm(seq=20, state="UNTRUSTED")), standing_trust_s=60)
    try:
        verdict = await guardian.get_verdict(reading(15), 1.0)
    finally:
        await guardian.aclose()

    assert verdict.status == "untrusted" and "standing" not in (verdict.model_extra or {})


async def test_the_event_sink_tries_again_when_the_broker_was_down():
    import brain.adapters.guardian_kafka as module

    sent, starts = [], []

    class Producer:
        async def start(self):
            starts.append(1)
            if len(starts) == 1:
                raise ConnectionError("broker down")

        async def stop(self): ...
        async def send(self, topic, value, key=None):
            sent.append(topic)

    module.RETRY_S = 0.05
    config = GuardianConfig(adapter="kafka")
    config.kafka.events_topic = "brain.events"
    sink = KafkaEventSink(config.kafka, Producer())
    try:
        sink.write(TimelineEvent(type="brain.decision.made"))
        for _ in range(100):
            if sent:
                break
            await asyncio.sleep(0.02)
    finally:
        module.RETRY_S = 5.0
        await sink.aclose()

    assert sent == ["brain.events"] and len(starts) == 2


async def test_a_consumer_that_could_not_start_is_closed_before_the_retry(monkeypatch):
    from brain.adapters.guardian_kafka import AioKafkaTransport
    from brain.config import KafkaConfig

    stopped = []

    class Consumer:
        def __init__(self, *topics, **options): ...
        async def start(self):
            raise ConnectionError("not authorized")

        async def stop(self):
            stopped.append(1)

    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: types.SimpleNamespace(AIOKafkaConsumer=Consumer))
    with pytest.raises(ConnectionError):
        await AioKafkaTransport(KafkaConfig(security_protocol="PLAINTEXT")).__aenter__()
    assert stopped == [1]


async def test_a_sensor_the_guardian_has_not_judged_is_waited_for_once_not_on_every_reading():
    guardian = adapter(0.4, wire(confirm(seq=45)))  # the first verdict comes late, as the real Guardian's does after a start
    started = time.monotonic()
    for sensor, seq in (("z1-wl-01", 42), ("z1-wl-01", 43), ("z2-wl-01", 7)):  # nothing has ever arrived: one wait covers them all
        with pytest.raises(GuardianUnavailable):
            await guardian.get_verdict(reading(seq, sensor), 0.2)
    assert time.monotonic() - started < 0.35

    await asyncio.sleep(0.4)  # the verdict arrives: that sensor is answered again
    assert (await guardian.get_verdict(reading(44), 0.2)).status.value == "trusted"
    await guardian.aclose()


async def test_a_verdict_that_is_not_believed_reaches_the_timeline_once_per_reason():
    guardian, said = adapter(), []
    guardian.emit = lambda type, subject=None, data=None, *_: said.append((type, data["reason"]))

    for raw in (b"{not json", b"{also not", wire(confirm(key=Ed25519PrivateKey.generate()))):
        await guardian.feed(raw)

    assert said == [("brain.verdict.rejected", "not a verdict"), ("brain.verdict.rejected", "signature does not match the Guardian's key")]


async def test_with_standing_verdicts_an_unjudged_sensor_does_not_hold_up_the_readings_behind_it():
    guardian = adapter(standing_trust_s=60)  # nothing arrives, as between the real Guardian's batches, minutes apart
    try:
        started = time.monotonic()
        for n in range(20):
            with pytest.raises(GuardianUnavailable):
                await guardian.get_verdict(reading(1, f"z{n}-wl-01"), 4.0)
        assert time.monotonic() - started < 0.5

        started = time.monotonic()
        with pytest.raises(GuardianUnavailable):  # a call is judged as it arrives: that verdict is worth waiting for
            await guardian.get_verdict({**reading(1, "call-INC-1-R1"), "type": "emergency_call"}, 0.3)
        assert time.monotonic() - started >= 0.28
    finally:
        await guardian.aclose()


# ---- secrets that arrive as files and are rotated while the Brain runs (deploy/brain-vault)


def pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def kafka_config(tmp_path, **kafka):
    (tmp_path / "guardian.pub").write_bytes(PRIVATE.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
    return GuardianConfig(adapter="kafka", kafka={"public_key_file": str(tmp_path / "guardian.pub"), **kafka})


async def test_a_rotated_decryption_key_is_picked_up_without_a_restart_and_the_old_one_still_reads(tmp_path, monkeypatch):
    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.setenv("KAFKA_BRAIN_PASSWORD", "x")
    encrypt = load_guardian_jwe().encrypt_jwe
    old, new = x25519.X25519PrivateKey.generate(), x25519.X25519PrivateKey.generate()
    current, previous = tmp_path / "private.pem", tmp_path / "private.prev.pem"
    current.write_bytes(pem(old))
    previous.write_bytes(b"")  # what the Vault Agent writes while there is only one version
    guardian = open_guardian(kafka_config(tmp_path, jwe_private_key_file=str(current)), None)
    assert await guardian.feed(encrypt(wire(confirm(seq=1)), old.public_key(), kid="1"))

    previous.write_bytes(pem(old))
    current.write_bytes(pem(new))
    assert await guardian.feed(encrypt(wire(confirm(seq=2)), new.public_key(), kid="2"))
    assert await guardian.feed(encrypt(wire(confirm(seq=3)), old.public_key(), kid="1"))  # senders keep the old key for an hour
    stranger = x25519.X25519PrivateKey.generate()
    assert not await guardian.feed(encrypt(wire(confirm(seq=4)), stranger.public_key(), kid="?"))


def test_the_kafka_password_is_read_from_its_file_each_time_it_connects(tmp_path, monkeypatch):
    from brain.adapters.guardian_kafka import _client_options, check_kafka
    from brain.config import KafkaConfig

    monkeypatch.setattr("brain.adapters.guardian_kafka._aiokafka", lambda: object())
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    monkeypatch.delenv("KAFKA_BRAIN_PASSWORD", raising=False)
    file = tmp_path / "brain.password"
    config = KafkaConfig(password_file=str(file))
    with pytest.raises(SystemExit, match="brain.password"):
        check_kafka(config)  # not there yet: stop at start-up, naming it

    file.write_text("first\n")
    check_kafka(config)
    assert _client_options(config)["sasl_plain_password"] == "first"
    file.write_text("second\n")
    assert _client_options(config)["sasl_plain_password"] == "second"


async def test_a_consumer_reconnects_when_its_password_file_changes(tmp_path, monkeypatch):
    import brain.adapters.guardian_kafka as module
    from brain.config import KafkaConfig

    class Consumer:
        def __init__(self, *topics, **options):
            self.stopped = asyncio.Event()

        async def start(self): ...

        async def stop(self):
            self.stopped.set()

        def __aiter__(self):
            return self

        async def __anext__(self):
            await self.stopped.wait()  # as aiokafka does: iteration ends once the consumer is stopped
            raise StopAsyncIteration

    monkeypatch.setattr(module, "_aiokafka", lambda: types.SimpleNamespace(AIOKafkaConsumer=Consumer))
    monkeypatch.setattr(module, "WATCH_S", 0.02)
    monkeypatch.setenv("KAFKA_BRAIN_USERNAME", "brain")
    file = tmp_path / "brain.password"
    file.write_text("first")

    async def change():
        await asyncio.sleep(0.1)
        file.write_text("second")

    changer = asyncio.create_task(change())
    async with module.AioKafkaTransport(KafkaConfig(password_file=str(file))) as transport:
        with pytest.raises(ConnectionError, match="changed"):
            async with asyncio.timeout(2):
                async for _ in transport.messages():
                    pass
    await changer


def test_the_production_config_takes_every_secret_from_the_ignored_folders_and_waits_for_verdicts_on_calls():
    from pathlib import Path

    from brain import config
    from brain.config import PartnersConfig

    partners = config.load(PartnersConfig, "partners", Path(__file__).resolve().parents[1] / "config" / "partners.prod.yaml")
    kafka, tls = partners.guardian.kafka, partners.twin.tls

    assert kafka.security_protocol == "SASL_SSL" and "emergency_call" not in partners.guardian.unjudged_types
    files = [kafka.password_file, kafka.tls.ca, kafka.public_key_file, kafka.jwe_private_key_file, tls.ca, tls.cert, tls.key]
    assert all(f.startswith("../deploy/brain-vault/") for f in files), files


def test_the_kafka_extra_can_open_the_guardians_compressed_verdicts():
    """The Guardian's topics are compressed with lz4; without the codec the consumer drops the whole stream."""
    codec = pytest.importorskip("aiokafka.codec")
    assert codec.has_lz4()
