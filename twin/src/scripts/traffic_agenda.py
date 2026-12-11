"""The vehicles' daily agendas, the way the citizens have theirs (society_kernel.gd).

Every civilian vehicle of the closed fleet (the trips of sumo/city.rou.xml: cars, taxis, buses) owns one agenda a day: who drives
it (a commuter, someone on errands, a delivery round, a day or night taxi, a bus line) and, minute by minute, whether it is out
driving or parked (at home, at work, at the depot). The agenda is drawn from the vehicle's slot and the day, so it is the same
every run.

FleetScheduler keeps SUMO on those agendas, on the city clock Godot sends (`city_clock`, every city minute):
* a car whose agenda turns to parked drives to the nearest car park with room and parks (the normal visible way in); with every
  lot full it leaves the city by the nearest gate;
* a parked car whose agenda turns to driving leaves its bay; a vehicle that is out of the city comes in at a gate;
* when the operator moves the clock (`jump`), the agendas hold at once: every vehicle in the streets whose agenda says parked is
  taken off the road and put in a bay (or away when the lots are full), and Godot fades it out (`vanished` in the packet).
Before the first clock message nothing is changed (SUMO's own tests run without Godot).
"""
from __future__ import annotations

import math
import time
import random
import zlib

CIVILIAN_PREFIX = "civ_"
INCIDENT_PREFIX = "civ_inc"
VANISHED_KEEP_SECONDS = 3.0
NATURAL_ADMISSIONS = 2        # vehicles let in at the gates per check as the agendas fill the streets
JUMP_ADMISSIONS = 6           # after a clock change


def hhmm(minute: float) -> str:
    minute = int(minute) % 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _entry(start: int, end: int, activity: str, driving: bool) -> dict:
    return {"start": int(start), "end": int(end), "activity": activity, "driving": bool(driving)}


class FleetAgenda:
    """Which vehicle drives when. Slots are the route file's trips; a replacement vehicle takes the slot it stands in for."""

    def __init__(self, trips: list[tuple[str, str]], seed: int = 1407) -> None:
        self.seed = seed
        self.slot_types = [vehicle_type for _, vehicle_type in trips]
        self.slot_by_id: dict[str, int] = {vehicle_id: index for index, (vehicle_id, _) in enumerate(trips)}
        self.profiles = [self._profile(index, vehicle_type) for index, vehicle_type in enumerate(self.slot_types)]
        self._cache: dict[tuple[int, int], list[dict]] = {}

    # ---- who drives each vehicle

    def _profile(self, slot: int, vehicle_type: str) -> str:
        roll = random.Random(self.seed * 7919 + slot).random()
        if vehicle_type == "bus":
            return "bus line"
        if vehicle_type == "taxi":
            return "night taxi" if roll < 0.2 else "day taxi"
        if roll < 0.46:
            return "commuter"
        if roll < 0.72:
            return "errands"
        if roll < 0.92:
            return "delivery round"
        return "night worker"

    def agenda(self, slot: int, day: int) -> list[dict]:
        key = (slot, day)
        if key not in self._cache:
            if len(self._cache) > 4000:
                self._cache.clear()
            self._cache[key] = self._make(slot, day)
        return self._cache[key]

    def _make(self, slot: int, day: int) -> list[dict]:
        rng = random.Random(self.seed * 104729 + slot * 977 + day * 31)
        profile = self.profiles[slot]
        if profile == "bus line":
            start, end = rng.randint(320, 350), rng.randint(1420, 1439)
            return [_entry(0, start, "at the bus depot", False), _entry(start, end, "bus line service", True), _entry(end, 1440, "at the bus depot", False)]
        if profile == "day taxi":
            start, pause = rng.randint(360, 480), rng.randint(720, 840)
            end = rng.randint(1260, 1350)
            return [_entry(0, start, "parked at home", False), _entry(start, pause, "taxi service", True), _entry(pause, pause + 45, "taxi stand break", False),
                    _entry(pause + 45, end, "taxi service", True), _entry(end, 1440, "parked at home", False)]
        if profile == "night taxi":
            off, on = rng.randint(330, 390), rng.randint(1140, 1230)
            return [_entry(0, off, "night taxi service", True), _entry(off, on, "parked at home (sleeping)", False), _entry(on, 1440, "night taxi service", True)]
        if profile == "commuter":
            leave = rng.randint(400, 500)
            back = rng.randint(990, 1090)
            entries = [_entry(0, leave, "parked at home", False), _entry(leave, leave + rng.randint(25, 50), "commute to work", True)]
            entries.append(_entry(entries[-1]["end"], back, "parked at work", False))
            entries.append(_entry(back, back + rng.randint(25, 50), "drive home", True))
            if rng.random() < 0.45:
                out = entries[-1]["end"] + rng.randint(60, 120)
                entries.append(_entry(entries[-1]["end"], out, "parked at home", False))
                entries.append(_entry(out, min(out + rng.randint(60, 110), 1360), "evening outing", True))
            entries.append(_entry(entries[-1]["end"], 1440, "parked at home", False))
            return entries
        if profile == "errands":
            first, second = rng.randint(510, 630), rng.randint(870, 990)
            back = first + rng.randint(90, 170)
            home = second + rng.randint(80, 150)
            return [_entry(0, first, "parked at home", False), _entry(first, back, "errands in town", True), _entry(back, second, "parked at home", False),
                    _entry(second, home, "shopping trip", True), _entry(home, 1440, "parked at home", False)]
        if profile == "delivery round":
            start, lunch, end = rng.randint(400, 450), rng.randint(720, 760), rng.randint(1000, 1080)
            return [_entry(0, start, "at the depot", False), _entry(start, lunch, "delivery round", True), _entry(lunch, lunch + 50, "lunch break", False),
                    _entry(lunch + 50, end, "delivery round", True), _entry(end, 1440, "at the depot", False)]
        # night worker
        go, back = rng.randint(1290, 1350), rng.randint(360, 420)
        return [_entry(0, back, "night shift work", False), _entry(back, back + 35, "drive home from the night shift", True), _entry(back + 35, go, "parked at home", False),
                _entry(go, 1440, "drive to the night shift", True)]

    def _normalised(self, slot: int, day: int) -> list[dict]:
        entries = sorted(self.agenda(slot, day), key=lambda entry: entry["start"])
        result: list[dict] = []
        cursor = 0
        for entry in entries:
            start, end = max(cursor, entry["start"]), min(1440, entry["end"])
            if start > cursor:
                result.append(_entry(cursor, start, "parked at home", False))
            if end > start:
                result.append(dict(entry, start=start, end=end))
                cursor = end
        if cursor < 1440:
            result.append(_entry(cursor, 1440, "parked at home", False))
        return result

    def day_plan(self, slot: int, day: int) -> list[dict]:
        return self._normalised(slot, day)

    def entry_at(self, slot: int, day: int, minute: float) -> tuple[dict, dict]:
        plan = self.day_plan(slot, day)
        for index, entry in enumerate(plan):
            if entry["start"] <= minute < entry["end"]:
                following = plan[index + 1] if index + 1 < len(plan) else self.day_plan(slot, day + 1)[0]
                return entry, following
        return plan[-1], self.day_plan(slot, day + 1)[0]

    def driving(self, slot: int, day: int, minute: float) -> bool:
        return bool(self.entry_at(slot, day, minute)[0]["driving"])

    def driving_slots(self, day: int, minute: float) -> list[int]:
        return [slot for slot in range(len(self.slot_types)) if self.driving(slot, day, minute)]

    # ---- vehicles and slots

    def slot_of(self, vehicle_id: str) -> int | None:
        return self.slot_by_id.get(vehicle_id)

    def bind(self, vehicle_id: str, slot: int) -> None:
        for other, bound in list(self.slot_by_id.items()):
            if bound == slot and other != vehicle_id:
                del self.slot_by_id[other]
        self.slot_by_id[vehicle_id] = slot

    def describe(self, vehicle_id: str, day: int, minute: float) -> dict:
        slot = self.slot_of(vehicle_id)
        if slot is None:
            return {}
        now, following = self.entry_at(slot, day, minute)
        return {"who": self.profiles[slot], "now": now["activity"], "driving": now["driving"], "until": hhmm(now["end"]), "next": following["activity"]}

    def full(self, vehicle_id: str, day: int) -> list[dict]:
        slot = self.slot_of(vehicle_id)
        if slot is None:
            return []
        return [{"from": hhmm(entry["start"]), "to": hhmm(entry["end"]) if entry["end"] < 1440 else "24:00", "activity": entry["activity"], "driving": entry["driving"]}
                for entry in self.day_plan(slot, day)]


class FleetScheduler:
    """Keeps SUMO's civilian vehicles on their agendas (see the module text)."""

    def __init__(self, traci_module, agenda: FleetAgenda, parking, outbound_gates: list, inbound_gates: list, civilian_types: tuple) -> None:
        self.traci = traci_module
        self.agenda = agenda
        self.parking = parking
        self.outbound = outbound_gates
        self.inbound = inbound_gates
        self.civilian_types = civilian_types
        self.active = False
        self.minute = 9 * 60.0
        self.day = 0
        self.jump_pending = False
        self.followed = ""
        self.leaving: set[str] = set()       # on their way out of the city by a gate (lots full)
        self.vanished: dict[str, float] = {}  # taken off the road by a clock change: Godot fades them out
        self._agenda_sent: dict[str, tuple] = {}  # vehicle id -> (agenda last sent, when): Godot keeps the last one it got
        self.removed_ids: set[str] = set()
        self.admitted = 0
        self.now = 0.0
        if parking is not None:
            parking.may_leave = self._may_leave

    # ---- clock

    def set_clock(self, minute: float, day: int, jump: bool, followed: str = "") -> str:
        first = not self.active
        self.active = True
        self.minute, self.day = float(minute) % 1440.0, int(day)
        if jump or first:
            self.jump_pending = True
            self.followed = followed
        return f"city clock {hhmm(self.minute)}" + (" (agendas applied at once)" if jump else "")

    def _may_leave(self, vehicle_id: str) -> bool:
        if not self.active:
            return True
        slot = self.agenda.slot_of(vehicle_id)
        return slot is None or self.agenda.driving(slot, self.day, self.minute)

    # ---- per check

    def _is_civilian(self, vehicle_id: str, data: dict) -> bool:
        return vehicle_id.startswith(CIVILIAN_PREFIX) and not vehicle_id.startswith(INCIDENT_PREFIX) and str(data.get("type", "")) in self.civilian_types

    def _slot_for(self, vehicle_id: str, taken: set[int], wanted_driving: bool) -> int | None:
        slot = self.agenda.slot_of(vehicle_id)
        if slot is not None:
            return slot
        for candidate in range(len(self.agenda.slot_types)):
            if candidate not in taken and self.agenda.driving(candidate, self.day, self.minute) == wanted_driving:
                self.agenda.bind(vehicle_id, candidate)
                return candidate
        return None

    def step(self, snapshot: dict, controlled: set[str], now: float) -> None:
        self.now = now
        self.vanished = {vehicle_id: at for vehicle_id, at in self.vanished.items() if now - at <= VANISHED_KEEP_SECONDS}
        if not self.active:
            return
        jump, self.jump_pending = self.jump_pending, False
        in_traffic = {vehicle_id: data for vehicle_id, data in snapshot.items() if self._is_civilian(vehicle_id, data)}
        lot_cars = self.parking.lot_cars() if self.parking is not None else {}
        self.leaving &= set(in_traffic)
        taken: set[int] = set()
        for vehicle_id in list(in_traffic) + list(lot_cars):
            slot = self.agenda.slot_of(vehicle_id)
            if slot is not None:
                taken.add(slot)
        # Vehicles in the streets whose agenda says parked.
        for vehicle_id, data in in_traffic.items():
            slot = self._slot_for(vehicle_id, taken, wanted_driving=True)
            if slot is not None:
                taken.add(slot)
            # A vehicle with no slot is one too many for the fleet (a replacement made before the agendas began): it goes home.
            if vehicle_id in controlled or (slot is not None and self.agenda.driving(slot, self.day, self.minute)):
                continue
            if jump:
                self._take_off_road(vehicle_id, data)
            elif self.parking is not None and vehicle_id in self.parking.intents:
                continue
            elif vehicle_id not in self.leaving and not (self.parking is not None and self.parking.request_park(vehicle_id, snapshot)):
                # Only when every lot is full does it leave the city; a lot that is merely busy at its gate is tried again.
                if self.parking is None or not self.parking.has_room():
                    self._send_out(vehicle_id, data)
        # Parked vehicles whose agenda says driving.
        if self.parking is not None:
            for vehicle_id, car in lot_cars.items():
                slot = self.agenda.slot_of(vehicle_id)
                if slot is None:
                    continue
                driving = self.agenda.driving(slot, self.day, self.minute)
                if driving and car.get("overnight") and car.get("phase") == "parked":
                    self.parking.wake(vehicle_id)
                elif not driving and car.get("phase") == "parked":
                    car["overnight"], car["leave_at"] = True, float("inf")
                elif not driving and jump:
                    self.parking.keep_parked(vehicle_id)
        # Vehicles out of the city whose agenda says driving come in at a gate.
        present = set(in_traffic) | set(lot_cars) | set(self.vanished)
        try:
            pending = {vehicle_id for vehicle_id in self.traci.simulation.getPendingVehicles()}
        except self.traci.exceptions.TraCIException:
            pending = set()
        occupied_slots = {self.agenda.slot_of(vehicle_id) for vehicle_id in present | pending} - {None}
        away_driving = [slot for slot in self.agenda.driving_slots(self.day, self.minute) if slot not in occupied_slots]
        for slot in away_driving[: (JUMP_ADMISSIONS if jump else NATURAL_ADMISSIONS)]:
            self._admit(slot)

    def _take_off_road(self, vehicle_id: str, data: dict) -> None:
        if self.parking is not None:
            self.parking.cancel_intent(vehicle_id)
        try:
            self.traci.vehicle.unsubscribe(vehicle_id)
        except self.traci.exceptions.TraCIException:
            pass
        try:
            self.traci.vehicle.remove(vehicle_id)
        except self.traci.exceptions.TraCIException:
            return
        self.removed_ids.add(vehicle_id)
        self.vanished[vehicle_id] = self.now
        front_x, front_y = data.get("front", (0.0, 0.0))
        if self.parking is not None:
            cls = self.parking.class_of(str(data.get("type", "car")))
            self.parking.park_directly(vehicle_id, str(data.get("type", "car")), cls, float(front_x), float(front_y))

    def _send_out(self, vehicle_id: str, data: dict) -> None:
        """Every lot is full: the car leaves the city by the nearest gate (it parks outside the map)."""
        front_x, front_y = data.get("front", (0.0, 0.0))
        gates = sorted(self.outbound, key=lambda gate: (gate[1] - front_x) ** 2 + (gate[2] - front_y) ** 2)
        for gate in gates[:4]:
            try:
                self.traci.vehicle.changeTarget(vehicle_id, gate[0])
                self.leaving.add(vehicle_id)
                return
            except self.traci.exceptions.TraCIException:
                continue

    def _admit(self, slot: int) -> None:
        gate = self.inbound[(slot * 13 + self.admitted * 7) % len(self.inbound)]
        vehicle_id = f"civ_a{self.admitted:05d}"
        self.admitted += 1
        route_id = f"route_{vehicle_id}"
        try:
            self.traci.route.add(route_id, [gate])
            self.traci.vehicle.add(vehicle_id, route_id, typeID=self.agenda.slot_types[slot], depart="now", departLane="best", departSpeed="max")
        except self.traci.exceptions.TraCIException:
            return
        self.agenda.bind(vehicle_id, slot)

    def consume_removed_ids(self) -> set[str]:
        removed, self.removed_ids = self.removed_ids, set()
        return removed

    # ---- published

    AGENDA_RESEND_SECONDS = 1.0

    def annotate(self, vehicle_id: str, entry: dict, now: float | None = None) -> None:
        ## A vehicle's agenda goes out when it changes and otherwise about once a second (Godot keeps the last one it got):
        ## sent with every vehicle in every packet it added some 7 KB to each, and a full city overflowed the UDP limit.
        if self.active and vehicle_id.startswith(CIVILIAN_PREFIX) and not vehicle_id.startswith(INCIDENT_PREFIX):
            described = self.agenda.describe(vehicle_id, self.day, self.minute)
            agenda = described or {"who": "visitor", "now": "leaving the city", "driving": True, "until": "", "next": "away"}
            now = time.monotonic() if now is None else now
            last = self._agenda_sent.get(vehicle_id)
            if last is None or last[0] != agenda or now - last[1] >= self.AGENDA_RESEND_SECONDS:
                entry["agenda"] = agenda
                self._agenda_sent[vehicle_id] = (agenda, now)

    def forget_sent(self, present_ids) -> None:
        for vehicle_id in [known for known in self._agenda_sent if known not in present_ids]:
            del self._agenda_sent[vehicle_id]

    def public_state(self, in_traffic: int) -> dict:
        lot_cars = self.parking.lot_cars() if self.parking is not None else {}
        return {"active": self.active, "clock": hhmm(self.minute), "driving_target": len(self.agenda.driving_slots(self.day, self.minute)) if self.active else in_traffic,
                "in_traffic": in_traffic, "parked": len(lot_cars), "leaving_city": len(self.leaving), "fleet": len(self.agenda.slot_types)}
