"""The City Ground Zero Twin's own tools (twin/INTERFACE.md) as the Brain's TwinPort."""
import asyncio
import inspect
import time

import pytest
import yaml

from brain.adapters import CityTwinAdapter
from brain.config import TwinConfig
from brain.contracts import ActuatorCall
from brain.perception import ContractError, Perception
from brain.ports import TwinError
from tests.conftest import ROOT

SECTORS = {"sectors": [{"sector": "A", "name": "A", "centre": {"x": 0, "z": 0}, "neighbours": ["B"]},
                       {"sector": "B", "name": "B", "centre": {"x": 100, "z": 0}, "neighbours": ["A"]}]}
# Fleet rows as twin/src/scripts/incident_engine.py `Unit.public()` writes them: a free unit has incident "" and a patrol car has no base.
UNITS = {"units": [{"unit": "POL-1", "kind": "police", "depot": "D1", "available": True, "incident": "", "status": "garaged", "base": {"x": 5, "z": 0}},
                   {"unit": "POL-2", "kind": "police", "depot": "D2", "available": True, "incident": "", "status": "garaged", "base": {"x": 95, "z": 0}},
                   {"unit": "POL-3", "kind": "police", "depot": "D2", "available": False, "incident": "INC-0009", "status": "en_route", "base": None, "location": {"x": 1, "z": 0}},
                   {"unit": "POL-4", "kind": "police", "depot": "D3", "available": True, "incident": "", "status": "patrol", "vehicle": "veh_9", "base": None, "location": {"x": 88, "z": 0}}]}
REQUEST = {"count": 3, "requests": [{"incident": "INC-0001", "id": "INC-0001-R1", "ask": 1, "kind": "police", "aid_allowed": False, "location": {"x": 90, "z": 0}},
                                    {"incident": "INC-0001", "id": "INC-0001-R2", "ask": 1, "kind": "police", "aid_allowed": False, "location": {"x": 90, "z": 0}},
                                    {"incident": "INC-0001", "id": "INC-0001-R3", "ask": 1, "kind": "tow", "aid_allowed": False, "location": {"x": 90, "z": 0}}]}


def device(value, id="AIR-B.1", kind="sensor"):
    return {"id": id, "kind": kind, "family": "air", "sector": "B", "readings": {"pm2_5": {"value": value, "unit": "ug/m3"}}}


class FakeCity(CityTwinAdapter):
    def __init__(self, frames=(), state=None):
        super().__init__(None, poll_interval_ms=1, state=state)
        self.frames, self.calls, self.refuse = list(frames), [], set()

    async def call_tool(self, name, arguments=None):
        self.calls.append((name, arguments))
        if name == "read_all":
            return {"devices": self.frames.pop(0) if self.frames else []}
        if name in self.refuse:
            raise TwinError(f"twin tool {name!r} failed: tool not allowed for this identity")
        if name == "dispatch_units":  # as twin/src/scripts/incident_types.py receive_decisions answers
            return {"incident": arguments["incident"], "applied": "; ".join(f"{d['request']}: {d.get('unit') or d['action']}" for d in arguments["decisions"])}
        return {"list_sectors": SECTORS, "list_emergency_units": UNITS, "list_dispatch_requests": REQUEST}.get(name, {"applied": "ok"})


def call(**params):
    return ActuatorCall(actuator_id="police-dispatch-B", action="dispatch_unit", params={"unit_type": "police", "zone_id": "B", "incident_id": "inc-1", **params},
                        justification="closest", trust_ref=None)


async def test_readings_are_the_brains_envelopes_and_only_changes_are_sent():
    twin = FakeCity([[device(7.5), device(1, "SWT-B.1", "actuator")], [device(7.5)], [device(9.0)]])

    async def take(n):
        out = []
        async for reading in twin.stream_readings():
            out.append(reading)
            if len(out) == n:
                return out

    first, second = await take(2)
    assert (first["sensor_id"], first["type"], first["zone_id"], first["value"]) == ("AIR-B.1", "air", "B", {"pm2_5": 7.5})
    assert second["sequence_no"] == first["sequence_no"] + 1 and second["value"] == {"pm2_5": 9.0}  # one apart: no gap for the Guardian to read as loss
    Perception(["2026-09-17"], None, False).ingest(second)  # passes the Brain's own contract check


def test_a_restarted_adapter_numbers_past_what_the_last_one_sent():
    # The Brain keeps the last sequence it saw per sensor across a restart; the twin sends none, so the adapter's must keep rising.
    before = FakeCity().stamp("AIR-B.1", "air", "B", {"pm2_5": 1.0})["sequence_no"]
    perception = Perception(["2026-09-17"], None, False)
    perception.ingest({**FakeCity().stamp("AIR-B.1", "air", "B", {"pm2_5": 1.0}), "sequence_no": before})
    time.sleep(0.002)  # a restart takes longer than a millisecond
    assert perception.ingest(FakeCity().stamp("AIR-B.1", "air", "B", {"pm2_5": 2.0})).reading.sequence_no > before


async def test_topology_has_zones_adjacency_and_facilities_from_depots():
    topology = await FakeCity([[device(7.5)]]).get_topology()
    assert [z["id"] for z in topology["zones"]] == ["A", "B"] and topology["adjacency"] == [["A", "B"]]
    assert {(f["id"], f["zone_id"], f["type"], f["units"]) for f in topology["facilities"]} == {("D1", "A", "police_station", 1), ("D2", "B", "police_station", 2), ("D3", "B", "police_station", 1)}


async def test_dispatch_unit_answers_the_nearest_call_with_the_nearest_free_unit():
    twin = FakeCity()
    result = await twin.call_actuator(call())
    assert (result.status, result.unit_id) == ("dispatched", "POL-4")  # the patrol car on the road at 88 m beats the depot unit at 95 m; the busy one is never chosen
    # both police calls of the incident are answered, each by a different unit; the tow call is not the Brain's to answer
    assert twin.calls[-1] == ("dispatch_units", {"incident": "INC-0001", "decisions": [
        {"request": "INC-0001-R1", "ask": 1, "action": "unit", "unit": "POL-4", "reason": "closest"},
        {"request": "INC-0001-R2", "ask": 1, "action": "unit", "unit": "POL-2", "reason": "closest"}]})
    assert result.units == ["POL-4", "POL-2"]


async def test_a_dispatch_answers_only_calls_in_the_brain_incidents_own_zone():
    twin = FakeCity()
    await twin.report_incident({"id": "INC-0001", "category": "collision", "block": "B.2"}, [])
    with pytest.raises(TwinError, match="no open police call in A"):
        await twin.call_actuator(call(zone_id="A"))  # INC-0001's calls are in B: not the Brain's sector-A incident to answer
    assert not any(name == "dispatch_units" for name, _ in twin.calls)


async def test_only_units_the_twin_confirms_count_and_an_unanswered_dispatch_can_be_tried_again():
    class Refusing(FakeCity):
        def __init__(self, applied):
            super().__init__()
            self.applied = applied

        async def call_tool(self, name, arguments=None):
            reply = await super().call_tool(name, arguments)
            return {"applied": self.applied} if name == "dispatch_units" else reply

    late = Refusing("INC-0001-R1: not waiting for this answer; INC-0001-R2: POL-2")
    result = await late.call_actuator(call())
    assert (result.status, result.unit_id, result.units, result.partial) == ("dispatched", "POL-2", ["POL-2"], True)  # POL-4 never left; R1 may be asked again
    assert late._sent == {"INC-0001": {"inc-1": "B"}}
    with pytest.raises(TwinError, match="the twin took no unit"):  # the gate gives the key back, so the twin's next ask is answered
        await Refusing("INC-0001-R1: not waiting for this answer; INC-0001-R2: already answered").call_actuator(call())


def act(action, **params):
    return ActuatorCall(actuator_id="x", action=action, params=params, justification="j", trust_ref=None)


async def test_valve_and_grid_calls_become_the_twins_tools():
    twin = FakeCity()
    assert (await twin.call_actuator(act("set_valve_state", valve_id="VLV-B.1", state="closed"))).status == "set"
    assert twin.calls[-1] == ("set_valve", {"id": "VLV-B.1", "state": "close"})
    assert (await twin.call_actuator(act("set_grid_connection", zone_id="B", state="disconnected"))).status == "set"
    assert twin.calls[-1] == ("set_sector_service", {"id": "SEC-B", "service": "power", "state": "cut"})


async def test_a_setter_the_twin_refuses_comes_back_rejected_with_its_reason():
    twin = FakeCity()
    twin.refuse = {"set_valve"}
    result = await twin.call_actuator(act("set_valve_state", valve_id="VLV-B.1", state="open"))
    assert result.status == "rejected" and "not allowed" in result.reason


async def test_actions_the_twin_has_no_tool_for_and_bad_params_are_rejected_not_guessed():
    assert (await FakeCity().call_actuator(act("set_signal_phase", intersection_id="i", phase="red", duration_s=5))).status == "rejected"
    assert (await FakeCity().call_actuator(act("set_valve_state"))).status == "rejected"


def test_the_city_partners_file_turns_the_twins_families_into_the_contracts_types():
    config = TwinConfig.model_validate(yaml.safe_load((ROOT / "config/partners.city.yaml").read_text())["twin"])
    perception = Perception(["2026-09-17"], None, False, config.profiles, config.type_aliases)

    def seen(family, **metrics):
        twin = FakeCity()
        reading = twin.stamp(f"{family}-1", family, "B", metrics)
        return perception.ingest(reading).reading

    air = seen("air", air_quality_index=82.0, pm2_5=20.0, pm10=31.0)
    assert (air.type, air.value["aqi"], air.value["pm25_ugm3"], air.value["pm10_ugm3"]) == ("air_quality", 82.0, 20.0, 31.0)
    # Families no pack reads (seismic, noise, waste ...) never leave the adapter: 60 % of the twin's readings, and the Brain's time.
    # A routine reading that waited past its family's limit is refused; a pushed call never is (S1.3).
    limited = Perception(["2026-09-17"], None, False, config.profiles, config.type_aliases, max_age_by_type=config.max_age_by_type)
    old = "2020-01-01T00:00:00+00:00"
    with pytest.raises(ContractError) as error:
        limited.ingest({**FakeCity().stamp("air-1", "air", "B", {"air_quality_index": 82.0}), "timestamp": old})
    assert error.value.code == "reading_stale"
    call = FakeCity().stamp("call-1", "emergency_call", "B", {"call_id": "1", "category": "fire"})
    assert limited.ingest({**call, "timestamp": old}).reading.type == "emergency_call"
    assert set(config.max_age_by_type) == {"air_quality", "traffic_camera", "water_level"}
    city = FakeCity()
    city._city = config.city
    assert city.envelope(device(1.0)) is not None
    assert city.envelope({**device(1.0, "SEIS-B.1"), "family": "seismic"}) is None
    traffic = seen("traffic", vehicle_count=12.0, speed=14.0, occupancy=55.0)
    assert (traffic.type, traffic.value["congestion_score"], traffic.value["avg_speed_kmh"], traffic.value["vehicle_count"]) == ("traffic_camera", 0.55, 14.0, 12)
    flood = seen("flood", surface_water_depth=350.0, rise_rate=2.0)
    assert (flood.type, round(flood.value["level_m"], 3)) == ("water_level", 0.35)


async def test_the_twins_close_ends_the_brains_incident_through_unit_status():
    twin = FakeCity()
    await twin.call_actuator(call())
    answer = await twin.close_incident("INC-0001", "resolved", 61.0, ["POL-4"])
    reading = twin._inbox.get_nowait()
    assert answer["closed"] and (reading["type"], reading["zone_id"], reading["value"]) == ("unit_status", "B", {"unit_id": "POL-4", "incident_id": "inc-1", "state": "returning"})
    assert Perception(["2026-09-17"], None, False).ingest(reading).reading.value["state"] == "returning"  # the Brain's own UnitStatus accepts it
    assert (await twin.close_incident("INC-0001", "resolved", 61.0, ["POL-4"]))["note"].startswith("0 ") and twin._inbox.empty()  # a second close says nothing again
    await twin.close_incident("INC-0777", "resolved", 1.0, ["AMB-1"])  # an incident the Brain never dispatched to: nothing to release
    assert twin._inbox.empty()


async def test_a_reports_calls_are_separate_witnesses_categorised_by_what_the_incident_is():
    twin = FakeCity()
    crash = {"id": "INC-0002", "category": "collision", "block": "K.3"}
    requests = [{"id": "INC-0002-R1", "kind": "police", "role": "traffic_control"}, {"id": "INC-0002-R2", "kind": "ambulance", "role": "medical"},
                {"id": "INC-0002-R3", "kind": "tow", "role": "recovery"}]
    assert (await twin.report_incident(crash, requests))["note"] == "3 of 3 call(s) passed to the Brain"
    calls = [twin._inbox.get_nowait() for _ in range(3)]
    assert [(c["sensor_id"], c["zone_id"], c["value"]["category"], c["value"]["unit_type"]) for c in calls] == [
        ("call-INC-0002-R1", "K", "medical", "police"), ("call-INC-0002-R2", "K", "medical", "ambulance"),
        ("call-INC-0002-R3", "K", "medical", "tow")]  # what the incident is, and who the caller wants
    assert {c["value"]["case_id"] for c in calls} == {"INC-0002"}  # the twin's case: two crashes on one block stay two incidents
    perception = Perception(["2026-09-17"], None, False)
    assert {perception.ingest(c).reading.sensor_id for c in calls} == {"call-INC-0002-R1", "call-INC-0002-R2", "call-INC-0002-R3"}  # three witnesses, not one
    await twin.report_incident({"id": "INC-0005", "category": "collision", "block": "K.3"}, [{"id": "INC-0005-R1", "kind": "utility"}])
    assert twin._inbox.empty()  # a unit the Brain has none of stays with the twin's dispatcher
    await twin.report_incident({"id": "INC-0003", "category": "fire", "block": "B.1"}, [{"id": "INC-0003-R1", "kind": "fire"}])
    assert twin._inbox.get_nowait()["value"]["category"] == "fire"
    await twin.report_incident({"id": "INC-0006", "category": "service", "block": "C.2"}, [{"id": "INC-0006-R1", "kind": "garbage"}])  # a garbage round
    assert twin._inbox.empty()


async def test_a_breakdown_a_lost_load_a_water_main_and_a_dark_signal_pass_on_their_police_and_tow_calls():
    # Handled like an accident: the Brain answers the police and tow calls (POL-006, REC-001) and sends nothing nobody asked for.
    # The utility crew a water main or a dark signal asks for is not the Brain's to send: that call stays with the twin's dispatcher.
    twin = FakeCity()
    cases = [("INC-0010", "road", ["police", "tow"]), ("INC-0011", "road", ["police", "tow"]),  # a breakdown, a lost load
             ("INC-0012", "utility", ["utility", "police"]), ("INC-0013", "infrastructure", ["police", "utility"])]  # a water main, a signal failure
    for case, category, kinds in cases:
        await twin.report_incident({"id": case, "category": category, "block": "C.2"}, [{"id": f"{case}-R{n}", "kind": k} for n, k in enumerate(kinds, 1)])

    passed = []
    while not twin._inbox.empty():
        value = twin._inbox.get_nowait()["value"]
        passed.append((value["case_id"], value["category"], value["unit_type"]))
    assert passed == [("INC-0010", "medical", "police"), ("INC-0010", "medical", "tow"), ("INC-0011", "medical", "police"), ("INC-0011", "medical", "tow"),
                      ("INC-0012", "medical", "police"), ("INC-0013", "medical", "police")]


async def test_a_call_reaches_the_brain_while_a_slow_read_all_is_still_out():
    """With the control-room window open the twin takes seconds per read_all; a call must not wait behind it."""
    class Slow(FakeCity):
        async def call_tool(self, name, arguments=None):
            if name == "read_all":
                await asyncio.sleep(1.0)
            return await super().call_tool(name, arguments)

    twin = Slow([[device(7.5)]])
    loop = asyncio.get_running_loop()
    # The MCP server runs a coroutine tool on the loop; a plain function would run on a worker thread, where Queue.put_nowait does not wake the loop.
    assert inspect.iscoroutinefunction(CityTwinAdapter.report_incident) and inspect.iscoroutinefunction(CityTwinAdapter.close_incident)
    loop.call_later(0.1, lambda: asyncio.ensure_future(twin.report_incident({"id": "INC-0009", "category": "collision", "block": "B.2"}, [{"id": "INC-0009-R1", "kind": "ambulance"}])))
    started = loop.time()
    stream = twin.stream_readings()
    reading = await anext(stream)
    assert reading["type"] == "emergency_call" and loop.time() - started < 0.5  # not after the 1 s poll
    await stream.aclose()  # closed mid-poll: nothing left running


async def test_a_dispatch_on_a_slow_twin_costs_two_round_trips_not_three():
    """Under load each twin call takes seconds (22:03:07 on 2 Dec: 8 s from request to dispatch_units), all out of the twin's 10 s wait."""
    class Slow(FakeCity):
        async def call_tool(self, name, arguments=None):
            await asyncio.sleep(0.5)
            return await super().call_tool(name, arguments)

    twin = Slow()
    await twin._sectors()  # the layout is known before the first call, as in a run
    loop = asyncio.get_running_loop()
    started = loop.time()
    result = await twin.call_actuator(call())
    assert result.status == "dispatched" and loop.time() - started < 1.25  # the two lists at once, then dispatch_units


async def test_a_twin_that_never_answers_is_an_error_not_a_brain_that_waits_forever():
    class Silent:
        async def call_tool(self, name, arguments):
            await asyncio.Event().wait()  # a request whose answer was lost: nothing ever arrives

    twin = CityTwinAdapter(None)
    twin._client, twin.call_timeout_s = Silent(), 0.05
    with pytest.raises(TwinError, match="gave no answer"):
        await twin.call_tool("read_all")


def test_the_city_twin_says_it_keeps_the_fleet_and_a_plain_twin_does_not():
    from brain.adapters import McpTwinAdapter
    from brain.ports import twin_keeps_fleet

    assert twin_keeps_fleet(CityTwinAdapter(None)) and not twin_keeps_fleet(McpTwinAdapter(None))
    assert not twin_keeps_fleet(object())  # a Twin that does not say keeps the Brain's books authoritative


async def test_closing_a_case_also_passes_on_the_case_itself():
    twin = FakeCity()
    await twin.report_incident({"id": "INC-0004", "category": "fire", "block": "B.1"}, [{"id": "INC-0004-R1", "kind": "fire"}])
    twin._inbox.get_nowait()

    await twin.close_incident("INC-0004", "resolved")

    reading = twin._inbox.get_nowait()
    assert (reading["sensor_id"], reading["type"], reading["zone_id"], reading["value"]) == ("case-INC-0004", "case_status", "B", {"case_id": "INC-0004", "state": "closed"})
    assert Perception(["2026-09-17"], None, False).ingest(reading).value.case_id == "INC-0004"


async def test_a_restarted_adapter_resumed_from_the_saved_position_still_releases_units_and_closes_the_case():
    import json
    before = FakeCity()
    await before.report_incident({"id": "INC-0001", "category": "crime", "block": "B.1"}, [])
    await before.call_actuator(call())
    saved = json.loads(json.dumps(before.position()))  # the snapshot keeps it as JSON

    after = FakeCity()
    assert await after.resume(saved)
    await after.close_incident("INC-0001", "resolved", 61.0, ["POL-4"])

    released, case = after._inbox.get_nowait(), after._inbox.get_nowait()
    assert (released["type"], released["value"]["incident_id"], released["zone_id"]) == ("unit_status", "inc-1", "B")
    assert (case["type"], case["value"]) == ("case_status", {"case_id": "INC-0001", "state": "closed"})


async def test_a_call_pushed_while_a_polls_readings_are_handled_goes_before_the_rest_of_them():
    twin = FakeCity([[device(1.0, id="AIR-B.1"), device(2.0, id="AIR-B.2"), device(3.0, id="AIR-B.3")]])
    stream = twin.stream_readings()
    assert (await anext(stream))["sensor_id"] == "AIR-B.1"
    await twin.report_incident({"id": "INC-0009", "category": "collision", "block": "B.2"}, [{"id": "INC-0009-R1", "kind": "ambulance"}])  # while AIR-B.1 is handled

    assert [(await anext(stream))["sensor_id"] for _ in range(3)] == ["call-INC-0009-R1", "AIR-B.2", "AIR-B.3"]
    assert twin.inbox_depth() == 0
    await stream.aclose()


def listening(twin):
    said = []
    twin.emit = lambda type, subject=None, data=None, *_: said.append((type, data))
    return said


async def test_a_broken_device_is_refused_out_loud_and_the_rest_are_still_read():
    twin = FakeCity([[{"kind": "sensor", "sector": "B", "readings": {"x": {"value": 1}}}, "junk", {**device(1), "readings": "junk"}, device(7.5)]])
    said = listening(twin)

    stream = twin.stream_readings()
    reading = await anext(stream)
    await stream.aclose()

    assert reading["value"] == {"pm2_5": 7.5}
    assert [(t, d["code"]) for t, d in said] == [("brain.reading.rejected", "bad_device")]  # said once, not once a poll


async def test_a_report_the_brain_cannot_read_is_not_acknowledged_as_taken():
    twin = FakeCity()
    said = listening(twin)

    junk = await twin.report_incident({}, [{"kind": "police"}])
    half = await twin.report_incident({"id": "INC-9", "category": "collision", "block": "B.1"}, [{"id": "INC-9-R1", "kind": "police"}, {"id": "INC-9-R2", "kind": "tank"}])
    service = await twin.report_incident({"id": "INC-10", "category": "service", "block": "B.1"}, [])

    assert not junk["accepted"] and half["accepted"] and half["note"] == "1 of 2 call(s) passed to the Brain" and service["accepted"]
    assert [(t, d["code"]) for t, d in said] == [("brain.reading.rejected", "bad_call"), ("brain.reading.rejected", "bad_call")]


async def test_an_incident_in_a_block_outside_the_listed_sectors_is_placed_by_where_it_is():
    twin = FakeCity()
    await twin.get_topology()  # sectors A at x=0 and B at x=100, as the Brain reads them at start

    await twin.report_incident({"id": "INC-4", "category": "collision", "block": "N.2", "point": {"x": 90, "z": 5}}, [{"id": "INC-4-R1", "kind": "police"}])

    assert twin._inbox.get_nowait()["zone_id"] == "B"


def test_a_wobble_inside_the_deadband_is_not_a_new_reading_but_a_slow_drift_still_gets_through():
    twin = FakeCity()
    twin._city = twin._city.model_copy(update={"deadband": 0.5})

    sent = [(twin.envelope(device(v)) or {}).get("value", {}).get("pm2_5") for v in (10.0, 10.2, 9.8, 10.3, 10.6, 10.7)]

    assert sent == [10.0, None, None, None, 10.6, None]  # measured against what was last passed on, so a drift adds up


async def test_an_alert_becomes_a_note_on_the_twins_timeline():
    twin = FakeCity()

    result = await twin.call_actuator(act("broadcast_alert", message="Air is poor near Harbor.", channel="app", zone_id="B"))

    assert result.status == "set"
    assert twin.calls[-1] == ("post_briefing", {"to": "", "summary": "Air is poor near Harbor.", "payload": {"zone_id": "B", "channel": "app"}})


async def test_a_long_alert_is_cut_to_the_twins_200_characters():
    twin = FakeCity()

    await twin.call_actuator(act("broadcast_alert", message="x" * 280, channel="app", zone_id="B"))

    assert twin.calls[-1][1]["summary"] == "x" * 200


async def test_alerts_are_offered_exactly_when_the_twin_offers_post_briefing():
    from types import SimpleNamespace

    async def offered(*names):
        twin = FakeCity()
        tools = [SimpleNamespace(name=n) for n in names]
        twin._client = SimpleNamespace(list_tools=lambda: _tools(tools))
        return await twin.list_capabilities()

    async def _tools(tools):
        return SimpleNamespace(tools=tools)

    assert "broadcast_alert" in await offered("post_briefing", "set_valve")
    assert "broadcast_alert" not in await offered("set_valve")



class SignalCity(FakeCity):
    def __init__(self, tools=("favour_signals",)):
        super().__init__()
        self.tools = set(tools)

    async def _offered(self):
        return self.tools


async def test_a_twin_that_can_favour_a_queue_has_one_signal_per_sector_and_a_green_goes_to_it():
    twin = SignalCity()
    signals = [f for f in (await twin.get_topology())["facilities"] if f["type"] == "signal_controller"]
    assert [(f["id"], f["zone_id"], f["actuator_id"]) for f in signals] == [("SIG-A", "A", "SIG-A"), ("SIG-B", "B", "SIG-B")]

    def hold(phase):
        return ActuatorCall(actuator_id="SIG-B", action="set_signal_phase", params={"intersection_id": "SIG-B", "phase": phase, "duration_s": 900}, justification="jam", trust_ref=None)

    assert (await twin.call_actuator(hold("green"))).status == "set"
    assert twin.calls[-1] == ("favour_signals", {"sector": "B", "seconds": 600})
    assert (await twin.call_actuator(hold("red"))).status == "rejected"  # it can favour a queue, nothing else


async def test_a_twin_without_that_tool_offers_no_signal():
    assert not [f for f in (await SignalCity(tools=()).get_topology())["facilities"] if f["type"] == "signal_controller"]


def test_the_actuation_lane_is_on_for_the_city_twin_unless_it_is_set():
    from brain.config import PartnersConfig

    assert PartnersConfig.model_validate({"twin": {"adapter": "city"}}).brain.actuation_lane
    assert not PartnersConfig.model_validate({"twin": {"adapter": "city"}, "brain": {"actuation_lane": False}}).brain.actuation_lane
    assert not PartnersConfig().brain.actuation_lane  # the mocks, and every repeatable run, act inline
