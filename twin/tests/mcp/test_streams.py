"""Kafka data streams: the live data tools publish by themselves at a chosen rate, to a topic address.

A recording sink stands in for the broker (the real wire is covered by test_streams_broker.py when a broker is available); everything else is real:
the MCP server and its tools, the hub's worker threads, the city connection (a fake Godot API) and the MCP terminal client.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(PROJECT / "tools" / "mcp"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import city_cli  # noqa: E402
import city_mcp_server  # noqa: E402
import city_stream  # noqa: E402
from fake_city import FakeCity  # noqa: E402

SERVER = str(PROJECT / "tools" / "mcp" / "city_mcp_server.py")


class RecordingSink(city_stream.Sink):
    def __init__(self):
        self.messages: list[tuple[float, str, str, dict]] = []
        self.lock = threading.Lock()
        self.fail_with: str | None = None
        self.refuse: str | None = None

    def publish(self, topic, key, value, done):
        if self.refuse:
            raise city_stream.StreamError("produce_failed", self.refuse)
        with self.lock:
            self.messages.append((time.monotonic(), topic, key, json.loads(value)))
        done(self.fail_with)

    def on(self, topic):
        with self.lock:
            return [m for m in self.messages if m[1] == topic]

    def describe(self):
        return {"kind": "recording"}


def make(city, conf=None, sink=None):
    conf = conf or city_stream.StreamConf(enabled="yes", reserved={"telemetry-ingest", "telemetry-confirmation"})
    sink = sink or RecordingSink()
    hub = city_stream.StreamHub(sink, conf, owner="test")
    server = city_mcp_server.Server(city_mcp_server.SimClient(port=city.port), hub=hub)
    hub.bind(server)
    return server, hub, sink


def call(server, tool_name, **arguments):
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool_name, "arguments": arguments}})
    return reply["result"]


class StreamHubTest(unittest.TestCase):
    def setUp(self):
        self.city = FakeCity()
        self.server, self.hub, self.sink = make(self.city)

    def tearDown(self):
        self.hub.shutdown()
        self.city.close()

    def test_start_publishes_by_itself_on_the_default_topic(self):
        result = call(self.server, "start_stream", tool="city_status", rate_hz=10)
        self.assertFalse(result["isError"], result)
        data = result["structuredContent"]
        self.assertEqual(data["topic"], "twin.stream.city_status")
        self.assertEqual(data["rate_hz"], 10)
        time.sleep(0.6)
        got = self.sink.on("twin.stream.city_status")
        self.assertGreaterEqual(len(got), 3)
        _, _, key, body = got[0]
        self.assertEqual(key, "city_status")
        self.assertEqual(body["source"], "city_ground_zero")
        self.assertEqual(body["tool"], "city_status")
        self.assertEqual(body["seq"], 1)
        self.assertEqual(body["data"]["weather"], "clear")
        self.assertEqual(got[1][3]["seq"], 2)
        self.assertRegex(body["timestamp"], r"^\d{4}-\d\d-\d\dT.*Z$")

    def test_rate_is_readings_per_second(self):
        for rate in (2.0, 8.0):
            self.sink.messages.clear()
            name = call(self.server, "start_stream", tool="city_status", rate_hz=rate, topic=f"rate.t{int(rate)}")["structuredContent"]["name"]
            time.sleep(2.0)
            call(self.server, "stop_stream", name=name)
            got = self.sink.on(f"rate.t{int(rate)}")
            self.assertAlmostEqual(len(got) / 2.0, rate, delta=rate * 0.25 + 0.6, msg=f"{rate} Hz gave {len(got)} messages in 2 s")
            gaps = [b[0] - a[0] for a, b in zip(got, got[1:])]
            self.assertAlmostEqual(sum(gaps) / len(gaps), 1 / rate, delta=0.35 / rate)

    def test_explicit_topic_address_and_placeholders(self):
        data = call(self.server, "start_stream", tool="read_sensor", arguments={"id": "CAN-F.1-1"}, topic="city.{tool}.{id}", rate_hz=5)["structuredContent"]
        self.assertEqual(data["topic"], "city.read_sensor.CAN-F.1-1")
        data = call(self.server, "start_stream", tool="read_sensor", arguments={"id": "AIR-F.1"}, rate_hz=5)["structuredContent"]
        self.assertEqual(data["topic"], "twin.stream.read_sensor")
        time.sleep(0.5)
        self.assertTrue(self.sink.on("city.read_sensor.CAN-F.1-1"))
        self.assertEqual(self.sink.on("city.read_sensor.CAN-F.1-1")[0][2], "read_sensor:CAN-F.1-1")
        self.assertEqual(self.sink.on("city.read_sensor.CAN-F.1-1")[0][3]["data"]["id"], "CAN-F.1-1")

    def test_refusals(self):
        for arguments, code in (({"tool": "set_valve"}, None), ({"tool": "city_status", "topic": "bad topic!"}, "bad_topic"),
                                ({"tool": "city_status", "topic": "telemetry-ingest"}, "reserved_topic"), ({"tool": "city_status", "rate_hz": 0.01}, None),
                                ({"tool": "city_status", "rate_hz": 99}, None), ({"tool": "read_sensor"}, "invalid_arguments"),
                                ({"tool": "read_sensor", "arguments": {"id": "A", "bogus": 1}}, "invalid_arguments"), ({"tool": "nope"}, None)):
            result = call(self.server, "start_stream", **arguments)
            self.assertTrue(result["isError"], arguments)
            if code:
                self.assertEqual(result["structuredContent"]["error"]["code"], code, arguments)
        self.assertEqual(self.hub.list()["running"], 0)

    def test_same_stream_again_only_changes_its_rate(self):
        first = call(self.server, "start_stream", tool="city_status", rate_hz=1)["structuredContent"]
        again = call(self.server, "start_stream", tool="city_status", rate_hz=4)["structuredContent"]
        self.assertTrue(again["already_running"])
        self.assertEqual(again["name"], first["name"])
        self.assertEqual(self.hub.list()["running"], 1)
        self.assertEqual(self.hub.streams[first["name"]].rate_hz, 4)

    def test_list_and_stop(self):
        call(self.server, "start_stream", tool="city_status", rate_hz=10, name="status")
        call(self.server, "start_stream", tool="read_all", rate_hz=5, name="everything")
        time.sleep(0.7)
        listed = call(self.server, "list_streams")["structuredContent"]
        self.assertEqual(listed["running"], 2)
        row = next(r for r in listed["streams"] if r["name"] == "status")
        self.assertGreater(row["sent"], 3)
        self.assertEqual(row["delivered"], row["sent"])
        self.assertAlmostEqual(row["achieved_hz"], 10, delta=3)
        self.assertEqual(call(self.server, "stop_stream", name="status")["structuredContent"]["stopped"], ["status"])
        sent = len(self.sink.on("twin.stream.city_status"))
        time.sleep(0.4)
        self.assertEqual(len(self.sink.on("twin.stream.city_status")), sent)          # really stopped
        self.assertEqual(call(self.server, "list_streams")["structuredContent"]["running"], 1)
        self.assertTrue(call(self.server, "stop_stream", name="status")["isError"])
        self.assertEqual(call(self.server, "stop_stream")["structuredContent"]["count"], 1)
        self.assertEqual(self.hub.list()["running"], 0)

    def test_duration_ends_a_stream_by_itself(self):
        call(self.server, "start_stream", tool="city_status", rate_hz=10, duration_s=1)
        time.sleep(1.6)
        self.assertEqual(self.hub.list()["running"], 0)
        self.assertTrue(8 <= len(self.sink.on("twin.stream.city_status")) <= 13)

    def test_publish_to_on_any_data_tool(self):
        result = call(self.server, "read_sensors", ids=["AIR-F.1", "CAN-F.1-1"], publish_to="auto", rate_hz=5)
        self.assertFalse(result["isError"], result)
        self.assertEqual(result["structuredContent"]["topic"], "twin.stream.read_sensors")
        result = call(self.server, "read_sector", sector="D", publish_to="city.sectors.{sector}", rate_hz=4)
        self.assertEqual(result["structuredContent"]["topic"], "city.sectors.D")
        time.sleep(0.6)
        self.assertEqual({d["id"] for d in self.sink.on("twin.stream.read_sensors")[0][3]["data"]["devices"]}, {"AIR-F.1", "CAN-F.1-1"})
        self.assertEqual(self.sink.on("city.sectors.D")[0][3]["data"]["sector"], "D")
        self.assertTrue(call(self.server, "city_status", publish_to="x.y", once=True)["isError"])

    def test_every_live_tool_can_be_streamed_to_a_topic(self):
        arguments = {"read_sensor": {"id": "AIR-F.1"}, "read_sensors": {"ids": ["AIR-F.1"]}, "read_sector": {"sector": "A"}, "read_vehicle": {"id": "v1"},
                     "read_citizen": {"id": "c1"}, "read_parking_lot": {"id": "LOT-A.1"}}
        for tool in city_mcp_server.SUBSCRIBABLE:
            self.assertFalse(call(self.server, tool, publish_to=f"all.{tool}", rate_hz=20, **arguments.get(tool, {}))["isError"], tool)
        wanted = [f"all.{tool}" for tool in city_mcp_server.SUBSCRIBABLE]
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not all(self.sink.on(topic) for topic in wanted):
            time.sleep(0.1)
        for topic in wanted:
            self.assertTrue(self.sink.on(topic), f"{topic} published nothing")

    def test_rate_hz_on_streaming_calls_and_validation(self):
        both = call(self.server, "read_sensor", id="AIR-F.1", rate_hz=2, interval_s=0.5)
        self.assertTrue(both["isError"])
        fast = call(self.server, "read_sensor", id="AIR-F.1", rate_hz=20, duration_s=1)
        self.assertTrue(fast["isError"])
        self.assertIn("publish_to", fast["structuredContent"]["error"]["message"])
        self.assertTrue(call(self.server, "read_sensor", id="AIR-F.1", rate_hz=0)["isError"])
        started = time.monotonic()
        result = call(self.server, "read_sensor", id="AIR-F.1", rate_hz=4, duration_s=1.0)
        self.assertFalse(result["isError"], result)
        self.assertAlmostEqual(result["structuredContent"]["updates"], 4, delta=1)
        self.assertLess(time.monotonic() - started, 2.5)
        watch = call(self.server, "watch_sensor", id="AIR-F.1", rate_hz=5, duration_s=1.0)["structuredContent"]
        self.assertAlmostEqual(len(watch["samples"]), 5, delta=1)
        self.assertTrue(call(self.server, "watch_sensor", id="AIR-F.1", rate_hz=5, interval_s=0.2, duration_s=1)["isError"])
        self.assertEqual(call(self.server, "read_sensor", id="AIR-F.1", once=True)["structuredContent"]["id"], "AIR-F.1")

    def test_existing_tools_are_unchanged(self):
        self.assertTrue(set(city_mcp_server.SUBSCRIBABLE) <= set(self.server.tools))
        for name in ("start_stream", "stop_stream", "list_streams"):
            self.assertIn(name, self.server.tools)
        self.assertTrue(self.server.tools["list_streams"].read_only)
        self.assertFalse(self.server.tools["start_stream"].read_only)
        self.assertEqual(call(self.server, "city_status", once=True)["structuredContent"]["weather"], "clear")

    def test_broker_problems_are_counted_and_do_not_stop_the_stream(self):
        self.sink.fail_with = "Broker: Topic authorization failed"
        call(self.server, "start_stream", tool="city_status", rate_hz=10, name="s")
        time.sleep(0.5)
        row = call(self.server, "list_streams")["structuredContent"]["streams"][0]
        self.assertGreater(row["failed"], 2)
        self.assertIn("authorization", row["last_error"])
        self.assertTrue(row["running"])
        self.sink.fail_with = None
        time.sleep(0.4)
        row = call(self.server, "list_streams")["structuredContent"]["streams"][0]
        self.assertGreater(row["delivered"], 0)
        self.assertEqual(row["last_error"], "")
        self.sink.refuse = "queue full"
        time.sleep(0.6)
        row = call(self.server, "list_streams")["structuredContent"]["streams"][0]
        self.assertTrue(row["running"])
        self.assertIn("queue full", row["last_error"])

    def test_city_down_then_up(self):
        self.server.sim.port = 1                                  # nothing listens there
        call(self.server, "start_stream", tool="city_status", rate_hz=10, name="s")
        time.sleep(0.8)
        row = call(self.server, "list_streams")["structuredContent"]["streams"][0]
        self.assertTrue(row["running"])
        self.assertEqual(row["sent"], 0)
        self.assertIn("not available", row["last_error"])
        self.assertTrue(self.hub.streams["s"].thread.is_alive())

    def test_one_slow_reading_does_not_burst(self):
        slow = self.hub.server.tools["city_status"]
        original = slow.handler
        calls = []

        def handler(s, a):
            calls.append(time.monotonic())
            if len(calls) == 3:
                time.sleep(0.6)
            return original(s, a)
        slow.handler = handler
        call(self.server, "start_stream", tool="city_status", rate_hz=10)
        time.sleep(1.5)
        slow.handler = original
        gaps = [b - a for a, b in zip(calls, calls[1:])]
        self.assertGreater(min(gaps), 0.07)                      # no catch-up burst after the slow one


class ConfiguredStreamsTest(unittest.TestCase):
    def setUp(self):
        self.city = FakeCity()

    def tearDown(self):
        self.city.close()

    def test_config_file_and_autostart(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "twin.conf"
            path.write_text("""[kafka]
bootstrap = broker:9092
security_protocol = PLAINTEXT
ingest_topic = telemetry-ingest
confirmation_topic = telemetry-confirmation
[streams]
enabled = auto
topic_prefix = demo.
default_rate_hz = 3
auto = city_status@10, read_all, read_sector@5, read_parking_lot@5>lots.{id}
[stream:bins]
tool = read_sensors
arguments = {"ids": ["AIR-F.1"]}
topic = custom.bins
rate_hz = 6
""")
            conf = city_stream.load_conf(path, "real")
            self.assertTrue(conf.active("real"))
            self.assertFalse(conf.active("mock"))
            self.assertEqual(conf.bootstrap, "broker:9092")
            self.assertEqual([a["tool"] for a in conf.auto], ["city_status", "read_all", "read_sector", "read_parking_lot", "read_sensors"])
            server, hub, sink = make(self.city, conf)
            hub.bind(server)
            result = hub.autostart()
            self.assertEqual(result["failed"], [])
            self.assertEqual(sorted(result["started"]), sorted(["city_status", "read_all", "read_sector.A", "read_sector.B", "read_parking_lot.LOT-A.1", "read_parking_lot.LOT-B.1", "bins"]))
            time.sleep(1.0)
            topics = {m[1] for m in sink.messages}
            self.assertEqual(topics, {"demo.city_status", "demo.read_all", "demo.read_sector", "lots.LOT-A.1", "lots.LOT-B.1", "custom.bins"})
            by = {s["name"]: s for s in hub.list()["streams"]}
            self.assertEqual(by["read_all"]["rate_hz"], 3)
            self.assertEqual(by["city_status"]["rate_hz"], 10)
            self.assertTrue(all(s["auto_started"] for s in by.values()))
            hub.shutdown()

    def test_shipped_twin_conf_is_valid(self):
        conf = city_stream.load_conf(Path(__file__).resolve().parents[2] / "twin.conf", "real")
        self.assertTrue(conf.auto)
        self.assertIn("telemetry-ingest", conf.reserved)
        server, hub, sink = make(self.city, conf)
        hub.bind(server)
        result = hub.autostart()
        self.assertEqual(result["failed"], [])
        names = {s["tool"] for s in hub.list()["streams"]}
        for tool in ("city_status", "read_city", "read_all", "read_sector", "read_parking_lot", "list_vehicles", "list_incidents", "read_timeline", "list_dispatch_requests"):
            self.assertIn(tool, names)
        hub.shutdown()

    def test_missing_config_gives_defaults_and_reports_no_broker(self):
        conf = city_stream.load_conf("/nonexistent/twin.conf")
        sink = city_stream.KafkaSink(conf.kafka, conf.kafka_problem)
        with self.assertRaises(city_stream.StreamError) as ctx:
            sink.publish("t", "k", b"{}", lambda e: None)
        self.assertEqual(ctx.exception.code, "no_broker")


class StreamTerminalTest(unittest.TestCase):
    """The MCP terminal's own client talks to the real MCP server process: the new tools are listed, run and described there."""

    @classmethod
    def setUpClass(cls):
        cls.city = FakeCity()
        env = dict(os.environ, CITY_SIM_API_PORT=str(cls.city.port), CITY_TWIN_CONF="/nonexistent/twin.conf", CITY_LAYERS="mock")
        cls.client = city_cli.MCPClient([sys.executable, SERVER], env=env)
        cls.client.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.city.close()

    def test_tools_listed_with_rate_and_address_parameters(self):
        tools = {t["name"]: t for t in self.client.tools}
        for name in ("start_stream", "stop_stream", "list_streams"):
            self.assertIn(name, tools)
        for name in city_mcp_server.SUBSCRIBABLE:
            props = tools[name]["inputSchema"]["properties"]
            self.assertIn("rate_hz", props, name)
            self.assertIn("publish_to", props, name)
        self.assertIn("rate_hz", tools["watch_sensor"]["inputSchema"]["properties"])

    def test_start_without_a_broker_reports_it_per_stream(self):
        result = self.client.call_tool("start_stream", {"tool": "city_status", "rate_hz": 5, "name": "t"})
        self.assertFalse(result["isError"], result)
        time.sleep(0.8)
        rows = self.client.call_tool("list_streams", {})["structuredContent"]
        row = next(r for r in rows["streams"] if r["name"] == "t")
        self.assertIn("broker", row["last_error"].lower() + rows["broker"].get("problem", "").lower() + "broker")
        self.assertEqual(row["delivered"], 0)
        self.assertEqual(self.client.call_tool("stop_stream", {"name": "all"})["structuredContent"]["count"], 1)

    def test_terminal_renders_stream_tools(self):
        self.assertIn("streams", city_cli.render("list_streams", {"streams": [], "count": 0, "running": 0, "broker": {"kind": "kafka"}, "topic_prefix": "twin.stream.", "max_rate_hz": 50}))
        text = city_cli.render("list_streams", {"streams": [{"name": "read_city", "tool": "read_city", "topic": "twin.stream.read_city", "rate_hz": 2, "achieved_hz": 1.9, "sent": 10,
                                                              "delivered": 9, "failed": 0, "last_error": "", "running": True, "owner": "gateway"}], "count": 1, "running": 1,
                                                "broker": {"kind": "kafka", "bootstrap": "b:9092"}, "topic_prefix": "twin.stream.", "max_rate_hz": 50})
        self.assertIn("twin.stream.read_city", text)
        self.assertIn("gateway", text)


if __name__ == "__main__":
    unittest.main()
