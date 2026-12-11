"""The City Ground Zero Twin (twin/INTERFACE.md) behind the Brain's `TwinPort` (`twin.adapter: city`).

That Twin is MCP over mutual TLS, like `McpTwinAdapter`, but its tools are its own, so the translation lives here and the Brain does not change:

- **Readings.** `read_all` is a live snapshot, not a feed. It is polled every `poll_interval_ms`; a sensor whose readings changed since the last poll
  (or that was not seen yet) becomes one envelope: `sensor_id` = device id, `type` = family, `zone_id` = sector letter, `value` = {metric: number}.
  The Twin signs nothing, so run with `twin.require_signature: false`, and rename or rebuild fields with `twin.type_aliases` and `twin.profiles`.
- **Topology.** Zones and adjacency from `list_sectors`; one facility per depot of emergency units, placed where its units are (`base`, else `location`), from `list_emergency_units`.
- **Dispatch.** The Twin asks per emergency call and the Brain decides per zone, so `dispatch_unit` is matched to the nearest open call of that kind
  (`list_dispatch_requests`) and answered with the nearest free unit of that kind through `dispatch_units`.
- **Setters.** `set_valve_state` is the twin's `set_valve` and `set_grid_connection` is its `set_sector_service` (power, sector `SEC-<zone>`). The twin
  lets the Brain call only what its `twin.conf` `[partner:brain] allow` lists, so these are refused until the twin team adds `set_valve` and `set_sector_service`;
  the refusal comes back as `rejected` with the twin's reason. `flow_target_pct` has no twin equivalent and is dropped.
  An alert (`broadcast_alert`) is sent as a note on the twin's timeline (`post_briefing`, which the Brain may call): the twin has no public alert, so it reaches
  no citizen.
  A signal is offered only by a Twin with `favour_signals` (one controller per sector, `SIG-<zone>`; it can only favour a queue, so only phase green); without it a jam is announced and left to the Twin.
  shortcut: pumps and recall have no twin tool, so they are not offered; add them when the twin gets one.
- **Pushes.** The Twin reports an incident to the Brain (`report_incident`) and closes it (`close_incident`) at the Brain's own endpoint, over mutual TLS
  (`twin.city.listen_port`, the Brain's `twin.tls` certificate). Each emergency call in a report becomes an `emergency_call` reading in the stream, so
  triage treats it like any other. Every call is its own sensor (`call-<request id>`): the twin's calls come from different callers, so two calls about one
  collision are two witnesses to the gate, honestly. The category says what the incident is (a collision is `medical`, the Brain's accident pack; a fire
  is `fire`); the unit the caller wants rides along as `unit_type`, so a police call about a crash is not a crime yet still gets the police
  (rules POL-006, FIR-003, FIR-004 send a department's unit to another department's incident). A breakdown, a lost load, a water main and a
  signal failure are handled like an accident, so their police and tow calls are answered too (`CATEGORY`). Calls for units the Brain cannot
  send (utility, garbage) are not passed on; the twin's own dispatcher answers those after its 10 s wait. A close becomes one `unit_status: returning` reading per unit the Brain sent to that incident (the Brain's incident id
  is learned from its `dispatch_unit` call), which is how the Brain ends a fire or an accident; a unit the twin's own dispatcher sent is not the Brain's to release.
  It also becomes one `case_status: closed` reading, which ends the case's Brain incidents that got no Brain unit (a lone caller held for
  evidence): they have no unit to report them over. The Brain takes that close on the twin's word (it came over this mutual-TLS push).
  shortcut: any certificate from the triplet CA may push (the caller's common name is not pinned to `city-twin`); pin it when the CA signs more than the triplet.
- **A push survives a crash.** With the Brain's state file (`state`), each push that passes readings on is committed there before the twin is told
  `accepted`. The saved position says up to which push the Brain has handled; after a restart the later ones are handed over again first, with their
  own sequence numbers, so a reading the Brain had already handled is refused by perception as a replay instead of handled twice.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import re
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError

from brain.adapters.tls import uvicorn_options
from brain.adapters.twin_mcp import McpTwinAdapter
from brain.config import CityConfig, TlsConfig
from brain.contracts import CONTRACT_VERSION, PARAM_MODELS, ActuatorCall, ActuatorResult, DispatchUnitParams
from brain.ports import TwinError

log = logging.getLogger("brain.twin_city")

# Brain action -> (twin tool, its arguments from the Brain's params).
SETTERS = {
    "set_valve_state": ("set_valve", lambda p: {"id": p["valve_id"], "state": "open" if p["state"] == "open" else "close"}),
    "set_grid_connection": ("set_sector_service", lambda p: {"id": f"SEC-{p['zone_id']}", "service": "power", "state": "restore" if p["state"] == "connected" else "cut"}),
    # The twin's briefing takes one plain sentence of at most 200 characters.
    # A sector's lights as one controller: the Twin can only favour its queued approaches.
    "set_signal_phase": ("favour_signals", lambda p: {"sector": p["intersection_id"].removeprefix("SIG-"), "seconds": min(p["duration_s"], 600)}),
    "broadcast_alert": ("post_briefing", lambda p: {"to": "", "summary": p["message"][:200], "payload": {"zone_id": p["zone_id"], "channel": p["channel"]}}),
}

FACILITY = {"police": "police_station", "ambulance": "hospital", "fire": "fire_station", "tow": "tow_yard"}
# The twin's incident category -> the Brain's call category. A road incident (a breakdown, a lost load), a burst water main and a dark
# signal are handled like an accident: their callers name the units they want, so only those go (POL-006 police, REC-001 tow), and an
# accident has no other action. A scheduled service round ("service") calls nobody.
CATEGORY = {"collision": "medical", "fire": "fire", "road": "medical", "utility": "medical", "infrastructure": "medical"}
UNITS = {"police", "ambulance", "fire", "tow"}  # the unit kinds the Brain dispatches


def _distance(a: dict[str, Any] | None, b: dict[str, Any] | None) -> float:
    if not a or not b:
        return math.inf
    return math.hypot(float(a["x"]) - float(b["x"]), float(a["z"]) - float(b["z"]))


class CityTwinAdapter(McpTwinAdapter):
    keeps_fleet = True  # the twin answers a dispatch with its own nearest free unit, and its own dispatcher moves units the Brain never hears of

    def __init__(self, target: Any, poll_interval_ms: int = 200, stop_when_done: bool = False, city: CityConfig | None = None, tls: TlsConfig | None = None,
                 state: Any = None) -> None:  # the Brain's StateFile (brain.persistence), passed in: an adapter does not import it
        super().__init__(target, poll_interval_ms, stop_when_done)
        self._city, self._tls = city or CityConfig(listen_port=None), tls
        self._seq: dict[str, int] = {}
        self._epoch = time.time_ns() // 1_000_000
        self._last: dict[str, dict[str, Any]] = {}
        self._centres: dict[str, dict[str, Any]] = {}
        self._inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._sent: dict[str, dict[str, str]] = {}  # the twin's incident -> {the Brain's incident id: its zone}, learned when the Brain dispatches
        self._zone: dict[str, str] = {}  # the twin's incident -> its sector, from its report
        self._listener: Any = None
        self._serving: asyncio.Task[None] | None = None
        self._state = state
        self._recovered = state.pushes() if state is not None else []  # an earlier run's pushes, handed over again on `resume` if not handled
        self._rows: dict[tuple[str, int], int] = {}  # (sensor, sequence) of each push's last reading -> the push's number
        self._handed = self._reported = self._saved = 0  # the last push handed over in full; as of the last position(); as of the last save
        self.emit: Any = None  # the timeline's, set by the live run: what is thrown away is said there
        self._bad_device = False

    # ---- the Twin's pushes

    async def __aenter__(self) -> CityTwinAdapter:
        await super().__aenter__()
        if self._city.listen_port is not None:
            await self._listen()
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._listener is not None:
            self._listener.should_exit = True
            await self._serving
            self._listener = self._serving = None
        await super().__aexit__(*exc)

    async def _listen(self) -> None:
        import uvicorn
        from mcp.server.mcpserver import MCPServer

        server = MCPServer("city-brain", instructions="The City Brain. The twin reports incidents with report_incident and closes them with close_incident.", log_level="WARNING")
        server.add_tool(self.report_incident, name="report_incident", description="The twin reports an incident and the emergency calls waiting for a unit.")
        server.add_tool(self.close_incident, name="close_incident", description="The twin reports that an incident is over.")
        app = server.streamable_http_app(streamable_http_path="/mcp", json_response=True, stateless_http=True)
        self._listener = uvicorn.Server(uvicorn.Config(app, host=self._city.listen_host, port=self._city.listen_port, log_level="warning", **uvicorn_options(self._tls)))
        self._listener.capture_signals = contextlib.nullcontext  # the process's signals belong to the Brain's own server, not to this listener
        self._serving = asyncio.create_task(self._listener.serve())
        while not self._listener.started and not self._serving.done():
            await asyncio.sleep(0.02)
        if self._serving.done():
            await self._serving  # the port is taken or the certificate is wrong: say so now, not on the first push

    # Coroutines, not plain functions: the MCP server runs a plain tool on a worker thread, where Queue.put_nowait does not wake the loop
    # and a call could wait unseen behind a slow read_all, out of the twin's 10 s.
    async def report_incident(self, incident: dict[str, Any], requests: list[dict[str, Any]]) -> dict[str, Any]:
        facts = incident if isinstance(incident, dict) else {}
        zone = str(facts.get("block") or "").split(".")[0]
        if not facts.get("id"):
            self._refuse("bad_call", "an incident report with no incident id")
            return {"accepted": False, "case": "", "note": "no incident id: nothing passed to the Brain"}
        if self._centres and zone not in self._centres:  # the Twin can name a block outside the sectors it lists: go by where it is
            zone = self._zone_of(facts.get("point")) or zone
        if facts.get("id") and zone:
            self._zone[str(facts["id"])] = zone
        category = CATEGORY.get(str(facts.get("category")))
        calls = [r for r in requests if isinstance(r, dict) and r.get("id") and r.get("kind") in UNITS] if category else []
        self._pass_on([self.stamp(f"call-{request['id']}", "emergency_call", zone or "unknown", {"call_id": str(request["id"]), "category": category, "unit_type": request["kind"], "case_id": str(facts.get("id") or "") or None})
                       for request in calls], {"reported": str(facts["id"]), "zone": zone} if facts.get("id") and zone else {})
        if len(calls) < len(requests):
            self._refuse("bad_call", f"{len(requests) - len(calls)} of {len(requests)} emergency call(s) have no id, or a category or unit kind the Brain does not handle")
        return {"accepted": bool(calls) or not requests, "case": f"CASE-{facts['id']}", "note": f"{len(calls)} of {len(requests)} call(s) passed to the Brain"}

    async def close_incident(self, incident: str, outcome: str = "", resolved_at_s: float | None = None, units: list[Any] | None = None) -> dict[str, Any]:
        mine = self._sent.pop(incident, {})
        sector = self._zone.pop(incident, None)
        readings = [self.stamp(f"unit-{unit}", "unit_status", zone, {"unit_id": str(unit), "incident_id": brain_incident, "state": "returning"})
                    for brain_incident, zone in mine.items() for unit in units or []]
        # The case itself, for the Brain incidents of it that got no Brain unit (a lone caller): they have no unit to report them over.
        # Only for a case the twin reported to the Brain, once: a repeated close, or one for a case the Brain never heard of, says nothing.
        if sector is not None:
            readings.append(self.stamp(f"case-{incident}", "case_status", sector, {"case_id": str(incident), "state": "closed"}))
        self._pass_on(readings, {"closed": str(incident)})
        log.info("twin closed %s (%s): %d Brain incident(s) told", incident, outcome, len(mine))
        return {"closed": True, "note": f"{len(mine)} incident(s) closed on the Brain"}

    def _pass_on(self, readings: list[dict[str, Any]], change: dict[str, Any]) -> None:
        """Into the stream; on disk first when the Brain keeps state. `change` is what the push did to the adapter, replayed with it."""
        if readings and self._state is not None:
            last = readings[-1]
            self._rows[(last["sensor_id"], last["sequence_no"])] = self._state.push({**change, "readings": readings}, self._saved)
        for reading in readings:
            self._inbox.put_nowait(reading)

    def _hand_over(self, reading: dict[str, Any]) -> dict[str, Any]:
        self._handed = self._rows.pop((reading["sensor_id"], reading["sequence_no"]), self._handed)
        return reading

    def committed(self) -> None:
        """The Brain saved a snapshot holding the last `position()`: the pushes it covers need not be kept."""
        self._saved = self._reported

    # ---- readings

    def stamp(self, sensor_id: str, kind: str, zone: str, value: dict[str, Any]) -> dict[str, Any]:
        # The twin numbers nothing, and the Brain remembers each sensor's last sequence across a restart. Each adapter counts on from the
        # millisecond it started: one apart within a run (the Guardian reads a jump of more than 1000 as a replay), and past any earlier run,
        # whose sensors sent fewer readings than it ran milliseconds.
        self._seq[sensor_id] = seq = self._seq.get(sensor_id, self._epoch) + 1
        return {"contract_version": CONTRACT_VERSION, "sensor_id": sensor_id, "type": kind, "zone_id": zone, "timestamp": datetime.now(UTC).isoformat(), "sequence_no": seq, "value": value}

    def _refuse(self, code: str, message: str) -> None:
        """Say what was thrown away. The words are the Brain's own: a stranger's text never reaches the timeline."""
        log.warning("%s: %s", code, message)
        if self.emit is not None:
            self.emit("brain.reading.rejected", None, {"code": code, "message": message})

    def envelope(self, device: dict[str, Any]) -> dict[str, Any] | None:
        if not (isinstance(device, dict) and isinstance(device.get("readings") or {}, dict) and (device.get("kind") != "sensor" or isinstance(device.get("id"), str))):
            if not self._bad_device:  # a broken Twin sends it again at every poll
                self._bad_device = True
                self._refuse("bad_device", "a read_all device is not an object with a text id and a readings object: skipped")
            return None
        readings = device.get("readings") or {}
        if device.get("kind") != "sensor" or not readings or not device.get("sector"):
            return None
        if self._city.families is not None and device.get("family") not in self._city.families:
            return None
        value = {metric: sample.get("value") for metric, sample in readings.items() if isinstance(sample, dict)}
        if self._same(self._last.get(device["id"]), value):
            return None
        self._last[device["id"]] = value
        return self.stamp(device["id"], device.get("family", "unknown"), device["sector"], value)

    def _same(self, last: dict[str, Any] | None, value: dict[str, Any]) -> bool:
        """Nothing moved by more than the deadband since what was last passed on (instrument noise would be a new reading at every poll)."""
        band = self._city.deadband
        return last is not None and last.keys() == value.keys() and all(
            abs(v - last[k]) < band if band and isinstance(v, int | float) and isinstance(last[k], int | float) else v == last[k] for k, v in value.items())

    async def stream_readings(self) -> AsyncIterator[dict[str, Any]]:
        # An emergency call is passed on while a read_all is still out: with the control-room window open the twin takes seconds to answer one,
        # and those seconds come out of its 10 s wait for the Brain's decision.
        while True:
            poll = asyncio.ensure_future(self.call_tool("read_all"))
            call: asyncio.Future[dict[str, Any]] | None = None
            try:
                while not poll.done():
                    call = asyncio.ensure_future(self._inbox.get())
                    await asyncio.wait({poll, call}, return_when=asyncio.FIRST_COMPLETED)
                    if call.done():
                        yield self._hand_over(call.result())
                    call.cancel()
            finally:  # the stream closed mid-poll: nothing left running, and no call taken off the queue unread
                poll.cancel()
                if call is not None:
                    call.cancel()
            for device in poll.result().get("devices", []):
                while not self._inbox.empty():  # a call pushed while the last reading was handled goes before the rest of the batch
                    yield self._hand_over(self._inbox.get_nowait())
                if (reading := self.envelope(device)) is not None:
                    yield reading
            while not self._inbox.empty():
                yield self._hand_over(self._inbox.get_nowait())
            await asyncio.sleep(self._poll_s)

    def inbox_depth(self) -> int:
        return self._inbox.qsize()

    # A snapshot feed has no cursor, but a restarted Brain must still know the twin's open cases and what it sent them, or the twin's
    # close releases no unit and closes no lone caller's incident. `_seq` needs no saving: it counts on from this adapter's start.
    # Called by the Brain as it saves, after the readings handed over so far were handled: `pushed` is the last push handled in full.
    def position(self) -> dict[str, Any]:
        self._reported = self._handed
        return {"cursor": 0, "stream_id": None, "sent": {k: dict(v) for k, v in self._sent.items()}, "zone": dict(self._zone), "pushed": self._handed}

    async def resume(self, position: dict[str, Any]) -> bool:
        self._sent = {str(k): {str(i): str(z) for i, z in v.items()} for k, v in (position.get("sent") or {}).items()}
        self._zone = {str(k): str(v) for k, v in (position.get("zone") or {}).items()}
        self._handed = self._reported = self._saved = int(position.get("pushed") or 0)
        # Pushes acknowledged but not handled before the restart go first, ahead of any that came while this Brain started.
        waiting = [self._inbox.get_nowait() for _ in range(self._inbox.qsize())]
        for row, push in self._recovered:
            if row > self._handed:
                if "closed" in push:
                    self._sent.pop(push["closed"], None)
                    self._zone.pop(push["closed"], None)
                elif "reported" in push:
                    self._zone[push["reported"]] = push["zone"]
                last = push["readings"][-1]
                self._rows[(last["sensor_id"], last["sequence_no"])] = row
                for reading in push["readings"]:
                    self._inbox.put_nowait(reading)
        self._recovered = []
        for reading in waiting:
            self._inbox.put_nowait(reading)
        return True

    # ---- layout

    async def _sectors(self) -> list[dict[str, Any]]:
        sectors = (await self.call_tool("list_sectors")).get("sectors", [])
        self._centres = {s["sector"]: s["centre"] for s in sectors}
        return sectors

    def _zone_of(self, where: dict[str, Any] | None) -> str | None:
        return min(self._centres, key=lambda s: _distance(self._centres[s], where), default=None) if where else None

    async def get_topology(self) -> dict[str, Any]:
        sectors = await self._sectors()
        facilities: dict[str, dict[str, Any]] = {}
        for unit in (await self.call_tool("list_emergency_units")).get("units", []):
            kind, depot = unit.get("kind"), unit.get("depot")
            zone = self._zone_of(unit.get("base") or unit.get("location"))  # a patrol car has no bay: it is where it is
            if kind in FACILITY and depot and zone:
                name = re.sub(r"[^A-Za-z0-9._:#-]", "-", str(depot))
                facility = facilities.setdefault(name, {"id": name, "type": FACILITY[kind], "zone_id": zone, "actuator_id": f"{kind}-dispatch-{name}", "units": 0})
                facility["units"] += 1
        if "favour_signals" in await self._offered():
            facilities |= {f"SIG-{s['sector']}": {"id": f"SIG-{s['sector']}", "type": "signal_controller", "zone_id": s["sector"], "actuator_id": f"SIG-{s['sector']}"} for s in sectors}
        adjacency = sorted({tuple(sorted((s["sector"], n))) for s in sectors for n in s.get("neighbours", [])})
        return {"zones": [{"id": s["sector"], "name": s.get("name", s["sector"])} for s in sectors], "adjacency": [list(pair) for pair in adjacency],
                "exits": [], "facilities": list(facilities.values()),
                "sensors": [{"id": d["id"], "type": d.get("family", "unknown"), "zone_id": d["sector"]}
                            for d in (await self.call_tool("read_all")).get("devices", []) if d.get("kind") == "sensor" and d.get("sector")]}

    async def _offered(self) -> set[str]:
        return set() if self._client is None else {t.name for t in (await self._client.list_tools()).tools}

    async def list_capabilities(self) -> dict[str, str]:
        if self._client is None:
            raise TwinError("twin adapter is not connected")
        offered = await self._offered()
        caps = {"dispatch_unit": "Answer the nearest open emergency call of the unit type with the nearest free unit (twin tool dispatch_units)."} if "dispatch_units" in offered else {}
        return {**caps, **{action: f"twin tool {tool}" for action, (tool, _) in SETTERS.items() if tool in offered}}

    # ---- dispatch

    async def call_actuator(self, call: ActuatorCall) -> ActuatorResult:
        try:
            return await self._actuate(call)
        except ValidationError as error:
            return ActuatorResult(status="rejected", reason=f"invalid params for {call.action}: {error.errors()[0]['msg']}")

    async def _actuate(self, call: ActuatorCall) -> ActuatorResult:
        if call.action == "set_signal_phase" and call.params.get("phase") != "green":
            return ActuatorResult(status="rejected", reason="the twin can only favour a queue (phase green)")
        if call.action in SETTERS:
            tool, arguments = SETTERS[call.action]
            try:
                reply = await self.call_tool(tool, arguments(PARAM_MODELS[call.action].model_validate(call.params).model_dump()))
            except TwinError as error:
                return ActuatorResult(status="rejected", reason=str(error))
            return ActuatorResult(status="set", twin=reply)
        if call.action != "dispatch_unit":
            return ActuatorResult(status="rejected", reason=f"the city twin adapter does not translate {call.action!r}")
        params = DispatchUnitParams.model_validate(call.params)
        if not self._centres:
            await self._sectors()
        # Both lists at once: under load each twin call takes seconds, all out of the twin's 10 s wait for this answer.
        open_calls, fleet = await asyncio.gather(self.call_tool("list_dispatch_requests"), self.call_tool("list_emergency_units", {"kind": params.unit_type}))
        # Only the calls in the Brain incident's own sector: from every twin incident there (two crashes on one block are one Brain incident).
        asked = [r for r in open_calls.get("requests", [])
                 if r.get("kind") == params.unit_type and (self._zone.get(r.get("incident")) or self._zone_of(r.get("location"))) == params.zone_id]
        if not asked:
            raise TwinError(f"no open {params.unit_type} call in {params.zone_id} on the twin")  # an error, so the gate frees the key for the next ask
        free = [u for u in fleet.get("units", []) if u.get("available")]
        used: list[str] = []
        taken: list[str] = []  # the units the twin confirmed
        aid = False
        replies = {}
        for incident in dict.fromkeys(r["incident"] for r in asked):
            decisions = []
            for request in (r for r in asked if r["incident"] == incident):
                where = request.get("location")
                unit = min((u for u in free if u["unit"] not in used), key=lambda u: _distance(u.get("location") if u.get("status") == "patrol" and u.get("vehicle") else u.get("base"), where), default=None)
                if unit is None:
                    action: dict[str, Any] = {"action": "mutual_aid" if request.get("aid_allowed") else "hold", "reason": f"no free {params.unit_type} unit"}
                else:
                    used.append(unit["unit"])
                    action = {"action": "unit", "unit": unit["unit"], "reason": call.justification[:200]}
                decisions.append({"request": request["id"], "ask": request.get("ask", 1), **action})
            replies[incident] = reply = await self.call_tool("dispatch_units", {"incident": incident, "decisions": decisions})
            # The twin answers each decision in `applied` ("R1: POL-4; R2: not waiting for this answer"): only what it took is the Brain's.
            applied = set(str(reply.get("applied") or "").split("; "))
            mine = [d["unit"] for d in decisions if d["action"] == "unit" and f"{d['request']}: {d['unit']}" in applied]
            aid = aid or any(d["action"] == "mutual_aid" and f"{d['request']}: mutual_aid" in applied for d in decisions)
            if mine:
                taken += mine
                self._sent.setdefault(incident, {})[params.incident_id] = params.zone_id
        if taken:
            return ActuatorResult(status="dispatched", unit_id=taken[0], units=taken, twin=replies, partial=len(taken) < len(asked))
        if aid:
            return ActuatorResult(status="mutual_aid", reason=f"no free {params.unit_type} unit: mutual aid called in", twin=replies)
        raise TwinError(f"the twin took no unit: {'; '.join(str(r.get('applied')) for r in replies.values())}"[:300])  # held or refused: asked again later
