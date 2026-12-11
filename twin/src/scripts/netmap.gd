class_name NetMap
extends RefCounted

## The city's street network in Godot's world, read from sumo/city_map.json (written by scripts/build_sumo_city.py from
## the SUMO network). The world is SUMO's frame re-centred on the city: world x = SUMO x - half.x, world z = SUMO y - half.y.
## SUMO y runs south (the network is mirrored, see build_sumo_city.py), so +z is south, -z is north, and the lane side
## of a street is its true right of travel: the kerb normal of a direction d is (-d.z, 0, d.x).
##
## Every position along a street is a SUMO lane position (metres from the lane start), exactly what TraCI reports.

const MAP_PATH := "res://sumo/city_map.json"
const STRAIGHT_TOLERANCE := 1.0

static var _instance: NetMap

var half := Vector2.ZERO
## The ground the streets cover (world metres), a little wider than the streets: the sectors tile this, not the whole crop of the
## map (much of which is lake and airport).
var city_rect := Rect2()
var size := Vector2.ZERO
var streets: Dictionary = {}
var nodes: Dictionary = {}
var signals: Array = []
var signals_by_id: Dictionary = {}
var gates_in: Array = []
var gates_out: Array = []
var _incoming: Dictionary = {}
var _outgoing: Dictionary = {}


static func get_map() -> NetMap:
	if _instance == null:
		_instance = NetMap.new()
		_instance._load()
	return _instance


static func reload() -> NetMap:
	_instance = null
	return get_map()


func _load() -> void:
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(MAP_PATH))
	if not parsed is Dictionary:
		push_error("NetMap: %s is missing or unreadable (run scripts/build_sumo_city.py)" % MAP_PATH)
		return
	var data: Dictionary = parsed
	half = Vector2(float(data.half[0]), float(data.half[1]))
	size = Vector2(float(data.size[0]), float(data.size[1]))
	for node_id in data.nodes:
		var node: Dictionary = data.nodes[node_id]
		var shape := PackedVector2Array()
		for p in node.shape:
			shape.append(Vector2(float(p[0]), float(p[1])) - half)
		nodes[node_id] = {"id": node_id, "pos": Vector2(float(node.x), float(node.y)) - half, "type": str(node.type), "shape": shape}
	for edge_id in data.edges:
		var edge: Dictionary = data.edges[edge_id]
		var points := PackedVector2Array()
		var cumulative := PackedFloat32Array([0.0])
		for p in edge.shape:
			var point := Vector2(float(p[0]), float(p[1])) - half
			if points.size() > 0:
				cumulative.append(cumulative[cumulative.size() - 1] + points[points.size() - 1].distance_to(point))
			points.append(point)
		var length := float(edge.len)
		var drawn: float = cumulative[cumulative.size() - 1]
		var chord: Vector2 = points[points.size() - 1] - points[0]
		var deviation := 0.0
		if chord.length() > 0.001:
			for point in points:
				deviation = maxf(deviation, absf((point - points[0]).cross(chord.normalized())))
		streets[edge_id] = {
			"id": edge_id, "from": str(edge["from"]), "to": str(edge["to"]), "len": length, "speed": float(edge.speed),
			"width": float(edge.width), "kind": str(edge.kind), "rev": str(edge.rev),
			"pts": points, "cum": cumulative, "scale": drawn / length if length > 0.0 and drawn > 0.0 else 1.0,
			"straight": deviation <= STRAIGHT_TOLERANCE,
			"standard": float(edge.width) >= 4.4 and str(edge.rev) != "",
		}
		var from_id := str(edge["from"])
		var to_id := str(edge["to"])
		if not _outgoing.has(from_id):
			_outgoing[from_id] = []
		if not _incoming.has(to_id):
			_incoming[to_id] = []
		(_outgoing[from_id] as Array).append(edge_id)
		(_incoming[to_id] as Array).append(edge_id)
	var low := Vector2(INF, INF)
	var high := Vector2(-INF, -INF)
	for street_id in streets:
		for p in (streets[street_id].pts as PackedVector2Array):
			low = Vector2(minf(low.x, p.x), minf(low.y, p.y))
			high = Vector2(maxf(high.x, p.x), maxf(high.y, p.y))
	city_rect = Rect2(low - Vector2(30.0, 30.0), high - low + Vector2(60.0, 60.0))
	for signal_data in data.signals:
		var entry: Dictionary = (signal_data as Dictionary).duplicate(true)
		entry["pos"] = Vector2(float(entry.x), float(entry.y)) - half
		signals.append(entry)
		signals_by_id[str(entry.id)] = entry
	gates_in = data.gates["in"]
	gates_out = data.gates["out"]


# -- lookups --------------------------------------------------------------------------------------------------------
func has_street(edge_id: String) -> bool:
	return streets.has(edge_id)


func street(edge_id: String) -> Dictionary:
	return streets.get(edge_id, {})


func incoming(node_id: String) -> Array:
	return _incoming.get(node_id, [])


func outgoing(node_id: String) -> Array:
	return _outgoing.get(node_id, [])


func node_position(node_id: String) -> Vector3:
	var node: Dictionary = nodes.get(node_id, {})
	if node.is_empty():
		return Vector3.ZERO
	var pos: Vector2 = node.pos
	return Vector3(pos.x, 0.0, pos.y)


# -- geometry (street is a streets[...] dictionary) ------------------------------------------------------------------
func _segment(street_data: Dictionary, lane_position: float) -> Vector2:
	## (segment index, distance along the drawn polyline).
	var cumulative: PackedFloat32Array = street_data.cum
	var along := clampf(lane_position, 0.0, float(street_data.len)) * float(street_data.scale)
	var low := 0
	var high := cumulative.size() - 2
	while low < high:
		var mid := (low + high + 1) >> 1
		if cumulative[mid] <= along:
			low = mid
		else:
			high = mid - 1
	return Vector2(float(low), along)


func direction(street_data: Dictionary, lane_position: float) -> Vector3:
	var points: PackedVector2Array = street_data.pts
	if points.size() < 2:
		return Vector3(0.0, 0.0, 1.0)
	var index := int(_segment(street_data, lane_position).x)
	var step := (points[index + 1] - points[index]).normalized()
	return Vector3(step.x, 0.0, step.y)


static func kerb_normal(direction_vector: Vector3) -> Vector3:
	## The lane side (true right of travel) of a direction.
	return Vector3(-direction_vector.z, 0.0, direction_vector.x)


func point(street_data: Dictionary, lane_position: float, lateral: float = 0.0) -> Vector3:
	## The lane centre at a lane position, ``lateral`` metres toward the kerb.
	var points: PackedVector2Array = street_data.pts
	var cumulative: PackedFloat32Array = street_data.cum
	var seg := _segment(street_data, lane_position)
	var index := int(seg.x)
	var span: float = cumulative[index + 1] - cumulative[index]
	var t := (seg.y - cumulative[index]) / span if span > 0.0 else 0.0
	var at := points[index].lerp(points[index + 1], t)
	var result := Vector3(at.x, 0.0, at.y)
	if lateral != 0.0:
		result += kerb_normal(direction(street_data, lane_position)) * lateral
	return result


func project(street_data: Dictionary, world_point: Vector3) -> Vector2:
	## (lane position, signed distance toward the kerb from the lane centre) of the closest point on the street.
	var points: PackedVector2Array = street_data.pts
	var cumulative: PackedFloat32Array = street_data.cum
	var target := Vector2(world_point.x, world_point.z)
	var best_distance := INF
	var best := Vector2.ZERO
	for index in points.size() - 1:
		var a := points[index]
		var step := points[index + 1] - a
		var span := step.length_squared()
		var t := 0.0 if span == 0.0 else clampf((target - a).dot(step) / span, 0.0, 1.0)
		var foot := a + step * t
		var distance := target.distance_to(foot)
		if distance < best_distance:
			best_distance = distance
			var heading := step.normalized()
			var normal := Vector2(-heading.y, heading.x)
			best = Vector2((cumulative[index] + sqrt(span) * t) / float(street_data.scale), (target - foot).dot(normal))
	return best


func distance_to_street(street_data: Dictionary, world_point: Vector3) -> float:
	var projected := project(street_data, world_point)
	return absf(projected.y)


func yaw_of_direction(direction_vector: Vector3) -> float:
	return atan2(direction_vector.x, direction_vector.z)


func nearest_street(world_point: Vector3, within: float = 60.0, only_straight: bool = false, only_standard: bool = false) -> Dictionary:
	var best: Dictionary = {}
	var best_distance := within
	for edge_id in streets:
		var candidate: Dictionary = streets[edge_id]
		if only_straight and not candidate.straight:
			continue
		if only_standard and not candidate.standard:
			continue
		var points: PackedVector2Array = candidate.pts
		var first := points[0]
		var last := points[points.size() - 1]
		var margin := within + 10.0
		if absf((first.x + last.x) * 0.5 - world_point.x) > margin + absf(first.x - last.x) * 0.5 and points.size() <= 2:
			continue
		var distance := distance_to_street(candidate, world_point)
		if distance < best_distance:
			best_distance = distance
			best = candidate
	return best


func border_distance(world_point: Vector3) -> float:
	return minf(minf(world_point.x + half.x, half.x - world_point.x), minf(world_point.z + half.y, half.y - world_point.z))


func contains(world_point: Vector3, margin: float = 0.0) -> bool:
	return absf(world_point.x) <= half.x - margin and absf(world_point.z) <= half.y - margin
