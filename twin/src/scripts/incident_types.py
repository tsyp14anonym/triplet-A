"""Incident definitions: selection, choreography, scene control and cleanup.

Each incident is a small state machine driven once per bridge step. The
participants are real SUMO vehicles (all rendered), manipulated only through
TraCI speed/lane/stop commands, so every other road user reacts to exactly
what is drawn. Every waiting phase has a timeout with a legal fallback.
"""

from __future__ import annotations

import math
import random
import time

import netmap
from incident_physics import Body, Box, contact_point, damage_zone, heading_vector, overlap, polyline_hits_box, resolve_impact

NET = netmap.get()
CIVILIAN_TYPES = ("car", "taxi", "bus")
ARM_RELAX_SECONDS = 12.0
ARM_FALLBACK_SECONDS = 30.0
# A trigger must always produce its incident: a pinned car or junction that
# never offers a safe geometry is released and the nearest feasible one used.
ARM_UNPIN_SECONDS = 75.0
# An incident that has searched this long (from the trigger, not from the last fallback) with no vehicle pair able to make its collision
# safely is withdrawn with a reason, so the operator sees the outcome instead of an incident that searches forever.
ARM_GIVE_UP_SECONDS = 120.0
# Vehicles an incident staged for itself that it has not taken within this long (one was held up entering, traffic got in the way)
# go back to ordinary driving and a new set is staged on another street.
STAGE_RETRY_SECONDS = 10.0
# A wreck's SUMO body that has to leave the junction (two wrecks inside one junction hang SUMO) creeps out at this speed.
JUNCTION_CREEP_SPEED = 2.0
# A water main breaks under a street with room for its whole scene: the closure, the queue behind it and the way out after it.
WATER_MAIN_MIN_EDGE_LENGTH = 76.0
OVERTAKE_CUT_IN_BY = 46.0
# The unsafe overtaker is a speeding driver (72 km/h in a 50 zone): enough
# speed advantage to be past the overtaken car within about two seconds.
OVERTAKE_MAX_SPEED = 20.0
OVERTAKE_SPEED_ADVANTAGE = 9.0
# A crash scene starts at least this far into its edge: the response block
# (police, ambulance) forms behind it on the same edge, never on the
# approach to the junction where no flagger can manage it.
SCENE_MIN_POSITION = 26.0
# ...and ends early enough for a tow slot ahead of it and a flagger line that
# holds oncoming cars clear of the junction (78 - 48.5 - 16 >= 12 m): the scene window of a street
# ends this far before its end.
SCENE_END_ROOM = 30.0
# Streets shorter than this never host a mid-block scene.
SCENE_MIN_EDGE_LENGTH = 70.0
HEAD_ON_MIN_EDGE_LENGTH = 76.0
# A street within this distance of the city border is a gate, never a scene.
BORDER_KEEP_OUT = 80.0
COAST_MAX_DECEL = 4.5
TOW_STUCK_SECONDS = 90.0
# A disabled drivable vehicle blocking a street the flagger cannot pass (no straight continuation) is not left
# waiting for a tow stuck in the queue behind it: shorter limits than a crash scene.
BREAKDOWN_ESCORT_SECONDS = 60.0
BREAKDOWN_TOW_STUCK_SECONDS = 30.0
# A responder held in a stationary queue close to its stop is on scene where it
# stands and its crew walks in (traffic is jammed behind the wreck).
QUEUED_ARRIVAL_SECONDS = 20.0
QUEUED_ARRIVAL_METRES = 70.0
# A request the local fleet cannot serve for this long (every unit of the kind
# busy, or trapped behind the very scene that needs it) is answered by a
# contracted mutual-aid unit that drives in through a perimeter gate.
MUTUAL_AID_AFTER_SECONDS = 90.0
# A burning vehicle cannot wait a minute and a half for the only local engine
# to become free. Contracted fire cover is called while the scene is still
# being secured, before recovery is ever allowed to begin.
FIRE_MUTUAL_AID_AFTER_SECONDS = 20.0
CHOREOGRAPHY_TIMEOUT = 22.0
UNIT_NEAR_SCENE_METRES = 38.0
UNIT_NEAR_SCENE_WAIT = 8.0
DRIVER_RETURN_TIMEOUT = 30.0
TOW_LOAD_TIMEOUT = 12.0
# Live caps on Godot acknowledgements (see incident_engine): a driver who
# cannot get back to the car or a winch that never reports done delays the
# scene but never freezes it.
DRIVER_RETURN_LIVE_LIMIT = 90.0
TOW_LOAD_LIVE_LIMIT = 45.0
TOW_MAX_CENTRE_DISTANCE = 16.0
TOW_MIN_HEADING_DOT = 0.70
# A car whose front is this close behind a flatbed's recovery slot (or in it) is waved through the held junction.
TOW_SLOT_HEAD_REACH = 10.0
WAVED_SPEED = 3.0
# ...along a path whose centreline passes the wrecks at least this far off (half a car's width and a margin: the
# officer guides it by at walking pace), onto a street free for this far beyond the junction.
WAVE_PATH_GAP = 1.4
WAVE_EXIT_ROOM = 12.0
# A flatbed whose recovery slot stays occupied this long winches from where it stands if the drag line is clear,
# else lifts the wreck onto its bed with its crane (the car in the slot is boxed in by that wreck).
TOW_SLOT_WAIT_SECONDS = 60.0
POLICE_REPORT_SECONDS = 12.0
# Emergency phone calls: a person who is out of their vehicle and standing at a
# safe distance phones each facility whose unit will respond, one call after the
# other. A unit leaves its facility when the call that asked for it is over.
CALL_RING_SECONDS = (3.0, 5.0)
CALL_TALK_SECONDS = (14.0, 24.0)
CALLER_READY_SILENT_SECONDS = 12.0
CALLER_READY_LIVE_SECONDS = 40.0
CALL_RETRY_SECONDS = 20.0
# Wall-clock seconds the twin waits for the City Brain to say which unit answers a call before its own dispatcher answers.
BRAIN_ANSWER_SECONDS = 10.0
TREATMENT_SECONDS = 15.0
# Godot confirms that everyone has left a scene before the lanes reopen; if that confirmation is this late (simulated
# seconds into the cleanup), road control reopens them anyway rather than leave the incident open.
CLEANUP_CONFIRM_LIMIT = 150.0
# A fire crew whose hose position Godot has not confirmed this long after its engine arrived is taken to be at work anyway
# (its crew could not reach the exact spot), so a fire never burns on unfought until the supervisor steps in.
HOSE_CONFIRM_LIMIT = 40.0


def godot_xy(x: float, y: float) -> list[float]:
    return [round(x - NET.half_x, 2), round(y - NET.half_y, 2)]


def edge_length(edge: str) -> float:
    street = NET.street(edge)
    return street.length if street is not None else 0.0


def is_interior_edge(edge: str, min_length: float = 0.0) -> bool:
    """A street of the city proper (not at the border) at least ``min_length`` long."""
    street = NET.street(edge)
    if street is None or street.length < min_length or (min_length > 0.0 and not (street.straight and street.standard)):
        return False
    mx, my = street.point(street.length * 0.5)
    return NET.border_distance(mx, my) > BORDER_KEEP_OUT


def scene_window(edge: str) -> tuple[float, float]:
    """Lane positions where a crash or breakdown scene may stand on a street."""
    return SCENE_MIN_POSITION, edge_length(edge) - SCENE_END_ROOM


def reverse_edge(edge: str) -> str:
    street = NET.street(edge)
    return street.reverse if street is not None else ""


def edge_to_junction(edge: str) -> str:
    street = NET.street(edge)
    return street.end if street is not None else ""


def vehicle_box(data: dict) -> Box:
    from incident_physics import body_centre
    x, y = body_centre(data["front"], data["angle"], data["length"])
    return Box(x, y, data["angle"], data["length"], data["width"])


# Change of speed (m/s) in a crash above which fire crews are sent too.
FIRE_RESPONSE_DELTA_V = 10.0


class Incident:
    kind = "incident"
    title = "Incident"
    category = "road"
    # Whether responders are summoned by phone (a scheduled service round is not).
    phones = True

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        self.engine = engine
        self.traci = engine.traci
        self.id = incident_id
        self.params = params
        self.rng = random.Random(engine.seed_for(incident_id))
        self.phase = "arming"
        self.created = engine.now
        self.phase_since = engine.now
        self.participants: dict[str, dict] = {}
        self.units: dict[str, dict] = {}
        self.unit_requests: list[dict] = []
        self.location: dict = {}
        self.timeline: list[dict] = []
        self.impact: dict | None = None
        self.scene: dict = {}
        self.severity = "minor"
        self.resolve_requested = False
        self.resolve_requested_at = -1.0
        self.calls: list[dict] = []
        self.callers: dict[str, dict] = {}
        # Callers Godot has reported at a safe spot, phone in hand - kept even when the report comes before the call is
        # queued (when the City Brain decides, a call is queued only once its answer is in).
        self.ready_callers: set[str] = set()
        self._call_requests: dict[str, dict] = {}
        self.call_rng = random.Random(engine.seed_for(incident_id) ^ 0x5CA11)
        self.note(f"{self.title} reported")

    # -- staging --------------------------------------------------------------------
    # An incident never waits for traffic to happen to line up. When the city's traffic does not offer the vehicles it needs at the
    # moment it is triggered, it brings its own: ordinary civilian cars enter an empty street at its mouth (as if they had just turned
    # in) with the speeds and spacing the incident needs, and its own selection then takes them as soon as they are in place.

    staged: list

    def _staged_ids(self) -> list[str]:
        return getattr(self, "staged", [])

    def _staged_ready(self, snapshot: dict) -> bool:
        return bool(self._staged_ids()) and all(vehicle_id in snapshot for vehicle_id in self._staged_ids())

    def _staging_due(self, snapshot: dict) -> bool:
        """True when new vehicles should be staged: none are staged yet, or the staged ones never entered / were used up."""
        if not self._staged_ids():
            return True
        if self.now - getattr(self, "staged_at", self.now) < STAGE_RETRY_SECONDS:
            return False
        self._drop_staged()
        return True

    def _eligible(self, vehicle_id: str) -> bool:
        """While staged vehicles are on their way in, only they are taken (a chance vehicle must not steal the staging)."""
        staged = self._staged_ids()
        return not staged or vehicle_id in staged

    def _drop_staged(self) -> None:
        for vehicle_id in self._staged_ids():
            if vehicle_id in self.participants:
                continue
            try:
                if vehicle_id in self.traci.vehicle.getIDList():
                    self.release_vehicle(vehicle_id)
                else:
                    self.traci.vehicle.remove(vehicle_id)
            except self.traci.exceptions.TraCIException:
                pass
        self.staged = []

    def _empty_edges(self, snapshot: dict, min_length: float, two_way: bool = False) -> list[str]:
        """Interior straight streets at least `min_length` long with nobody on them (and on their reverse, when `two_way`), away
        from every other incident, nearest the middle of the city first with a little shuffle so repeated triggers vary."""
        occupied: set[str] = {data["road"] for data in snapshot.values()}
        taken: set[str] = set()
        for incident in self.engine.incidents.values():
            if incident is not self:
                edge = str(incident.location.get("edge", ""))
                taken |= {edge, reverse_edge(edge)} if edge else set()
                junction = str(incident.location.get("junction", "") or getattr(incident, "junction", ""))
                if junction:
                    taken |= set(NET.incoming(junction)) | set(NET.outgoing(junction))
        options = []
        for edge in NET.streets:
            if edge in occupied or edge in taken or not is_interior_edge(edge, min_length):
                continue
            if self._continuation(edge) == []:
                continue
            if two_way:
                back = reverse_edge(edge)
                if not back or back in occupied or back in taken or not NET.has(back):
                    continue
            street = NET.street(edge)
            mx, my = street.point(street.length * 0.5)
            options.append((NET.border_distance(mx, my) * -1.0 + self.rng.uniform(0.0, 120.0), edge))
        return [edge for _score, edge in sorted(options)]

    def _continuation(self, edge: str, hops: int = 3) -> list[str]:
        """The straightest way on from the end of `edge` (never back the way it came), `hops` streets long."""
        route: list[str] = []
        current = edge
        for _ in range(hops):
            street = NET.street(current)
            if street is None:
                break
            heading = street.heading(street.length)
            best = None
            for out in NET.outgoing(street.end):
                if out == reverse_edge(current) or NET.street(out) is None:
                    continue
                turn = abs((heading - NET.street(out).heading(0.0) + 180.0) % 360.0 - 180.0)
                if best is None or turn < best[0]:
                    best = (turn, out)
            if best is None:
                break
            route.append(best[1])
            current = best[1]
        return route

    def _stage_vehicle(self, edge: str, position: float, speed: float, lane: int = 0, onward: list[str] | None = None, type_id: str = "car") -> str:
        """Puts a civilian car on `edge` at `position` driving at `speed`; returns its id ('' when SUMO refused it)."""
        index = getattr(self, "stage_index", 0)
        self.stage_index = index + 1
        vehicle_id = f"civ_{self.id.lower()}_{index}"
        route_id = f"route_{vehicle_id}"
        route = [edge] + (onward if onward is not None else self._continuation(edge))
        try:
            self.traci.route.add(route_id, route)
            self.traci.vehicle.add(vehicle_id, route_id, typeID=type_id, depart="now", departLane=str(lane),
                                   departPos=f"{position:.2f}", departSpeed=f"{speed:.2f}")
        except self.traci.exceptions.TraCIException:
            return ""
        self.staged = self._staged_ids() + [vehicle_id]
        self.staged_at = self.now
        return vehicle_id

    # -- shared helpers -------------------------------------------------------------

    @property
    def now(self) -> float:
        return self.engine.now

    def note(self, text: str) -> None:
        self.timeline.append({"t": round(self.engine.now, 1), "text": text})
        self.engine.events.push(self.engine.now, {"kind": "incident_note", "incident": self.id, "text": text})

    def set_phase(self, phase: str) -> None:
        if phase != self.phase:
            self.phase = phase
            self.phase_since = self.now
            self.engine.events.push(self.now, {"kind": "incident_phase", "incident": self.id, "phase": phase})

    def in_phase(self) -> float:
        return self.now - self.phase_since

    def controlled_ids(self) -> set[str]:
        return {vehicle_id for vehicle_id, record in self.participants.items() if record.get("status") not in ("released", "towed")}

    def hold_vehicle(self, vehicle_id: str, stop: bool = True) -> None:
        """Keep a vehicle stationary in its lane as a real obstacle."""
        try:
            self.traci.vehicle.setSpeedMode(vehicle_id, 0)
            self.traci.vehicle.setLaneChangeMode(vehicle_id, 0)
            self.traci.vehicle.setSpeed(vehicle_id, 0.0)
            road = self.traci.vehicle.getRoadID(vehicle_id)
            if stop and not road.startswith(":") and road in self.traci.vehicle.getRoute(vehicle_id) and self.traci.vehicle.getSpeed(vehicle_id) < 0.05:
                position = self.traci.vehicle.getLanePosition(vehicle_id)
                self.traci.vehicle.setStop(vehicle_id, road, pos=position, laneIndex=self.traci.vehicle.getLaneIndex(vehicle_id), duration=100000.0)
                self.traci.vehicle.setSpeed(vehicle_id, -1)
                self.traci.vehicle.setSpeedMode(vehicle_id, 31)
        except self.traci.exceptions.TraCIException:
            pass

    def release_vehicle(self, vehicle_id: str) -> None:
        """Return a participant to normal, law-abiding driving."""
        record = self.participants.get(vehicle_id, {})
        self.engine.pose_offsets.pop(vehicle_id, None)
        try:
            self.engine.fleet._clear_stops(vehicle_id)
            self.traci.vehicle.setSpeed(vehicle_id, -1)
            self.traci.vehicle.setSpeedMode(vehicle_id, 31)
            self.traci.vehicle.setLaneChangeMode(vehicle_id, 1621)
            road = self.traci.vehicle.getRoadID(vehicle_id)
            if not road.startswith(":") and road not in self.traci.vehicle.getRoute(vehicle_id):
                # Left in the oncoming lane: it is held still and steered back
                # only when SUMO confirms the move is safe (engine supervises).
                self.engine.rejoin_own_lane(vehicle_id)
        except self.traci.exceptions.TraCIException:
            pass
        record["status"] = "released"

    def request_unit(self, kind: str, role: str, stop: dict, response: bool = True, target: str = "", immediate: bool = False) -> None:
        aid_after = FIRE_MUTUAL_AID_AFTER_SECONDS if role in ("fire_suppression", "fire_attack", "fire_support") else MUTUAL_AID_AFTER_SECONDS
        self.unit_requests.append({"kind": kind, "role": role, "stop": stop, "response": response, "target": target,
                                   "unit": "", "since": self.now, "aid_after": aid_after, "immediate": immediate or not self.phones, "call": None, "retry_at": -1.0,
                                   # The City Brain's part (external decisions): which ask this is, what the twin saw when it asked, the answer.
                                   "id": f"{self.id}-R{len(self.unit_requests) + 1}", "ask": 0, "asked_with": None, "waiting": False, "asked_at": 0.0,
                                   "aid_allowed": False, "decision": None, "declined": False, "own": False})

    def _dispatch_request(self, request: dict, unit) -> None:
        location = (self.location.get("sx", NET.half_x), self.location.get("sy", NET.half_y))
        lights = {"police": 1, "ambulance": 1, "fire": 1 | 16, "tow": 8 | 16, "utility": 8 | 16, "garbage": 8}.get(request["kind"], 1)
        if request["kind"] not in ("tow", "garbage") and self.engine.fleet.can_stage_from_bay(unit, request["stop"], location):
            self.engine.fleet.stage_from_bay(unit, request["stop"], self.id, self.now, on_scene_lights=lights)
            self.note(f"{unit.id} works the scene from its station bay next door (crew on foot)")
        else:
            self.engine.fleet.dispatch(unit, request["stop"], self.id, self.now, response=request["response"], on_scene_lights=lights)
        request["unit"] = unit.id
        self.units[unit.id] = {"role": request["role"], "kind": request["kind"], "stop": request["stop"],
                               "target": request.get("target", ""), "since": self.now, "near_since": -1.0}
        self.note(f"{unit.id} dispatched ({request['role']})")

    def _service_unit_requests(self) -> None:
        location = (self.location.get("sx", NET.half_x), self.location.get("sy", NET.half_y))
        self._step_calls()
        for request in self.unit_requests:
            if request["unit"] or request["call"] is not None:
                continue
            busy = set(self.units)
            if request["kind"] == "tow":
                # A tow that already left with one wreck may come back for the next one once it is free again.
                busy = {unit_id for unit_id in self.units if getattr(self.engine.fleet.units.get(unit_id), "incident_id", "") == self.id}
            unit = self.engine.fleet.select_unit(request["kind"], location, busy)
            waited = self.now - float(request.get("since", self.now)) >= float(request.get("aid_after", MUTUAL_AID_AFTER_SECONDS))
            if request["immediate"] or self.resolve_requested:
                # Operator dispatches and scheduled rounds need no phone call.
                if unit is None and waited:
                    unit = self.engine.fleet.call_mutual_aid(request["kind"], location, self.now)
                    if unit is not None:
                        self.note(f"No local {request['kind']} unit free; mutual-aid {unit.id} called in from outside the city")
                if unit is not None:
                    self._dispatch_request(request, unit)
                continue
            aid_allowed = waited and self.now >= request["retry_at"]
            if self.engine.external_decisions() and not request["own"]:
                go, unit = self._brain_choice(request, unit, aid_allowed)
                if not go:
                    continue
            else:
                request["waiting"] = False
                if unit is None and not aid_allowed:
                    continue                # nobody is phoned until some facility has a vehicle to send
            if unit is not None:
                unit.reserved_by = self.id
            self._queue_call(request, unit)

    # -- the City Brain's decisions ------------------------------------------------------

    def _brain_choice(self, request: dict, local_unit, aid_allowed: bool) -> tuple[bool, object]:
        """Who answers this emergency call, when the City Brain decides. The twin asks only at the moments its own dispatcher
        would act (a unit of the kind is free, or the wait for mutual aid is over) and asks again only when that changes; the
        call is queued with the Brain's unit. Returns (queue the call now, unit or None for mutual aid)."""
        decision = request["decision"]
        if decision is not None:
            request["decision"] = None
            request["waiting"] = False
            action = str(decision.get("action", ""))
            if action == "unit":
                unit = self.engine.fleet.units.get(str(decision.get("unit", "")))
                if unit is not None and unit.kind == request["kind"] and unit.is_available and unit.id not in self.units:
                    return True, unit
                self.note(f"{decision.get('unit')} chosen by the City Brain is no longer free; the Brain is asked again")
                request["asked_with"] = None
                return False, None
            if action == "mutual_aid" and aid_allowed:
                return True, None
            if action == "decline":
                request["declined"] = True
                self.note(f"The City Brain declined the {request['role'].replace('_', ' ')} request: {str(decision.get('reason', ''))[:120]}")
            return False, None                    # hold: asked again when the twin's view of the fleet changes
        if request["declined"] or (local_unit is None and not aid_allowed):
            return False, None
        if request["waiting"]:
            if time.monotonic() - request["asked_at"] < BRAIN_ANSWER_SECONDS:
                return False, None
            request["waiting"] = False
            request["own"] = True
            self.note("No answer from the City Brain in 10 s: the twin's own dispatcher answers this call")
            return True, local_unit
        view = (local_unit.id if local_unit is not None else "", aid_allowed)
        if request["asked_with"] == view:
            return False, None
        request["ask"] += 1
        request["asked_with"] = view
        request["aid_allowed"] = aid_allowed
        request["waiting"] = True
        request["asked_at"] = time.monotonic()
        return False, None

    def receive_decisions(self, decisions: list) -> str:
        """Answers from the City Brain: [{request, ask, action: unit|mutual_aid|hold|decline, unit, reason}]."""
        results = []
        by_id = {request["id"]: request for request in self.unit_requests}
        for value in decisions:
            decision = value if isinstance(value, dict) else {}
            request = by_id.get(str(decision.get("request", "")))
            if request is None:
                results.append(f"{decision.get('request')}: unknown request")
            elif request["unit"] or request["call"] is not None:
                results.append(f"{request['id']}: already answered")
            elif not request["waiting"] or int(decision.get("ask", request["ask"])) != request["ask"]:
                results.append(f"{request['id']}: not waiting for this answer")
            else:
                request["decision"] = decision
                results.append(f"{request['id']}: {decision.get('unit') or decision.get('action')}")
        return "; ".join(results)

    def dispatch_requests_public(self) -> list[dict]:
        location = (self.location.get("sx", NET.half_x), self.location.get("sy", NET.half_y))
        return [{"id": request["id"], "ask": request["ask"], "kind": request["kind"], "role": request["role"], "aid_allowed": request["aid_allowed"],
                 "location": {"x": round(location[0] - NET.half_x, 3), "z": round(location[1] - NET.half_y, 3)}, "waiting_s": round(self.now - request["since"], 1)}
                for request in self.unit_requests if request["waiting"] and request["decision"] is None]

    # -- emergency phone calls ---------------------------------------------------------

    def _pick_caller(self) -> str:
        """A driver who is out of the vehicle (not injured), else a witness."""
        drivers = [vehicle_id for vehicle_id, record in self.participants.items()
                   if record.get("status") not in ("released", "towed", "coasting") and not record.get("trapped")]
        candidates = drivers or ["bystander"]
        load = lambda who: sum(1 for call in self.calls if call["caller"] == who and call["state"] in ("queued", "ringing", "talking"))
        return min(candidates, key=load)

    def _queue_call(self, request: dict, unit) -> None:
        caller = self._pick_caller()
        facility = unit.depot.get("label", unit.depot.get("id", request["kind"])) if unit is not None else "Regional mutual-aid control"
        call = {"id": f"{self.id}-C{len(self.calls) + 1}", "caller": caller, "facility": facility, "kind": request["kind"], "role": request["role"],
                "unit": unit.id if unit is not None else "", "aid": unit is None, "state": "queued", "queued_at": round(self.now, 1), "started_at": -1.0,
                "order": len(self.calls),
                "ring_s": round(self.call_rng.uniform(*CALL_RING_SECONDS), 1), "talk_s": round(self.call_rng.uniform(*CALL_TALK_SECONDS), 1)}
        request["call"] = call
        self.calls.append(call)
        self._call_requests[call["id"]] = request
        self.callers.setdefault(caller, {"ready": False, "since": self.now})

    def caller_label(self, caller: str) -> str:
        return "A passer-by" if caller == "bystander" else f"The driver of {caller}"

    def _caller_ready(self, caller: str) -> bool:
        record = self.callers.get(caller, {})
        if caller in self.ready_callers and not record.get("ready"):
            record["ready"] = True
        fallback = CALLER_READY_SILENT_SECONDS if self.engine.fleet.godot_silent(self.now) else CALLER_READY_LIVE_SECONDS
        return bool(record.get("ready")) or self.now - float(record.get("since", self.now)) >= fallback or self.resolve_requested

    def _step_calls(self) -> None:
        for call in self.calls:
            state = call["state"]
            if state == "queued":
                if not self._caller_ready(call["caller"]):
                    continue
                mine = [other for other in self.calls if other["caller"] == call["caller"]]
                if any(other["state"] in ("ringing", "talking") for other in mine):
                    continue
                queued = [other for other in mine if other["state"] == "queued"]
                if min(queued, key=lambda other: other["order"]) is not call:
                    continue
                if self.resolve_requested:
                    call["ring_s"], call["talk_s"] = 0.3, 0.3
                call["state"], call["started_at"] = "ringing", round(self.now, 1)
                self.note(f"{self.caller_label(call['caller'])} called {call['facility']}")
                self.engine.events.push(self.now, {"kind": "phone_call", "incident": self.id, "caller": call["caller"], "facility": call["facility"], "state": "ringing"})
            elif state == "ringing" and self.now - call["started_at"] >= call["ring_s"]:
                call["state"], call["answered_at"] = "talking", round(self.now, 1)
            elif state == "talking" and self.now - call["answered_at"] >= call["talk_s"]:
                self._finish_call(call)

    def _finish_call(self, call: dict) -> None:
        request = self._call_requests.pop(call["id"], None)
        call["state"] = "done"
        self.note(f"{self.caller_label(call['caller'])} hung up on {call['facility']}")
        self.engine.events.push(self.now, {"kind": "phone_call", "incident": self.id, "caller": call["caller"], "facility": call["facility"], "state": "done"})
        if request is None:
            return
        location = (self.location.get("sx", NET.half_x), self.location.get("sy", NET.half_y))
        if call["aid"]:
            unit = self.engine.fleet.call_mutual_aid(request["kind"], location, self.now)
            if unit is None:
                self.note(f"{call['facility']} has no unit to spare; the call will be repeated")
                request["call"], request["retry_at"] = None, self.now + CALL_RETRY_SECONDS
                return
            self.note(f"No local {request['kind']} unit free; mutual-aid {unit.id} called in from outside the city")
        else:
            unit = self.engine.fleet.units[call["unit"]]
            unit.reserved_by = ""
        request["call"] = call
        self._dispatch_request(request, unit)

    def _cancel_calls(self) -> None:
        for call in self.calls:
            if call["state"] in ("queued", "ringing", "talking"):
                call["state"] = "cancelled"
                unit = self.engine.fleet.units.get(call["unit"])
                if unit is not None and unit.reserved_by == self.id:
                    unit.reserved_by = ""
        self._call_requests.clear()

    def _cleanup_overdue(self) -> bool:
        if self.in_phase() < CLEANUP_CONFIRM_LIMIT:
            return False
        self.note("Scene clearance not confirmed in time; road control reopens the lanes")
        return True

    def calls_public(self) -> list[dict]:
        # Kept small: the whole city state travels in one UDP packet.
        return [{key: call[key] for key in ("id", "caller", "facility", "kind", "unit", "state")} for call in self.calls[-8:]]

    def unit_status(self, unit_id: str) -> str:
        unit = self.engine.fleet.units.get(unit_id)
        return unit.status if unit else ""

    def units_on_scene(self, role: str | None = None) -> list[str]:
        return [unit_id for unit_id, record in self.units.items() if (role is None or record["role"] == role) and self.unit_status(unit_id) == "on_scene"]

    def maintain_block(self, snapshot: dict) -> None:
        """Keeps the scene a contiguous block in the closed lane:
        * a unit stopped right behind a scene vehicle is on scene;
        * an on-scene unit closes any gap that opens ahead of it;
        * the closure's extent and its no-overtake set follow the block."""
        edge = self.location.get("edge", "")
        if not edge or getattr(self, "junction", ""):
            return
        scene_ids = {vehicle_id for vehicle_id, record in self.participants.items() if record.get("status") not in ("released", "towed")}
        unit_vehicles = {}
        for unit_id in self.units:
            unit = self.engine.fleet.units.get(unit_id)
            if unit is not None and unit.vehicle_id:
                unit_vehicles[unit.vehicle_id] = unit
                if unit.status == "on_scene":
                    scene_ids.add(unit.vehicle_id)
        for vehicle_id, unit in unit_vehicles.items():
            data = snapshot.get(vehicle_id)
            if data is None or data["road"] != edge:
                continue
            try:
                leader = self.traci.vehicle.getLeader(vehicle_id, 12.0)
            except self.traci.exceptions.TraCIException:
                continue
            record = self.units[unit.id]
            if self._stop_beyond_block(record, snapshot):
                # Heading for a slot ahead of the wrecks (a tow): the flagger
                # waves it past; it never stops short behind the scene.
                continue
            if unit.status == "en_route" and leader is not None and leader[0] not in scene_ids:
                self._arrive_from_queue(unit, record, data, leader[0], snapshot)
                continue
            if leader is None or leader[0] not in scene_ids:
                continue
            if unit.status == "en_route" and data["speed"] < 0.1 and leader[1] < 4.0:
                if record.get("adjacent_since", -1.0) < 0.0:
                    record["adjacent_since"] = self.now
                elif self.now - record["adjacent_since"] >= 2.0:
                    self.engine.fleet.arrive_in_place(unit, self.now)
                    self.note(f"{unit.id} on scene")
            elif unit.status == "on_scene" and leader[1] > 3.2 and data["speed"] < 0.1:
                # Close up behind the block (the vehicle ahead left).
                try:
                    self.engine.fleet._clear_stops(vehicle_id)
                    target = snapshot[vehicle_id]["lane_position"] + leader[1] - 1.8
                    self.traci.vehicle.setStop(vehicle_id, edge, pos=target, laneIndex=0, duration=100000.0)
                except self.traci.exceptions.TraCIException:
                    pass
        # The block is the wrecks plus the on-scene units contiguous with them;
        # a unit that stopped further back (crew walked in) is not part of it,
        # so traffic queued between stays in the flagger's queue.
        block = {vehicle_id for vehicle_id in scene_ids if vehicle_id not in unit_vehicles}
        grown = True
        while grown:
            grown = False
            for vehicle_id in list(block):
                # Ahead: a unit in its slot just beyond the wrecks (a tow).
                try:
                    ahead = self.traci.vehicle.getLeader(vehicle_id, 6.0)
                except self.traci.exceptions.TraCIException:
                    ahead = None
                if ahead is not None and ahead[0] in scene_ids and ahead[0] not in block:
                    block.add(ahead[0])
                    grown = True
            for vehicle_id in scene_ids - block:
                try:
                    leader = self.traci.vehicle.getLeader(vehicle_id, 6.0)
                except self.traci.exceptions.TraCIException:
                    continue
                if leader is not None and leader[0] in block:
                    block.add(vehicle_id)
                    grown = True
        start, end = math.inf, -math.inf
        for vehicle_id in block:
            data = snapshot.get(vehicle_id)
            if data is None or data["road"] != edge:
                continue
            if self.engine.road._off_route(vehicle_id, data):
                # Facing the wrong way (head-on wreck): body beyond its front.
                start = min(start, data["lane_position"] - 0.5)
                end = max(end, data["lane_position"] + data["length"] + 0.5)
            else:
                start = min(start, data["lane_position"] - data["length"] - 0.5)
                end = max(end, data["lane_position"] + 0.5)
        if start < end:
            stay = {vehicle_id for vehicle_id, unit in unit_vehicles.items() if float(self.units[unit.id]["stop"].get("pos", 0.0)) < start + 1.0}
            self.engine.road.set_extent(self.id, edge, start, end, stay)
        self.scene["flagger"] = self.engine.road.flagger_public(self.id)

    def _tow_progressing(self, stuck_after: float = TOW_STUCK_SECONDS) -> bool:
        """An assigned tow that is still on its way (not stuck) is waited for:
        the escorted drive-away is only for a recovery that cannot arrive."""
        for unit_id, record in self.units.items():
            if record["role"] != "recovery":
                continue
            unit = self.engine.fleet.units.get(unit_id)
            if unit is None:
                continue
            if unit.status in ("mobilizing", "inserting"):
                return True
            data = self.engine.last_snapshot.get(unit.vehicle_id)
            if unit.status == "en_route" and data is not None and data["waiting"] < stuck_after:
                return True
        return False

    def _stop_beyond_block(self, record: dict, snapshot: dict) -> bool:
        edge = self.location.get("edge", "")
        stop = record.get("stop", {})
        if stop.get("edge") != edge:
            return False
        fronts = [snapshot[vehicle_id]["lane_position"] for vehicle_id, participant in self.participants.items()
                  if participant.get("status") not in ("released", "towed") and snapshot.get(vehicle_id, {}).get("road") == edge]
        return bool(fronts) and float(stop.get("pos", 0.0)) > max(fronts) + 1.0

    def _arrive_from_queue(self, unit, record: dict, data: dict, ahead: str, snapshot: dict) -> None:
        stop_pos = float(record["stop"].get("pos", 0.0))
        queued = data["speed"] < 0.1 and snapshot.get(ahead, {}).get("speed", 1.0) < 0.1 and 0.0 <= stop_pos - data["lane_position"] <= QUEUED_ARRIVAL_METRES
        if not queued:
            record["queued_since"] = -1.0
            return
        if record.get("queued_since", -1.0) < 0.0:
            record["queued_since"] = self.now
        elif self.now - record["queued_since"] >= QUEUED_ARRIVAL_SECONDS:
            self.engine.fleet.arrive_in_place(unit, self.now)
            self.note(f"{unit.id} held in the queue; crew continues to the scene on foot")

    def _watch_units(self, snapshot: dict) -> None:
        """A unit stuck in queue near its stop is declared on scene in place."""
        if not getattr(self, "junction", "") and self.location.get("edge"):
            # Midblock scenes use maintain_block: queueing units are never on
            # scene until they reach the block itself.
            return
        for unit_id, record in self.units.items():
            unit = self.engine.fleet.units.get(unit_id)
            if unit is None or unit.status != "en_route" or unit.vehicle_id not in snapshot:
                continue
            data = snapshot[unit.vehicle_id]
            stop = record["stop"]
            target = stop.get("xy")
            if target is None:
                continue
            fx, fy = data["front"]
            near = math.hypot(fx - target[0], fy - target[1]) <= UNIT_NEAR_SCENE_METRES
            if near and data["speed"] < 0.2:
                if record["near_since"] < 0.0:
                    record["near_since"] = self.now
                elif self.now - record["near_since"] >= UNIT_NEAR_SCENE_WAIT:
                    self.engine.fleet.arrive_in_place(unit, self.now)
                    if record.get("role") == "recovery":
                        record["staged"] = True
                        self.note(f"{unit_id} staged at the police closure; awaiting a protected recovery manoeuvre")
                    else:
                        self.note(f"{unit_id} on scene (stopped short of its planned position)")
            else:
                record["near_since"] = -1.0

    # (A mutual-aid unit that has driven out of the city has left too.)
    DEPARTED_STATUSES = ("returning", "entering_depot", "garaged", "patrol", "stood_down")

    def start_wrap_up(self) -> None:
        """Crews that finished work are released and given time to pack up and drive off before the incident closes, so a scene is
        never declared resolved with the units still standing in the lane."""
        self.release_units()
        self.set_phase("cleanup")

    def wrap_up_done(self) -> bool:
        """True once every unit of this incident has left its stop (or after a generous wait)."""
        for unit_id in self.units:
            unit = self.engine.fleet.units.get(unit_id)
            if unit is not None and unit.status not in self.DEPARTED_STATUSES and unit.status != "garaged":
                return self.in_phase() >= 75.0
        return self.in_phase() >= 2.0

    def wrap_up_done_since(self, since: float) -> bool:
        """Every unit has left its stop (checked from the moment the lanes reopened), or a generous wait is over."""
        for unit_id in self.units:
            unit = self.engine.fleet.units.get(unit_id)
            if unit is not None and unit.status not in self.DEPARTED_STATUSES:
                return self.now - since >= 75.0
        return True

    def recall_unit(self, unit_id: str) -> str:
        """A partner layer stands one of this incident's units down: it goes home now, and the call it answered is open again, so the
        scene is not left waiting for a unit that has left (another unit is sought, or the deciding layer asked again)."""
        unit = self.engine.fleet.units.get(unit_id)
        if unit is None or unit_id not in self.units:
            return f"{unit_id} is not working {self.id}"
        record = self.units.pop(unit_id)
        if unit.incident_id == self.id:
            self.engine.fleet.release(unit, self.now)
        for request in self.unit_requests:
            if request["unit"] == unit_id:
                request.update({"unit": "", "call": None, "since": self.now, "retry_at": -1.0, "waiting": False, "asked_with": None,
                                "decision": None, "declined": False, "own": False})
        self.note(f"{unit_id} recalled ({record['role'].replace('_', ' ')}); its call is open again")
        return f"{unit_id} recalled from {self.id}"

    def release_units(self) -> None:
        for unit_id in list(self.units):
            unit = self.engine.fleet.units.get(unit_id)
            if unit is not None and unit.incident_id == self.id:
                self.engine.fleet.release(unit, self.now)
        self._cancel_calls()
        for request in self.unit_requests:
            request["unit"] = request["unit"] or "cancelled"

    def step(self, snapshot: dict) -> None:
        raise NotImplementedError

    def request_resolve(self) -> None:
        if not self.resolve_requested:
            self.resolve_requested_at = self.now
        self.resolve_requested = True
        self.note("Operator requested immediate resolution")

    def force_close(self, reason: str) -> None:
        """Last resort when even an ordered clearance cannot finish (no unit can reach the scene): every vehicle and unit is
        released, the road reopened and the incident closed, with the reason in its timeline."""
        self.note(reason)
        for vehicle_id, record in list(self.participants.items()):
            if record.get("status") in ("released", "towed"):
                continue
            if self.keeps_wreck(record):
                # A crash wreck never drives on: it is cleared, not released.
                self.clear_wreck(vehicle_id)
            else:
                self.release_vehicle(vehicle_id)
        self.release_units()
        self.engine.road.release(self.id)
        junction = getattr(self, "junction", "")
        if junction:
            self.engine.road.release_junction(junction)
        self.set_phase("resolved")

    def keeps_wreck(self, record: dict) -> bool:
        """True for a participant that must never be released to drive (a crash wreck nobody may drive)."""
        return False

    def acknowledge(self, action: str, command: dict) -> str:
        if action == "fire_attack_ready":
            ready = self.scene.setdefault("fire_attack_ready_units", [])
            unit_id = str(command.get("unit", ""))
            if unit_id and unit_id not in ready:
                ready.append(unit_id)
            return "ok"
        if action == "scene_cleanup_complete":
            self.scene["cleanup_complete"] = True
            return "ok"
        if action == "caller_ready":
            who = str(command.get("caller", ""))
            self.ready_callers.add(who)
            if who in self.callers:
                self.callers[who]["ready"] = True
            return "ok"
        return "ignored"

    def public(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title, "category": self.category,
            "phase": self.phase, "severity": self.severity, "created": round(self.created, 1),
            "location": {key: value for key, value in self.location.items() if key not in ("sx", "sy")},
            "participants": [dict(record, id=vehicle_id) for vehicle_id, record in self.participants.items()],
            "units": [{"unit": unit_id, "role": record["role"], "kind": record["kind"], "status": self.unit_status(unit_id)} for unit_id, record in self.units.items()],
            "impact": self.impact, "scene": self.scene, "timeline": self.timeline[-14:],
            "calls": self.calls_public(), "callers": {who: {"ready": bool(record.get("ready"))} for who, record in self.callers.items()},
            "label": str(self.params.get("label", "")), "dispatch_requests": self.dispatch_requests_public(),
        }

    def finished(self) -> bool:
        return self.phase == "resolved"


# ---------------------------------------------------------------------------------
# Collisions
# ---------------------------------------------------------------------------------

class CrashIncident(Incident):
    """Shared impact → rest → scene → response → cleanup flow."""

    category = "collision"

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.bodies: dict[str, Body] = {}
        self.boxes_at_impact: dict[str, Box] = {}
        self.creeping: dict[str, Box] = {}
        # Civilians an officer waved through the held junction to clear a recovery slot -> the approach they left.
        self.waved: dict[str, str] = {}
        self.junction = ""
        self.closed_edges: list[str] = []
        self.report_done_at = -1.0
        self.treatment_done_at = -1.0

    # Subclasses implement select() → bool and choreograph(snapshot) → bool (impact happened).

    def select(self, snapshot: dict, relaxed: bool) -> bool:
        raise NotImplementedError

    def choreograph(self, snapshot: dict) -> bool:
        raise NotImplementedError

    def stage(self, snapshot: dict) -> bool:
        """Brings the vehicles this collision needs onto an empty street (see Incident staging); False when no street fits now."""
        return False

    def first_contact(self, subjects: list[str], snapshot: dict) -> bool:
        """Registers the first overlap between a choreographed vehicle and ANY
        vehicle (scripted target or a third party) as the impact."""
        for subject in subjects:
            subject_data = snapshot.get(subject)
            if subject_data is None:
                continue
            subject_box = vehicle_box(subject_data)
            for other, other_data in snapshot.items():
                if other == subject:
                    continue
                if abs(other_data["front"][0] - subject_data["front"][0]) > 14.0 or abs(other_data["front"][1] - subject_data["front"][1]) > 14.0:
                    continue
                other_box = vehicle_box(other_data)
                hit, normal, _depth = overlap(subject_box, other_box)
                if hit:
                    if other not in self.participants:
                        self.participants[other] = {"role": "struck"}
                        try:
                            self.traci.vehicle.setSpeedMode(other, 0)
                            self.traci.vehicle.setLaneChangeMode(other, 0)
                        except self.traci.exceptions.TraCIException:
                            pass
                    for vehicle_id in list(self.participants):
                        if vehicle_id not in (subject, other):
                            # A choreographed vehicle not involved in the
                            # contact goes back to normal driving.
                            self.release_vehicle(vehicle_id)
                            self.participants.pop(vehicle_id, None)
                    self.register_impact(subject, other, snapshot, subject_box, other_box, normal)
                    return True
        return False

    def abort_choreography(self) -> None:
        # Hand participants back with a firm but normal deceleration so a car
        # that was being sped up never arrives at a queue at choreography speed.
        for vehicle_id in list(self.participants):
            try:
                speed = self.traci.vehicle.getSpeed(vehicle_id)
                self.release_vehicle(vehicle_id)
                if speed > 8.0:
                    self.traci.vehicle.slowDown(vehicle_id, 7.0, 2.0)
            except self.traci.exceptions.TraCIException:
                continue
        self.participants.clear()
        # Staged vehicles that were not used drive on as ordinary traffic; the next attempt stages new ones.
        self.staged = []

    def step(self, snapshot: dict) -> None:
        if self.resolve_requested and self.phase in ("arming", "approach"):
            self.abort_choreography()
            self.note("Cancelled before impact")
            self.set_phase("resolved")
            return
        if self.phase == "arming":
            relaxed = self.in_phase() >= ARM_RELAX_SECONDS
            if self.select(snapshot, relaxed):
                self.staged = []
                self.set_phase("approach")
                self.engine.events.push(self.now, {"kind": "incident_armed", "incident": self.id, "participants": list(self.participants)})
            elif not self.params.get("vehicle") and self._staging_due(snapshot) and self.stage(snapshot):
                self.note("Staging the vehicles for this collision")
            elif self.now - self.created >= ARM_GIVE_UP_SECONDS and not any(self.params.get(key) for key in ("vehicle", "junction")):
                self.abort_choreography()
                self.note("No vehicles in the city could make this collision safely; the trigger was withdrawn")
                self.engine.events.push(self.now, {"kind": "incident_withdrawn", "incident": self.id, "reason": "no_safe_geometry"})
                self.set_phase("resolved")
                return
            elif self.in_phase() >= ARM_FALLBACK_SECONDS:
                pinned = [key for key in ("vehicle", "junction") if self.params.get(key)]
                if pinned and self.now - self.created >= ARM_UNPIN_SECONDS:
                    released = ", ".join(str(self.params.pop(key)) for key in pinned)
                    self.note(f"{released} never offered a safe geometry; staging at the nearest feasible location instead")
                else:
                    self.note("No safe geometry for this collision type yet; still searching with relaxed constraints")
                self.phase_since = self.now - ARM_RELAX_SECONDS
        elif self.phase == "approach":
            if any(vehicle_id not in snapshot for vehicle_id in self.participants):
                self.abort_choreography()
                self.set_phase("arming")
            elif self.choreograph(snapshot):
                self.set_phase("sliding")
            elif getattr(self, "choreography_failed", False):
                self.choreography_failed = False
                self.abort_choreography()
                self.set_phase("arming")
            elif self.in_phase() >= CHOREOGRAPHY_TIMEOUT:
                self.abort_choreography()
                self.note("Participants diverged before contact; selecting new vehicles")
                self.set_phase("arming")
        elif self.phase == "sliding":
            self._step_slide(snapshot)
        elif self.phase in ("responding", "working", "cleanup"):
            self._step_creep(snapshot)
            self._step_scene(snapshot)

    # -- impact -----------------------------------------------------------------------

    def register_impact(self, first: str, second: str, snapshot: dict, box_a: Box, box_b: Box, normal: tuple[float, float]) -> None:
        data_a, data_b = snapshot[first], snapshot[second]
        body_a = Body.for_vehicle(first, data_a["length"], data_a["width"], data_a["speed"], data_a["angle"])
        body_b = Body.for_vehicle(second, data_b["length"], data_b["width"], data_b["speed"], data_b["angle"])
        contact = contact_point(box_a, box_b)
        delta_v = resolve_impact(body_a, box_a, body_b, box_b, normal, contact)
        closing = max(data_a["speed"], data_b["speed"])
        self.severity = "severe" if delta_v >= 6.0 else ("moderate" if delta_v >= 3.0 else "minor")
        self.delta_v = delta_v
        self.bodies = {first: body_a, second: body_b}
        self.boxes_at_impact = {first: box_a, second: box_b}
        # A wreck inside a junction can never be re-seated legally in SUMO, so
        # it is always recovered by a tow truck rather than driven off.
        in_junction = data_a["road"].startswith(":") or data_b["road"].startswith(":")
        for vehicle_id, box in ((first, box_a), (second, box_b)):
            record = self.participants.setdefault(vehicle_id, {})
            record.update({
                "damage_area": damage_zone(box, contact), "level": round(min(1.0, delta_v / 9.0 + 0.15), 2),
                "status": "wreck", "drivable": self.severity == "minor" and not in_junction, "injured": self.severity != "minor",
                # In a severe crash the first vehicle's driver stays belted in for the paramedics; everyone else walks out.
                "trapped": self.severity == "severe" and vehicle_id == first,
                "impact_speed": round(snapshot[vehicle_id]["speed"], 2),
            })
            try:
                # Freeze the SUMO bodies at the contact pose; the slide is the
                # bounded pose offset streamed to Godot.
                self.traci.vehicle.setSpeedMode(vehicle_id, 0)
                self.traci.vehicle.setLaneChangeMode(vehicle_id, 0)
                self.traci.vehicle.setSpeed(vehicle_id, 0.0)
            except self.traci.exceptions.TraCIException:
                pass
        self.impact = {
            "t": round(self.now, 2), "point": godot_xy(*contact), "speed": round(closing, 2), "delta_v": round(delta_v, 2),
            "vehicles": [first, second], "normal": [round(normal[0], 3), round(normal[1], 3)],
        }
        self.location.update({"x": godot_xy(*contact)[0], "z": godot_xy(*contact)[1], "sx": contact[0], "sy": contact[1]})
        self.engine.events.push(self.now, {"kind": "impact", "incident": self.id, "point": self.impact["point"], "vehicles": [first, second], "delta_v": round(delta_v, 2), "severity": self.severity})
        self.note(f"Impact at {closing * 3.6:.0f} km/h ({self.severity})")

    def _step_slide(self, snapshot: dict) -> None:
        dt = self.engine.step_length
        for vehicle_id, body in self.bodies.items():
            previous = (body.dx, body.dy, body.dyaw)
            body.step(dt)
            if self._slide_blocked(vehicle_id, snapshot):
                # A sliding wreck stops against any third vehicle instead of
                # passing through it.
                body.dx, body.dy, body.dyaw = previous
                body.vx = body.vy = body.spin = 0.0
                body.resting = True
            self.engine.pose_offsets[vehicle_id] = [round(body.dx, 3), round(body.dy, 3), round(body.dyaw, 4)]
            try:
                self.traci.vehicle.setSpeed(vehicle_id, 0.0)
            except self.traci.exceptions.TraCIException:
                pass
        if all(body.resting for body in self.bodies.values()):
            self._settle(snapshot)

    def _slide_blocked(self, vehicle_id: str, snapshot: dict) -> bool:
        moved = self._rest_box(vehicle_id)
        for other_id, other in snapshot.items():
            if other_id in self.bodies:
                continue
            if abs(other["front"][0] - moved.x) > 12.0 or abs(other["front"][1] - moved.y) > 12.0:
                continue
            hit, _normal, depth = overlap(moved, vehicle_box(other))
            if hit and depth > 0.02:
                return True
        return False

    def _rest_box(self, vehicle_id: str) -> Box:
        box = self.boxes_at_impact[vehicle_id]
        body = self.bodies[vehicle_id]
        return Box(box.x + body.dx, box.y + body.dy, box.angle + math.degrees(body.dyaw), box.length, box.width)

    def _settle(self, snapshot: dict) -> None:
        # Move SUMO bodies on normal lanes to their rest position along the lane
        # (the visual stays where it is: the offset shrinks by the same amount),
        # so queued traffic stops behind the real wreck, not its impact point.
        for vehicle_id, body in self.bodies.items():
            try:
                road = self.traci.vehicle.getRoadID(vehicle_id)
                if road.startswith(":") or road not in self.traci.vehicle.getRoute(vehicle_id):
                    # Never moveTo an opposite-driving body (SUMO corrupts the
                    # lane occupancy); it stays exactly where it came to rest.
                    continue
                hx, hy = heading_vector(snapshot[vehicle_id]["angle"])
                along = body.dx * hx + body.dy * hy
                lane = self.traci.vehicle.getLaneID(vehicle_id)
                lane_length = self.traci.lane.getLength(lane)
                position = self.traci.vehicle.getLanePosition(vehicle_id)
                if position - snapshot[vehicle_id]["length"] < 0.3:
                    # Its rear still straddles the junction lane: never moveTo
                    # a partially-occupying vehicle (SUMO asserts on it).
                    continue
                target = max(snapshot[vehicle_id]["length"] + 0.1, min(lane_length - 0.1, position + along))
                # Never move a body into the vehicle ahead or behind on its lane.
                for other_id, other in snapshot.items():
                    if other_id == vehicle_id or self.traci.vehicle.getLaneID(other_id) != lane:
                        continue
                    if other["road"] not in self.traci.vehicle.getRoute(other_id):
                        # Driving this lane the wrong way (a head-on partner):
                        # its body lies the other side of its front, never "behind".
                        continue
                    if other["lane_position"] > position and target > other["lane_position"] - other["length"] - 0.3:
                        target = min(target, other["lane_position"] - other["length"] - 0.3)
                    elif other["lane_position"] <= position and target - snapshot[vehicle_id]["length"] < other["lane_position"] + 0.3:
                        target = max(target, other["lane_position"] + snapshot[vehicle_id]["length"] + 0.3)
                target = max(snapshot[vehicle_id]["length"] + 0.1, min(lane_length - 0.1, target))
                moved = target - position
                if abs(moved) > 0.05:
                    self.traci.vehicle.moveTo(vehicle_id, lane, target)
                    body.dx -= hx * moved
                    body.dy -= hy * moved
                    self.boxes_at_impact[vehicle_id] = Box(self.boxes_at_impact[vehicle_id].x + hx * moved, self.boxes_at_impact[vehicle_id].y + hy * moved, self.boxes_at_impact[vehicle_id].angle, self.boxes_at_impact[vehicle_id].length, self.boxes_at_impact[vehicle_id].width)
                    # moveTo takes effect at SUMO's next step: the matching
                    # offset is published with that step's positions, never
                    # with this step's old ones (the wreck would jump back).
                    self.engine.pending_pose_offsets[vehicle_id] = [round(body.dx, 3), round(body.dy, 3), round(body.dyaw, 4)]
            except self.traci.exceptions.TraCIException:
                continue
        self._separate_junction_wrecks(snapshot)
        for vehicle_id in self.bodies:
            if vehicle_id not in self.creeping:
                self.hold_vehicle(vehicle_id)
        self._secure_scene(snapshot)
        self._plan_response()
        self.set_phase("responding")

    def _separate_junction_wrecks(self, snapshot: dict) -> None:
        """Wrecks stopped on lanes inside a junction become leaders of crossing traffic in SUMO, and SUMO's search along a column
        of leaders (run for every car queued behind them) can then never end: the whole city stops. So no wreck's SUMO body stays
        in a junction: each one creeps on along its own lane until it is wholly on its exit street,
        while its drawn wreck stays exactly where it came to rest (its pose offset follows the creep step by step). The scene
        (junction control, flaggers, the tow) is planned from the drawn wrecks, so nothing else changes."""
        self.creeping = {}
        inside: dict[str, list[tuple[float, str]]] = {}
        for vehicle_id in self.bodies:
            data = snapshot.get(vehicle_id)
            if data is None or not data["road"].startswith(":"):
                continue
            junction = data["road"][1:].rsplit("_", 1)[0]
            try:
                progress = self.traci.vehicle.getLanePosition(vehicle_id) / max(self.traci.lane.getLength(self.traci.vehicle.getLaneID(vehicle_id)), 0.1)
            except self.traci.exceptions.TraCIException:
                progress = 0.5
            inside.setdefault(junction, []).append((progress, vehicle_id))
        for entries in inside.values():
            # Even a single wreck body left on a junction lane can start that endless search (the queue behind it reaches the
            # crossing traffic's lanes): every one leaves.
            for _progress, vehicle_id in entries:
                self.creeping[vehicle_id] = self._rest_box(vehicle_id)
                try:
                    self.traci.vehicle.setSpeedMode(vehicle_id, 0)
                    self.traci.vehicle.setLaneChangeMode(vehicle_id, 0)
                    self.traci.vehicle.setSpeed(vehicle_id, JUNCTION_CREEP_SPEED)
                except self.traci.exceptions.TraCIException:
                    self.creeping.pop(vehicle_id, None)

    def _step_creep(self, snapshot: dict) -> None:
        for vehicle_id, rest in list(getattr(self, "creeping", {}).items()):
            data = snapshot.get(vehicle_id)
            if data is None:
                self.creeping.pop(vehicle_id)
                continue
            box = vehicle_box(data)
            body = self.bodies[vehicle_id]
            # The drawn wreck stays at rest: the offset is whatever separates it from where the SUMO body is now.
            self.boxes_at_impact[vehicle_id] = Box(box.x, box.y, box.angle, box.length, box.width)
            body.dx, body.dy = rest.x - box.x, rest.y - box.y
            body.dyaw = math.radians((rest.angle - box.angle + 180.0) % 360.0 - 180.0)
            self.engine.pose_offsets[vehicle_id] = [round(body.dx, 3), round(body.dy, 3), round(body.dyaw, 4)]
            if not data["road"].startswith(":") and data["lane_position"] - data["length"] >= 0.3:
                self.creeping.pop(vehicle_id)
                self.hold_vehicle(vehicle_id)
                continue
            try:
                leader = self.traci.vehicle.getLeader(vehicle_id, 12.0)
                blocked = leader is not None and leader[0] not in self.bodies and leader[1] < 2.0
                self.traci.vehicle.setSpeed(vehicle_id, 0.0 if blocked else JUNCTION_CREEP_SPEED)
            except self.traci.exceptions.TraCIException:
                continue

    def wreck_boxes(self) -> list[Box]:
        return [self._rest_box(vehicle_id) for vehicle_id in self.bodies]

    def _secure_scene(self, snapshot: dict) -> None:
        roads = {vehicle_id: snapshot.get(vehicle_id, {}).get("road", "") for vehicle_id in self.bodies}
        internal = [road for road in roads.values() if road.startswith(":")]
        if internal or self.junction:
            junction = self.junction or internal[0][1:].rsplit("_", 1)[0]
            self.junction = junction
            if junction in self.traci.trafficlight.getIDList():
                self.engine.road.take_junction(junction, "police", self.wreck_boxes(), self.now)
                self.note(f"Junction {junction} under police control; only paths physically clear of the wreck may move while apparatus stage")
            incoming = [edge for edge in self.traci.junction.getIncomingEdges(junction) if not edge.startswith(":")] if hasattr(self.traci.junction, "getIncomingEdges") else []
            self.engine.road.penalise_edges(self.id, incoming, 240.0)
            self.location.setdefault("junction", junction)
        settled_edge = False
        for vehicle_id, road in roads.items():
            if road and not road.startswith(":"):
                position = snapshot[vehicle_id]["lane_position"]
                length = snapshot[vehicle_id]["length"]
                if road not in self.traci.vehicle.getRoute(vehicle_id):
                    # Stopped facing the wrong way (a head-on in the oncoming
                    # lane): its body lies beyond its front along this lane.
                    self.engine.road.close_lane(self.id, road, position - 1.0, position + length + 1.0)
                else:
                    self.engine.road.close_lane(self.id, road, position - length - 1.0, position + 1.0)
                self.closed_edges.append(road)
                if not settled_edge:
                    # Where the wrecks came to rest, not where the manoeuvre
                    # began (an overtake can end in the oncoming lane).
                    self.location["edge"] = road
                    self.location["pos"] = round(position, 1)
                    settled_edge = True

    def _plan_response(self) -> None:
        stops = self.engine.scene_planner.stops_for(self, self.wreck_boxes())
        self.scene["planned_stops"] = stops
        police_count = 2 if self.junction or self.severity == "severe" else 1
        plan = [("police", "traffic_control")] + ([("police", "investigation")] if police_count > 1 else [])
        if self.severity != "minor":
            plan.append(("ambulance", "medical"))
        if self.severity == "severe" and getattr(self, "delta_v", 0.0) >= FIRE_RESPONSE_DELTA_V:
            # Fire crews come to a crash only when it is violent enough to crush
            # a cabin or split a tank (extrication, fuel); an ordinary severe
            # crash is police, ambulance and recovery.
            plan.append(("fire", "fire_safety"))
        non_drivable = [vehicle_id for vehicle_id, record in self.participants.items() if not record.get("drivable")]
        for wreck_id in non_drivable[:2]:
            plan.append(("tow", "recovery", wreck_id))
        plan = [(item[0], item[1], item[2] if len(item) > 2 else "") for item in plan]
        recovery_stops = self.engine.scene_planner.junction_recovery_stops(
            self.junction, [(wreck_id, self._rest_box(wreck_id)) for wreck_id in non_drivable[:2]]) if self.junction else []
        recovery_edges = {str(stop.get("edge", "")) for stop in recovery_stops}
        apparatus_stops = [stop for stop in stops if str(stop.get("edge", "")) not in recovery_edges] or stops
        recovery_index = 0
        for index, (kind, role, target) in enumerate(plan):
            if role == "recovery" and recovery_stops:
                stop = recovery_stops[min(recovery_index, len(recovery_stops) - 1)]
                recovery_index += 1
            elif self.junction:
                stop = apparatus_stops[index % len(apparatus_stops)] if apparatus_stops else {"edge": self.location.get("edge", ""), "pos": 60.0}
                if apparatus_stops and index >= len(apparatus_stops):
                    # A second unit on the same approach parks behind the first.
                    stop = dict(self.engine.scene_planner.stop(stop["edge"], float(stop["pos"]) - 9.0 * (index // len(apparatus_stops))))
            elif role == "recovery" and len(stops) > 1:
                recovery_index += 1
                stop = stops[min(recovery_index, len(stops) - 1)]
            else:
                stop = stops[0] if stops else {"edge": self.location.get("edge", ""), "pos": 30.0}
            self.request_unit(kind, role, stop, response=True, target=target)
        self.note(f"Response plan: {', '.join(role for _kind, role, _target in plan)}")

    # -- scene work --------------------------------------------------------------------

    def _step_scene(self, snapshot: dict) -> None:
        self._step_waved(snapshot)
        if self.junction:
            self.scene["junction_control"] = self.engine.road.junction_public(self.junction)
        self.maintain_block(snapshot)
        self._service_unit_requests()
        self._watch_units(snapshot)
        police = self.units_on_scene("traffic_control") + self.units_on_scene("investigation")
        if self.phase == "responding" and self.resolve_requested:
            # Operator resolution never waits for units: the same legal
            # clearing path runs now (drivers clear drivable cars, tows on
            # scene load the rest).
            self.set_phase("working")
        if self.phase == "responding" and police:
            self.set_phase("working")
            self.note("Police on scene: traffic control established")
        if self.phase == "working":
            if self.report_done_at < 0.0 and police:
                self.report_done_at = self.now + POLICE_REPORT_SECONDS
            medical_needed = any(record.get("injured") for record in self.participants.values())
            if medical_needed and self.treatment_done_at < 0.0 and self.units_on_scene("medical"):
                self.treatment_done_at = self.now + TREATMENT_SECONDS
                self.note("Paramedics treating occupants")
            report_done = self.report_done_at >= 0.0 and self.now >= self.report_done_at
            treatment_done = not medical_needed or (self.treatment_done_at >= 0.0 and self.now >= self.treatment_done_at)
            # Tows with work still to do here (one that already left with a wreck no longer holds the box open, nor
            # keeps the next one from having the junction held for its recovery).
            recovery_units = [unit_id for unit_id, unit in self.units.items() if unit.get("role") == "recovery"
                              and getattr(self.engine.fleet.units.get(unit_id), "incident_id", "") == self.id
                              and not getattr(self.engine.fleet.units.get(unit_id), "cargo", "")]
            recovery_staged = not recovery_units or all(self.unit_status(unit_id) == "on_scene" for unit_id in recovery_units)
            if self.junction and report_done and treatment_done and recovery_staged:
                # Once apparatus is physically staged, recovery owns the box.
                # No civilian path reopens until Godot confirms that people,
                # wrecks, cones and debris have all been removed.
                self.engine.road.hold_junction(self.junction, self.now + 2.0)
                self.scene["junction_control"] = self.engine.road.junction_public(self.junction)
            if treatment_done and medical_needed and not self.scene.get("patient_transport"):
                self.scene["patient_transport"] = True
                for unit_id in self.units_on_scene("medical"):
                    self.note(f"{unit_id} transporting patient to hospital")
                    unit = self.engine.fleet.units[unit_id]
                    unit.response = True
                    self.engine.fleet.release(unit, self.now, keep_response=True)
            # Recovery follows investigation and patient care. A tow can be
            # staged nearby, but no operator approaches and no winch starts
            # while either prerequisite is unfinished.
            self._step_wrecks(report_done and treatment_done, False)
            if self.resolve_requested:
                self._force_clear()
            if all(record.get("status") in ("released", "towed") for record in self.participants.values()):
                self.set_phase("cleanup")
        if self.phase == "cleanup":
            if not self.scene.get("cleanup_started"):
                self.scene["cleanup_started"] = True
                self.scene["cleanup_complete"] = False
                self.release_units()
                self.note("Vehicles recovered; crews collecting debris and boarding before traffic is released")
            if not self.scene.get("lanes_reopened") and (self.scene.get("cleanup_complete") or (self.engine.fleet.godot_silent(self.now) and self.in_phase() >= 5.0) or self._cleanup_overdue()):
                self.engine.road.release(self.id)
                if self.junction:
                    self.engine.road.release_junction(self.junction)
                self.scene["lanes_reopened"] = True
                self.scene["reopened_at"] = self.now
                self.note("Scene physically empty; lanes reopened")
            if self.scene.get("lanes_reopened") and (self.wrap_up_done_since(float(self.scene.get("reopened_at", self.now)))):
                self.set_phase("resolved")

    def _step_wrecks(self, report_done: bool, scene_secured: bool = False) -> None:
        # Frontmost wreck first: the tow waits ahead of the scene, so the one
        # nearest to it is winched first and no wreck is dragged through
        # another on its way to the flatbed.
        snapshot = self.engine.last_snapshot
        ordered = sorted(self.participants.items(), key=lambda item: -snapshot.get(item[0], {}).get("lane_position", 0.0))
        for vehicle_id, record in ordered:
            status = record.get("status")
            if status == "wreck" and record.get("drivable") and report_done:
                record["status"] = "driver_returning"
                record["since"] = self.now
                self.note(f"{vehicle_id} cleared to drive away")
            elif status == "driver_returning":
                if record.get("driver_ready") or (self.engine.fleet.godot_silent(self.now) and self.now - record["since"] >= DRIVER_RETURN_TIMEOUT) or self.now - record["since"] >= DRIVER_RETURN_LIVE_LIMIT:
                    if self._clear_to_drive(vehicle_id):
                        self.release_vehicle(vehicle_id)
                    else:
                        record["status"] = "wreck"
                        record["drivable"] = False
                        if not any(request["kind"] == "tow" and request["unit"] != "cancelled" for request in self.unit_requests):
                            self.note(f"{vehicle_id} cannot be driven clear safely; recovery requested")
                            self.request_unit("tow", "recovery", (self.scene.get("planned_stops") or [{"edge": self.location.get("edge", ""), "pos": 40.0}])[-1], response=False)
            elif status == "wreck" and not record.get("drivable") and (report_done or scene_secured):
                # A tow works as soon as the police have secured the scene; the
                # paperwork carries on beside it instead of holding it up.
                tow = self._tow_for(vehicle_id)
                if not tow:
                    # A wreck that cannot be driven never drives again (it was once "driven clear under escort" when no
                    # tow was on its way, and followed the first tow off the scene). If no tow is coming for it any
                    # more (the other one left with the first wreck), another is called; the supervisor's last resort
                    # removes it instead (force_close).
                    self._ensure_tow_for(vehicle_id)
                    continue
                if tow and self.units.get(tow, {}).get("lift"):
                    # Boxed in behind a car that cannot leave: the crane lifts the wreck straight onto the flatbed
                    # (no winch drag past that car).
                    record["tow"] = tow
                    self.note(f"{tow} lifts {vehicle_id} onto the flatbed with its crane")
                    self._tow_loaded(vehicle_id, record)
                elif tow:
                    record["status"] = "loading"
                    record["tow"] = tow
                    record["since"] = self.now
                    self.note(f"{tow} winching {vehicle_id} onto the flatbed")
            elif status == "loading":
                if record.get("loaded") or (self.engine.fleet.godot_silent(self.now) and self.now - record["since"] >= TOW_LOAD_TIMEOUT) or self.now - record["since"] >= TOW_LOAD_LIVE_LIMIT:
                    self._tow_loaded(vehicle_id, record)

    def _tow_loaded(self, vehicle_id: str, record: dict) -> None:
        tow = record["tow"]
        self.engine.handoffs.push(self.now, {"id": vehicle_id, "reason": "towed", "unit": tow, "incident": self.id})
        self.engine.fleet.remove_vehicle(vehicle_id)
        self.engine.pose_offsets.pop(vehicle_id, None)
        record["status"] = "towed"
        unit = self.engine.fleet.units.get(tow)
        if unit is not None:
            unit.cargo = vehicle_id
            self.engine.fleet.release(unit, self.now)
        self.note(f"{tow} departing with {vehicle_id}")

    def _tows_coming(self) -> int:
        """Tows still on their way to (or standing at) this scene with an empty flatbed, plus requests not yet filled."""
        coming = 0
        for request in self.unit_requests:
            if request["kind"] != "tow" or request["unit"] == "cancelled":
                continue
            if not request["unit"]:
                coming += 1
                continue
            unit = self.engine.fleet.units.get(request["unit"])
            if unit is not None and unit.incident_id == self.id and not unit.cargo and unit.status in ("mobilizing", "inserting", "en_route", "on_scene"):
                coming += 1
        return coming

    def _ensure_tow_for(self, vehicle_id: str) -> None:
        waiting = sum(1 for record in self.participants.values() if record.get("status") == "wreck" and not record.get("drivable"))
        if self._tows_coming() >= waiting:
            return
        stop = next((dict(request["stop"]) for request in self.unit_requests if request["kind"] == "tow" and request.get("target") == vehicle_id), None)
        if stop is None:
            stop = dict((self.scene.get("planned_stops") or [{"edge": self.location.get("edge", ""), "pos": 40.0}])[-1])
        self.note(f"{vehicle_id} still needs recovery; another tow requested")
        self.request_unit("tow", "recovery", stop, response=True, target=vehicle_id)

    def clear_wreck(self, vehicle_id: str) -> None:
        """Last resort for a wreck no tow could reach: it is lifted off the network (never driven away)."""
        record = self.participants.get(vehicle_id, {})
        self.engine.handoffs.push(self.now, {"id": vehicle_id, "reason": "wreck_cleared", "incident": self.id})
        self.engine.fleet.remove_vehicle(vehicle_id)
        self.engine.pose_offsets.pop(vehicle_id, None)
        record["status"] = "towed"
        record["cleared"] = True
        self.note(f"No tow could reach {vehicle_id}; the wreck is cleared from the road")

    def keeps_wreck(self, record: dict) -> bool:
        return record.get("status") in ("wreck", "loading") and not record.get("drivable")

    def _clear_to_drive(self, vehicle_id: str) -> bool:
        snapshot = self.engine.last_snapshot
        data = snapshot.get(vehicle_id)
        # A wreck standing inside a junction is driven out of it like any other (it was refused here for ever, the
        # whole scene waiting on a driver who never got the go-ahead).
        if data is None:
            return False
        box = vehicle_box(data)
        hx, hy = heading_vector(data["angle"])
        for other_id, other in snapshot.items():
            if other_id == vehicle_id or abs(other["front"][0] - box.x) > 10.0 or abs(other["front"][1] - box.y) > 10.0:
                continue
            other_box = vehicle_box(other)
            hit, _normal, _depth = overlap(box.grown(0.15), other_box)
            if hit and (other_box.x - box.x) * hx + (other_box.y - box.y) * hy > 0.0:
                # Something ahead: driving forward would push into it. Contact
                # only behind (the other wreck of a pair) parts as it drives off.
                return False
        return True

    def _tow_for(self, vehicle_id: str) -> str:
        busy = {record.get("tow") for record in self.participants.values() if record.get("status") == "loading"}
        candidates = self.units_on_scene("recovery")
        candidates.sort(key=lambda unit_id: self.units[unit_id].get("target") != vehicle_id)
        wreck = self._rest_box(vehicle_id)
        wreck_heading = heading_vector(wreck.angle)
        for unit_id in candidates:
            unit = self.engine.fleet.units[unit_id]
            data = self.engine.last_snapshot.get(unit.vehicle_id)
            if unit_id in busy or getattr(unit, "cargo", "") or data is None:
                continue
            if not self.junction:
                # Mid-block recovery already has a validated downstream tow
                # slot and visible overtake/load choreography; do not impose
                # the junction-only protected positioning rules on it.
                return unit_id
            if self.units[unit_id].get("target") == vehicle_id:
                # A recovery truck can reach `on_scene` in two legitimate
                # ways: it may be held in the approach queue (marked staged
                # by _watch_units), or it may reach its reserved stop
                # normally.  Treating only the queued case as eligible left
                # the second wreck in a junction permanently stranded after
                # the first truck departed.
                if self._position_recovery_unit(unit_id, vehicle_id):
                    return unit_id
                continue
            tow_box = vehicle_box(data)
            tow_heading = heading_vector(tow_box.angle)
            heading_dot = tow_heading[0] * wreck_heading[0] + tow_heading[1] * wreck_heading[1]
            if math.hypot(tow_box.x - wreck.x, tow_box.y - wreck.y) <= TOW_MAX_CENTRE_DISTANCE and heading_dot >= TOW_MIN_HEADING_DOT:
                return unit_id
        return ""

    def _position_recovery_unit(self, unit_id: str, vehicle_id: str) -> bool:
        """Hand a staged flatbed an exact protected recovery pose. True once it has one.

        The tow's approved recovery stop is on the *same approach* as the
        wreck.  Godot may make the short final alignment into that stop, but
        must never send the truck through the closed junction and across a
        wreck to an exit road on the opposite side.

        The truck stays a SUMO vehicle throughout: its body is moved along its
        own route to the stop (Godot draws the drive there), so traffic keeps
        seeing it and it leaves the scene on the network like any vehicle. It
        waits while a car still stands in that space.
        """
        record = self.units[unit_id]
        if record.get("positioned"):
            return True
        unit = self.engine.fleet.units[unit_id]
        data = self.engine.last_snapshot.get(unit.vehicle_id)
        if data is None:
            return False
        tow = vehicle_box(data)
        stop = record.get("stop", {})
        approach_edge = str(stop.get("edge", ""))
        approach_pos = float(stop.get("pos", 0.0))
        if not approach_edge or approach_pos <= 0.0:
            return True
        from incident_engine import TOW_LENGTH, edge_point
        target = edge_point(approach_edge, approach_pos)
        if target is None:
            return True
        tx, ty = target
        # The drawn truck's centre ends on the stop point; SUMO places a vehicle by its front.
        front = min(edge_length(approach_edge) - 0.2, approach_pos + TOW_LENGTH * 0.5)
        rear = front - TOW_LENGTH
        lane = f"{approach_edge}_0"
        blocker = next((other_id for other_id, other in self.engine.last_snapshot.items()
                        if other_id != unit.vehicle_id and ((other.get("lane") == lane
                        and other["lane_position"] > rear - 1.0 and other["lane_position"] - other["length"] < front + 1.0)
                        # A car waved on into the box still covers the slot until its rear is past the stop line.
                        or (other_id in self.waved and other["road"].startswith(":") and other["lane_position"] < other["length"] + 1.0))), "")
        if blocker:
            if record.get("position_wait_since", -1.0) < 0.0:
                record["position_wait_since"] = self.now
                self.note(f"{unit_id} waiting for {blocker} to clear its recovery position")
            self._wave_slot_clear(lane, front)
            if self.now - record["position_wait_since"] >= TOW_SLOT_WAIT_SECONDS:
                record["positioned"] = True
                if self._drag_line_clear(tow, vehicle_id, unit.vehicle_id):
                    # The truck winches from where it stands (no manoeuvre): the wreck is pulled straight to its tail.
                    self.note(f"{unit_id} winches {vehicle_id} from where it stands")
                else:
                    # The car in its slot is boxed in by this very wreck: nothing can move until the wreck is gone.
                    record["lift"] = True
                return True
            return False
        try:
            if unit.vehicle_id in self.traci.vehicle.getIDList() and approach_edge in self.traci.vehicle.getRoute(unit.vehicle_id):
                self.engine.fleet._clear_stops(unit.vehicle_id)
                self.traci.vehicle.setStop(unit.vehicle_id, approach_edge, pos=front, laneIndex=0, duration=100000.0)
                self.traci.vehicle.moveTo(unit.vehicle_id, lane, front)
                self.traci.vehicle.setSpeed(unit.vehicle_id, 0.0)
            else:
                raise self.traci.exceptions.TraCIException("recovery stop is not on the truck's route")
        except self.traci.exceptions.TraCIException as error:
            self.note(f"{unit_id} recovery positioning delayed: {str(error)[:80]}")
            return False
        record["positioned"] = True
        self.scene.setdefault("recovery_maneuvers", {})[unit_id] = {
            "target": vehicle_id,
            "from": {"x": godot_xy(tow.x, tow.y)[0], "z": godot_xy(tow.x, tow.y)[1], "yaw": round(math.radians(tow.angle), 5)},
            "to": {"x": godot_xy(tx, ty)[0], "z": godot_xy(tx, ty)[1], "yaw": round(math.radians(tow.angle), 5)},
        }
        return True

    def _wave_slot_clear(self, lane: str, front: float) -> None:
        """An officer waves the car standing at the head of a flatbed's recovery slot through the junction.

        Its own movement is usually closed (a left turn, or a path across the wreck) and the junction is all-red
        for the recovery, so it would otherwise wait there for ever. It is waved only while the junction is held
        (nothing else moves) and only along a path physically clear of the wrecks: its own, or else any exit of
        its lane that is, from where it carries on to its destination."""
        control = self.engine.road.junctions.get(self.junction)
        if control is None or control.phase != "crew_hold":
            return
        snapshot = self.engine.last_snapshot
        inside = f":{self.junction}_"
        if any(data["road"].startswith(inside) and vehicle_id not in self.participants for vehicle_id, data in snapshot.items()):
            # The hold stops new entries, not cars already crossing: wave only into an empty box.
            return
        queued = [(data["lane_position"], vehicle_id) for vehicle_id, data in snapshot.items() if data.get("lane") == lane]
        if not queued:
            return
        position, head = max(queued)
        if position < front - TOW_SLOT_HEAD_REACH or head in self.waved or head in self.engine.fleet.vehicle_to_unit or head in self.participants:
            return
        # Only wrecks still standing there (one already towed away no longer blocks anybody).
        wrecks = [self._rest_box(vehicle_id) for vehicle_id in self.bodies if self.participants.get(vehicle_id, {}).get("status") not in ("towed", "released")]

        def clear(via: str, edge: str) -> bool:
            # Its path through the box passes the wrecks with room to spare, and the street it leaves by is free at
            # its mouth (a wreck's SUMO body may have crept onto it).
            try:
                shape = [tuple(point) for point in self.traci.lane.getShape(via)]
            except self.traci.exceptions.TraCIException:
                return False
            if not shape or any(polyline_hits_box(shape, wreck, WAVE_PATH_GAP) for wreck in wrecks):
                return False
            return not any(data["road"] == edge and data["lane_position"] - data["length"] < WAVE_EXIT_ROOM for data in snapshot.values())

        try:
            route = list(self.traci.vehicle.getRoute(head))
            index = self.traci.vehicle.getRouteIndex(head)
            wanted = route[index + 1] if index + 1 < len(route) else ""
            links = self.traci.lane.getLinks(lane)
            exits = [(str(link[0]).rsplit("_", 1)[0], str(link[4])) for link in links]
            own = next((via for edge, via in exits if edge == wanted and clear(via, edge)), "")
            if not own:
                exit_edge = next((edge for edge, via in exits if clear(via, edge)), "")
                if not exit_edge:
                    return
                tail = []
                if route[-1] != exit_edge:
                    found = self.traci.simulation.findRoute(exit_edge, route[-1], vType=self.traci.vehicle.getTypeID(head))
                    tail = list(found.edges)[1:]
                self.traci.vehicle.setRoute(head, [route[index], exit_edge] + tail)
            # Through the red the officer is holding (nothing else is moving), at a walking pace.
            self.traci.vehicle.setSpeedMode(head, 7)
            self.traci.vehicle.setMaxSpeed(head, WAVED_SPEED)
        except self.traci.exceptions.TraCIException:
            return
        self.waved[head] = route[index]
        self.note(f"Officer waves {head} through to clear the recovery position")

    def _drag_line_clear(self, tow: Box, vehicle_id: str, tow_vehicle: str) -> bool:
        wreck = self._rest_box(vehicle_id)
        hx, hy = heading_vector(tow.angle)
        tail = (tow.x - hx * (tow.length * 0.5 + 0.5), tow.y - hy * (tow.length * 0.5 + 0.5))
        if math.hypot(tail[0] - wreck.x, tail[1] - wreck.y) > 2.0 * TOW_MAX_CENTRE_DISTANCE:
            return False
        line = [(wreck.x, wreck.y), tail]
        for other_id, other in self.engine.last_snapshot.items():
            if other_id in (tow_vehicle, vehicle_id) or other_id in self.participants:
                continue
            if abs(other["front"][0] - tow.x) > 40.0 or abs(other["front"][1] - tow.y) > 40.0:
                continue
            if polyline_hits_box(line, vehicle_box(other), wreck.width * 0.5 + 0.3):
                return False
        return True

    def _step_waved(self, snapshot: dict) -> None:
        for vehicle_id, approach in list(self.waved.items()):
            data = snapshot.get(vehicle_id)
            if data is None:
                del self.waved[vehicle_id]
                continue
            if data["road"].startswith(":") or data["road"] == approach:
                continue
            try:
                self.traci.vehicle.setSpeedMode(vehicle_id, 31)
                self.traci.vehicle.setMaxSpeed(vehicle_id, self.traci.vehicletype.getMaxSpeed(self.traci.vehicle.getTypeID(vehicle_id)))
            except self.traci.exceptions.TraCIException:
                pass
            del self.waved[vehicle_id]

    def _force_clear(self) -> None:
        """Resolve now: fast-forward the same legal path. Drivable cars are driven clear; a wreck nobody can drive is
        towed, or cleared from the road when no tow can come — never driven away."""
        self.report_done_at = min(self.report_done_at, self.now) if self.report_done_at >= 0.0 else self.now
        self.treatment_done_at = self.now
        for vehicle_id, record in list(self.participants.items()):
            if record.get("status") == "wreck" and not record.get("drivable") and not self.units_on_scene("recovery") and not self._tow_progressing():
                # A wreck nobody can drive is never pushed back into traffic: with no tow on scene or on its way it is
                # cleared from the road. (A tow still coming loads it; the supervisor's force_close clears whatever is left.)
                self.clear_wreck(vehicle_id)

    def acknowledge(self, action: str, command: dict) -> str:
        if action not in ("driver_ready", "wreck_loaded"):
            return super().acknowledge(action, command)       # caller_ready, scene_cleanup_complete ... name no vehicle
        record = self.participants.get(str(command.get("vehicle", "")))
        if record is None:
            return "unknown vehicle"
        if action == "driver_ready":
            record["driver_ready"] = True
            return "ok"
        record["loaded"] = True
        return "ok"


class RearEndIncident(CrashIncident):
    kind = "rear_end"
    title = "Rear-end collision"

    def select(self, snapshot: dict, relaxed: bool) -> bool:
        target = str(self.params.get("vehicle", ""))
        candidates = []
        for follower, data in snapshot.items():
            if data["type"] not in CIVILIAN_TYPES or follower in self.engine.busy_vehicles():
                continue
            if target and follower != target:
                continue
            if not self._eligible(follower):
                continue
            road = data["road"]
            if not is_interior_edge(road, SCENE_MIN_EDGE_LENGTH) or data["speed"] < (4.0 if relaxed else 6.0):
                continue
            position = data["lane_position"]
            if not (6.0 <= position <= (38.0 if relaxed else 30.0)):
                continue
            try:
                leader = self.traci.vehicle.getLeader(follower, 45.0)
            except self.traci.exceptions.TraCIException:
                continue
            if not leader or leader[0] not in snapshot or leader[0] in self.engine.busy_vehicles():
                continue
            leader_data = snapshot[leader[0]]
            if leader_data["road"] != road or leader_data["type"] not in CIVILIAN_TYPES:
                continue
            gap = leader[1]
            if not (5.0 <= gap <= (40.0 if relaxed else 28.0)):
                continue
            # Leave room downstream for responders to stop ahead of the wreck,
            # and upstream for the response block behind it on the same edge.
            window_low, window_high = scene_window(road)
            if not (window_low <= leader_data["lane_position"] <= window_high):
                continue
            candidates.append((abs(gap - 15.0), follower, leader[0]))
        if not candidates:
            return False
        _score, follower, leader = sorted(candidates)[0]
        self.participants = {follower: {"role": "striking"}, leader: {"role": "struck"}}
        self.follower, self.leader = follower, leader
        self.leader_brake = 6.2 + self.rng.random() * 1.2
        for vehicle_id in (follower, leader):
            self.traci.vehicle.setSpeedMode(vehicle_id, 0)
            self.traci.vehicle.setLaneChangeMode(vehicle_id, 0)
        road = snapshot[follower]["road"]
        self.location = {"edge": road, "pos": round(snapshot[leader]["lane_position"], 1)}
        self.note(f"{leader} brakes suddenly; following driver in {follower} is distracted")
        return True

    def stage(self, snapshot: dict) -> bool:
        # A car and the one following it a car length and a half behind turn into an empty street together.
        for edge in self._empty_edges(snapshot, SCENE_MIN_EDGE_LENGTH)[:6]:
            onward = self._continuation(edge)
            if self._stage_vehicle(edge, 14.0, 9.0, onward=onward) and self._stage_vehicle(edge, 2.0, 9.0, onward=onward):
                return True
            self._drop_staged()
        return False

    def choreograph(self, snapshot: dict) -> bool:
        dt = self.engine.step_length
        lead, follow = snapshot[self.leader], snapshot[self.follower]
        if lead["road"] != follow["road"] and self.first_contact([self.follower], snapshot):
            return True
        if lead["road"] != follow["road"]:
            return False
        leader_speed = max(0.0, lead["speed"] - self.leader_brake * dt)
        self.traci.vehicle.setSpeed(self.leader, leader_speed)
        gap = lead["lane_position"] - lead["length"] - follow["lane_position"]
        speed = follow["speed"]
        # The distracted driver keeps speed until braking can no longer avoid
        # contact, then brakes hard: impact speed ≈ 30–55 % of travel speed.
        if gap <= speed * speed / (2.0 * 9.0) * 0.55 or self.scene.get("braking"):
            self.scene["braking"] = True
            speed = max(2.5, speed - 7.5 * dt)
        self.traci.vehicle.setSpeed(self.follower, speed)
        if gap <= speed * dt + 0.02:
            lane = self.traci.vehicle.getLaneID(self.follower)
            self.traci.vehicle.moveTo(self.follower, lane, lead["lane_position"] - lead["length"] - 0.02)
            follow = dict(follow)
            follow["lane_position"] = lead["lane_position"] - lead["length"] - 0.02
            hx, hy = heading_vector(follow["angle"])
            fx = lead["front"][0] - hx * (lead["length"] + 0.02)
            fy = lead["front"][1] - hy * (lead["length"] + 0.02)
            follow["front"] = (fx, fy)
            follow["speed"] = speed
            box_f = vehicle_box(follow)
            box_l = vehicle_box(lead)
            # Slight lateral offset of the contact makes the struck car yaw.
            box_f.x += hy * self.rng.uniform(-0.25, 0.25)
            box_f.y -= hx * self.rng.uniform(-0.25, 0.25)
            snapshot_copy = dict(snapshot)
            snapshot_copy[self.follower] = follow
            self.register_impact(self.follower, self.leader, snapshot_copy, box_f, box_l, heading_vector(follow["angle"]))
            return True
        return False


class RedLightIncident(CrashIncident):
    kind = "red_light_tbone"
    title = "Red-light collision"

    def select(self, snapshot: dict, relaxed: bool) -> bool:
        if len(self._staged_ids()) == 2 and self._staged_ready(snapshot):
            runner, crosser = self._staged_ids()
            return self._arm(runner, crosser, self.stage_junction, snapshot)
        if self._staged_ids():
            return False
        busy = self.engine.busy_vehicles()
        approaching: dict[str, list] = {}
        for vehicle_id, data in snapshot.items():
            if data["type"] not in CIVILIAN_TYPES or vehicle_id in busy or not is_interior_edge(data["road"]):
                continue
            try:
                tls = self.traci.vehicle.getNextTLS(vehicle_id)
                route = self.traci.vehicle.getRoute(vehicle_id)
                index = self.traci.vehicle.getRouteIndex(vehicle_id)
            except self.traci.exceptions.TraCIException:
                continue
            if not tls or index + 1 >= len(route):
                continue
            junction, _link, distance, state = tls[0]
            if junction != edge_to_junction(data["road"]):
                continue
            straight = self._goes_straight(data["road"], route[index + 1])
            approaching.setdefault(junction, []).append((vehicle_id, distance, str(state), straight, data))
        candidates = []
        for junction, entries in approaching.items():
            if self.params.get("junction") and junction != self.params["junction"]:
                continue
            for runner, runner_distance, runner_state, runner_straight, runner_data in entries:
                if runner_state.lower() not in ("r", "y") or not runner_straight or runner_data["speed"] < (1.5 if relaxed else 2.0):
                    continue
                if not (12.0 <= runner_distance <= (140.0 if relaxed else 80.0)):
                    continue
                for crosser, crosser_distance, crosser_state, crosser_straight, crosser_data in entries:
                    if crosser == runner or not crosser_straight:
                        continue
                    if not self._crossing(runner_data["road"], crosser_data["road"]):
                        continue
                    if crosser_state not in ("G", "g"):
                        # Late red-runner versus a car pulling away on a fresh
                        # green: the waiting car's green start is read from the
                        # signal program, its launch uses its real acceleration.
                        to_green = self._seconds_to_green(junction, crosser)
                        if crosser_distance > 9.0 or crosser_data["speed"] > 0.5 or not (1.5 <= to_green <= 16.0):
                            continue
                        launch = to_green + math.sqrt(2.0 * (crosser_distance + 10.0 + crosser_data["length"] * 0.5) / 2.4)
                        needed = (runner_distance + 10.0) / launch
                        if not (4.5 <= needed <= 15.0):
                            continue
                        candidates.append((abs(needed - 10.0), runner, crosser, junction))
                        continue
                    if crosser_data["speed"] < 1.5 or not (5.0 <= crosser_distance <= (130.0 if relaxed else 70.0)):
                        continue
                    # Feasible with both speeds adapted: crossing car 3–14 m/s,
                    # runner 4–16 m/s (the conflict lies ~10 m past each line).
                    runner_path = runner_distance + 10.0
                    flank = crosser_distance + 10.0 + crosser_data["length"] * 0.5
                    crosser_speed = max(3.0, min(14.0, flank * 10.0 / runner_path))
                    needed = runner_path / max(flank / crosser_speed, 0.3)
                    if not ((4.0 if relaxed else 4.5) <= needed <= (18.0 if relaxed else 15.5)):
                        continue
                    candidates.append((abs(needed - 10.0) + abs(crosser_speed - crosser_data["speed"]) * 0.5, runner, crosser, junction))
        if not candidates:
            return False
        for _score, runner, crosser, junction in sorted(candidates):
            # A vehicle already inside the junction is not excluded: if it is
            # struck, first_contact makes it part of the same collision.
            if self._first_in_line(runner, snapshot) and self._first_in_line(crosser, snapshot):
                break
        else:
            return False
        return self._arm(runner, crosser, junction, snapshot)

    def _arm(self, runner: str, crosser: str, junction: str, snapshot: dict) -> bool:
        self.runner, self.crosser, self.junction = runner, crosser, junction
        self.participants = {runner: {"role": "striking"}, crosser: {"role": "struck"}}
        # The runner is scripted from here (speed mode 6: physical acceleration
        # limits kept; safe gap, right of way and red-light braking ignored).
        self.traci.vehicle.setSpeedMode(runner, 6)
        self.traci.vehicle.setLaneChangeMode(runner, 0)
        self.crosser_speed = max(8.0, min(13.0, snapshot[crosser]["speed"]))
        self.location = {"junction": junction, "edge": snapshot[runner]["road"]}
        self.note(f"{runner} approaches {junction} on red without slowing; {crosser} is crossing on green")
        return True

    def stage(self, snapshot: dict) -> bool:
        """A signalised crossing whose two approaches are empty: the crossing street's light is held green (so the other one is
        red) and a car turns into each approach, timed so the one running the red meets the other in the junction."""
        busy_roads = {data["road"] for data in snapshot.values()}
        taken = set(self.engine.road.junctions) | set(self.engine.protected_signal_ids())
        for incident in self.engine.incidents.values():
            if incident is not self and getattr(incident, "junction", ""):
                taken.add(str(incident.junction))
        options = []
        for junction in NET.signals_by_id:
            if junction in taken or (self.params.get("junction") and junction != self.params["junction"]):
                continue
            if any(road.startswith(f":{junction}_") for road in busy_roads):
                continue
            approaches = [edge for edge in NET.incoming(junction) if edge not in busy_roads and is_interior_edge(edge) and 45.0 <= edge_length(edge) <= 160.0]
            for runner_edge in approaches:
                for crosser_edge in approaches:
                    if crosser_edge != runner_edge and self._crossing(runner_edge, crosser_edge):
                        options.append((self.rng.random(), junction, runner_edge, crosser_edge))
        for _score, junction, runner_edge, crosser_edge in sorted(options)[:12]:
            plan = self._signal_plan(junction, runner_edge, crosser_edge)
            if plan is None:
                continue
            runner_lane, runner_next, crosser_lane, crosser_next, green_phase = plan
            runner_path = edge_length(runner_edge) - 2.0 + 10.0
            # The crossing car drives 10 m/s; it starts where it reaches the conflict point when the runner, at about 11 m/s, does.
            flank = runner_path * 10.0 / 11.0
            crosser_start = max(1.0, min(edge_length(crosser_edge) - 12.0, edge_length(crosser_edge) + 10.0 + 2.3 - flank))
            needed = runner_path / ((edge_length(crosser_edge) - crosser_start + 12.3) / 10.0)
            if not 4.5 <= needed <= 15.0:
                continue
            try:
                self.traci.trafficlight.setPhase(junction, green_phase)
                self.traci.trafficlight.setPhaseDuration(junction, 40.0)
            except self.traci.exceptions.TraCIException:
                continue
            if (self._stage_vehicle(runner_edge, 2.0, 11.0, lane=runner_lane, onward=[runner_next] + self._continuation(runner_next, 2))
                    and self._stage_vehicle(crosser_edge, crosser_start, 10.0, lane=crosser_lane, onward=[crosser_next] + self._continuation(crosser_next, 2))):
                self.stage_junction = junction
                return True
            self._drop_staged()
        return False

    def _signal_plan(self, junction: str, runner_edge: str, crosser_edge: str):
        """(runner lane, runner's straight exit, crosser lane, crosser's straight exit, a phase green for the crosser and red for
        the runner) at this junction, or None."""
        try:
            links = self.traci.trafficlight.getControlledLinks(junction)
            program = self.traci.trafficlight.getProgram(junction)
            logics = self.traci.trafficlight.getAllProgramLogics(junction)
        except self.traci.exceptions.TraCIException:
            return None
        logic = next((entry for entry in logics if entry.programID == program), logics[0] if logics else None)
        if logic is None:
            return None

        def straight_link(edge: str):
            for index, link in enumerate(links):
                for incoming, outgoing, _via in link:
                    in_edge, out_edge = incoming.rsplit("_", 1)[0], outgoing.rsplit("_", 1)[0]
                    if in_edge == edge and self._goes_straight(edge, out_edge):
                        return index, int(incoming.rsplit("_", 1)[1]), out_edge
            return None

        runner, crosser = straight_link(runner_edge), straight_link(crosser_edge)
        if runner is None or crosser is None:
            return None
        for phase_index, phase in enumerate(logic.phases):
            state = phase.state
            if max(runner[0], crosser[0]) < len(state) and state[crosser[0]] in ("G", "g") and state[runner[0]] == "r":
                return runner[1], runner[2], crosser[1], crosser[2], phase_index
        return None

    def _seconds_to_green(self, junction: str, vehicle_id: str) -> float:
        """Time until vehicle_id's own signal link turns green, from the
        controller's active program (inf if it does not within one cycle)."""
        try:
            link_index = self.traci.vehicle.getNextTLS(vehicle_id)[0][1]
            logic = self.traci.trafficlight.getAllProgramLogics(junction)[0]
            phase = self.traci.trafficlight.getPhase(junction)
            remaining = self.traci.trafficlight.getNextSwitch(junction) - self.traci.simulation.getTime()
        except (self.traci.exceptions.TraCIException, IndexError):
            return math.inf
        elapsed = max(0.0, remaining)
        phases = logic.phases
        for step in range(1, len(phases) + 1):
            candidate = phases[(phase + step) % len(phases)]
            if link_index < len(candidate.state) and candidate.state[link_index] in ("G", "g"):
                return elapsed
            elapsed += candidate.duration
        return math.inf

    def _first_in_line(self, vehicle_id: str, snapshot: dict) -> bool:
        """No vehicle between this one and the junction (it would be hit)."""
        try:
            tls = self.traci.vehicle.getNextTLS(vehicle_id)
            leader = self.traci.vehicle.getLeader(vehicle_id, (tls[0][2] if tls else 40.0) + 20.0)
        except self.traci.exceptions.TraCIException:
            return False
        return leader is None

    def _junction_occupied(self, junction: str, snapshot: dict, exclude: set[str]) -> bool:
        prefix = f":{junction}_"
        return any(data["road"].startswith(prefix) for vehicle_id, data in snapshot.items() if vehicle_id not in exclude)

    @staticmethod
    def _crossing(edge: str, other: str) -> bool:
        """The two approaches meet at a clearly crossing angle (not the same road, not a merge)."""
        a, b = NET.street(edge), NET.street(other)
        if a is None or b is None:
            return False
        turn = abs((a.heading(a.length) - b.heading(b.length) + 180.0) % 360.0 - 180.0)
        return 50.0 <= turn <= 130.0

    @staticmethod
    def _goes_straight(edge: str, next_edge: str) -> bool:
        a, b = NET.street(edge), NET.street(next_edge)
        if a is None or b is None:
            return False
        turn = abs((a.heading(a.length) - b.heading(0.0) + 180.0) % 360.0 - 180.0)
        return turn <= 22.0

    def _conflict(self, runner: dict, crosser: dict) -> tuple[float, float]:
        rx, ry = runner["front"]
        rhx, rhy = heading_vector(runner["angle"])
        cx, cy = crosser["front"]
        chx, chy = heading_vector(crosser["angle"])
        # Intersection of the two straight paths (perpendicular grid roads).
        denominator = rhx * chy - rhy * chx
        if abs(denominator) < 0.2:
            return math.inf, math.inf
        t = ((cx - rx) * chy - (cy - ry) * chx) / denominator
        u = ((cx - rx) * rhy - (cy - ry) * rhx) / denominator
        return t, u

    def choreograph(self, snapshot: dict) -> bool:
        if self.first_contact([self.runner, self.crosser], snapshot):
            return True
        runner, crosser = snapshot[self.runner], snapshot[self.crosser]
        runner_to_conflict, crosser_to_conflict = self._conflict(runner, crosser)
        if crosser_to_conflict < -crosser["length"] or runner_to_conflict < -2.0:
            return False
        flank = crosser_to_conflict + crosser["length"] * 0.5
        distance = runner_to_conflict - crosser["width"] * 0.5
        try:
            next_signal = self.traci.vehicle.getNextTLS(self.runner)[0]
            to_line = next_signal[2] if next_signal[0] == self.junction else 0.0
        except (self.traci.exceptions.TraCIException, IndexError):
            to_line = 0.0
        braking_distance = runner["speed"] * runner["speed"] / (2.0 * 4.0) + 3.0
        # Inside the junction (or past its signal) the runner is committed.
        committed = runner["road"].startswith(":") or to_line <= braking_distance
        # The crossing driver is only scripted once its own light is green (it
        # then keeps going instead of braking for the runner); before that it
        # waits at the line under SUMO's normal control.
        crosser_green = crosser["speed"] > 0.5 or crosser["road"].startswith(":")
        if not crosser_green:
            try:
                crosser_green = str(self.traci.vehicle.getNextTLS(self.crosser)[0][3]) in ("G", "g")
            except (self.traci.exceptions.TraCIException, IndexError):
                crosser_green = False
        if crosser_green and not self.scene.get("crosser_scripted"):
            self.scene["crosser_scripted"] = True
            self.traci.vehicle.setSpeedMode(self.crosser, 6)
            self.traci.vehicle.setLaneChangeMode(self.crosser, 0)
        if committed and flank <= 0.5:
            # The crossing car's centre is already past: strike its rear quarter.
            self.traci.vehicle.setSpeed(self.runner, max(7.0, runner["speed"]))
            return False
        if crosser_green:
            self.traci.vehicle.setSpeed(self.crosser, self.crosser_speed)
            speed = max(crosser["speed"], 0.1)
            # Remaining time under constant acceleration toward crosser_speed.
            if speed < self.crosser_speed - 0.5:
                acceleration = 2.4
                time_to_cruise = (self.crosser_speed - speed) / acceleration
                cruise_distance = speed * time_to_cruise + 0.5 * acceleration * time_to_cruise ** 2
                arrival = (math.sqrt(speed * speed + 2.0 * acceleration * flank) - speed) / acceleration if flank <= cruise_distance else time_to_cruise + (flank - cruise_distance) / self.crosser_speed
            else:
                arrival = flank / speed
        else:
            to_green = self._seconds_to_green(self.junction, self.crosser)
            arrival = (to_green if math.isfinite(to_green) else 30.0) + math.sqrt(2.0 * max(flank, 0.1) / 2.4)
        desired = distance / max(arrival, 0.3)
        if not 2.5 <= desired <= 16.0 and not committed:
            # Still able to stop for the red: abandon cleanly and early.
            self.choreography_failed = True
            return False
        self.traci.vehicle.setSpeed(self.runner, max(4.0 if committed else 2.5, min(16.0, desired)))
        return False


class OvertakeIncident(CrashIncident):
    """A driver stuck behind a slower car pulls into the oncoming lane to pass
    and meets an oncoming car head-on: both drivers brake, far too late."""

    kind = "unsafe_overtake"
    title = "Unsafe overtaking collision"
    # Where on the edge the two meet (inside the response scene window), and
    # how long the pass takes from pulling out to contact.
    MEETING_POSITION = 38.0
    PASS_SECONDS = 2.6
    LATE_BRAKE_SECONDS = 0.7
    ONCOMING_BRAKE_SECONDS = 1.1

    def select(self, snapshot: dict, relaxed: bool) -> bool:
        busy = self.engine.busy_vehicles()
        candidates = []
        for overtaker, data in snapshot.items():
            if data["type"] not in ("car", "taxi") or overtaker in busy or not is_interior_edge(data["road"], HEAD_ON_MIN_EDGE_LENGTH):
                continue
            if not self._eligible(overtaker):
                continue
            if data["lane_position"] > (24.0 if relaxed else 18.0) or data["speed"] < 3.0:
                continue
            try:
                leader = self.traci.vehicle.getLeader(overtaker, 30.0)
            except self.traci.exceptions.TraCIException:
                continue
            if not leader or leader[0] not in snapshot or leader[0] in busy or leader[1] > 25.0:
                continue
            slow = snapshot[leader[0]]
            if slow["type"] not in ("car", "taxi") or slow["road"] != data["road"]:
                continue
            oncoming = self._oncoming_partner(data, snapshot, busy, relaxed)
            if oncoming is None:
                continue
            candidates.append((leader[1], overtaker, leader[0], oncoming))
        if not candidates:
            return False
        _gap, overtaker, slow, oncoming = sorted(candidates)[0]
        self.overtaker, self.slow, self.oncoming = overtaker, slow, oncoming
        self.participants = {overtaker: {"role": "striking"}, oncoming: {"role": "struck"}}
        for vehicle_id in (overtaker, oncoming):
            self.traci.vehicle.setSpeedMode(vehicle_id, 0)
            self.traci.vehicle.setLaneChangeMode(vehicle_id, 0)
        self.traci.vehicle.changeLaneRelative(overtaker, 1, 2.0)
        self.state = "passing"
        self.pass_started = self.now
        self.location = {"edge": snapshot[slow]["road"]}
        self.note(f"{overtaker} pulls into the oncoming lane to pass {slow} while {oncoming} is approaching")
        return True

    def stage(self, snapshot: dict) -> bool:
        # On an empty two-way street: a slow car with an impatient one close behind it turn in at one end while another car
        # comes the other way, about 55 m ahead of them.
        for edge in self._empty_edges(snapshot, HEAD_ON_MIN_EDGE_LENGTH, two_way=True)[:6]:
            length = edge_length(edge)
            onward = self._continuation(edge)
            back = reverse_edge(edge)
            if (self._stage_vehicle(edge, 14.0, 6.0, onward=onward) and self._stage_vehicle(edge, 3.0, 9.0, onward=onward)
                    and self._stage_vehicle(back, max(0.0, length - 58.0), 9.0)):
                return True
            self._drop_staged()
        return False

    def _oncoming_partner(self, data: dict, snapshot: dict, busy: set, relaxed: bool) -> str | None:
        """An oncoming car on the opposite lane of the same block, far enough
        to meet mid-block within the pass, with nothing else between them."""
        opposite = reverse_edge(data["road"])
        best = None
        for other_id, other in snapshot.items():
            if other_id in busy or other["road"] != opposite or other["type"] not in ("car", "taxi"):
                continue
            # Its distance from the overtaker's edge start, measured the same way.
            length = edge_length(data["road"])
            position = length - other["lane_position"]
            gap = position - data["lane_position"]
            if not (38.0 <= gap <= (70.0 if relaxed else 64.0)) or other["speed"] < 2.0:
                continue
            between = [v for v_id, v in snapshot.items() if v_id != other_id and v["road"] == opposite and length - v["lane_position"] < position]
            if between:
                continue
            if best is None or gap < best[0]:
                best = (gap, other_id)
        return best[1] if best else None

    def choreograph(self, snapshot: dict) -> bool:
        if self.first_contact([self.overtaker, self.oncoming], snapshot):
            return True
        if self.oncoming not in snapshot:
            self.choreography_failed = True
            return False
        overtaker, oncoming = snapshot[self.overtaker], snapshot[self.oncoming]
        elapsed = self.now - self.pass_started
        remaining = max(self.PASS_SECONDS - elapsed, 0.25)
        # Positions along the overtaker's edge (the oncoming car runs the
        # reverse edge, so its position is mirrored).
        length = edge_length(self.location["edge"])
        own_position = overtaker["lane_position"] if overtaker["road"] == self.location["edge"] else length - overtaker["lane_position"]
        oncoming_position = length - oncoming["lane_position"] if oncoming["road"] == reverse_edge(self.location["edge"]) else oncoming["lane_position"]
        meeting = max(self.MEETING_POSITION, own_position + 4.0)
        overtaker_speed = max(8.0, min(OVERTAKE_MAX_SPEED, (meeting - own_position) / remaining))
        oncoming_speed = max(6.0, min(16.0, (oncoming_position - meeting) / remaining))
        if remaining <= self.ONCOMING_BRAKE_SECONDS:
            # The oncoming driver sees it too late: hard braking, not enough.
            oncoming_speed = max(5.5, oncoming["speed"] - 6.0 * self.engine.step_length)
        if remaining <= self.LATE_BRAKE_SECONDS:
            # The overtaker sees the oncoming car far too late and stamps on the
            # brakes in the oncoming lane (a swerve back would need room it no
            # longer has): both still meet front to front.
            overtaker_speed = max(9.0, overtaker["speed"] - 5.0 * self.engine.step_length)
            if self.state == "passing":
                self.state = "braking"
                self.note(f"{self.overtaker} brakes too late in the oncoming lane")
        self.traci.vehicle.setSpeed(self.overtaker, overtaker_speed)
        self.traci.vehicle.setSpeed(self.oncoming, oncoming_speed)
        if elapsed > self.PASS_SECONDS + 3.0:
            self.note(f"{self.overtaker} and the oncoming car passed without contact")
            self.choreography_failed = True
        return False

    def _plan_response(self) -> None:
        super()._plan_response()
        edge = self.location.get("edge", "")
        if not edge or getattr(self, "junction", ""):
            return
        # Both wrecks block the one lane; the overtaker's own lane runs free
        # beside them. Recovery comes down that lane and stops just past the
        # wrecks (no tow could get through the blocked lane to a slot beyond).
        from incident_engine import TOW_LENGTH, TOW_SLOT_GAP
        planner = self.engine.scene_planner
        own = reverse_edge(edge)
        front = max(planner.lane_position_of(own, x, y) for box in self.wreck_boxes() for x, y in box.corners())
        slot = min(edge_length(own) - 3.0, front + TOW_SLOT_GAP + TOW_LENGTH)
        for request in self.unit_requests:
            if request["kind"] == "tow" and not request["unit"]:
                request["stop"] = planner.stop(own, slot)
        # Until recovery comes, that lane stays open: its own traffic drives
        # by and the blocked lane's queue is waved through it. Only once a tow
        # is close is the slot taken (the flagger then stops, both lanes being
        # taken), so a passer never meets the arriving tow head-on.
        self.tow_lane = (own, max(0.0, slot - TOW_LENGTH - 3.0), slot + 1.0)

    TOW_LANE_RESERVE_METRES = 260.0

    def step(self, snapshot: dict) -> None:
        super().step(snapshot)
        lane = getattr(self, "tow_lane", None)
        if lane is None or self.phase == "resolved":
            return
        for unit_id, entry in self.units.items():
            if entry.get("kind") != "tow":
                continue
            unit = self.engine.fleet.units.get(unit_id)
            data = snapshot.get(getattr(unit, "vehicle_id", "") or "")
            near = data is not None and math.dist(data["front"], (self.location.get("sx", NET.half_x), self.location.get("sy", NET.half_y))) <= self.TOW_LANE_RESERVE_METRES
            if near or (unit is not None and unit.status == "on_scene"):
                self.engine.road.close_lane(self.id, *lane)
                self.note("Recovery arriving: the open lane is held for the tow")
                self.tow_lane = None
                return


class SecondaryCollisionIncident(CrashIncident):
    """Any unscripted contact becomes a coherent incident: the cars stop as
    wrecks (separated along the contact normal) and receive a response, so no
    two vehicles ever overlap and drive on."""

    kind = "secondary_collision"
    title = "Secondary collision"

    def select(self, snapshot: dict, relaxed: bool) -> bool:
        first, second = str(self.params.get("collider", "")), str(self.params.get("victim", ""))
        if first not in snapshot or second not in snapshot:
            self.set_phase("resolved")
            return False
        if snapshot[first]["speed"] < 0.3 and snapshot[second]["speed"] < 0.3 and self._nudge_apart(first, second, snapshot):
            # Two stationary bodies touching by centimetres (no energy): they
            # are separated in-lane and no response is needed.
            self.note(f"{first} and {second} separated (stationary contact)")
            self.set_phase("resolved")
            return False
        self.participants = {first: {"role": "striking"}, second: {"role": "struck"}}
        self.location = {"edge": snapshot[first]["road"] if not snapshot[first]["road"].startswith(":") else snapshot[second]["road"]}
        return True

    def _nudge_apart(self, first: str, second: str, snapshot: dict) -> bool:
        a, b = snapshot[first], snapshot[second]
        try:
            lane_a, lane_b = self.traci.vehicle.getLaneID(first), self.traci.vehicle.getLaneID(second)
        except self.traci.exceptions.TraCIException:
            return False
        if lane_a != lane_b or lane_a.startswith(":"):
            return False
        rear, front = (first, second) if a["lane_position"] < b["lane_position"] else (second, first)
        overlap_length = snapshot[rear]["lane_position"] - (snapshot[front]["lane_position"] - snapshot[front]["length"])
        if overlap_length <= 0.0 or overlap_length > 1.2:
            return False
        target = snapshot[rear]["lane_position"] - overlap_length - 0.3
        if target < snapshot[rear]["length"]:
            return False
        try:
            if snapshot[rear]["road"] not in self.traci.vehicle.getRoute(rear):
                return False
            self.traci.vehicle.moveTo(rear, lane_a, target)
        except self.traci.exceptions.TraCIException:
            return False
        return True

    def choreograph(self, snapshot: dict) -> bool:
        first, second = list(self.participants)[:2]
        box_a, box_b = vehicle_box(snapshot[first]), vehicle_box(snapshot[second])
        hit, normal, depth = overlap(box_a, box_b)
        if not hit:
            dx, dy = box_b.x - box_a.x, box_b.y - box_a.y
            length = max(math.hypot(dx, dy), 0.01)
            normal, depth = (dx / length, dy / length), 0.0
        self.register_impact(first, second, snapshot, box_a, box_b, normal)
        # Start the slide from a touching pose, never an interpenetrating one.
        for vehicle_id, sign in ((first, -0.5), (second, 0.5)):
            body = self.bodies[vehicle_id]
            body.dx += normal[0] * depth * sign
            body.dy += normal[1] * depth * sign
        return True


# ---------------------------------------------------------------------------------
# Breakdowns, vehicle fire and lost load
# ---------------------------------------------------------------------------------

class BreakdownIncident(Incident):
    kind = "breakdown"
    title = "Vehicle breakdown"
    ignites = False

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.vehicle_id = ""
        self.fire = {"intensity": 0.0, "water": False}
        self.report_done_at = -1.0

    def controlled_ids(self) -> set[str]:
        return {self.vehicle_id} if self.vehicle_id and self.participants.get(self.vehicle_id, {}).get("status") not in ("released", "towed") else set()

    def _choose(self, snapshot: dict, types: tuple[str, ...]) -> bool:
        target = str(self.params.get("vehicle", ""))
        busy = self.engine.busy_vehicles()
        options = []
        for vehicle_id, data in snapshot.items():
            if data["type"] not in types or vehicle_id in busy or not is_interior_edge(data["road"], SCENE_MIN_EDGE_LENGTH):
                continue
            if target and vehicle_id != target:
                continue
            if not self._eligible(vehicle_id):
                continue
            if not (14.0 <= data["lane_position"] <= 42.0) or data["speed"] < 2.0:
                continue
            # Must be able to come to rest inside the scene window.
            if data["lane_position"] + data["speed"] ** 2 / (2.0 * COAST_MAX_DECEL) > scene_window(data["road"])[1]:
                continue
            options.append((abs(data["lane_position"] - 26.0), vehicle_id))
        if not options:
            if not target and self._staging_due(snapshot):
                # Nobody suitable on the road right now: a car of the city turns into an empty street and is the one it happens to.
                for edge in self._empty_edges(snapshot, SCENE_MIN_EDGE_LENGTH)[:6]:
                    if self._stage_vehicle(edge, 3.0, 9.0):
                        break
            return False
        self.staged = []
        self.vehicle_id = sorted(options)[0][1]
        self.participants = {self.vehicle_id: {"role": "disabled", "status": "coasting", "damage_area": "front", "level": 0.0, "drivable": False, "injured": False}}
        self.traci.vehicle.setSpeedMode(self.vehicle_id, 0)
        self.traci.vehicle.setLaneChangeMode(self.vehicle_id, 0)
        data = snapshot[self.vehicle_id]
        self.location = {"edge": data["road"]}
        natural = data["lane_position"] + data["speed"] ** 2 / (2.0 * 2.2)
        self.coast_target = min(scene_window(data["road"])[1], max(SCENE_MIN_POSITION + 4.0, natural))
        return True

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            if self._choose(snapshot, CIVILIAN_TYPES):
                self.note(f"{self.vehicle_id} loses engine power and coasts to a stop")
                self.set_phase("coasting")
            return
        if self.vehicle_id not in snapshot and self.participants[self.vehicle_id]["status"] != "towed":
            self.set_phase("resolved")
            return
        if self.phase == "coasting":
            data = snapshot[self.vehicle_id]
            # Rolls to rest at its target inside the scene window, so the
            # response block, the flagger line and the tow slot all fit.
            remaining = getattr(self, "coast_target", data["lane_position"]) - data["lane_position"]
            if data["road"] != self.location.get("edge") or remaining <= 0.3:
                decel = COAST_MAX_DECEL
            else:
                decel = min(COAST_MAX_DECEL, max(0.5, data["speed"] ** 2 / (2.0 * remaining)))
            self.traci.vehicle.setSpeed(self.vehicle_id, max(0.0, data["speed"] - decel * self.engine.step_length))
            if data["speed"] < 0.05:
                self.hold_vehicle(self.vehicle_id)
                self.participants[self.vehicle_id]["status"] = "wreck"
                box = vehicle_box(data)
                self.location.update({"pos": round(data["lane_position"], 1), "x": godot_xy(box.x, box.y)[0], "z": godot_xy(box.x, box.y)[1], "sx": box.x, "sy": box.y})
                self.engine.road.close_lane(self.id, data["road"], data["lane_position"] - data["length"] - 1.0, data["lane_position"] + 1.0)
                self.engine.events.push(self.now, {"kind": "vehicle_disabled", "incident": self.id, "vehicle": self.vehicle_id})
                self.note("Vehicle stopped in lane with hazard lights; lane closed to through traffic")
                self._plan()
                self.set_phase("responding")
        elif self.phase in ("responding", "working", "cleanup"):
            self._step_work(snapshot)
        self.scene["fire"] = {"intensity": round(self.fire["intensity"], 3), "water": self.fire["water"]}

    def _plan(self) -> None:
        stops = self.engine.scene_planner.stops_for(self, [vehicle_box(self.engine.last_snapshot[self.vehicle_id])])
        self.scene["planned_stops"] = stops
        plan = [("police", "traffic_control"), ("tow", "recovery")]
        if self.ignites:
            plan = [("police", "traffic_control"), ("fire", "fire_suppression"), ("tow", "recovery")]
        for kind, role in plan:
            stop = stops[min(1, len(stops) - 1)] if role == "recovery" and len(stops) > 1 else stops[0]
            self.request_unit(kind, role, stop, response=kind not in ("tow",), target=self.vehicle_id if role == "recovery" else "")
        self.note("Response plan: " + ", ".join(role for _kind, role in plan))

    def _step_work(self, snapshot: dict) -> None:
        self.maintain_block(snapshot)
        self._service_unit_requests()
        self._watch_units(snapshot)
        dt = self.engine.step_length
        record = self.participants[self.vehicle_id]
        if self.phase == "cleanup":
            if not self.scene.get("cleanup_started"):
                self.scene["cleanup_started"] = True
                self.scene["cleanup_complete"] = False
                self.release_units()
                self.note("Recovery complete; crews and equipment clearing the closed lane")
            if not self.scene.get("lanes_reopened") and (self.scene.get("cleanup_complete") or (self.engine.fleet.godot_silent(self.now) and self.in_phase() >= 5.0) or self._cleanup_overdue()):
                self.engine.road.release(self.id)
                self.scene["lanes_reopened"] = True
                self.scene["reopened_at"] = self.now
                self.note("Closed lane verified empty; traffic released")
            if self.scene.get("lanes_reopened") and self.wrap_up_done_since(float(self.scene.get("reopened_at", self.now))):
                self.set_phase("resolved")
            return
        if self.ignites:
            elapsed = self.now - self.created
            if record["status"] == "wreck" and elapsed > 14.0 and self.fire["intensity"] <= 0.0 and not self.scene.get("extinguished"):
                self.fire["intensity"] = 0.15
                self.note("Smoke from the engine bay turns into an engine fire")
                self.engine.events.push(self.now, {"kind": "fire_ignition", "incident": self.id, "vehicle": self.vehicle_id})
            for unit_id in self.units_on_scene("fire_suppression"):
                self.units[unit_id].setdefault("arrived", self.now)
            ready_units = set(self.scene.get("fire_attack_ready_units", []))
            hose_ready = any(unit_id in ready_units or (self.engine.fleet.godot_silent(self.now) and self.now - self.units[unit_id]["arrived"] >= 14.0)
                             or self.now - self.units[unit_id]["arrived"] >= HOSE_CONFIRM_LIMIT
                             for unit_id in self.units_on_scene("fire_suppression") if "arrived" in self.units[unit_id])
            self.fire["water"] = hose_ready and self.fire["intensity"] > 0.0
            if self.fire["intensity"] > 0.0:
                if self.fire["water"]:
                    self.fire["intensity"] = max(0.0, self.fire["intensity"] - (0.035 if not self.resolve_requested else 0.12) * dt)
                    if self.fire["intensity"] == 0.0:
                        self.scene["extinguished"] = True
                        self.note("Fire extinguished; overhaul and cooling")
                else:
                    self.fire["intensity"] = min(1.0, self.fire["intensity"] + 0.02 * dt)
                record["level"] = round(max(record.get("level", 0.0), self.fire["intensity"]), 2)
        police = self.units_on_scene("traffic_control")
        if self.phase == "responding" and police:
            self.set_phase("working")
            self.note("Police on scene: traffic directed around the vehicle")
        fire_safe = not self.ignites or self.scene.get("extinguished")
        if self.report_done_at < 0.0 and police and fire_safe:
            self.report_done_at = self.now + (12.0 if not self.resolve_requested else 0.0)
        if self.resolve_requested and self.report_done_at > self.now:
            self.report_done_at = self.now
        if record["status"] == "wreck" and self.report_done_at >= 0.0 and self.now >= self.report_done_at:
            tow = self._recovery_tow()
            if tow:
                record.update({"status": "loading", "tow": tow, "since": self.now})
                self.note(f"{tow} aligned with the disabled vehicle; winching begins")
            elif (self.resolve_requested and not self.ignites) or (fire_safe and self.now - self.report_done_at >= BREAKDOWN_ESCORT_SECONDS and not self._tow_progressing(BREAKDOWN_TOW_STUCK_SECONDS)):
                if not self.resolve_requested:
                    self.note(f"No tow can reach the scene; {self.vehicle_id} is driven clear under police escort")
                record["status"] = "driver_returning"
                record["since"] = self.now
        elif record["status"] == "loading":
            if record.get("loaded") or (self.engine.fleet.godot_silent(self.now) and self.now - record["since"] >= TOW_LOAD_TIMEOUT) or self.now - record["since"] >= TOW_LOAD_LIVE_LIMIT:
                tow = record["tow"]
                self.engine.handoffs.push(self.now, {"id": self.vehicle_id, "reason": "towed", "unit": tow, "incident": self.id})
                self.engine.fleet.remove_vehicle(self.vehicle_id)
                record["status"] = "towed"
                unit = self.engine.fleet.units.get(tow)
                if unit is not None:
                    unit.cargo = self.vehicle_id
                    self.engine.fleet.release(unit, self.now)
                self.note(f"{tow} departing with {self.vehicle_id}")
        elif record["status"] == "driver_returning":
            if record.get("driver_ready") or (self.engine.fleet.godot_silent(self.now) and self.now - record["since"] >= DRIVER_RETURN_TIMEOUT) or self.now - record["since"] >= DRIVER_RETURN_LIVE_LIMIT:
                self.release_vehicle(self.vehicle_id)
        if record["status"] in ("towed", "released"):
            self.set_phase("cleanup")

    def _recovery_tow(self) -> str:
        wreck_data = self.engine.last_snapshot.get(self.vehicle_id)
        if wreck_data is None:
            return ""
        wreck = vehicle_box(wreck_data)
        wreck_heading = heading_vector(wreck.angle)
        for unit_id in self.units_on_scene("recovery"):
            unit = self.engine.fleet.units[unit_id]
            data = self.engine.last_snapshot.get(unit.vehicle_id)
            if data is None or unit.cargo:
                continue
            tow = vehicle_box(data)
            tow_heading = heading_vector(tow.angle)
            heading_dot = tow_heading[0] * wreck_heading[0] + tow_heading[1] * wreck_heading[1]
            if math.hypot(tow.x - wreck.x, tow.y - wreck.y) <= TOW_MAX_CENTRE_DISTANCE and heading_dot >= TOW_MIN_HEADING_DOT:
                return unit_id
        return ""

    def acknowledge(self, action: str, command: dict) -> str:
        if action not in ("driver_ready", "wreck_loaded"):
            return super().acknowledge(action, command)       # caller_ready, scene_cleanup_complete ... name no vehicle
        record = self.participants.get(str(command.get("vehicle", "")))
        if record is None:
            return "unknown vehicle"
        if action == "wreck_loaded":
            record["loaded"] = True
            return "ok"
        record["driver_ready"] = True
        return "ok"


class VehicleFireIncident(BreakdownIncident):
    kind = "vehicle_fire"
    title = "Vehicle fire"
    category = "fire"
    ignites = True


class LostLoadIncident(BreakdownIncident):
    kind = "lost_load"
    title = "Lost load on carriageway"

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            if self._choose(snapshot, ("car", "taxi", "bus")):
                self.participants[self.vehicle_id]["role"] = "load_lost"
                self.scene["debris_seed"] = self.rng.randint(1, 10_000)
                self.note(f"{self.vehicle_id} sheds part of its load and stops")
                self.set_phase("coasting")
            return
        super().step(snapshot)


# ---------------------------------------------------------------------------------
# Building fire, water main, signal failure
# ---------------------------------------------------------------------------------

class BuildingFireIncident(Incident):
    kind = "building_fire"
    title = "Building fire"
    category = "fire"

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.fire = {"intensity": 0.2, "water": False}
        building = params.get("building", {})
        self.edge = str(building.get("edge", ""))
        self.pos = float(building.get("pos", 40.0))
        self.location = {"building": building.get("path", ""), "edge": self.edge, "pos": self.pos, "x": building.get("x", 0.0), "z": building.get("z", 0.0), "sx": float(building.get("x", 0.0)) + NET.half_x, "sy": float(building.get("z", 0.0)) + NET.half_y}
        self.scene["building"] = building
        self.hose_since = -1.0
        self.overhaul_until = -1.0

    def step(self, snapshot: dict) -> None:
        dt = self.engine.step_length
        if self.phase == "arming":
            if not self.edge:
                self.note("No building address supplied")
                self.set_phase("resolved")
                return
            stops = self.engine.scene_planner.building_stops(self)
            self.scene["planned_stops"] = stops
            for kind, role in [("fire", "fire_attack"), ("fire", "fire_support"), ("police", "traffic_control"), ("ambulance", "medical_standby")]:
                self.request_unit(kind, role, stops[0])
            self.engine.events.push(self.now, {"kind": "fire_ignition", "incident": self.id})
            self.note("Fire reported; apparatus responding")
            self.set_phase("responding")
        self.maintain_block(snapshot)
        self._service_unit_requests()
        self._watch_units(snapshot)
        if self.phase == "cleanup":
            if not self.scene.get("cleanup_started"):
                self.scene["cleanup_started"] = True
                self.scene["cleanup_complete"] = False
                self.release_units()
                self.note("Overhaul complete; hose, crews and equipment clearing the closed lane")
            if not self.scene.get("lanes_reopened") and (self.scene.get("cleanup_complete") or (self.engine.fleet.godot_silent(self.now) and self.in_phase() >= 5.0) or self._cleanup_overdue()):
                self.engine.road.release(self.id)
                self.scene["lanes_reopened"] = True
                self.scene["reopened_at"] = self.now
                self.note("Fireground physically clear; lane reopened")
            if self.scene.get("lanes_reopened") and self.wrap_up_done_since(float(self.scene.get("reopened_at", self.now))):
                self.set_phase("resolved")
            self.scene["fire"] = {"intensity": 0.0, "water": False, "hoses": 0}
            return
        engines = self.units_on_scene("fire_attack") + self.units_on_scene("fire_support")
        if self.units_on_scene() and not self.scene.get("lane_closed"):
            # The lane is closed once apparatus physically occupies it; the
            # block then follows the parked units (maintain_block).
            self.scene["lane_closed"] = True
            self.engine.road.close_lane(self.id, self.edge, max(0.0, self.pos - 6.0), min(78.0, self.pos + 8.0))
            self.note("Lane in front of the building closed; traffic passes under stop/go control")
        for unit_id in engines:
            self.units[unit_id].setdefault("arrived", self.now)
        if self.phase == "responding" and engines:
            self.set_phase("working")
            self.note("First engine on scene; crews laying hose")
        ready_units = set(self.scene.get("fire_attack_ready_units", []))
        hoses = sum(1 for unit_id in engines
                    if unit_id in ready_units or (self.engine.fleet.godot_silent(self.now) and self.now - self.units[unit_id]["arrived"] >= 16.0)
                    or self.now - self.units[unit_id]["arrived"] >= HOSE_CONFIRM_LIMIT)
        self.fire["water"] = hoses > 0 and self.fire["intensity"] > 0.0
        if self.fire["intensity"] > 0.0:
            if hoses:
                rate = 0.08 if self.resolve_requested else 0.016
                self.fire["intensity"] = max(0.0, self.fire["intensity"] - rate * hoses * dt)
            else:
                self.fire["intensity"] = min(1.0, self.fire["intensity"] + 0.012 * dt)
            if self.fire["intensity"] == 0.0:
                self.overhaul_until = self.now + (25.0 if not self.resolve_requested else 3.0)
                self.note("Fire knocked down; overhaul and ventilation")
        elif self.overhaul_until >= 0.0 and self.now >= self.overhaul_until:
            self.set_phase("cleanup")
        self.scene["fire"] = {"intensity": round(self.fire["intensity"], 3), "water": self.fire["water"], "hoses": hoses}


class WaterMainIncident(Incident):
    kind = "water_main_break"
    title = "Water main break"
    category = "utility"

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.flow = 1.0
        self.repair_until = -1.0

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            edge = str(self.params.get("edge", ""))
            if not edge:
                # Any street of the city long enough for the scene (not only one with traffic on it right now: it never waits).
                choices = sorted(edge for edge in NET.streets if is_interior_edge(edge, WATER_MAIN_MIN_EDGE_LENGTH))
                if not choices:
                    return
                edge = choices[self.rng.randrange(len(choices))]
            # The lane closure (14 m before the burst) starts as far into the street as a crash scene does, so the queue that
            # forms behind it stays on the street and never backs up into the junction it came from.
            low, high = SCENE_MIN_POSITION + 14.0, max(SCENE_MIN_POSITION + 14.0, edge_length(edge) - SCENE_END_ROOM)
            pos = float(self.params.get("pos", low + self.rng.random() * (high - low)))
            self.edge, self.pos = edge, pos
            from incident_engine import edge_point
            x, y = edge_point(edge, pos, 5.2)
            self.location = {"edge": edge, "pos": round(pos, 1), "x": godot_xy(x, y)[0], "z": godot_xy(x, y)[1], "sx": x, "sy": y}
            # A kerb-side burst floods the lane: traffic slows through the water
            # until the crew coning the lane closes it physically.
            self.engine.road.slow_lane(edge, 4.5)
            self.engine.events.push(self.now, {"kind": "water_burst", "incident": self.id})
            stops = self.engine.scene_planner.point_stops(self, edge, pos)
            self.scene["planned_stops"] = stops
            for kind, role in [("utility", "repair"), ("police", "traffic_control")]:
                self.request_unit(kind, role, stops[0], response=kind == "police")
            self.note("Water erupting at the kerb; traffic slowed through the flooded lane")
            self.set_phase("responding")
        if self.phase == "cleanup":
            self._watch_units(snapshot)
            if self.wrap_up_done():
                self.note("Utility crew and police have left the scene")
                self.set_phase("resolved")
            return
        self.maintain_block(snapshot)
        self._service_unit_requests()
        self._watch_units(snapshot)
        crews = self.units_on_scene("repair")
        if self.units_on_scene() and not self.scene.get("lane_closed"):
            # The first unit stopped in the lane is an obstruction: the lane is
            # closed (and flagged) from then on, never left as a bare queue.
            self.engine.road.close_lane(self.id, self.edge, max(0.0, self.pos - 14.0), min(edge_length(self.edge) - 2.0, self.pos + 6.0))
            self.scene["lane_closed"] = True
        if self.phase == "responding" and crews:
            self.set_phase("working")
            self.repair_until = self.now + (70.0 if not self.resolve_requested else 4.0)
            self.note("Utility crew on scene: lane coned off, isolation valve located")
        if self.phase == "working":
            if self.resolve_requested:
                self.repair_until = min(self.repair_until, self.now + 4.0)
            remaining = max(0.0, self.repair_until - self.now)
            self.flow = max(0.0, min(1.0, remaining / 35.0))
            if self.now >= self.repair_until:
                self.engine.road.release(self.id)
                self.engine.road.release_slow_lane(self.edge)
                self.note("Main isolated and repaired; lane reopened, crew and police packing up")
                self.start_wrap_up()
        elif self.phase == "responding" and self.resolve_requested:
            self.engine.road.release(self.id)
            self.engine.road.release_slow_lane(self.edge)
            self.release_units()
            self.set_phase("resolved")
        self.scene["water"] = {"flow": round(self.flow, 3), "kerb_offset": 5.2}


class SignalFailureIncident(Incident):
    kind = "signal_failure"
    title = "Traffic signal failure"
    category = "infrastructure"

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.junction = str(params.get("junction", ""))
        self.repair_until = -1.0

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            lights = sorted(self.traci.trafficlight.getIDList())
            busy = {incident.location.get("junction") for incident in self.engine.incidents.values() if incident is not self}
            if not self.junction:
                options = [tls for tls in lights if tls not in busy]
                self.junction = options[self.rng.randrange(len(options))]
            x, y = NET.node_xy(self.junction)
            self.location = {"junction": self.junction, "x": godot_xy(x, y)[0], "z": godot_xy(x, y)[1], "sx": x, "sy": y}
            self.engine.road.take_junction(self.junction, "dark", [], self.now)
            stops = self.engine.scene_planner.junction_stops(self, self.junction, [])
            self.scene["planned_stops"] = stops
            for index, (kind, role) in enumerate([("police", "traffic_control"), ("utility", "repair")]):
                self.request_unit(kind, role, stops[min(index, len(stops) - 1)], response=kind == "police")
            self.note("Controller fault: signals dark, drivers treating the junction as unsignalled")
            self.set_phase("responding")
        if self.phase == "cleanup":
            self._watch_units(snapshot)
            if self.wrap_up_done():
                self.note("Crew and police have left the junction")
                self.set_phase("resolved")
            self.scene["junction_control"] = self.engine.road.junction_public(self.junction)
            return
        self._service_unit_requests()
        self._watch_units(snapshot)
        if self.units_on_scene("traffic_control") and self.engine.road.junctions.get(self.junction) and self.engine.road.junctions[self.junction].mode == "dark":
            self.engine.road.release_junction(self.junction)
            self.engine.road.take_junction(self.junction, "police", [], self.now)
            self.set_phase("working")
            self.note("Officer directing traffic manually")
        if self.units_on_scene("repair") and self.repair_until < 0.0:
            self.repair_until = self.now + (45.0 if not self.resolve_requested else 3.0)
            self.note("Technician resetting the signal controller")
        if self.resolve_requested and self.repair_until > self.now + 3.0:
            self.repair_until = self.now + 3.0
        if (self.repair_until >= 0.0 and self.now >= self.repair_until) or (self.resolve_requested and not self.units):
            self.engine.road.release_junction(self.junction)
            self.note("Signals restored to their normal program; crew and police packing up")
            self.start_wrap_up()
        self.scene["junction_control"] = self.engine.road.junction_public(self.junction)


class GarbageCollectionIncident(Incident):
    """A municipal collection round: the refuse truck leaves the sanitation
    depot, stops beside each container on its route, the crew wheels the
    container to the hopper, tips it and returns it to the kerb, then the
    truck moves on; after the last stop it drives back to the depot."""
    phones = False      # a scheduled service round: nobody phones for it

    kind = "garbage_collection"
    title = "Garbage collection round"
    category = "service"
    ROUND_STOPS = 3
    # Without Godot (headless) a stop takes this long once the truck is there.
    HEADLESS_STOP_SECONDS = 35.0

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        self.route: list[dict] = []
        self.stop_index = -1
        self.arrived_at = -1.0
        self.stop_done = False
        self.collected: list[str] = []

    def _plan_round(self) -> None:
        bins = load_garbage_bins()
        if not bins:
            return
        start = next((entry for entry in bins if entry["id"] == self.params.get("bin")), None)
        if start is None:
            # Rounds start in the depot's own district: one of the containers
            # closest to the sanitation depot.
            depot = next((depot for depot in self.engine.fleet.depots if depot.get("id") == "SANITATION-DEPOT"), None)
            door = depot.get("door", [0.0, 0.0]) if depot else [0.0, 0.0]
            nearby = sorted(bins, key=lambda entry: math.hypot(entry["x"] - door[0], entry["z"] - door[1]))[:6]
            start = nearby[self.rng.randrange(len(nearby))]
        # Each next stop is the container the truck reaches soonest by road.
        route, remaining = [start], [entry for entry in bins if entry is not start]
        while len(route) < self.ROUND_STOPS and remaining:
            last = route[-1]
            remaining.sort(key=lambda entry: math.hypot(entry["x"] - last["x"], entry["z"] - last["z"]))
            route.append(min(remaining[:8], key=lambda entry: self._drive_seconds(last, entry)))
            remaining.remove(route[-1])
        self.route = route

    def _drive_seconds(self, origin: dict, target: dict) -> float:
        try:
            found = self.traci.simulation.findRoute(origin["edge"], target["edge"])
            return float(found.travelTime) - (float(origin["stop_pos"]) - float(target["stop_pos"])) / 10.0 if found.edges else math.inf
        except self.traci.exceptions.TraCIException:
            return math.inf

    def _locate(self, entry: dict) -> None:
        from incident_engine import edge_point
        x, y = edge_point(entry["edge"], float(entry["pos"]), 4.4)
        self.location = {"edge": entry["edge"], "pos": entry["pos"], "x": entry["x"], "z": entry["z"], "sx": x, "sy": y, "bin": entry["id"]}

    def _stop_for(self, entry: dict) -> dict:
        return self.engine.scene_planner.stop(entry["edge"], float(entry["stop_pos"]))

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            self._plan_round()
            if not self.route:
                self.note("No refuse containers sited in the city")
                self.set_phase("resolved")
                return
            self.stop_index = 0
            self._locate(self.route[0])
            self.request_unit("garbage", "collection", self._stop_for(self.route[0]), response=False)
            self.note(f"Collection round of {len(self.route)} containers: {', '.join(entry['id'] for entry in self.route)}")
            self.set_phase("responding")
        if self.phase == "cleanup":
            if self.wrap_up_done():
                self.note("The truck has left the last stop")
                self.set_phase("resolved")
            return
        self._service_unit_requests()
        unit = next((self.engine.fleet.units.get(unit_id) for unit_id in self.units), None)
        if unit is not None and self.phase != "arming" and unit.incident_id != self.id and unit.status in ("on_scene", "garaged", "patrol"):
            # The truck is no longer working this round (released elsewhere):
            # the round ends rather than waiting on it forever.
            self.engine.road.release(self.id)
            self.note("Round ended: the truck was released")
            self.set_phase("resolved")
            return
        if self.resolve_requested and (unit is None or unit.status != "on_scene"):
            self.release_units()
            self.engine.road.release(self.id)
            self.note("Round called off")
            self.set_phase("resolved")
        elif unit is not None and unit.status == "on_scene" and unit.incident_id == self.id:
            if self.arrived_at < 0.0:
                self.arrived_at = self.now
                self.stop_done = False
                self.set_phase("working")
                entry = self.route[self.stop_index]
                # The stopped truck closes its lane with room behind its tail
                # for the crew and the container; traffic is flagged past.
                tail = float(entry["stop_pos"]) - 8.6
                self.engine.road.close_lane(self.id, entry["edge"], max(0.0, tail - 7.0), float(entry["stop_pos"]) + 0.5)
                self.note(f"{unit.id} stopped at {entry['id']}; crew collecting")
            headless = (self.engine.fleet.godot_silent(self.now) and self.now - self.arrived_at >= self.HEADLESS_STOP_SECONDS) or self.now - self.arrived_at >= 150.0
            if self.stop_done or headless or self.resolve_requested:
                self._next_stop(unit)
        self.scene["collection"] = {
            "route": [entry["id"] for entry in self.route], "stop": self.stop_index,
            "bin": self.route[self.stop_index]["id"] if 0 <= self.stop_index < len(self.route) else "",
            "collected": list(self.collected),
        }

    def _next_stop(self, unit) -> None:
        self.engine.road.release(self.id)
        self.collected.append(self.route[self.stop_index]["id"])
        self.arrived_at = -1.0
        self.stop_index += 1
        if self.stop_index < len(self.route) and not self.resolve_requested:
            entry = self.route[self.stop_index]
            self._locate(entry)
            self.units[unit.id]["stop"] = self._stop_for(entry)
            self.engine.fleet.move_on(unit, self.units[unit.id]["stop"], self.now)
            self.set_phase("responding")
            self.note(f"{unit.id} moving on to {entry['id']}")
        else:
            self.stop_index = len(self.route) - 1
            self.note(f"Round complete: {len(self.collected)} containers emptied; {unit.id} returning to the depot")
            self.start_wrap_up()

    def acknowledge(self, action: str, command: dict) -> str:
        if action == "service_stop_done" and str(command.get("bin", "")) == self.location.get("bin"):
            self.stop_done = True
            return "ok"
        return super().acknowledge(action, command)


_GARBAGE_BINS: list[dict] | None = None


def load_garbage_bins() -> list[dict]:
    global _GARBAGE_BINS
    if _GARBAGE_BINS is None:
        import json
        from pathlib import Path
        path = Path(__file__).resolve().parent.parent / "sumo" / "garbage_bins.json"
        _GARBAGE_BINS = json.loads(path.read_text(encoding="utf-8")).get("bins", []) if path.is_file() else []
    return _GARBAGE_BINS


class UtilityCrisisIncident(Incident):
    """A supply crisis: the source a part of the city depends on fails (the power plant loses generation, a reservoir's
    supply stops). The twin applies it to its utilities (the source runs down with demand, sectors fall dark or dry as it
    empties, nothing refills it until the repair), reports it to the City Brain like any incident, and sends the utility crew
    to the failed site. What the partner layers do meanwhile (shed or ration sectors, valves, pumps, public alerts) is up to
    them, through the twin's tools. The crisis ends when the crew has repaired the source."""

    kind = "utility_crisis"
    title = "Utility crisis"
    category = "utility"
    REPAIR_SECONDS = 150.0

    def __init__(self, engine, incident_id: str, params: dict) -> None:
        super().__init__(engine, incident_id, params)
        site = params.get("site") or {}
        self.target = str(params.get("target", ""))
        self.sectors = [str(sector) for sector in params.get("sectors", [])]
        self.site = {"x": float(site.get("x", 0.0)), "z": float(site.get("z", 0.0)), "name": str(site.get("name", ""))}
        self.edge, self.pos = "", 0.0
        self.repair_until = -1.0
        self.severity = "severe"

    def step(self, snapshot: dict) -> None:
        if self.phase == "arming":
            if not self.target:
                self.note("No failed source was named (the city's utilities did not answer)")
                self.set_phase("resolved")
                return
            # The crew's truck stops by the network equipment it repairs (the meter nearest the failed source), else by the site.
            work = self.params.get("work") or {}
            wx, wz = (float(work["x"]), float(work["z"])) if "x" in work and "z" in work else (self.site["x"], self.site["z"])
            sx, sy = wx + NET.half_x, wz + NET.half_y
            street, _distance = NET.nearest_street(sx, sy, 400.0, lambda street: street.length >= 30.0 and not street.id.startswith(":"))
            if street is None:
                self.note("No street reaches the failed site")
                self.set_phase("resolved")
                return
            from incident_engine import edge_point
            self.edge = street.id
            self.pos = min(max(SCENE_MIN_POSITION + 6.0, street.length * 0.5), max(SCENE_MIN_POSITION + 6.0, street.length - SCENE_END_ROOM))
            x, y = edge_point(self.edge, self.pos, 5.2)
            # The incident is where the crew works (the street at the site), which is where a watching camera goes; the failed
            # source itself may stand off the road (a generation hub beyond the city, a reservoir compound).
            gx, gz = godot_xy(x, y)
            self.location = {"edge": self.edge, "pos": round(self.pos, 1), "x": gx, "z": gz, "sx": x, "sy": y,
                             "site": self.site["name"], "site_x": self.site["x"], "site_z": self.site["z"], "sectors": list(self.sectors)}
            self.scene["crisis"] = {"kind": self.crisis, "source": self.target, "site": self.site["name"], "sectors": list(self.sectors), "active": True}
            self.engine.events.push(self.now, {"kind": "utility_crisis", "incident": self.id, "crisis": self.crisis, "target": self.target, "sectors": list(self.sectors)})
            stops = self.engine.scene_planner.point_stops(self, self.edge, self.pos)
            self.scene["planned_stops"] = stops
            self.request_unit("utility", "repair", stops[0], response=True)
            self.note(self.onset_note())
            self.set_phase("responding")
        if self.phase == "cleanup":
            self._watch_units(snapshot)
            if self.wrap_up_done():
                self.note("Utility crew has left the site")
                self.set_phase("resolved")
            return
        self.maintain_block(snapshot)
        self._service_unit_requests()
        self._watch_units(snapshot)
        crews = self.units_on_scene("repair")
        if self.units_on_scene() and not self.scene.get("lane_closed"):
            # The crew's truck parked in the lane is an obstruction: the lane is closed (and flagged) while it works.
            self.engine.road.close_lane(self.id, self.edge, max(0.0, self.pos - 14.0), min(edge_length(self.edge) - 2.0, self.pos + 6.0))
            self.scene["lane_closed"] = True
        if self.phase == "responding" and crews:
            self.set_phase("working")
            self.repair_until = self.now + (self.REPAIR_SECONDS if not self.resolve_requested else 4.0)
            self.note(self.work_note())
        if self.phase == "working":
            if self.resolve_requested:
                self.repair_until = min(self.repair_until, self.now + 4.0)
            if self.now >= self.repair_until:
                self._restore()
                self.start_wrap_up()
        elif self.phase == "responding" and self.resolve_requested:
            self._restore()
            self.release_units()
            self.set_phase("resolved")

    def _restore(self) -> None:
        if not self.scene.get("crisis", {}).get("active"):
            return
        self.scene["crisis"]["active"] = False
        self.engine.road.release(self.id)
        self.engine.events.push(self.now, {"kind": "utility_restored", "incident": self.id, "crisis": self.crisis, "target": self.target, "sectors": list(self.sectors)})
        self.note(self.restored_note())

    crisis = ""

    def work_label(self, fallback: str) -> str:
        """Where the crew works: the network meter by the failed source, when the city named one."""
        work = self.params.get("work") or {}
        return f"meter {work['name']} by {self.site['name'] or fallback}" if work.get("name") else fallback

    # The failure is seen on the utility's own monitoring: its control room calls the crews, no one at the site does.
    def _pick_caller(self) -> str:
        return "control_room"

    def caller_label(self, caller: str) -> str:
        return "The utility's control room" if caller == "control_room" else super().caller_label(caller)

    def _caller_ready(self, caller: str) -> bool:
        return True if caller == "control_room" else super()._caller_ready(caller)

    def onset_note(self) -> str:
        return "Supply failed"

    def work_note(self) -> str:
        return "Utility crew on site"

    def restored_note(self) -> str:
        return "Supply restored"


class PowerCrisisIncident(UtilityCrisisIncident):
    kind = "power_crisis"
    title = "Power supply crisis"
    crisis = "power"

    def onset_note(self) -> str:
        return f"The power plant lost most of its generation: the city runs on what is stored, sectors {', '.join(self.sectors)} go dark as it runs out"

    def work_note(self) -> str:
        return f"Utility crew at {self.work_label('the power plant')}: generator fault located, repair under way"

    def restored_note(self) -> str:
        return "Generation back on line: the grid is recharging and supply returns to every sector"


class WaterCrisisIncident(UtilityCrisisIncident):
    kind = "water_crisis"
    title = "Water supply crisis"
    crisis = "water"

    def onset_note(self) -> str:
        return f"{self.site['name'] or self.target} lost its supply (pump station fault): sectors {', '.join(self.sectors)} draw on what it holds and run dry as it empties"

    def work_note(self) -> str:
        return f"Utility crew at {self.work_label('the reservoir')}: pump station fault located, repair under way"

    def restored_note(self) -> str:
        return "Pump station repaired: the reservoir refills and water returns to its sectors"


INCIDENT_TYPES = {
    cls.kind: cls for cls in (
        RearEndIncident, RedLightIncident, OvertakeIncident, SecondaryCollisionIncident, BreakdownIncident, VehicleFireIncident,
        LostLoadIncident, BuildingFireIncident, WaterMainIncident, SignalFailureIncident, GarbageCollectionIncident,
        PowerCrisisIncident, WaterCrisisIncident,
    )
}
