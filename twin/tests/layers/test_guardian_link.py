"""The twin's link to the real Guardian: signed readings in the Guardian's contract, its MCP endpoint (SSE and Streamable HTTP), containment, verdicts.

The signature checks repeat, line for line, what the Guardian's own code does (guardian_layer/consumer_producer/kafka_consumer/jobs/signature.py:
Ed25519SignatureVerifier, and orchestrator.publish_confirmation for verdicts), so a pass here means its verifier accepts the twin's messages.
"""
from __future__ import annotations

import base64
import configparser
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

import helpers  # noqa: F401  (paths)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat

import guardian_conf
import guardian_feed
from guardian_kafka import KafkaLink
from guardian_mcp import GuardianMcpServer, Tools

CONF = """
[kafka]
enabled = auto
bootstrap = localhost:29094
username = twin
password_file = pw.txt
guardian_public_key = guardian.pem
[guardian_mcp]
enabled = yes
listen = 127.0.0.1
port = 0
[guardian_feed]
interval_s = 1.0
origin_lat = 36.8065
origin_lon = 10.1815
key_seed = seed.bin
air = air_quality_index, pm2_5
traffic = speed, occupancy
flood = surface_water_depth
[guardian_ranges]
air_quality_index = 0, 500
pm2_5 = 0, 1000
speed = 0, 150
occupancy = 0, 100
surface_water_depth = 0, 5000
"""

ROWS = [
    {"family": "air", "id": "AIR-F.1", "kind": "sensor", "sector": "F", "location": {"x": -137.0, "y": 0.17, "z": -130.0},
     "readings": {"air_quality_index": {"unit": "AQI", "value": 45.3}, "pm2_5": {"unit": "µg/m³", "value": 10.9}, "pm10": {"unit": "µg/m³", "value": 17.1}}},
    {"family": "traffic", "id": "TRAF-B.2", "kind": "sensor", "sector": "B", "location": {"x": 40.0, "y": 0.0, "z": 12.5},
     "readings": {"speed": {"unit": "km/h", "value": 38}, "occupancy": {"unit": "%", "value": 12.5}, "vehicle_count": {"unit": "vehicles", "value": 4}}},
    {"family": "flood", "id": "FLOOD-C.1", "kind": "sensor", "sector": "C", "location": {"x": 10.0, "y": 0.0, "z": 5.0}, "readings": {"surface_water_depth": {"unit": "mm", "value": 0.0}}},
    {"family": "lighting", "id": "LGT-A.1-1", "kind": "actuator", "sector": "A", "location": {"x": 0.0, "y": 0.0, "z": 0.0}, "readings": {"light_level": {"unit": "%", "value": 50.0}}},
]


def guardian_verifies(payload: dict, public_b64: str) -> bool:
    """Ed25519SignatureVerifier.verify as the Guardian runs it, with the key it gets from get_device_key."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    body = {key: value for key, value in payload.items() if key != "sig"}
    message = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64, validate=True)).verify(base64.b64decode(payload["sig"], validate=True), message)
        return True
    except Exception:
        return False


def make_verdict(private: Ed25519PrivateKey, device: str, trusted: bool, reasons: list[str] | None = None) -> dict:
    """orchestrator.publish_confirmation, reproduced."""
    body = {"device_id": device, "expires_at": "2099-01-01T00:00:30Z", "issued_at": "2099-01-01T00:00:00Z", "reading_id": f"r-{device}-9", "reasons": reasons or [],
            "state": "TRUSTED" if trusted else "UNTRUSTED", "trust": 0.97 if trusted else 0.02, "verdict_id": "v-abc123"}
    canonical_body = json.dumps(body, sort_keys=True)
    canonical = json.dumps(canonical_body, sort_keys=True, separators=(",", ":")).encode()
    return {**body, "trusted": trusted, "sig_hash": "0" * 16, "sig": base64.b64encode(private.sign(canonical)).decode()}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dir = Path(tempfile.mkdtemp(prefix="cgz-guardian-"))
        (cls.dir / "pw.txt").write_text("secret-twin-password\n")
        cls.guardian_key = Ed25519PrivateKey.generate()
        (cls.dir / "guardian.pem").write_bytes(cls.guardian_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        (cls.dir / "twin.conf").write_text(CONF)
        parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
        parser.read(cls.dir / "twin.conf")
        cls.conf = guardian_conf.read(parser, cls.dir)


class FeedTest(Base):
    def setUp(self) -> None:
        self.feed = guardian_feed.Feed(self.conf.feed)

    def test_only_configured_metrics_become_devices(self) -> None:
        sent = self.feed.update(ROWS)
        ids = sorted(device.id for device, _ in sent)
        self.assertEqual(ids, ["AIR-F.1", "AIR-F.1.pm2_5", "FLOOD-C.1", "TRAF-B.2", "TRAF-B.2.occupancy"])    # pm10, vehicle_count and the street light are not sent

    def test_message_has_the_guardians_fields_and_a_valid_signature(self) -> None:
        for device, body in self.feed.update(ROWS):
            for field in ("device_id", "device_type", "reading_id", "value", "unit", "ts", "seq", "status", "sig"):
                self.assertIn(field, body)
            self.assertIsInstance(body["value"], float)
            self.assertIsInstance(body["seq"], int)
            self.assertTrue(body["ts"].endswith("Z") and "T" in body["ts"])
            self.assertEqual(body["reading_id"], f"r-{device.id}-{body['seq']}")
            wire = json.loads(json.dumps(body))                 # through the broker and back, as the Guardian's Flink job reads it
            self.assertTrue(guardian_verifies(wire, self.feed.public_key(device.id)), device.id)

    def test_a_tampered_message_does_not_verify(self) -> None:
        device, body = self.feed.update(ROWS)[0]
        body["value"] = body["value"] + 1.0
        self.assertFalse(guardian_verifies(body, self.feed.public_key(device.id)))

    def test_each_device_has_its_own_key_and_it_survives_a_restart(self) -> None:
        self.feed.update(ROWS)
        self.assertNotEqual(self.feed.public_key("AIR-F.1"), self.feed.public_key("AIR-F.1.pm2_5"))
        again = guardian_feed.Feed(self.conf.feed)
        again.update(ROWS)
        self.assertEqual(self.feed.public_key("AIR-F.1"), again.public_key("AIR-F.1"))
        self.assertIsNone(self.feed.public_key("no-such-device"))

    def test_sequence_numbers_rise_and_never_restart_low(self) -> None:
        first = {device.id: body["seq"] for device, body in self.feed.update(ROWS)}
        second = {device.id: body["seq"] for device, body in self.feed.update(ROWS)}
        self.assertTrue(all(second[key] == first[key] + 1 for key in first))
        self.assertGreater(min(first.values()), 1_000_000_000)    # epoch-based, so a restart is not read as a replay

    def test_device_metadata_for_the_guardian(self) -> None:
        self.feed.update(ROWS)
        spec = next(item for item in self.feed.list_devices() if item["device_id"] == "TRAF-B.2")
        self.assertEqual((spec["zone_id"], spec["device_type"], spec["unit"], spec["min_val"], spec["max_val"]), ("B", "traffic_speed", "km/h", 0.0, 150.0))
        self.assertAlmostEqual(spec["lat"], 36.8065 - 12.5 / 111320.0, places=5)
        self.assertEqual([item["device_id"] for item in self.feed.list_devices("F")], ["AIR-F.1", "AIR-F.1.pm2_5"])
        self.assertEqual(sorted(self.feed.city_state()["zones"]), ["B", "C", "F"])

    def test_containment_marks_the_readings_and_unknown_devices_are_refused(self) -> None:
        self.feed.update(ROWS)
        self.assertEqual(self.feed.contain("AIR-F.1", "quarantined"), {"status": "ok", "device_id": "AIR-F.1", "new_status": "quarantined"})
        marks = {device.id: body["status"] for device, body in self.feed.update(ROWS)}
        self.assertEqual((marks["AIR-F.1"], marks["TRAF-B.2"]), ("quarantined", "ok"))
        self.assertEqual(self.feed.contain("AIR-F.1", "ok")["new_status"], "ok")
        self.assertEqual(self.feed.contain("ghost", "isolated")["status"], "error")
        reading = next(iter(self.feed.recent))
        self.assertEqual(self.feed.rollback(reading)["new_status"], "rolled_back")
        self.assertEqual(self.feed.reading(reading)["status"], "rolled_back")
        self.assertEqual(self.feed.rollback("nope")["status"], "error")


class VerdictTest(Base):
    def setUp(self) -> None:
        self.feed = guardian_feed.Feed(self.conf.feed)
        self.feed.update(ROWS)
        self.told: list[tuple] = []
        self.link = KafkaLink(self.conf.kafka, self.feed, lambda: [], lambda *a, **k: self.told.append((a, k)), threading.Event(), 1.0)

    def test_the_guardians_signature_is_checked(self) -> None:
        good = make_verdict(self.guardian_key, "AIR-F.1", True)
        self.assertTrue(self.link.verify(good))
        self.assertFalse(self.link.verify(dict(good, trust=0.99)))                     # tampered
        self.assertFalse(self.link.verify(make_verdict(Ed25519PrivateKey.generate(), "AIR-F.1", True)))   # someone else's key
        self.assertFalse(self.link.verify({k: v for k, v in good.items() if k != "sig"}))

    def test_a_verified_verdict_updates_trust_and_a_forged_one_is_reported(self) -> None:
        self.link._verdict(json.dumps(make_verdict(self.guardian_key, "AIR-F.1", False, ["out_of_range"])).encode())
        self.assertEqual(self.feed.device_state("AIR-F.1")["verdict"]["state"], "UNTRUSTED")
        self.assertTrue(any("UNTRUSTED" in args[3] for args, _ in self.told))
        self.link._verdict(json.dumps(make_verdict(Ed25519PrivateKey.generate(), "TRAF-B.2", True)).encode())
        self.assertEqual(self.link.refused, 1)
        self.assertEqual(self.feed.device_state("TRAF-B.2")["verdict"], {})
        self.link._verdict(b"eyJhbGciOiJSU0EtT0FFUCJ9.encrypted.jwe")                 # not JSON: counted, ignored
        self.assertEqual(self.link.unreadable, 1)


class McpTest(Base):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.feed = guardian_feed.Feed(cls.conf.feed)
        cls.feed.update(ROWS)
        cls.told: list[tuple] = []
        cls.server = GuardianMcpServer(cls.conf.mcp, Tools(cls.feed, lambda *a, **k: cls.told.append((a, k))))
        cls.server.start()
        cls.port = cls.server.servers[0].server_address[1]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    # a raw SSE client: GET /sse, read the endpoint event, POST messages, read the answers from the stream
    def sse(self):
        stream = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        stream.request("GET", "/sse", headers={"Accept": "text/event-stream"})
        response = stream.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")

        def event():
            name, data = "", ""
            while True:
                line = response.readline().decode().rstrip("\r\n")
                if line.startswith(":"):
                    continue
                if line.startswith("event:"):
                    name = line[6:].strip()
                elif line.startswith("data:"):
                    data = line[5:].strip()
                elif not line and name:
                    return name, data

        kind, endpoint = event()
        self.assertEqual(kind, "endpoint")
        self.assertTrue(endpoint.startswith("/messages/?session_id="))

        def call(identifier: int, method: str, params: dict | None = None):
            post = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            post.request("POST", endpoint, body=json.dumps({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params or {}}), headers={"Content-Type": "application/json"})
            self.assertEqual(post.getresponse().status, 202)
            post.close()
            kind, data = event()
            self.assertEqual(kind, "message")
            return json.loads(data)
        return stream, call

    def test_sse_session_initialize_list_and_call(self) -> None:
        stream, call = self.sse()
        try:
            self.assertEqual(call(1, "initialize", {"protocolVersion": "2025-06-18"})["result"]["serverInfo"]["name"].split(" (")[0], "City Ground Zero twin")
            names = {tool["name"] for tool in call(2, "tools/list")["result"]["tools"]}
            self.assertTrue({"get_device_key", "list_devices", "get_city_state", "get_device_state", "isolate_device", "quarantine_device", "reinstate_device", "release_device", "rollback_reading"} <= names)
            key = call(3, "tools/call", {"name": "get_device_key", "arguments": {"device_id": "AIR-F.1"}})["result"]
            self.assertEqual(key["structuredContent"], {"result": self.feed.public_key("AIR-F.1")})
            self.assertEqual(key["content"][0]["text"], self.feed.public_key("AIR-F.1"))
            self.assertEqual(len(base64.b64decode(key["structuredContent"]["result"])), 32)
            listing = call(4, "tools/call", {"name": "list_devices", "arguments": {"zone_id": "F"}})["result"]
            self.assertEqual(len(listing["content"]), 2)                                 # one text block per device, as their synchronizer reads it
            self.assertEqual(json.loads(listing["content"][0]["text"])["device_id"], "AIR-F.1")
            state = call(5, "tools/call", {"name": "get_city_state", "arguments": {}})["result"]
            self.assertEqual(len(state["content"]), 1)
            self.assertIn("zones", json.loads(state["content"][0]["text"]))
            unknown = call(6, "tools/call", {"name": "get_device_key", "arguments": {"device_id": "ghost"}})["result"]
            self.assertEqual((unknown["structuredContent"], unknown["content"]), ({"result": None}, []))
            self.assertEqual(call(7, "tools/call", {"name": "format_disk", "arguments": {}})["error"]["code"], -32602)
            self.assertEqual(call(8, "ping")["result"], {})
        finally:
            stream.close()

    def test_containment_over_mcp_reaches_the_feed_and_the_timeline(self) -> None:
        stream, call = self.sse()
        try:
            result = call(1, "tools/call", {"name": "isolate_device", "arguments": {"device_id": "TRAF-B.2"}})["result"]
            self.assertEqual(result["structuredContent"], {"status": "ok", "device_id": "TRAF-B.2", "new_status": "isolated"})
            self.assertEqual(self.feed.device_state("TRAF-B.2")["status"], "isolated")
            self.assertTrue(any("isolates device TRAF-B.2" in args[3] for args, _ in self.told))
            self.assertEqual(call(2, "tools/call", {"name": "reinstate_device", "arguments": {"device_id": "TRAF-B.2"}})["result"]["structuredContent"]["new_status"], "ok")
            self.assertEqual(call(3, "tools/call", {"name": "quarantine_device", "arguments": {"device_id": "nobody"}})["result"]["structuredContent"]["status"], "error")
        finally:
            stream.close()

    def test_streamable_http_endpoint(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_device_key", "arguments": {"device_id": "FLOOD-C.1"}}}),
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())["result"]["structuredContent"]["result"], self.feed.public_key("FLOOD-C.1"))
        connection.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}), headers={"Content-Type": "application/json"})
        self.assertEqual(connection.getresponse().status, 202)
        connection.close()

    def test_unknown_session_and_paths(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/messages/?session_id=nope", body="{}")
        self.assertEqual(connection.getresponse().status, 404)
        other = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        other.request("GET", "/etc/passwd")
        self.assertEqual(other.getresponse().status, 404)
        connection.close()
        other.close()

    def test_the_guardians_own_clients_work_when_installed(self) -> None:
        try:
            import asyncio
            from fastmcp import Client
            from mcp import ClientSession
            from mcp.client.sse import sse_client
        except ImportError:
            self.skipTest("mcp / fastmcp are not installed here")
        url = f"http://127.0.0.1:{self.port}/sse"

        async def official():
            async with sse_client(url) as (read, write):                      # guardian_layer/.../kafka_producer/main.py
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    state = await session.call_tool("get_city_state", {})
                    zones = json.loads(state.content[0].text)["zones"]             # synchronizer.py: _unwrap_result -> city_state[0]["zones"]
                    devices = [json.loads(block.text) for block in (await session.call_tool("list_devices", {"zone_id": "F"})).content]
                    return sorted(zones), [device["device_id"] for device in devices]

        async def fastmcp_key():
            async with Client(url, timeout=10) as client:                          # guardian_layer/.../kafka_consumer/mcp_client/client.py: result.data
                return (await client.call_tool("get_device_key", {"device_id": "AIR-F.1"})).data, (await client.call_tool("isolate_device", {"device_id": "TRAF-B.2"})).data

        zones, devices = asyncio.run(official())
        self.assertEqual((zones, devices), (["B", "C", "F"], ["AIR-F.1", "AIR-F.1.pm2_5"]))
        key, contained = asyncio.run(fastmcp_key())
        self.assertEqual(str(key).strip(), self.feed.public_key("AIR-F.1"))          # McpToolClient.get_device_key: str(value).strip()
        self.assertEqual(contained["new_status"], "isolated")
        self.feed.contain("TRAF-B.2", "ok")


class ConfTest(Base):
    def test_every_configured_metric_needs_a_range(self) -> None:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read_string(CONF.replace("speed = 0, 150\n", ""))
        with self.assertRaises(guardian_conf.ConfError) as caught:
            guardian_conf.read(parser, self.dir)
        self.assertIn("speed", str(caught.exception))

    def test_problems_are_named(self) -> None:
        self.assertEqual(guardian_conf.problems(self.conf, "real"), [])
        broken = guardian_conf.read(self._parser(CONF.replace("guardian.pem", "missing.pem")), self.dir)
        self.assertTrue(any("guardian_public_key" in item for item in guardian_conf.problems(broken, "real")))
        self.assertEqual(guardian_conf.problems(broken, "mock"), [])                   # nothing is checked when the Guardian link is off

    @staticmethod
    def _parser(text: str) -> configparser.ConfigParser:
        parser = configparser.ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))
        parser.read_string(text)
        return parser


class LayersModeTest(unittest.TestCase):
    """CITY_LAYERS (set by the launcher: --mock or the default) decides whether the partners are the bundled stand-ins."""
    CONF = "[partner:brain]\nrole = brain\nurl = https://127.0.0.1:8741/mcp\nidentity = city-brain\nstandin = yes\n[partner:guardian]\nrole = guardian\nurl = https://127.0.0.1:8742/mcp\nidentity = guardian\nstandin = yes\n"

    def standins(self, mode: str | None) -> dict:
        import os
        import layer_config
        saved = os.environ.pop("CITY_LAYERS", None)
        try:
            if mode is not None:
                os.environ["CITY_LAYERS"] = mode
            parser = configparser.ConfigParser(interpolation=None)
            parser.read_string(self.CONF)
            return {partner.role: partner.standin for partner in layer_config.partners(parser)}
        finally:
            os.environ.pop("CITY_LAYERS", None)
            if saved is not None:
                os.environ["CITY_LAYERS"] = saved

    def test_mock_runs_both_stand_ins(self) -> None:
        self.assertEqual(self.standins("mock"), {"brain": True, "guardian": True})

    def test_real_runs_neither(self) -> None:
        self.assertEqual(self.standins("real"), {"brain": False, "guardian": False})

    def test_without_the_variable_twin_conf_decides(self) -> None:
        self.assertEqual(self.standins(None), {"brain": True, "guardian": True})
        self.assertEqual(self.standins("nonsense"), {"brain": True, "guardian": True})


class BrainViewTest(unittest.TestCase):
    """The Brain's read_all shows only what the Guardian receives (real layers), so no reading waits for a verdict that cannot come."""

    def gateway(self, layers: str):
        import os
        import twin_gateway
        os.environ["CITY_LAYERS"] = layers
        try:
            return twin_gateway.Gateway(helpers.TWIN / "twin.conf")
        finally:
            os.environ.pop("CITY_LAYERS", None)

    @staticmethod
    def response() -> dict:
        data = {"count": 3, "devices": [{"id": "AIR-F.1", "family": "air"}, {"id": "CAN-F.1", "family": "waste"}, {"id": "TRAF-B.2", "family": "traffic"}], "sampled_at": {}}
        return {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps(data)}], "structuredContent": data, "isError": False}}

    def test_real_layers_withhold_what_the_guardian_never_judges(self) -> None:
        gateway = self.gateway("real")
        shown = gateway._brain_view(self.response())["result"]
        self.assertEqual([row["id"] for row in shown["structuredContent"]["devices"]], ["AIR-F.1", "TRAF-B.2"])
        self.assertEqual(shown["structuredContent"]["count"], 2)
        self.assertEqual([row["id"] for row in json.loads(shown["content"][0]["text"])["devices"]], ["AIR-F.1", "TRAF-B.2"])

    def test_the_stand_in_guardian_judges_anything_so_nothing_is_withheld(self) -> None:
        gateway = self.gateway("mock")
        self.assertIsNone(gateway.brain_families())
        self.assertEqual(len(gateway._brain_view(self.response())["result"]["structuredContent"]["devices"]), 3)


if __name__ == "__main__":
    unittest.main()


class GuardianOverMutualTlsTest(Base):
    """The real Guardian, holding its certificate, finds its containment tools on the twin's mutual-TLS endpoint (:8740) and they act on the live feed."""

    def test_guardian_lists_and_calls_containment_over_mutual_tls(self) -> None:
        import os
        import types
        import twin_gateway
        from mcp_https import McpHttpsClient, McpHttpsServer, client_context, server_context
        os.environ["CITY_LAYERS"] = "real"
        try:
            gateway = twin_gateway.Gateway(helpers.TWIN / "twin.conf")
        finally:
            os.environ.pop("CITY_LAYERS", None)
        feed = guardian_feed.Feed(self.conf.feed)
        feed.update(ROWS)
        gateway.guardian_link = types.SimpleNamespace(feed=feed)
        told: list = []
        gateway.emit = lambda *a, **k: told.append(a) or {"time": ""}
        keys = helpers.TWIN / "keys"
        ca = [str(keys / "triplet-ca.cert.pem")]
        gateway._probe = twin_gateway.GatewayServer(gateway.sim, gateway, "")
        server = McpHttpsServer("127.0.0.1", 0, "/mcp", server_context(str(keys / "city-twin.cert.pem"), str(keys / "city-twin.key.pem"), ca, "1.3"),
                                make_handler=lambda identity: twin_gateway.GatewayServer(gateway.sim, gateway, identity), authorize=gateway.authorize,
                                allowed_identities=lambda identity: gateway._allow_list(identity) is not None, filter_result=gateway.filter_result)
        server.start()
        try:
            port = server.port
            client = McpHttpsClient(f"https://127.0.0.1:{port}/mcp", client_context(str(keys / "guardian.cert.pem"), str(keys / "guardian.key.pem"), ca, "1.3"), "guardian-test")
            client.connect()
            names = {tool["name"] for tool in client.list_tools()}
            for name in ("isolate_device", "quarantine_device", "reinstate_device", "release_device", "rollback_reading", "get_device_key", "list_devices", "get_readings"):
                self.assertIn(name, names)
            self.assertEqual(client.call_tool("isolate_device", {"device_id": "AIR-F.1"})["status"], "ok")
            self.assertEqual(feed.device_state("AIR-F.1")["status"], "isolated")
            client.call_tool("quarantine_device", {"device_id": "TRAF-B.2"})
            self.assertEqual(feed.device_state("TRAF-B.2")["status"], "quarantined")
            client.call_tool("release_device", {"device_id": "AIR-F.1"})
            self.assertEqual(feed.device_state("AIR-F.1")["status"], "ok")
            self.assertTrue(any("isolates device AIR-F.1" in str(entry) for entry in told))
            client.close()
        finally:
            server.stop()
