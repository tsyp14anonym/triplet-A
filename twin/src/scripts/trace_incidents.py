#!/usr/bin/env python3
"""Frame-by-frame recorder for every incident type.

Runs each incident through the same operator path the control room uses and writes, per type, one text file with:
  * the incident's own phase changes, timeline notes, requests and unit statuses (what the engine says it is doing),
  * a 1 Hz table of every involved vehicle exactly as the bridge publishes it to the renderer (so what Godot draws),
  * every per-step anomaly in those published poses (jumps, spins, impossible accelerations, overlaps between bodies),
  * collisions SUMO reported, road control and junction control state, and how many civilians are held near the scene.

usage: trace_incidents.py OUTPUT_DIR [kind ...]
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import sumo_bridge

STEP = 1.0 / 15.0
LIMIT = {"rear_end": 700, "red_light_tbone": 800, "unsafe_overtake": 700, "breakdown": 600, "vehicle_fire": 700,
         "lost_load": 600, "building_fire": 450, "water_main_break": 600, "signal_failure": 600, "garbage_collection": 700}
KINDS = list(LIMIT)


def angle_delta(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def oriented_overlap(a: dict, b: dict) -> bool:
    """Whether two published bodies (oriented rectangles of their real length and width) overlap by more than a few centimetres."""
    def corners(body: dict) -> list[tuple[float, float]]:
        angle = math.radians(float(body.get("angle", 0.0)))
        forward = (math.sin(angle), math.cos(angle))
        right = (forward[1], -forward[0])
        half_length, half_width = float(body.get("len", 4.7)) / 2.0 - 0.05, float(body.get("wid", 1.9)) / 2.0 - 0.05
        return [(body["x"] + forward[0] * sl * half_length + right[0] * sw * half_width,
                 body["z"] + forward[1] * sl * half_length + right[1] * sw * half_width)
                for sl, sw in ((1, 1), (1, -1), (-1, -1), (-1, 1))]
    polygon_a, polygon_b = corners(a), corners(b)
    for polygon in (polygon_a, polygon_b):
        for index in range(4):
            edge = (polygon[(index + 1) % 4][0] - polygon[index][0], polygon[(index + 1) % 4][1] - polygon[index][1])
            axis = (-edge[1], edge[0])
            projections_a = [axis[0] * x + axis[1] * y for x, y in polygon_a]
            projections_b = [axis[0] * x + axis[1] * y for x, y in polygon_b]
            if max(projections_a) <= min(projections_b) or max(projections_b) <= min(projections_a):
                return False
    return True


def run(out_dir: Path, kinds: list[str]) -> int:
    sumo_bridge.prepare_environment()
    import traci  # type: ignore

    out_dir.mkdir(parents=True, exist_ok=True)
    traci.start(sumo_bridge.sumo_command(STEP), verbose=False)
    traffic = sumo_bridge.TrafficState(traci)
    engine = sumo_bridge.create_engine(traci, True, STEP)
    try:
        for _ in range(int(90 / STEP)):
            traci.simulationStep()
            sumo_bridge.make_state(traffic, engine, build_packet=False)
        for kind in kinds:
            params = {}
            if kind == "building_fire":
                params = {"building": {"edge": "704549322#0", "pos": 40.0, "x": -35.0, "z": -44.0, "path": "test"}}
            incident_id = engine.handle_command({"command": "incident", "action": "trigger", "type": kind, "params": params, "request": f"trace-{kind}"})
            lines: list[str] = []
            if not str(incident_id).startswith("INC-"):
                lines.append(f"TRIGGER FAILED: {incident_id}")
                (out_dir / f"{kind}.txt").write_text("\n".join(lines))
                continue
            started = engine.now
            incident = engine.incidents[incident_id]
            lines.append(f"=== {kind} {incident_id} triggered at sim t={started:.1f}s (rows are seconds since trigger)")
            last_phase = None
            last_note = 0
            seen_requests: dict = {}
            prev: dict[str, dict] = {}
            anomalies: list[str] = []
            collisions_log: list[str] = []
            collision_counts: dict = {}
            overlap_seen: dict = {}
            second = -1
            closed_at = None
            stopped_hist = []
            while True:
                traci.simulationStep()
                state = sumo_bridge.make_state(traffic, engine)
                now = engine.now - started
                current = engine.incidents.get(incident_id)
                if current is None:
                    closed_at = now
                    break
                incident = current
                published = {}
                for v in (state or {}).get("vehicles", []):
                    pose = v.get("pose")
                    if pose:
                        # what the renderer draws: the body centre plus the incident slide offset
                        v = dict(v, x=v["x"] + pose[0], z=v["z"] + pose[1], angle=(v["angle"] - math.degrees(pose[2])) % 360.0)
                    published[str(v["id"])] = v
                # involved vehicles: units' vehicles + participants + anything an incident of this run touches
                ids = set(incident.participants)
                for unit_id in incident.units:
                    unit = engine.fleet.units.get(unit_id)
                    if unit is not None and unit.vehicle_id:
                        ids.add(unit.vehicle_id)
                for sid, other in engine.incidents.items():
                    if sid != incident_id:
                        ids |= set(other.participants)
                if incident.phase != last_phase:
                    lines.append(f"[{now:7.2f}] PHASE {last_phase} -> {incident.phase}")
                    last_phase = incident.phase
                while last_note < len(incident.timeline):
                    entry = incident.timeline[last_note]
                    lines.append(f"[{now:7.2f}] NOTE  {entry['text']}")
                    last_note += 1
                for request_index, request in enumerate(incident.unit_requests):
                    key = (request_index, request.get("kind"), request.get("role"))
                    value = (request.get("unit"), json.dumps(request.get("stop", {}), sort_keys=True)[:90])
                    if seen_requests.get(key) != value:
                        seen_requests[key] = value
                        lines.append(f"[{now:7.2f}] REQUEST {request.get('kind')}/{request.get('role')} -> unit={request.get('unit') or '-'} stop={value[1]}")
                # per-step anomaly detection on the published poses
                for vid in ids:
                    pose = published.get(vid)
                    if pose is None:
                        if vid in prev and not prev[vid].get("gone"):
                            lines.append(f"[{now:7.2f}] VEHICLE {vid} left the published set")
                            prev[vid] = {"gone": True}
                        continue
                    before = prev.get(vid)
                    if before and not before.get("gone"):
                        jump = math.hypot(pose["x"] - before["x"], pose["z"] - before["z"])
                        allowed = max(before["speed"], pose["speed"]) * STEP * 1.6 + 0.35
                        # A sideways step of lane-change size is what SUMO does in one step; the renderer eases it as a steer.
                        heading = math.radians(pose["angle"])
                        along = abs((pose["x"] - before["x"]) * math.sin(heading) + (pose["z"] - before["z"]) * math.cos(heading))
                        lane_change = 2.5 <= math.sqrt(max(jump * jump - along * along, 0.0)) <= 6.8 and along <= allowed
                        if jump > allowed and jump > 0.6 and not lane_change:
                            anomalies.append(f"[{now:7.2f}] JUMP {vid} moved {jump:.2f} m in one step (speed {pose['speed']:.1f}, allowed {allowed:.2f}) on {pose.get('road', '?')}")
                        turn = angle_delta(pose["angle"], before["angle"])
                        if turn > 25.0 and max(pose["speed"], before["speed"]) < 25.0:
                            anomalies.append(f"[{now:7.2f}] SPIN {vid} turned {turn:.0f} deg in one step (speed {pose['speed']:.1f})")
                        accel = abs(pose["speed"] - before["speed"]) / STEP
                        if accel > 14.0:
                            anomalies.append(f"[{now:7.2f}] ACCEL {vid} changed speed {before['speed']:.1f} -> {pose['speed']:.1f} in one step")
                    prev[vid] = {"x": pose["x"], "z": pose["z"], "angle": pose["angle"], "speed": pose["speed"]}
                idlist = [v for v in ids if v in published]
                for i, a in enumerate(idlist):
                    for b in idlist[i + 1:]:
                        if oriented_overlap(published[a], published[b]) and overlap_seen.get((a, b), -9) < now - 2.0:
                            overlap_seen[(a, b)] = now
                            anomalies.append(f"[{now:7.2f}] OVERLAP {a} and {b} drawn {math.hypot(published[a]['x'] - published[b]['x'], published[a]['z'] - published[b]['z']):.2f} m apart")
                for collision in traci.simulation.getCollisions():
                    pair = (collision.collider, collision.victim)
                    collision_counts[pair] = collision_counts.get(pair, 0) + 1
                    if collision_counts[pair] == 1:
                        collisions_log.append(f"[{now:7.2f}] COLLISION {collision.collider}->{collision.victim} on {collision.lane} ({collision.type}) speeds {collision.colliderSpeed:.1f}/{collision.victimSpeed:.1f}")
                # 1 Hz table
                if int(now) != second:
                    second = int(now)
                    rows = []
                    for unit_id in incident.units:
                        unit = engine.fleet.units.get(unit_id)
                        if unit is None:
                            continue
                        pose = published.get(unit.vehicle_id) if unit.vehicle_id else None
                        where = f"{pose.get('road', '?')} ({pose['x']:.0f},{pose['z']:.0f}) v={pose['speed']:.1f}" if pose else "no-vehicle"
                        rows.append(f"{unit_id}:{unit.status}[{where}]")
                    for vid, record in incident.participants.items():
                        pose = published.get(vid)
                        where = f"{pose.get('road', '?')} ({pose['x']:.0f},{pose['z']:.0f}) v={pose['speed']:.1f}" if pose else "gone"
                        rows.append(f"{vid}:{record.get('status')}[{where}]")
                    near = 0
                    loc = incident.location
                    for vid, pose in published.items():
                        if vid.startswith("civ") and pose["speed"] < 0.3 and "x" in loc and math.hypot(pose["x"] - loc.get("x", 1e9), pose["z"] - loc.get("z", 1e9)) < 70.0:
                            near += 1
                    stopped_hist.append(near)
                    closures = engine.road.closures_public()
                    junction = list(engine.road.junctions)
                    if second % 20 == 0:
                        for debug_line in engine.road.flagger_debug(engine.last_snapshot):
                            lines.append(f"[{now:7.2f}] FLAGGER {debug_line}")
                    lines.append(f"[{now:7.2f}] {incident.phase:<10} held_civs_near_scene={near} closures={len(closures)} junctions={junction} | " + "  ".join(rows))
                if now > LIMIT.get(kind, 600):
                    lines.append(f"[{now:7.2f}] *** NOT RESOLVED within {LIMIT.get(kind, 600)} s; operator Resolve ordered")
                    engine.handle_command({"command": "incident", "action": "resolve", "incident": incident_id})
                    for _ in range(int(150 / STEP)):
                        traci.simulationStep()
                        sumo_bridge.make_state(traffic, engine, build_packet=False)
                        if incident_id not in engine.incidents:
                            break
                    closed_at = None if incident_id in engine.incidents else now
                    break
            summary = engine.resolved[-1] if engine.resolved and engine.resolved[-1]["id"] == incident_id else {}
            lines.append("--- ANOMALIES (published poses, per step; capped at 60) ---")
            lines.extend(anomalies[:60])
            lines.append(f"({len(anomalies)} anomalies total)")
            lines.append("--- SUMO COLLISIONS (capped at 40) ---")
            lines.extend(collisions_log[:40])
            lines.append(f"({len(collisions_log)} distinct collisions; repeat counts: {sorted(collision_counts.items(), key=lambda kv: -kv[1])[:8]})")
            lines.append(f"--- END: closed_at={closed_at} resolved_summary_keys={sorted(summary)[:12]} severity={summary.get('severity')} units={[u.get('unit') for u in summary.get('units', [])][:10] if isinstance(summary.get('units'), list) else summary.get('units')}")
            lines.append(f"secondary_collisions_so_far={engine.secondary_collisions} open_incidents_after={list(engine.incidents)} road_closures_after={engine.road.closures_public()} junctions_after={list(engine.road.junctions)} peak_held_civs={max(stopped_hist) if stopped_hist else 0}")
            (out_dir / f"{kind}.txt").write_text("\n".join(lines))
            print(f"traced {kind}: {len(lines)} lines, {len(anomalies)} anomalies, {len(collisions_log)} collisions", flush=True)
            # settle before the next one so they do not feed each other
            settle = engine.now + 120.0
            while engine.incidents and engine.now < settle:
                traci.simulationStep()
                sumo_bridge.make_state(traffic, engine, build_packet=False)
    finally:
        traci.close(False)
    return 0


if __name__ == "__main__":
    target = Path(sys.argv[1])
    selected = sys.argv[2:] or KINDS
    raise SystemExit(run(target, selected))
