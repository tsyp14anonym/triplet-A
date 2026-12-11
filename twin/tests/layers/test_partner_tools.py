"""The city's actions for partner layers, over the twin's real mutual-TLS endpoint (:8740), against a stand-in city.

Both partner identities (city-brain, guardian) see the same actions, the operator's controls are not offered to them, each action becomes the
right command for the city, get_topology names every facility a layer can act on, an incident is placed on the city's own sector map, and an
emergency call is signed and published to Kafka the moment it is raised.
"""
from __future__ import annotations

import os
import types
import unittest

import helpers  # noqa: F401  (paths)

import guardian_feed
import twin_gateway
from mcp_https import McpError, McpHttpsClient, McpHttpsServer, client_context, server_context

ACTIONS = {"dispatch_units", "recall_unit", "set_valve", "set_sector_service", "favour_signals", "set_signal_phase", "restore_signals", "set_pump_state",
           "broadcast_alert", "isolate_device", "quarantine_device", "reinstate_device", "release_device", "rollback_reading", "post_briefing"}
OPERATOR = {"trigger_incident", "resolve_all_incidents", "set_time_of_day", "set_camera", "pause_simulation", "set_weather", "set_simulation_speed", "follow"}

SECTORS = [{"sector": "A", "name": "A", "centre": {"x": -100.0, "y": 0.0, "z": -100.0}, "neighbours": ["B"]},
           {"sector": "B", "name": "B", "centre": {"x": 100.0, "y": 0.0, "z": -100.0}, "neighbours": ["A"]}]
DEVICES = [
    {"id": "SIG-A", "kind": "actuator", "family": "signal", "sector": "A", "location": {"x": -100, "z": -100}, "commands": ["favour", "red", "flashing", "restore"]},
    {"id": "PMP-B", "kind": "actuator", "family": "drainage", "sector": "B", "location": {"x": 100, "z": -100}, "commands": ["pump_on", "pump_off"]},
    {"id": "SEC-A", "kind": "actuator", "family": "sector_service", "sector": "C", "location": {"x": 0, "z": 0}, "commands": ["cut_power"]},
    {"id": "VLV-A.1-1", "kind": "actuator", "family": "water_valve", "sector": "A", "location": {"x": -90, "z": -90}, "commands": ["open", "close"]},
    {"id": "FLOOD-B.2", "kind": "sensor", "family": "flood", "sector": "B", "location": {"x": 90, "z": -90}},
]
UNITS = [{"unit": "AMB-1", "kind": "ambulance", "depot": "HOSPITAL-A", "base": {"x": -95.0, "z": -95.0}, "available": True},
         {"unit": "POL-1", "kind": "police", "depot": "POLICE-HQ", "location": {"x": 95.0, "z": -95.0}, "available": True}]


class FakeCity:
    """The device API as the twin's Godot side answers it, recording what it was asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict]] = []

    def request(self, method: str, params: dict | None = None, timeout: float | None = None):
        params = params or {}
        self.asked.append((method, params))
        if method == "list_sectors":
            return {"sectors": SECTORS, "count": 2}
        if method == "list_devices":
            page = DEVICES[int(params.get("offset", 0)): int(params.get("offset", 0)) + int(params.get("limit", 50))]
            return {"total": len(DEVICES), "devices": page, "count": len(page)}
        if method == "list_emergency_units":
            return {"units": UNITS, "count": len(UNITS)}
        if method == "list_alerts":
            return {"alerts": [], "count": 0}
        if method == "command":
            if params["id"] == "INCIDENTS":
                return {"id": "INCIDENTS", "applied": "recall sent", "request": "req-7"}
            return {"id": params["id"], "applied": f"{params['id']} {params['command']}"}
        if method == "command_result":
            return {"done": True, "result": "AMB-1 recalled from INC-0003"}
        return {}


class PartnerToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["CITY_LAYERS"] = "real"
        try:
            cls.gateway = twin_gateway.Gateway(helpers.TWIN / "twin.conf")
        finally:
            os.environ.pop("CITY_LAYERS", None)
        cls.city = FakeCity()
        cls.gateway.sim = cls.city
        cls.told: list = []
        cls.gateway.emit = lambda *a, **k: cls.told.append(a) or {"time": ""}
        keys = helpers.TWIN / "keys"
        cls.ca = [str(keys / "triplet-ca.cert.pem")]
        cls.keys = keys
        cls.gateway._probe = twin_gateway.GatewayServer(cls.city, cls.gateway, "")
        cls.server = McpHttpsServer("127.0.0.1", 0, "/mcp", server_context(str(keys / "city-twin.cert.pem"), str(keys / "city-twin.key.pem"), cls.ca, "1.3"),
                                    make_handler=lambda identity: twin_gateway.GatewayServer(cls.city, cls.gateway, identity), authorize=cls.gateway.authorize,
                                    allowed_identities=lambda identity: cls.gateway._allow_list(identity) is not None, filter_result=cls.gateway.filter_result)
        cls.server.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.stop()

    def client(self, name: str) -> McpHttpsClient:
        client = McpHttpsClient(f"https://127.0.0.1:{self.server.port}/mcp", client_context(str(self.keys / f"{name}.cert.pem"), str(self.keys / f"{name}.key.pem"), self.ca, "1.3"), "partner-test")
        client.connect()
        self.addCleanup(client.close)
        return client

    def test_both_partners_see_the_same_actions_and_not_the_operators(self) -> None:
        offered = {name: {tool["name"] for tool in self.client(name).list_tools()} for name in ("city-brain", "guardian")}
        self.assertEqual(offered["city-brain"], offered["guardian"])
        self.assertLessEqual(ACTIONS, offered["city-brain"])
        self.assertFalse(OPERATOR & offered["city-brain"])
        self.assertIn("get_topology", offered["guardian"])

    def test_each_action_becomes_the_citys_command(self) -> None:
        brain, guardian = self.client("city-brain"), self.client("guardian")
        self.city.asked.clear()
        brain.call_tool("favour_signals", {"sector": "A", "seconds": 90})
        brain.call_tool("set_signal_phase", {"intersection_id": "SIG-B", "phase": "red", "duration_s": 30})
        guardian.call_tool("set_signal_phase", {"intersection_id": "A", "phase": "flashing", "duration_s": 20})
        brain.call_tool("restore_signals", {"sector": "A"})
        guardian.call_tool("set_pump_state", {"pump_id": "PMP-B", "state": "on"})
        brain.call_tool("set_pump_state", {"pump_id": "b", "state": "off"})
        alert = brain.call_tool("broadcast_alert", {"message": "Flooding on the lake road: avoid it.", "channel": "sms", "zone_id": "b"})
        recall = guardian.call_tool("recall_unit", {"unit_id": "AMB-1", "incident_id": "INC-0003"})
        commands = [(p["id"], p["command"], p.get("value")) for m, p in self.city.asked if m == "command"]
        self.assertEqual(commands, [("SIG-A", "favour", 90), ("SIG-B", "red", 30), ("SIG-A", "flashing", 20), ("SIG-A", "restore", None),
                                    ("PMP-B", "pump_on", None), ("PMP-B", "pump_off", None),
                                    ("ALERT", "broadcast", {"message": "Flooding on the lake road: avoid it.", "channel": "sms", "sector": "B"}),
                                    ("INCIDENTS", "recall", {"unit": "AMB-1", "incident": "INC-0003"})])
        self.assertEqual(recall["status"], "recalled")
        self.assertIn("applied", alert)
        with self.assertRaises(McpError):
            brain.call_tool("set_signal_phase", {"intersection_id": "SIG-A", "phase": "blue", "duration_s": 30})

    def test_operator_controls_are_refused_to_a_partner(self) -> None:
        with self.assertRaises(McpError):
            self.client("guardian").call_tool("trigger_incident", {"kind": "rear_end"})

    def test_topology_names_every_facility_a_layer_can_act_on(self) -> None:
        topology = self.client("guardian").call_tool("get_topology", {})
        self.assertEqual([zone["id"] for zone in topology["zones"]], ["A", "B"])
        self.assertEqual(topology["adjacency"], [["A", "B"]])
        kinds = {row["id"]: (row["type"], row["zone_id"], row["actuator_id"]) for row in topology["facilities"]}
        self.assertEqual(kinds["SIG-A"], ("signal_controller", "A", "SIG-A"))
        self.assertEqual(kinds["PMP-B"], ("drainage_pump", "B", "PMP-B"))
        self.assertEqual(kinds["SEC-A"], ("grid_breaker", "A", "SEC-A"))       # a breaker serves the sector it is named after
        self.assertEqual(kinds["VLV-A.1-1"], ("valve", "A", "VLV-A.1-1"))
        # A depot is in the sector it stands in on the city's own sector map (sumo/city_sectors.json).
        import layer_config
        police = next(unit for unit in UNITS if unit["depot"] == "POLICE-HQ")
        self.assertEqual(kinds["HOSPITAL-A"][:2], ("hospital", layer_config.sector_of(-95.0, -95.0)))
        self.assertEqual(kinds["POLICE-HQ"][:2], ("police_station", layer_config.sector_of(float(police["location"]["x"]), float(police["location"]["z"]))))
        self.assertEqual(topology["sensors"], [{"id": "FLOOD-B.2", "type": "flood", "zone_id": "B"}])

    def test_an_incident_is_placed_on_the_citys_own_sectors(self) -> None:
        facts = twin_gateway.incident_facts({"id": "INC-0001", "kind": "rear_end", "block": "K.3", "sector": "K", "location": {"x": 900.0, "z": 900.0}})
        self.assertEqual((facts["block"], facts["sector"]), ("K.3", "K"))

    def test_a_call_is_signed_and_published_as_it_is_raised(self) -> None:
        import tempfile
        from pathlib import Path
        conf = types.SimpleNamespace(key_seed=Path(tempfile.mkdtemp()) / "seed.bin", origin_lat=36.8, origin_lon=10.18)
        feed = guardian_feed.Feed(conf)
        sent: list[dict] = []
        kafka = types.SimpleNamespace(conf=types.SimpleNamespace(ingest_topic="telemetry-ingest"), send_call=lambda body: sent.append(body) or True)
        self.gateway.guardian_link = types.SimpleNamespace(feed=feed, kafka=kafka)
        try:
            self.gateway._calls_to_kafka([{"id": "INC-0001-R1", "ask": 1, "location": {"x": 10.0, "z": -5.0}}, {"id": "INC-0001-R2", "ask": 2}])
            self.assertEqual([body["device_id"] for body in sent], ["call-INC-0001-R1"])     # an ask repeated is not a new call
            body = sent[0]
            self.assertEqual((body["device_type"], body["reading_id"], body["seq"]), ("emergency_call", "r-call-INC-0001-R1-1", 1))
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            import base64
            import json
            key = feed.public_key("call-INC-0001-R1")
            self.assertIsNotNone(key)
            Ed25519PublicKey.from_public_bytes(base64.b64decode(key)).verify(base64.b64decode(body["sig"]),
                                                                              json.dumps({k: v for k, v in body.items() if k != "sig"}, sort_keys=True, separators=(",", ":")).encode())
            self.assertIsNone(feed.public_key("call-INC-0009-R1"))
        finally:
            self.gateway.guardian_link = None


if __name__ == "__main__":
    unittest.main()
