"""The twin on the Guardian's Kafka broker.

Producer: every interval the city's readings (read_all) become signed messages on `telemetry-ingest` (SASL user `twin`, Write on that topic).
Consumer: the Guardian's signed verdicts on `telemetry-confirmation` (SASL user `twin`, Read, consumer group `twin-processor`); each verdict's Ed25519
signature is checked against the Guardian's public key, a verdict that does not verify is refused and reported, one that does updates the device's
trust and the timeline.

Only the broker address, credentials, topics and the Guardian's public key come from twin.conf [kafka]; the message contract is guardian_feed.
"""
from __future__ import annotations

import datetime
import json
import sys
import threading
import time
from typing import Any, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

import guardian_conf
from guardian_feed import Feed, load_public_key, verdict_bytes

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "vault"))
import twin_jwe  # noqa: E402
import twin_vault  # noqa: E402

SUMMARY_S = 30.0
DELIVERY_FRESH_S = 15.0


def _parse_time(text: str) -> float:
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return 0.0


class KafkaLink:
    def __init__(self, conf: guardian_conf.KafkaConf, feed: Feed, read_city: Callable[[], list[dict]], emit: Callable[..., Any], stop: threading.Event, interval_s: float,
                 security: "twin_vault.KafkaSecurity | None" = None) -> None:
        self.conf = conf
        # Vault (broker user and authority, SASL_SSL) and JWE (readings encrypted for the Guardian): see src/tools/vault. Without it, twin.conf [kafka] as before.
        self.security = security
        self.encrypted = 0
        self.undecryptable = 0
        self.feed = feed
        self.read_city = read_city
        self.emit = emit
        self.stop = stop
        self.interval_s = interval_s
        self.public_key: Ed25519PublicKey | None = load_public_key(conf.guardian_public_key) if conf.guardian_public_key and conf.guardian_public_key.is_file() else None
        self.lock = threading.Lock()
        self.sent = self.delivered = self.failed = 0
        self.last_ok = 0.0
        self.last_error = ""
        self.assigned = False
        self.verdicts = {"TRUSTED": 0, "UNTRUSTED": 0}
        self.refused = 0
        self.unreadable = 0
        self.last_verdict = 0.0
        self._told_error = ""
        self._told_untrusted: dict[str, float] = {}
        self.threads: list[threading.Thread] = []
        self.producer: Any = None                       # the producer thread's, also used to send an emergency call the moment it is raised
        self.calls_sent = 0

    # ---- life cycle

    def start(self) -> None:
        for name, target in (("kafka-producer", self._produce), ("kafka-consumer", self._consume)):
            thread = threading.Thread(target=target, name=name, daemon=True)
            thread.start()
            self.threads.append(thread)

    def status(self) -> tuple[bool, str]:
        fresh = time.monotonic() - self.last_ok < DELIVERY_FRESH_S
        if not fresh:
            return False, f"no reading delivered to {self.conf.ingest_topic} recently" + (f" ({self.last_error})" if self.last_error else "")
        if not self.assigned:
            return False, f"publishing to {self.conf.ingest_topic}; not yet reading {self.conf.confirmation_topic}"
        return True, f"publishing to {self.conf.ingest_topic}, reading {self.conf.confirmation_topic} ({self.verdicts['TRUSTED'] + self.verdicts['UNTRUSTED']} verdicts)"

    # ---- producer

    def _delivery(self, error: Any, message: Any) -> None:
        with self.lock:
            if error is not None:
                self.failed += 1
                self.last_error = str(error)
            else:
                self.delivered += 1
                self.last_ok = time.monotonic()

    def _settings(self, extra: dict) -> dict | None:
        """The client's settings once every secret it needs is there (waits, telling why, while the Vault Agent has not rendered them)."""
        while not self.stop.is_set():
            try:
                base = self.conf.librdkafka()
                return {**(self.security.properties(base) if self.security else base), **extra}
            except twin_vault.NotReady as error:
                self._tell_error(str(error))
                self.stop.wait(2.0)
        return None

    def _rotated(self, client: Any, seen: list) -> bool:
        """After a rotation: True when the client must be made again (new address or authority); otherwise it is given the new password."""
        if self.security is None or self.security.secrets is None or self.security.secrets.generation == seen[0]:
            return False
        seen[0] = self.security.secrets.generation
        connection = self.security.connection()
        if connection != seen[1]:
            seen[1] = connection
            self.emit("twin", "guardian", "link", "Kafka: the broker settings changed in Vault; reconnecting")
            return True
        if self.security.refresh_credentials(client):
            self.emit("twin", "guardian", "link", "Kafka: the broker password was rotated in Vault; the twin's client took the new one without reconnecting")
        return False

    def _produce(self) -> None:
        from confluent_kafka import Producer
        settings = self._settings({"client.id": "city-ground-zero-twin", "acks": "all", "linger.ms": "50", "compression.type": "lz4"})
        if settings is None:
            return
        producer = self.producer = Producer(settings)
        recipient = self.security.recipient("telemetry") if self.security else ""
        seen = [self.security.secrets.generation if self.security and self.security.secrets else 0, self.security.connection() if self.security else ()]
        window_started, window_sent = time.monotonic(), 0
        while not self.stop.is_set():
            started = time.monotonic()
            if self._rotated(producer, seen):
                producer.flush(5)
                settings = self._settings({"client.id": "city-ground-zero-twin", "acks": "all", "linger.ms": "50", "compression.type": "lz4"})
                if settings is None:
                    return
                producer = self.producer = Producer(settings)
            try:
                messages = self.feed.update(self.read_city())
            except Exception as error:                      # the city is not answering yet: wait, do not die
                self.stop.wait(1.0)
                self._tell_error(f"the city's readings are not available ({str(error)[:80]})")
                continue
            for device, body in messages:
                payload = json.dumps(body)
                if recipient:
                    try:
                        payload = self.security.seal(recipient, payload)       # the signed reading, as a JWE only the Guardian can open
                        self.encrypted += 1
                    except twin_vault.NotReady as error:
                        self._tell_error(f"not sending: {error}")           # never in clear when encryption is on
                        break
                for attempt in (0, 1):
                    try:
                        producer.produce(self.conf.ingest_topic, key=device.id, value=payload, on_delivery=self._delivery)
                        self.sent += 1
                        window_sent += 1
                        break
                    except BufferError:
                        producer.poll(0.2)
                    except Exception as error:
                        self._tell_error(f"cannot queue a reading ({str(error)[:80]})")
                        break
                producer.poll(0)
            producer.poll(0)
            if self.last_error and self.last_error != self._told_error and time.monotonic() - self.last_ok > 5:
                self._tell_error(f"the broker refuses or cannot take the readings: {self.last_error[:120]}")
            if time.monotonic() - window_started >= SUMMARY_S:
                self.emit("twin", "guardian", "publish", f"Published {window_sent} signed readings from {len(self.feed.devices)} devices to {self.conf.ingest_topic} in {time.monotonic() - window_started:.0f} s"
                          f" ({self.delivered} delivered, {self.failed} failed in all)", payload={"topic": self.conf.ingest_topic, "devices": len(self.feed.devices), "sent": self.sent, "delivered": self.delivered, "failed": self.failed})
                self._flush_verdict_summary()
                window_started, window_sent = time.monotonic(), 0
            self.stop.wait(max(0.0, self.interval_s - (time.monotonic() - started)))
        producer.flush(5)

    def send_call(self, body: dict) -> bool:
        """An emergency call, signed like a reading, on the ingest topic now (not at the next 1 s round). False when there is no producer yet."""
        producer = self.producer
        if producer is None:
            return False
        payload = json.dumps(body)
        recipient = self.security.recipient("telemetry") if self.security else ""
        if recipient:
            try:
                payload = self.security.seal(recipient, payload)
            except twin_vault.NotReady:
                return False
        try:
            producer.produce(self.conf.ingest_topic, key=body["device_id"], value=payload, on_delivery=self._delivery)
            producer.poll(0)
        except Exception as error:
            self._tell_error(f"cannot queue an emergency call ({str(error)[:80]})")
            return False
        self.calls_sent += 1
        return True

    def _tell_error(self, text: str) -> None:
        if text != self._told_error:
            self._told_error = text
            self.emit("twin", "guardian", "link", f"Kafka: {text}")

    # ---- consumer

    def _consume(self) -> None:
        from confluent_kafka import Consumer
        settings = self._settings({"group.id": self.conf.group_id, "client.id": "city-ground-zero-twin", "auto.offset.reset": "latest", "enable.auto.commit": True,
                                   "session.timeout.ms": 15000})
        if settings is None:
            return
        consumer = Consumer(settings)
        seen = [self.security.secrets.generation if self.security and self.security.secrets else 0, self.security.connection() if self.security else ()]

        def assigned(_consumer: Any, partitions: list) -> None:
            self.assigned = True
            self.emit("twin", "guardian", "link", f"Kafka: reading {self.conf.confirmation_topic} as group {self.conf.group_id} ({len(partitions)} partitions)")

        def revoked(_consumer: Any, _partitions: list) -> None:
            self.assigned = False

        consumer.subscribe([self.conf.confirmation_topic], on_assign=assigned, on_revoke=revoked)
        while not self.stop.is_set():
            if self._rotated(consumer, seen):
                consumer.close()
                self._consume()                                     # subscribes again with the new settings
                return
            message = consumer.poll(1.0)
            if message is None:
                continue
            if message.error():
                self.last_error = str(message.error())
                continue
            self._verdict(message.value())
        consumer.close()

    def verify(self, verdict: dict) -> bool:
        if self.public_key is None:
            return not self.conf.require_verdict_signature
        try:
            import base64
            self.public_key.verify(base64.b64decode(str(verdict.get("sig", "")), validate=True), verdict_bytes(verdict))
            return True
        except (InvalidSignature, ValueError, KeyError, TypeError):
            return False

    def _verdict(self, raw: bytes | None) -> None:
        if self.security is not None and raw and twin_jwe.looks_like_jwe(raw):
            try:
                raw = self.security.open("guardian", raw)              # a verdict the Guardian encrypted for the twin
            except twin_jwe.JweError:
                self.undecryptable += 1
                return
        try:
            verdict = json.loads(raw or b"")
            device = str(verdict["device_id"])
            state = str(verdict["state"]).upper()
        except (ValueError, KeyError, TypeError):
            self.unreadable += 1                            # for example an encrypted (JWE) verdict: not for this link
            return
        if not self.verify(verdict):
            self.refused += 1
            self.emit("guardian", "twin", "response", f"Refused a verdict for {device}: its signature does not verify against the Guardian's key", payload={"verdict": verdict})
            return
        if _parse_time(verdict.get("expires_at", "")) and _parse_time(verdict["expires_at"]) < time.time():
            return                                          # already expired: nothing to act on
        self.last_verdict = time.monotonic()
        with self.feed.lock:
            known = self.feed.devices.get(device)
            if known is not None:
                known.verdict = {"verdict_id": verdict.get("verdict_id", ""), "state": state, "trust": verdict.get("trust"), "reasons": verdict.get("reasons", []), "issued_at": verdict.get("issued_at", "")}
        self.verdicts[state if state in self.verdicts else "UNTRUSTED"] += 1
        if state != "TRUSTED":
            if time.monotonic() - self._told_untrusted.get(device, 0.0) >= 5.0:
                self._told_untrusted[device] = time.monotonic()
                self.emit("guardian", "twin", "response", f"Verdict on {device}: UNTRUSTED ({', '.join(verdict.get('reasons') or ['no reason given'])})", payload=verdict)

    def _flush_verdict_summary(self) -> None:
        total = self.verdicts["TRUSTED"] + self.verdicts["UNTRUSTED"]
        if total:
            self.emit("guardian", "twin", "response", f"Guardian verdicts so far: {self.verdicts['TRUSTED']} trusted, {self.verdicts['UNTRUSTED']} untrusted"
                      + (f", {self.refused} refused (bad signature)" if self.refused else ""), payload=dict(self.verdicts, refused=self.refused))
