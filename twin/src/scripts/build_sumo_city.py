#!/usr/bin/env python3
"""Build the SUMO network of City Ground Zero from real OpenStreetMap data.

The city is a crop of Tunis (the Berges du Lac district on the Lac de Tunis) taken from ``sumo/osm/map.osm``
(OpenStreetMap contributors, ODbL). The steps:

1. ``netconvert`` reads the drivable streets inside the crop box and writes a plain node/edge description.
2. The description is cleaned: one lane per direction (the incident system is built around a lane that a wreck can
   block), urban speeds, only the largest strongly connected part (every street can be left and reached again).
3. ``netconvert`` builds the final network (``sumo/city.net.xml``), with signals at the real junctions.
4. The network is exported as ``sumo/city_map.json`` (``scripts/netmap.py`` and ``scripts/netmap.gd`` read it) and
   the closed civilian fleet is written as ``sumo/city.rou.xml``.

Run it again to rebuild everything (the output is deterministic). ``--region`` picks another crop.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


PROJECT = Path(__file__).resolve().parents[1]
SUMO_DIR = PROJECT / "sumo"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sumo_runtime  # noqa: E402

OSM_FILE = SUMO_DIR / "osm" / "map.osm"
VEHICLE_CLASSES = json.loads((SUMO_DIR / "vehicle_classes.json").read_text(encoding="utf-8"))["classes"]

# The crop: a box (metres) around this point.
CENTRE_LAT, CENTRE_LON = 36.8347, 10.2359
HALF_SIDE_METRES = 780.0
DRIVABLE = "passenger"
CIVILIAN_METRES_PER_CAR = 135.0
CIVILIAN_FLEET_MIN, CIVILIAN_FLEET_MAX = 60, 100
CIVILIAN_DEPART_SPACING_SECONDS = 0.6
MIN_TRIP_DISTANCE = 450.0
GATE_BAND_METRES = 160.0
MIN_GATE_EDGE_LENGTH = 25.0
URBAN_SPEED_CAP = 16.67
# Streets carry the same 4.5 m lanes the incident scenes, depots and car parks are laid out for (an 11.5 m carriageway);
# only service lanes and alleys are narrow, and no scene is placed on those.
LANE_WIDTH_BY_CLASS = {"service": 3.0, "living_street": 3.0, "track": 3.0}
DEFAULT_LANE_WIDTH = 4.5


def _dimensions(visual_class: str) -> str:
    entry = VEHICLE_CLASSES[visual_class]
    return f'length="{entry["length"]}" width="{entry["width"]}"'


# Drivers on a minor road accept shorter gaps and grow impatient while they wait: without it a side street queue at a
# busy unsignalised junction starved for minutes (and held every responder routed through it).
MINOR_ROAD = 'jmTimegapMinor="0.5" impatience="0.7"'


def vehicle_type_lines() -> list[str]:
    """Return every vType. Lengths/widths come from vehicle_classes.json so the
    simulated body and the rendered model are the same object."""
    # Civilians never overtake through the opposite lane on their own
    # (lcOpposite=0); the incident engine grants it per vehicle only while a
    # lane is physically blocked ahead of them.
    civilian = [
        f'<vType id="car" vClass="passenger" carFollowModel="Krauss" accel="2.6" decel="4.5" '
        f'emergencyDecel="8.5" sigma="0.16" tau="1.1" {_dimensions("car")} minGap="2.5" '
        f'maxSpeed="15.5" speedFactor="normc(1.0,0.10)" lcStrategic="1.0" lcOpposite="0.0" {MINOR_ROAD}/>',
        f'<vType id="taxi" vClass="taxi" color="1,0.72,0.05" accel="2.4" decel="4.5" emergencyDecel="8.5" '
        f'sigma="0.12" tau="1.1" {_dimensions("taxi")} minGap="2.3" maxSpeed="14.5" lcOpposite="0.0" {MINOR_ROAD}/>',
        f'<vType id="bus" vClass="bus" color="0.15,0.45,0.95" accel="1.4" decel="3.2" emergencyDecel="7.0" '
        f'sigma="0.08" tau="1.2" {_dimensions("bus")} minGap="3.0" maxSpeed="12.0" lcOpposite="0.0" {MINOR_ROAD}/>',
    ]
    # Emergency units have a law-abiding base type and a response type that the
    # fleet swaps to live. The response type may clear red lights at a bounded
    # speed and overtake through the opposite lane; this junction-model approach
    # was validated collision-free, unlike SUMO's bluelight device alone.
    # Opposite-lane overtaking is never enabled per type: road_control grants
    # it per vehicle only when stuck behind a stopped/slow obstacle with room
    # to merge back before the next junction, and a head-on guard supervises.
    response = 'speedFactor="1.3" lcOpposite="0.0"'
    emergency = []
    for type_id, visual_class, accel, decel, max_speed in (
        ("police", "police", 3.0, 5.0, 19.0),
        ("ambulance", "ambulance", 2.4, 4.8, 17.0),
        ("fire", "fire", 1.9, 4.2, 16.0),
    ):
        common = (
            f'vClass="emergency" accel="{accel}" decel="{decel}" emergencyDecel="9.0" sigma="0.06" '
            f'tau="0.9" {_dimensions(visual_class)} minGap="2.0" maxSpeed="{max_speed}" lcStrategic="1.0"'
        )
        emergency.append(f'<vType id="{type_id}" {common} speedFactor="1.0" lcOpposite="0.0"/>')
        emergency.append(f'<vType id="{type_id}_response" {common} {response}/>')
    # Tow, utility and garbage trucks use amber beacons; they obey signals.
    for type_id, accel, max_speed in (("tow", 1.8, 14.0), ("utility", 1.8, 14.0), ("garbage", 1.4, 12.0)):
        emergency.append(
            f'<vType id="{type_id}" vClass="delivery" accel="{accel}" decel="4.2" emergencyDecel="8.0" '
            f'sigma="0.08" tau="1.0" {_dimensions(type_id)} minGap="2.0" maxSpeed="{max_speed}" '
            f'speedFactor="1.0" lcStrategic="1.0" lcOpposite="0.0"/>'
        )
    # A tow truck called to a scene drives as a responder: it keeps its own
    # size and amber beacons but accelerates and cruises like one and may
    # clear a red under the same supervised rules.
    emergency.append(
        f'<vType id="tow_response" vClass="delivery" accel="2.6" decel="4.8" emergencyDecel="9.0" '
        f'sigma="0.06" tau="0.9" {_dimensions("tow")} minGap="2.0" maxSpeed="17.0" '
        f'lcStrategic="1.0" {response}/>'
    )
    return civilian + emergency


# ---------------------------------------------------------------------------------------------------------------------
# Network
# ---------------------------------------------------------------------------------------------------------------------

def crop_box() -> tuple[float, float, float, float]:
    """(west, south, east, north) of the crop in degrees."""
    dlat = HALF_SIDE_METRES / 111320.0
    dlon = HALF_SIDE_METRES / (111320.0 * math.cos(math.radians(CENTRE_LAT)))
    return CENTRE_LON - dlon, CENTRE_LAT - dlat, CENTRE_LON + dlon, CENTRE_LAT + dlat


def _netconvert() -> str:
    sumo_runtime.prepare()
    binary = sumo_runtime.tool("netconvert")
    if not binary.is_file():
        raise SystemExit(f"netconvert is missing: {binary}")
    return str(binary)


def _typemap() -> str:
    home, _binary, _libraries = sumo_runtime.locate()
    return str(home / "data" / "typemap" / "osmNetconvert.typ.xml")


def _run(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, env=os.environ.copy(), capture_output=True, text=True)
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(f"{Path(command[0]).name} failed ({result.returncode})")


def crossing_nodes() -> list[str]:
    """The points where a pedestrian crossing or a footway meets the middle of a street (not a junction of streets).

    Joining junctions closer than 28 m merges the corners of one crossroads, but a crossing between two junctions chained
    them into one: a junction stretched over the street between them, drawn as a pinched asphalt blob with lanes through the
    grass and a gap in the pavement where it met the next street. Such points stay out of every join, so the street between
    the two junctions is built as a street."""
    root = ET.parse(OSM_FILE).getroot()
    walk_kinds = {"footway", "pedestrian", "path", "steps", "cycleway", "crossing"}
    degree: dict[str, int] = {}   # street ends meeting at a node: 2 is a point along one street
    walked: set[str] = set()
    for way in root.iter("way"):
        highway = next((tag.get("v") for tag in way.iter("tag") if tag.get("k") == "highway"), None)
        refs = [nd.get("ref") for nd in way.iter("nd")]
        if highway in walk_kinds:
            walked.update(refs)
        elif highway:
            for index, ref in enumerate(refs):
                degree[ref] = degree.get(ref, 0) + (1 if index in (0, len(refs) - 1) else 2)
    crossings = {node.get("id") for node in root.iter("node")
                 if any(tag.get("k") == "highway" and tag.get("v") == "crossing" for tag in node.iter("tag"))}
    return sorted(ref for ref in crossings | walked if degree.get(ref) == 2)


def stage_plain(work: Path) -> None:
    """OSM -> cropped drivable network -> plain node/edge files."""
    west, south, east, north = crop_box()
    _run([
        _netconvert(),
        "--osm-files", str(OSM_FILE),
        "--output-file", str(work / "stage1.net.xml"),
        "--plain-output-prefix", str(work / "plain"),
        "--type-files", _typemap(),
        "--keep-edges.by-vclass", DRIVABLE,
        "--keep-edges.in-geo-boundary", f"{west},{south},{east},{north}",
        "--geometry.remove", "--roundabouts.guess",
        "--junctions.join", "--junctions.join-dist", "28", "--junctions.join-exclude", ",".join(crossing_nodes()), "--tls.guess-signals", "--tls.guess", "--tls.guess.threshold", "38",
        "--no-turnarounds", "--proj.utm", "--no-warnings", "true",
        # Godot looks down -z at the north: SUMO y runs south so the city matches its real map there, and the
        # network is built left-hand so traffic drives on the right, as in Tunisia, in that mirrored frame.
        "--flip-y-axis",
    ], work)


def strongly_connected_edges(edges: list[ET.Element]) -> set[str]:
    """Edges inside the largest strongly connected component (iterative Tarjan)."""
    graph: dict[str, list[str]] = {}
    for edge in edges:
        graph.setdefault(edge.get("from"), []).append(edge.get("to"))
        graph.setdefault(edge.get("to"), [])
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0
    for root in graph:
        if root in index:
            continue
        work_stack = [(root, iter(graph[root]))]
        index[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work_stack:
            node, children = work_stack[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work_stack.append((child, iter(graph[child])))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work_stack.pop()
            if work_stack:
                parent = work_stack[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
    keep = set(max(components, key=len))
    return {edge.get("id") for edge in edges if edge.get("from") in keep and edge.get("to") in keep}


def stage_clean(work: Path) -> None:
    """Single lane per direction, urban speeds, one connected network; then the final netconvert."""
    edge_tree = ET.parse(work / "plain.edg.xml")
    edge_root = edge_tree.getroot()
    edges = edge_root.findall("edge")
    keep = strongly_connected_edges(edges)
    used_nodes: set[str] = set()
    for edge in edges:
        if edge.get("id") not in keep:
            edge_root.remove(edge)
            continue
        edge.set("numLanes", "1")
        for lane in edge.findall("lane"):
            edge.remove(lane)
        for stale in ("width", "spreadType"):
            edge.attrib.pop(stale, None)
        highway = (edge.get("type") or "").split(".")[-1]
        edge.set("speed", f"{min(float(edge.get('speed', '13.89')), URBAN_SPEED_CAP):.2f}")
        edge.set("width", str(LANE_WIDTH_BY_CLASS.get(highway, DEFAULT_LANE_WIDTH)))
        used_nodes.update((edge.get("from"), edge.get("to")))
    edge_tree.write(work / "clean.edg.xml", encoding="UTF-8", xml_declaration=True)

    node_tree = ET.parse(work / "plain.nod.xml")
    node_root = node_tree.getroot()
    for node in node_root.findall("node"):
        if node.get("id") not in used_nodes:
            node_root.remove(node)
    node_tree.write(work / "clean.nod.xml", encoding="UTF-8", xml_declaration=True)

    for _round in range(5):
        _final_netconvert(work)
        pointless = pointless_signals()
        if pointless:
            # A signal with a single always-green phase (a junction with nothing to separate) is just a priority junction.
            node_tree = ET.parse(work / "clean.nod.xml")
            for node in node_tree.getroot().findall("node"):
                if node.get("id") in pointless:
                    node.set("type", "priority")
            node_tree.write(work / "clean.nod.xml", encoding="UTF-8", xml_declaration=True)
            continue
        outside = edges_outside_main_component()
        if not outside:
            break
        # SUMO's own lane connections (turn restrictions, one-way ends) can cut an edge off from the rest even though the
        # plain graph is connected: drop those edges and build again.
        edge_tree = ET.parse(work / "clean.edg.xml")
        edge_root = edge_tree.getroot()
        for edge in edge_root.findall("edge"):
            if edge.get("id") in outside:
                edge_root.remove(edge)
        edge_tree.write(work / "clean.edg.xml", encoding="UTF-8", xml_declaration=True)
        remaining = {edge.get(key) for edge in edge_root.findall("edge") for key in ("from", "to")}
        node_tree = ET.parse(work / "clean.nod.xml")
        node_root = node_tree.getroot()
        for node in node_root.findall("node"):
            if node.get("id") not in remaining:
                node_root.remove(node)
        node_tree.write(work / "clean.nod.xml", encoding="UTF-8", xml_declaration=True)


def _final_netconvert(work: Path) -> None:
    _run([
        _netconvert(),
        "--node-files", str(work / "clean.nod.xml"),
        "--edge-files", str(work / "clean.edg.xml"),
        "--output-file", str(SUMO_DIR / "city.net.xml"),
        "--junctions.corner-detail", "5",
        "--junctions.internal-link-detail", "8",
        # Cars waiting inside a junction (a turn giving way) stop where the widest vehicle of the fleet (a 2.8 m bus or fire
        # engine) is still clear of the crossing lanes; netconvert's default assumes a 1.8 m car, and a waiting bus's corner
        # stood in the oncoming straight lane.
        "--internal-junctions.vehicle-width", str(max(float(entry["width"]) for entry in VEHICLE_CLASSES.values())),
        "--tls.default-type", "static", "--tls.layout", "opposites",
        # Readable urban signals: enough green to clear a queue, an unmistakable yellow.
        "--tls.green.time", "12", "--tls.yellow.time", "3",
        # Routes never need a U-turn; removing them avoids illogical edge-turn decisions.
        "--no-turnarounds", "--lefthand", "true",
        # Each carriageway knows its opposite lane: the incident system overtakes a blocked lane through the
        # oncoming one only while that lane is clear for the whole manoeuvre.
        "--opposites.guess", "true",
        "--no-warnings", "true",
    ], work)


def pointless_signals() -> set[str]:
    root = ET.parse(SUMO_DIR / "city.net.xml").getroot()
    return {controller.get("id") for controller in root.findall("tlLogic") if len(controller.findall("phase")) < 2}


def edges_outside_main_component() -> set[str]:
    """Edges that are not in the largest strongly connected part of the network SUMO built (by its lane connections)."""
    sumo_runtime.prepare()
    import sumolib  # type: ignore

    net = sumolib.net.readNet(str(SUMO_DIR / "city.net.xml"))
    edges = {edge.getID(): edge for edge in net.getEdges()}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    components: list[list[str]] = []
    counter = 0
    for root_id in edges:
        if root_id in index:
            continue
        work_stack = [(root_id, iter([e.getID() for e in edges[root_id].getOutgoing()]))]
        index[root_id] = low[root_id] = counter
        counter += 1
        stack.append(root_id)
        on_stack.add(root_id)
        while work_stack:
            node, children = work_stack[-1]
            advanced = False
            for child in children:
                if child not in index:
                    index[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work_stack.append((child, iter([e.getID() for e in edges[child].getOutgoing()])))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index[child])
            if advanced:
                continue
            work_stack.pop()
            if work_stack:
                parent = work_stack[-1][0]
                low[parent] = min(low[parent], low[node])
            if low[node] == index[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                components.append(component)
    keep = set(max(components, key=len))
    # A dead end has no way out (there are no U-turns): the street leaving it can only be entered by a new car and the
    # street ending at it only left by a car that is removed. They belong to the network all the same.
    for edge_id, edge in edges.items():
        if edge_id in keep:
            continue
        leaves_dead_end = edge.getFromNode().getType() == "dead_end" and all(out.getID() in keep for out in edge.getOutgoing()) and edge.getOutgoing()
        ends_at_dead_end = edge.getToNode().getType() == "dead_end" and any(edge in edges[other].getOutgoing() for other in keep if edge_id in {o.getID() for o in edges[other].getOutgoing()})
        if leaves_dead_end or ends_at_dead_end:
            keep.add(edge_id)
    return set(edges) - keep


# ---------------------------------------------------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------------------------------------------------

def _points(shape: str) -> list[list[float]]:
    return [[round(float(part), 2) for part in pair.split(",")[:2]] for pair in shape.split()]


def _polyline_length(points: list[list[float]]) -> float:
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))


def _end_heading(shape: list[list[float]]) -> float:
    """SUMO angle (degrees, 0 = +y, clockwise) of a street's last segment."""
    a, b = shape[-2], shape[-1]
    return math.degrees(math.atan2(b[0] - a[0], b[1] - a[1])) % 360.0


def approach_label(delta_degrees: float) -> str:
    """Name an approach by the way its traffic travels relative to the junction's frame (see netmap.py): the frame's own
    travel direction is "south", then west, north and east a quarter turn at a time."""
    delta = delta_degrees % 360.0
    if delta < 45.0 or delta >= 315.0:
        return "south"
    if delta < 135.0:
        return "west"
    if delta < 225.0:
        return "north"
    return "east"


def signal_entry(node_id: str, node: dict, edges: dict) -> dict:
    """A signal's place, its frame (the heading of its main road) and the compass label of every approach."""
    arriving = [(edge_id, edge) for edge_id, edge in edges.items() if edge["to"] == node_id]
    main = max(arriving, key=lambda item: (item[1]["speed"], item[1]["len"]), default=None)
    frame = round(_end_heading(main[1]["shape"])) % 360 if main else 0
    approaches = {edge_id: approach_label(_end_heading(edge["shape"]) - frame) for edge_id, edge in arriving}
    return {"id": node_id, "x": node["x"], "y": node["y"], "frame": frame, "approaches": approaches}


def export_map() -> dict:
    """Write sumo/city_map.json: the network as the other layers use it."""
    root = ET.parse(SUMO_DIR / "city.net.xml").getroot()
    location = root.find("location")
    x0, y0, x1, y1 = (float(v) for v in location.get("convBoundary").split(","))
    width, height = x1 - x0, y1 - y0
    nodes: dict[str, dict] = {}
    for junction in root.findall("junction"):
        if junction.get("type") == "internal":
            continue
        nodes[junction.get("id")] = {
            "x": round(float(junction.get("x")), 2), "y": round(float(junction.get("y")), 2),
            "type": junction.get("type"),
            "shape": _points(junction.get("shape", "")),
        }
    edges: dict[str, dict] = {}
    for edge in root.findall("edge"):
        if edge.get("function") == "internal":
            continue
        lane = edge.find("lane")
        shape = _points(lane.get("shape"))
        edges[edge.get("id")] = {
            "from": edge.get("from"), "to": edge.get("to"),
            "len": round(float(lane.get("length")), 2), "speed": round(float(lane.get("speed")), 2),
            "width": round(float(lane.get("width", DEFAULT_LANE_WIDTH)), 2),
            "kind": (edge.get("type") or "").split(".")[-1], "shape": shape,
        }
    # Opposite carriageway of every edge (the same road, the other way): the edge between the same two junctions, the other
    # way round, that runs beside this one (two different streets can join the same two junctions).
    by_nodes: dict[tuple[str, str], list[str]] = {}
    for edge_id, edge in edges.items():
        by_nodes.setdefault((edge["from"], edge["to"]), []).append(edge_id)

    def midpoint(edge: dict) -> list[float]:
        shape = edge["shape"]
        return shape[len(shape) // 2]

    for edge_id, edge in edges.items():
        edge["rev"] = ""
        best = None
        for other_id in by_nodes.get((edge["to"], edge["from"]), []):
            other = edges[other_id]
            mx, my = midpoint(other)
            distance = min(math.hypot(mx - px, my - py) for px, py in edge["shape"])
            if distance <= 2.0 * edge["width"] + 1.5 and (best is None or distance < best[0]):
                best = (distance, other_id)
        if best is not None:
            edge["rev"] = best[1]
    # The relation is symmetric: drop a link the other edge does not return.
    for edge_id, edge in edges.items():
        if edge["rev"] and edges[edge["rev"]]["rev"] != edge_id:
            edge["rev"] = ""
    # One entry per signalled junction. A controller can run several neighbouring junctions (SUMO joins signals that
    # are close together), so each junction records the controller whose links serve its approaches.
    controller_of_edge: dict[str, str] = {}
    for connection in root.findall("connection"):
        if connection.get("tl"):
            controller_of_edge.setdefault(connection.get("from"), connection.get("tl"))
    signals = []
    for node_id, node in nodes.items():
        if node["type"] != "traffic_light":
            continue
        entry = signal_entry(node_id, node, edges)
        controllers = {controller_of_edge[edge_id] for edge_id in entry["approaches"] if edge_id in controller_of_edge}
        if not controllers:
            continue
        entry["controller"] = sorted(controllers)[0]
        signals.append(entry)
    gates = find_gates(nodes, edges, width, height)
    gates = reachable_gates(gates)
    data = {
        "source": "OpenStreetMap contributors (ODbL), Tunis: the Berges du Lac district on the Lac de Tunis",
        "centre": {"lat": CENTRE_LAT, "lon": CENTRE_LON},
        "size": [round(width, 2), round(height, 2)],
        "half": [round(width / 2.0, 2), round(height / 2.0, 2)],
        "net_offset": location.get("netOffset"),
        "proj": location.get("projParameter"),
        "nodes": nodes, "edges": edges, "signals": signals, "gates": gates,
    }
    (SUMO_DIR / "city_map.json").write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return data


# ---------------------------------------------------------------------------------------------------------------------
# Map features (buildings, green, water, footways) for the Godot city builder
# ---------------------------------------------------------------------------------------------------------------------

# The old town. OpenStreetMap has few building footprints inside it, so the city builder fills it densely.
MEDINA: list[tuple[float, float]] = []
LANDMARKS = {
    "square": (36.8351, 10.2388), "police_hq": (36.8344, 10.2338), "hospital_a": (36.8338, 10.2392),
    "hospital_b": (36.8366, 10.2414), "fire_hq": (36.8353, 10.2352),
}
WALK_KINDS = ("pedestrian", "footway", "steps", "path", "living_street", "track")
GREEN_TAGS = {"leisure": ("park", "garden", "playground", "recreation_ground", "pitch"), "landuse": ("grass", "forest", "recreation_ground", "village_green", "meadow", "cemetery"), "natural": ("wood", "scrub", "grassland")}


def utm_project(lat: float, lon: float, zone: int = 32) -> tuple[float, float]:
    """WGS84 to UTM metres (Krueger series): the projection netconvert applies with --proj.utm."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    n = f / (2 - f)
    big_a = a / (1 + n) * (1 + n ** 2 / 4 + n ** 4 / 64)
    alpha = (n / 2 - 2 * n ** 2 / 3 + 5 * n ** 3 / 16, 13 * n ** 2 / 48 - 3 * n ** 3 / 5, 61 * n ** 3 / 240)
    lam = math.radians(lon) - math.radians((zone - 1) * 6 - 180 + 3)
    phi = math.radians(lat)
    e = math.sqrt(f * (2 - f))
    t = math.sinh(math.atanh(math.sin(phi)) - e * math.atanh(e * math.sin(phi)))
    xi = math.atan2(t, math.cos(lam))
    eta = math.atanh(math.sin(lam) / math.sqrt(1 + t * t))
    x, y = eta, xi
    for j, aj in enumerate(alpha, 1):
        x += aj * math.cos(2 * j * xi) * math.sinh(2 * j * eta)
        y += aj * math.sin(2 * j * xi) * math.cosh(2 * j * eta)
    return 500000.0 + k0 * big_a * x, k0 * big_a * y


def _inside(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def export_geo(data: dict) -> None:
    """Write sumo/city_geo.json: OpenStreetMap buildings, parks, water and footways in SUMO coordinates."""
    root = ET.parse(OSM_FILE).getroot()
    geo_nodes = {node.get("id"): (float(node.get("lat")), float(node.get("lon"))) for node in root.findall("node")}
    # The network's offset: SUMO x = UTM x + a, SUMO y = -UTM y + b (the network is flipped), fitted on shared nodes.
    shifts_x, shifts_y = [], []
    for node_id, node in data["nodes"].items():
        if node_id in geo_nodes:
            ux, uy = utm_project(*geo_nodes[node_id])
            shifts_x.append(node["x"] - ux)
            shifts_y.append(node["y"] + uy)
    if len(shifts_x) < 20:
        raise SystemExit("Could not fit the map projection: too few nodes shared by the network and the OSM file")
    offset_x, offset_y = sum(shifts_x) / len(shifts_x), sum(shifts_y) / len(shifts_y)

    def to_sumo(lat: float, lon: float) -> list[float]:
        ux, uy = utm_project(lat, lon)
        return [round(ux + offset_x, 2), round(-uy + offset_y, 2)]

    width, height = data["size"]
    margin = 40.0

    def near_map(points: list[list[float]]) -> bool:
        return any(-margin <= x <= width + margin and -margin <= y <= height + margin for x, y in points)

    buildings, green, water, walks = [], [], [], []
    for way in root.findall("way"):
        tags = {tag.get("k"): tag.get("v") for tag in way.findall("tag")}
        refs = [nd.get("ref") for nd in way.findall("nd") if nd.get("ref") in geo_nodes]
        if len(refs) < 2:
            continue
        points = [to_sumo(*geo_nodes[ref]) for ref in refs]
        if not near_map(points):
            continue
        closed = refs[0] == refs[-1] and len(refs) >= 4
        if "building" in tags and closed:
            levels = tags.get("building:levels", "")
            height_tag = tags.get("height", "")
            try:
                levels_value = int(float(levels)) if levels else 0
            except ValueError:
                levels_value = 0
            try:
                height_value = float(height_tag.split()[0]) if height_tag else 0.0
            except ValueError:
                height_value = 0.0
            buildings.append({"pts": points[:-1], "levels": levels_value, "height": height_value, "kind": tags.get("building", "yes")})
        elif tags.get("natural") == "water" or tags.get("landuse") == "reservoir" or tags.get("waterway") == "riverbank":
            if closed:
                water.append({"pts": points[:-1]})
        elif closed and any(tags.get(key) in values for key, values in GREEN_TAGS.items()):
            green.append({"pts": points[:-1], "kind": tags.get("leisure") or tags.get("landuse") or tags.get("natural")})
        elif tags.get("highway") in WALK_KINDS:
            walks.append({"pts": points, "kind": tags["highway"], "area": tags.get("area") == "yes" and closed})
    result = {
        "source": "OpenStreetMap contributors (ODbL)",
        # SUMO x = UTM x + offset[0], SUMO y = -UTM y + offset[1] (UTM zone 32): lets a tool place any latitude/longitude.
        "projection": {"zone": 32, "offset": [round(offset_x, 3), round(offset_y, 3)]},
        "buildings": buildings, "green": green, "water": water, "walks": walks,
        "zones": [],
        # Places the city builder keeps near their real position: the central square, and the sites chosen for the
        # police headquarters and the hospitals (the nearest suitable building to each).
        "landmarks": {name: to_sumo(lat, lon) for name, (lat, lon) in LANDMARKS.items()},
    }
    (SUMO_DIR / "city_geo.json").write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    print(f"Map features: {len(buildings)} buildings, {len(green)} green areas, {len(water)} water bodies, {len(walks)} footways")


def find_gates(nodes: dict, edges: dict, width: float, height: float) -> dict:
    """Entry and exit streets at the border of the crop: the only places civilians appear and leave."""
    def border_distance(x: float, y: float) -> float:
        return min(x, y, width - x, height - y)

    inbound, outbound = [], []
    for edge_id, edge in edges.items():
        if edge["len"] < MIN_GATE_EDGE_LENGTH:
            continue
        start, end = nodes[edge["from"]], nodes[edge["to"]]
        if start["type"] == "dead_end" and border_distance(start["x"], start["y"]) <= GATE_BAND_METRES:
            inbound.append(edge_id)
        if end["type"] == "dead_end" and border_distance(end["x"], end["y"]) <= GATE_BAND_METRES:
            outbound.append(edge_id)
    return {"in": sorted(inbound), "out": sorted(outbound)}


def reachable_gates(gates: dict) -> dict:
    """Keep only the gates every civilian can really drive between, following SUMO's own lane connections (turn
    restrictions and one-way streets included): a car must be able to reach any exit it is sent to."""
    sumo_runtime.prepare()
    import sumolib  # type: ignore  # from SUMO_HOME/tools

    net = sumolib.net.readNet(str(SUMO_DIR / "city.net.xml"))

    def reach(start_id: str) -> set[str]:
        start = net.getEdge(start_id)
        seen = {start_id}
        stack = [start]
        while stack:
            current = stack.pop()
            for following in current.getOutgoing():
                if following.getID() not in seen:
                    seen.add(following.getID())
                    stack.append(following)
        return seen

    reach_of = {gate: reach(gate) for gate in gates["in"]}
    outs = [gate for gate in gates["out"] if sum(gate in reached for reached in reach_of.values()) >= 0.95 * len(reach_of)]
    ins = [gate for gate in gates["in"] if sum(out in reach_of[gate] for out in outs) >= 0.95 * len(outs)]
    return {"in": sorted(ins), "out": sorted(outs)}


def write_routes_and_config(data: dict) -> None:
    edges, nodes = data["edges"], data["nodes"]
    gates_in, gates_out = data["gates"]["in"], data["gates"]["out"]
    if len(gates_in) < 4 or len(gates_out) < 4:
        raise SystemExit(f"Too few border gates: {len(gates_in)} in, {len(gates_out)} out")

    def end_xy(edge_id: str) -> tuple[float, float]:
        shape = edges[edge_id]["shape"]
        return shape[-1][0], shape[-1][1]

    def start_xy(edge_id: str) -> tuple[float, float]:
        shape = edges[edge_id]["shape"]
        return shape[0][0], shape[0][1]

    total_length = sum(edge["len"] for edge in edges.values())
    fleet = int(max(CIVILIAN_FLEET_MIN, min(CIVILIAN_FLEET_MAX, round(total_length / CIVILIAN_METRES_PER_CAR))))
    route_lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<routes>"]
    route_lines.extend(f"    {line}" for line in vehicle_type_lines())
    rng = random.Random(90210)
    # A closed civilian fleet: every vehicle SUMO simulates is rendered by Godot. Each enters at a border gate during
    # the bridge warm-up and is then kept inside the city by legal changeTarget continuations, so there is no
    # invisible background traffic for rendered cars to queue behind.
    gate_ids = {str(g) for g in gates_in} | {str(g) for g in gates_out}
    # Origins and destinations are anywhere in the city (weighted by street length), so every street carries traffic; a
    # share of the trips still starts at or heads for a border gate, the way a real city takes in and sends out traffic.
    pool = [edge_id for edge_id, edge in edges.items() if edge["len"] >= 30.0 and edge_id not in gate_ids]
    weights = [edges[edge_id]["len"] for edge_id in pool]
    for vehicle_index in range(fleet):
        from_gate = rng.random() < 0.12
        start = rng.choice(gates_in) if from_gate else rng.choices(pool, weights)[0]
        destination = start
        for _attempt in range(60):
            candidate = rng.choice(gates_out) if rng.random() < 0.12 else rng.choices(pool, weights)[0]
            sx, sy = start_xy(start)
            dx, dy = end_xy(candidate)
            if math.hypot(sx - dx, sy - dy) >= MIN_TRIP_DISTANCE:
                destination = candidate
                break
        roll = rng.random()
        vehicle_type = "bus" if roll < 0.06 else ("taxi" if roll < 0.28 else "car")
        depart = vehicle_index * CIVILIAN_DEPART_SPACING_SECONDS
        place = "" if from_gate else ' departPos="random"'
        route_lines.append(
            f'    <trip id="civ_{vehicle_index:03d}" type="{vehicle_type}" depart="{depart:.1f}" '
            f'from="{start}" to="{destination}" departLane="best" departSpeed="max"{place} arrivalLane="current"/>'
        )
    route_lines.append("</routes>")
    (SUMO_DIR / "city.rou.xml").write_text("\n".join(route_lines) + "\n", encoding="utf-8")

    config = """<?xml version="1.0" encoding="UTF-8"?>
<configuration>
    <input>
        <net-file value="city.net.xml"/>
        <route-files value="city.rou.xml"/>
    </input>
    <time>
        <begin value="0"/>
        <end value="86400"/>
        <step-length value="0.1"/>
    </time>
    <processing>
        <!-- Every vehicle is rendered: a teleport would be a visible jump. The
             bridge watchdog resolves genuine gridlock with legal reroutes. -->
        <time-to-teleport value="-1"/>
        <collision.action value="warn"/>
        <collision.check-junctions value="true"/>
    </processing>
    <routing>
        <device.rerouting.probability value="0.12"/>
        <device.rerouting.period value="45"/>
        <device.rerouting.adaptation-steps value="60"/>
    </routing>
    <report>
        <verbose value="false"/>
        <no-step-log value="true"/>
        <duration-log.disable value="true"/>
    </report>
</configuration>
"""
    (SUMO_DIR / "city.sumocfg").write_text(config, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args()
    if not OSM_FILE.is_file():
        raise SystemExit(f"Map source missing: {OSM_FILE}")
    work = Path(tempfile.mkdtemp(prefix="cgz_net_"))
    try:
        stage_plain(work)
        stage_clean(work)
    finally:
        keep = os.environ.get("CGZ_KEEP_BUILD")
        if keep:
            shutil.copytree(work, keep, dirs_exist_ok=True)
        shutil.rmtree(work, ignore_errors=True)
    data = export_map()
    write_routes_and_config(data)
    export_geo(data)
    print(
        f"Built SUMO city network: {SUMO_DIR / 'city.net.xml'} "
        f"({len(data['edges'])} edges, {len(data['signals'])} signals, "
        f"{len(data['gates']['in'])} entry and {len(data['gates']['out'])} exit gates)"
    )


if __name__ == "__main__":
    main()
