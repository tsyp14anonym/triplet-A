"""The gateway starts the configured Kafka data streams by itself when the city answers, and the MCP terminal's process sees (and cannot stop) them."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

import helpers  # noqa: F401  (paths)

from fake_city import FakeCity  # noqa: E402
from test_streams import RecordingSink  # noqa: E402

import city_stream  # noqa: E402
import twin_gateway  # noqa: E402


class GatewayStreamsTest(unittest.TestCase):
    def setUp(self):
        self.city = FakeCity()
        self.tmp = tempfile.mkdtemp()
        os.environ["CITY_SIM_API_PORT"] = str(self.city.port)
        os.environ["TMPDIR"] = self.tmp                      # the shared stream list goes here, not into the real /tmp of a running city
        os.environ["CITY_LAYERS"] = "real"

    def tearDown(self):
        for name in ("CITY_SIM_API_PORT", "TMPDIR", "CITY_LAYERS"):
            os.environ.pop(name, None)
        self.gateway.streams.shutdown()
        self.city.close()

    def make(self):
        self.gateway = twin_gateway.Gateway(helpers.TWIN / "twin.conf")
        self.sink = RecordingSink()
        self.gateway.streams.sink = self.sink
        self.gateway._probe = twin_gateway.GatewayServer(self.gateway.sim, self.gateway, "")
        return self.gateway

    def test_streams_start_with_the_city_and_are_listed_everywhere(self):
        gateway = self.make()
        gateway.stop.clear()
        gateway._autostream()
        time.sleep(1.5)
        listed = gateway.streams.list()
        self.assertGreaterEqual(listed["running"], 15)
        topics = {m[1] for m in self.sink.messages}
        for tool in ("city_status", "read_city", "read_all", "list_vehicles", "read_timeline"):
            self.assertIn(f"twin.stream.{tool}", topics)
        self.assertNotIn("telemetry-ingest", topics)
        # a partner session on the gateway sees the same hub, and a read-only partner cannot start or stop streams
        session = twin_gateway.GatewayServer(gateway.sim, gateway, "city-brain")
        self.assertIs(session.hub, gateway.streams)
        self.assertEqual(session.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_streams", "arguments": {}}})["result"]["structuredContent"]["running"],
                         listed["running"])
        brain = gateway.partners["brain"]
        self.assertTrue(gateway._tool_allowed(brain.identity, "list_streams"))
        self.assertFalse(gateway._tool_allowed(brain.identity, "start_stream"))
        self.assertFalse(gateway._tool_allowed(brain.identity, "stop_stream"))
        # the MCP terminal's own process lists the gateway's streams from the shared file and cannot stop them
        time.sleep(1.2)
        terminal = city_stream.StreamHub(RecordingSink(), city_stream.StreamConf(), owner="terminal")
        rows = terminal.list()
        self.assertEqual({r["tool"] for r in rows["streams"]} >= {"city_status", "read_city"}, True)
        self.assertTrue(all(r["owner"] == "gateway" for r in rows["streams"]))
        with self.assertRaises(city_stream.StreamError) as ctx:
            terminal.stop("read_city")
        self.assertEqual(ctx.exception.code, "managed_elsewhere")

    def test_off_with_the_stand_in_layers(self):
        os.environ["CITY_LAYERS"] = "mock"
        gateway = self.make()
        gateway._autostream()
        time.sleep(0.5)
        self.assertEqual(gateway.streams.list()["running"], 0)
        self.assertEqual(self.sink.messages, [])
        self.assertIsNotNone(gateway.streams.server)             # on-demand start_stream still works
        gateway.streams.start("city_status", {}, None, 5)
        time.sleep(0.6)
        self.assertTrue(self.sink.messages)


if __name__ == "__main__":
    unittest.main()


class ProvisioningTest(unittest.TestCase):
    def test_provisioning_script_creates_topics_and_grants_prefixed_acls(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("layers_tool", helpers.SRC / "tools" / "layers" / "layers.py")
        layers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(layers)
        seen = []

        class Done:
            returncode = 0
            stderr = ""

        provisioner = layers.Layers.__new__(layers.Layers)
        provisioner.compose = lambda *args, **kwargs: seen.append(args) or Done()
        provisioner.provision_streams()
        self.assertEqual(len(seen), 1)
        script = seen[0][-1]
        self.assertIn("--allow-principal User:twin --operation Write --operation Describe --topic twin.stream. --resource-pattern-type prefixed", script)
        self.assertIn("--allow-principal User:brain --operation Read", script)
        for topic in ("twin.stream.read_city", "twin.stream.read_sector", "twin.stream.read_parking_lot", "twin.stream.list_dispatch_requests"):
            self.assertIn(f"--create --if-not-exists --topic {topic} ", script)
        self.assertNotIn("telemetry-ingest", script)
