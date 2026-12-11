"""The streams on a real Kafka broker: set CITY_TEST_KAFKA=host:port (any broker that takes the topics, e.g. a throw-away Redpanda container) and run with the
twin's own Python (it has confluent_kafka). Skipped otherwise."""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(PROJECT / "tools" / "mcp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import city_mcp_server  # noqa: E402
import city_stream  # noqa: E402
from fake_city import FakeCity  # noqa: E402

BROKER = os.environ.get("CITY_TEST_KAFKA", "")


@unittest.skipUnless(BROKER, "set CITY_TEST_KAFKA=host:port to test against a real broker")
class BrokerTest(unittest.TestCase):
    def test_streams_reach_the_broker_at_the_requested_rate(self):
        from confluent_kafka import Consumer
        prefix = f"cgz.test.{uuid.uuid4().hex[:8]}."
        conf = city_stream.StreamConf(enabled="yes", topic_prefix=prefix, reserved={"telemetry-ingest"}, kafka={"bootstrap.servers": BROKER, "security.protocol": "PLAINTEXT"})
        city = FakeCity()
        sink = city_stream.KafkaSink(conf.kafka)
        hub = city_stream.StreamHub(sink, conf, owner="test")
        server = city_mcp_server.Server(city_mcp_server.SimClient(port=city.port), hub=hub)
        hub.bind(server)
        topic = prefix + "city_status"
        consumer = Consumer({"bootstrap.servers": BROKER, "group.id": "t-" + uuid.uuid4().hex, "auto.offset.reset": "earliest", "enable.auto.commit": False})
        try:
            hub.start("city_status", {}, None, 5)
            hub.start("read_sensor", {"id": "AIR-F.1"}, prefix + "own.address", 2)
            time.sleep(4.2)
            hub.stop("all")
            sink.flush(5)
            consumer.subscribe([topic, prefix + "own.address"])
            got: dict[str, list] = {topic: [], prefix + "own.address": []}
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and (len(got[topic]) < 18 or len(got[prefix + "own.address"]) < 7):
                message = consumer.poll(1.0)
                if message is not None and not message.error():
                    got[message.topic()].append((message.key().decode(), json.loads(message.value())))
            self.assertAlmostEqual(len(got[topic]) / 4.2, 5, delta=1.5)
            self.assertAlmostEqual(len(got[prefix + "own.address"]) / 4.2, 2, delta=1.0)
            key, body = got[topic][0]
            self.assertEqual(key, "city_status")
            self.assertEqual(body["data"]["weather"], "clear")
            self.assertEqual(got[prefix + "own.address"][0][0], "read_sensor:AIR-F.1")
            seqs = [b["seq"] for _, b in got[topic]]
            self.assertEqual(seqs, sorted(seqs))
            row = {r["name"]: r for r in hub.list()["streams"]}["city_status"]
            self.assertEqual(row["failed"], 0)
            self.assertEqual(row["delivered"], row["sent"])
        finally:
            consumer.close()
            hub.shutdown()
            city.close()


if __name__ == "__main__":
    unittest.main()
