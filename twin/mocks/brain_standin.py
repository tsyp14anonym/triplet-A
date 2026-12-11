#!/usr/bin/env python3
"""Stand-in for the City Brain layer.

Runs as its own process with its own key pair (standins.conf [brain]) and talks to the twin and the Guardian over MCP inside
mutual TLS, exactly as the real City Brain would:

* its tools (called by the twin): report_incident (an incident and the emergency calls that need a responding unit) and
  close_incident;
* for each report it asks the Guardian to verify it (the Guardian's verify_report), reads the emergency fleet from the twin
  (list_emergency_units) and answers every call with a unit through the twin's actuator tool dispatch_units;
* its rule is the dispatcher's classic one: the closest free unit of the kind asked for (a patrol car already on the road
  counts at 0.8 of its distance; a unit in its station adds 60 m to leave it), mutual aid from outside the city once the
  twin allows it, otherwise wait. A report the Guardian does not trust is declined, with the reason;
* it briefs the twin's timeline on what it asked the Guardian and why it chose each unit;
* a supply crisis (power_crisis, water_crisis) also gets the operator's crisis playbook, carried out through the twin's tools
  once the Guardian has confirmed the failure: in a power crisis it sheds the least critical sectors (never one with a
  hospital or an emergency station) until the load fits what the stricken plant still delivers, and alerts them by sms; in a
  water crisis it rations the sectors the failed reservoir feeds (cuts the least critical ones so the water lasts for the
  others) and asks everyone it feeds to save water. When the twin reports the incident closed, it restores every sector it
  cut and sends the all-clear.
"""
from __future__ import annotations

import math
import sys
import threading

from standin_common import Layer, McpError, ToolSpec, log

NAME = "BRAIN"


class Brain:
    def __init__(self) -> None:
        self.layer = Layer("brain", NAME, "City Brain stand-in. The twin reports incidents with report_incident and closes them with close_incident.")
        self.guardian = self.layer.partner("guardian")
        self.guardian_identity = self.layer.data.get("guardian_identity", "guardian").strip()
        self.cases: dict[str, dict] = {}
        self.lock = threading.Lock()
        self.layer.tool(ToolSpec("report_incident", "The twin reports an incident and the emergency calls waiting for a unit. Answered at once; the decision follows "
                                 "through the twin's dispatch_units tool.",
                                 {"type": "object", "properties": {"incident": {"type": "object"}, "requests": {"type": "array"}}, "required": ["incident", "requests"]},
                                 self.report_incident))
        self.layer.tool(ToolSpec("close_incident", "The twin reports that an incident is over.",
                                 {"type": "object", "properties": {"incident": {"type": "string"}, "outcome": {"type": "string"}}, "required": ["incident"]},
                                 self.close_incident))

    # ---- tools

    def report_incident(self, args: dict, meta: dict) -> dict:
        facts = args["incident"] if isinstance(args["incident"], dict) else {}
        requests = [request for request in args["requests"] if isinstance(request, dict) and request.get("id")]
        incident = str(facts.get("id", ""))
        if not incident:
            return {"error": {"code": "bad_value", "message": "incident.id is required"}}
        with self.lock:
            case = self.cases.setdefault(incident, {"verdict": None, "assigned": set(), "lock": threading.Lock(), "decisions": 0})
        crisis = facts.get("crisis") if isinstance(facts.get("crisis"), dict) else None
        if crisis and crisis.get("active") and not case.get("crisis_started"):
            case["crisis_started"] = True
            case["crisis"] = {"kind": crisis.get("kind"), "cut": [], "alerted": []}
            threading.Thread(target=self.manage_crisis, args=(facts, case), daemon=True).start()
        if not requests:
            return {"accepted": True, "case": f"CASE-{incident}", "note": "noted; nothing to decide (no emergency call)"}
        threading.Thread(target=self.decide, args=(facts, requests, case), daemon=True).start()
        fresh = case["verdict"] is None
        return {"accepted": True, "case": f"CASE-{incident}", "note": f"{len(requests)} call(s) taken" + ("; verifying the report with the Guardian" if fresh else "")}

    def close_incident(self, args: dict, meta: dict) -> dict:
        incident = str(args["incident"])
        with self.lock:
            case = self.cases.pop(incident, None)
        if case and case.get("crisis"):
            threading.Thread(target=self.end_crisis, args=(incident, case), daemon=True).start()
        return {"closed": True, "note": f"{case['decisions'] if case else 0} dispatch decision(s) on record"}

    # ---- supply crises

    def manage_crisis(self, facts: dict, case: dict) -> None:
        incident = str(facts["id"])
        crisis = facts["crisis"]
        try:
            with case["lock"]:
                if case["verdict"] is None:
                    case["verdict"] = self.verify(facts)
            if case["verdict"].get("verdict") == "untrusted":
                self.layer.brief("twin", f"No crisis measures for {incident}: the Guardian does not confirm the failure", incident, case["verdict"])
                return
            sectors = self.sector_states(incident)
            protected: set = set()
            if crisis.get("kind") == "power":
                self.shed_power(incident, sectors, protected, case)
            elif crisis.get("kind") == "water":
                self.ration_water(incident, [s for s in crisis.get("sectors", []) if s in sectors], sectors, protected, case, str(crisis.get("site") or "the reservoir"))
        except McpError as error:
            log(NAME, f"{incident} crisis: {error.message}")

    # How much a sector's supply matters, from what is in it (the operator's priority list): a hospital or an emergency
    # station comes first, then where people live (more at night), then hotels, industry, offices and shops.
    SERVICE_WEIGHT = {"hospital": 400.0, "hotel": 12.0, "industry": 8.0, "office": 5.0, "shops": 3.0, "homes": 2.0, "mixed": 2.0}
    STATION_WEIGHT = {"hospital": 400.0, "fire_station": 300.0, "police_station": 250.0, "tow_yard": 10.0}
    RESERVE_HOURS = 4.0                # a failed reservoir must last this long (clock hours) for the sectors it still feeds

    def sector_states(self, incident: str) -> dict:
        """Each sector's supply device (SEC-<sector>): what it uses now, who is there and what is in it."""
        out = {}
        for sector in "ABCDEFGHIJK":
            try:
                data = self.layer.call_twin("read_sensor", {"id": f"SEC-{sector}"}, incident)
            except McpError:
                continue
            readings = data.get("readings") or {}
            state = data.get("state") or {}

            def value(name: str) -> float:
                entry = readings.get(name)
                return float(entry.get("value", 0.0)) if isinstance(entry, dict) else float(entry or 0.0)
            out[sector] = {"demand_kw": value("sector_power_demand") or value("sector_power"),
                           "water_m3h": value("sector_water_demand") or value("sector_water"), "people": value("people_present"),
                           "residents": int(state.get("residents", 0)), "services": dict(state.get("services") or {}),
                           "reservoir": str(state.get("reservoir", "")), "power_cut": bool(state.get("power_cut")), "water_cut": bool(state.get("water_cut"))}
        return out

    def stations(self, incident: str) -> dict:
        """The emergency stations in each sector (get_topology), as {sector: [type, ...]}."""
        try:
            topology = self.layer.call_twin("get_topology", {}, incident)
        except McpError:
            return {}
        found: dict = {}
        for facility in topology.get("facilities", []):
            if facility.get("type") in self.STATION_WEIGHT:
                found.setdefault(str(facility.get("zone_id")), []).append(facility["type"])
        return found

    def priority(self, sector: str, state: dict, stations: dict) -> float:
        score = sum(self.SERVICE_WEIGHT.get(kind, 1.0) * count for kind, count in state["services"].items())
        score += sum(self.STATION_WEIGHT.get(kind, 0.0) for kind in stations.get(sector, []))
        return score + state["people"] / 50.0

    @staticmethod
    def essential(sector: str, state: dict, stations: dict) -> bool:
        """Never cut: a hospital, a fire station or a police station is in the sector."""
        return state["services"].get("hospital", 0) > 0 or any(kind in ("hospital", "fire_station", "police_station") for kind in stations.get(sector, []))

    def protected_zones(self, incident: str) -> set:
        sectors, stations = self.sector_states(incident), self.stations(incident)
        return {sector for sector, state in sectors.items() if self.essential(sector, state, stations)}

    def ranked(self, candidates: list, sectors: dict, stations: dict) -> list:
        """Least important first, as (sector, priority) pairs."""
        return sorted(((k, self.priority(k, sectors[k], stations)) for k in candidates), key=lambda pair: (pair[1], pair[0]))

    def shed_power(self, incident: str, sectors: dict, protected: set, case: dict) -> None:
        stations = self.stations(incident)
        total = sum(s["demand_kw"] for s in sectors.values())
        target = total * 0.5          # the stricken plant still delivers about half the load
        order = self.ranked([k for k in sectors if not self.essential(k, sectors[k], stations) and not sectors[k]["power_cut"]], sectors, stations)
        shed, kept = [], total
        for sector, _score in order:
            if kept <= target:
                break
            self.layer.call_twin("set_sector_service", {"id": f"SEC-{sector}", "service": "power", "state": "cut"}, incident)
            shed.append(sector)
            kept -= sectors[sector]["demand_kw"]
        kept_sectors = sorted(k for k in sectors if k not in shed)
        case["crisis"]["cut"] = [("power", sector) for sector in shed]
        self.layer.brief("twin", f"Power crisis {incident}: shed {', '.join(shed) or 'nothing'} ({total - kept:.0f} of {total:.0f} kW, least important first: "
                                 f"{', '.join(f'{k} {p:.0f}' for k, p in order[:len(shed)])}); {', '.join(kept_sectors)} stay supplied", incident,
                         {"shed": shed, "priorities": {k: round(p, 1) for k, p in order}, "essential": sorted(k for k in sectors if self.essential(k, sectors[k], stations)),
                          "load_kw": round(total), "kept_kw": round(kept)})
        for sector in shed:
            self.alert(incident, case, sector, "sms", "Power is cut in your sector while the power plant is repaired. Please keep fridges closed and unplug heavy appliances.")
        self.alert(incident, case, "ALL", "app", "Power supply crisis: the power plant has lost generation. Save electricity; some sectors are switched off in turn.")

    def ration_water(self, incident: str, fed: list, sectors: dict, protected: set, case: dict, site: str) -> None:
        """Ration the sectors the failed reservoir feeds, least important first, until what is left lasts RESERVE_HOURS."""
        stations = self.stations(incident)
        reservoir = "RSV-" + site.replace("Reservoir ", "")
        volume = 0.0
        try:
            readings = (self.layer.call_twin("read_sensor", {"id": reservoir}, incident).get("readings") or {})
            entry = readings.get("water_volume") or {}
            volume = float(entry.get("value", 0.0)) if isinstance(entry, dict) else float(entry)
        except McpError as error:
            log(NAME, f"{incident} {reservoir}: {error.message}")
        fed = [k for k in fed if k in sectors and sectors[k]["reservoir"] in ("", reservoir)] or [k for k in fed if k in sectors]
        draw = sum(sectors[k]["water_m3h"] for k in fed if not sectors[k]["water_cut"])
        order = self.ranked([k for k in fed if not self.essential(k, sectors[k], stations) and not sectors[k]["water_cut"]], sectors, stations)
        rationed = []
        for sector, _score in order:
            if draw <= 0.0 or volume / draw >= self.RESERVE_HOURS:
                break
            self.layer.call_twin("set_sector_service", {"id": f"SEC-{sector}", "service": "water", "state": "cut"}, incident)
            rationed.append(sector)
            draw -= sectors[sector]["water_m3h"]
        case["crisis"]["cut"] = [("water", sector) for sector in rationed]
        lasts = f"{volume / draw:.1f} h" if draw > 0 else "until the repair"
        self.layer.brief("twin", f"Water crisis {incident}: {reservoir} holds {volume:.0f} m³ for sectors {', '.join(fed)}; rationed {', '.join(rationed) or 'none'} "
                                 f"(least important first); the rest lasts {lasts} for {', '.join(k for k in fed if k not in rationed) or 'no sector'}"
                                 + (f" ({', '.join(k for k in fed if self.essential(k, sectors[k], stations))} essential: hospital or emergency station, never cut)"
                                    if any(self.essential(k, sectors[k], stations) for k in fed) else ""), incident,
                         {"reservoir": reservoir, "volume_m3": round(volume), "fed": fed, "rationed": rationed, "draw_m3h": round(draw, 1),
                          "priorities": {k: round(p, 1) for k, p in order}})
        for sector in fed:
            message = ("Water is cut in your sector while the pump station is repaired. Drinking water is being distributed."
                       if sector in rationed else "Water supply crisis: please use water only for essentials until the pump station is repaired.")
            self.alert(incident, case, sector, "sms", message)

    def alert(self, incident: str, case: dict, zone: str, channel: str, message: str) -> None:
        try:
            self.layer.call_twin("broadcast_alert", {"message": message, "channel": channel, "zone_id": zone}, incident)
            case["crisis"]["alerted"].append(zone)
        except McpError as error:
            log(NAME, f"{incident} alert {zone}: {error.message}")

    def end_crisis(self, incident: str, case: dict) -> None:
        crisis = case["crisis"]
        restored = []
        for service, sector in crisis.get("cut", []):
            try:
                self.layer.call_twin("set_sector_service", {"id": f"SEC-{sector}", "service": service, "state": "restore"}, incident)
                restored.append(sector)
            except McpError as error:
                log(NAME, f"{incident} restore {sector}: {error.message}")
        if crisis.get("alerted"):
            zones = sorted(set(crisis["alerted"]))
            for zone in zones:
                self.alert(incident, {"crisis": {"alerted": []}}, zone, "app", "All clear: supply is restored. Thank you for your patience.")
        self.layer.brief("twin", f"{incident} over: {crisis.get('kind')} restored to sectors {', '.join(restored) or 'none cut'}; all-clear sent", incident)

    # ---- deciding

    def decide(self, facts: dict, requests: list[dict], case: dict) -> None:
        incident = str(facts["id"])
        with case["lock"]:
            try:
                if case["verdict"] is None:
                    case["verdict"] = self.verify(facts)
                verdict = case["verdict"]
                if verdict.get("verdict") == "untrusted":
                    reason = f"the Guardian does not trust this report ({verdict.get('reason', 'no evidence')})"
                    self.layer.brief("twin", f"Not dispatching for {incident}: {reason}", incident, verdict)
                    self.layer.call_twin("dispatch_units", {"incident": incident, "decisions": [
                        {"request": request["id"], "ask": request.get("ask", 1), "action": "decline", "reason": reason} for request in requests]}, incident)
                    return
                fleet = self.layer.call_twin("list_emergency_units", {}, incident).get("units", [])
                decisions = self.choose(facts, requests, fleet, case)
                self.layer.call_twin("dispatch_units", {"incident": incident, "decisions": decisions}, incident)
                case["decisions"] += len(decisions)
            except McpError as error:
                log(NAME, f"{incident}: {error.message}")

    def verify(self, facts: dict) -> dict:
        incident = str(facts["id"])
        self.layer.brief("guardian", f"Asked the Guardian whether the {incident} report can be trusted", incident, {"tool": "verify_report", "incident": facts})
        try:
            verdict = self.guardian.call_tool("verify_report", {"incident": facts}, {"correlationId": incident})
            if self.guardian.peer_identity != self.guardian_identity:
                raise McpError("identity", f"the Guardian's certificate says '{self.guardian.peer_identity}'")
            return verdict
        except McpError as error:
            # An emergency is not left unanswered because the Guardian is down: act on it, and say so.
            self.layer.brief("twin", f"Guardian unreachable ({error.message[:80]}); acting on the {incident} report unverified", incident)
            return {"verdict": "unverified", "reason": error.message}

    @staticmethod
    def choose(facts: dict, requests: list[dict], fleet: list[dict], case: dict) -> list[dict]:
        incident = str(facts["id"])
        busy = {unit.get("unit") for unit in facts.get("units", [])} | {row.get("unit") for row in fleet if row.get("incident") == incident} | case["assigned"]
        decisions = []
        for request in requests:
            target = request.get("location") or facts.get("point") or {"x": 0.0, "z": 0.0}
            best, best_distance, how = None, math.inf, ""
            for row in fleet:
                if row.get("kind") != request.get("kind") or not row.get("available") or row.get("unit") in busy:
                    continue
                if row.get("status") == "patrol" and row.get("vehicle"):
                    where = row.get("location")
                    if not where:
                        continue
                    distance = math.hypot(float(where["x"]) - float(target["x"]), float(where["z"]) - float(target["z"])) * 0.8
                    kind_of_start = f"patrol car {distance / 0.8:.0f} m away"
                else:
                    base = row.get("base") or {"x": 0.0, "z": 0.0}
                    distance = math.hypot(float(base["x"]) - float(target["x"]), float(base["z"]) - float(target["z"])) + 60.0
                    kind_of_start = f"in station {distance - 60.0:.0f} m away"
                if distance < best_distance:
                    best, best_distance, how = row, distance, kind_of_start
            if best is not None:
                busy.add(best["unit"])
                case["assigned"].add(best["unit"])
                decisions.append({"request": request["id"], "ask": request.get("ask", 1), "action": "unit", "unit": best["unit"],
                                  "reason": f"closest free {request.get('kind')} unit ({how})"})
            elif request.get("aid_allowed"):
                decisions.append({"request": request["id"], "ask": request.get("ask", 1), "action": "mutual_aid",
                                  "reason": f"no free {request.get('kind')} unit in the city; mutual aid is due"})
            else:
                decisions.append({"request": request["id"], "ask": request.get("ask", 1), "action": "hold",
                                  "reason": f"no free {request.get('kind')} unit right now"})
        return decisions


def main() -> int:
    return Brain().layer.serve()


if __name__ == "__main__":
    sys.exit(main())
