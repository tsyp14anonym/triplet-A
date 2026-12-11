extends Node3D

## Functional visual grid: two renewable source hubs feed a redundant outer
## transmission ring, then street-side distribution feeders supply all six
## water-reservoir parcels and the three existing power-switch actuators.

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")
const POLE_SCENE := preload("res://assets/kenney/city_roads/electricity-pole-single.glb")
const WIDE_POLE_SCENE := preload("res://assets/kenney/city_roads/electricity-pole-single.glb")
const WIND_SCENE := preload("res://assets/kenney/city_industrial/windmill.glb")
const SOLAR_SCENE := preload("res://assets/kenney/city_industrial/solar-panel-landscape-group.glb")
const POWER_BOX_SCENE := preload("res://assets/poly_pizza/city_props/Power Box.glb")

const CABLE_HEIGHT := 10.8

var _nodes: Dictionary = {}
var _edges: Array[Dictionary] = []
var _poles_by_location: Dictionary = {}
var _line_material: StandardMaterial3D
var _source_ids: Array[String] = []


## Poles stand this far from a street's centre line: past the pavement's walking line, on the building side.
const POLE_OFFSET := 10.8
const POLE_SPACING := 42.0
const JUNCTION_CLEARANCE := 13.0

var _plan_sites: Dictionary = {}


func _ready() -> void:
	_line_material = _make_line_material()
	# After the terrain and the street network exist: the sites come from the real map.
	await get_tree().process_frame
	_choose_sites()
	for node_id in ["generation_1", "generation_2"]:
		_create_generation_hub(node_id, _plan_sites[node_id])
	for node_id in ["ring_1", "ring_2", "ring_3", "ring_4"]:
		_add_node(node_id, _plan_sites[node_id], "transmission")
		_make_substation(node_id, _plan_sites[node_id])
	for node_id in ["feeder_1", "feeder_2", "core_1", "core_2"]:
		_add_node(node_id, _plan_sites[node_id], "distribution")
		_make_substation(node_id, _plan_sites[node_id])
	_build_transmission_network()
	_connect_water_reservoirs()
	_connect_power_switches()
	_evaluate_grid()


# -- siting -------------------------------------------------------------------------------------------------------------
func _choose_sites() -> void:
	## Substations and feeders on open ground beside the streets, spread over the city; the two generation hubs on open
	## ground just outside it, on opposite sides, with dry ground all the way to their substation.
	var tree := get_tree()
	var rect := NetMap.get_map().city_rect
	var parcels := WorldPlan.parcels(tree, 36.0)
	var near_streets: Array = parcels.filter(func(p): return CityLayout.get_layout().distance_to_road(p) < 90.0 and rect.has_point(p))
	var centre := rect.get_center()
	var used: Array = []
	# Four transmission substations around the city (north-west, north-east, south-east, south-west of its middle).
	var targets := {
		"ring_1": centre + Vector2(-rect.size.x * 0.38, -rect.size.y * 0.3), "ring_2": centre + Vector2(rect.size.x * 0.38, -rect.size.y * 0.3),
		"ring_3": centre + Vector2(rect.size.x * 0.38, rect.size.y * 0.3), "ring_4": centre + Vector2(-rect.size.x * 0.38, rect.size.y * 0.3),
		"feeder_1": centre + Vector2(-rect.size.x * 0.16, -rect.size.y * 0.12), "feeder_2": centre + Vector2(rect.size.x * 0.18, rect.size.y * 0.12),
		"core_1": centre + Vector2(-rect.size.x * 0.12, rect.size.y * 0.14), "core_2": centre + Vector2(rect.size.x * 0.14, -rect.size.y * 0.14),
	}
	for node_id in targets:
		var best := Vector2.INF
		var best_distance := INF
		for p in near_streets:
			var distance: float = (p as Vector2).distance_to(targets[node_id])
			var too_close := false
			for other in used:
				if (other as Vector2).distance_to(p) < 70.0:
					too_close = true
					break
			if not too_close and distance < best_distance:
				best_distance = distance
				best = p
		if not best.is_finite():
			for p in parcels:
				var distance: float = (p as Vector2).distance_to(targets[node_id])
				if distance < best_distance and rect.grow(200.0).has_point(p):
					best_distance = distance
					best = p
		_plan_sites[node_id] = Vector3(best.x, 0.17, best.y)
		used.append(best)
	# Generation: wind and solar on open land outside the street grid, one to the west and one to the east.
	for pair in [["generation_1", "ring_2", 1.0], ["generation_2", "ring_4", -1.0]]:
		var anchor: Vector3 = _plan_sites[pair[1]]
		var best := Vector2.INF
		var best_score := -INF
		for p in parcels:
			var candidate: Vector2 = p
			if rect.grow(20.0).has_point(candidate) and not rect.grow(-rect.size.x * 0.05).has_point(candidate):
				pass
			var outside := not rect.has_point(candidate)
			var gap := candidate.distance_to(Vector2(anchor.x, anchor.z))
			if gap < 90.0 or gap > 520.0 or not WorldPlan.line_on_land(tree, candidate, Vector2(anchor.x, anchor.z), 16.0):
				continue
			var side := (candidate.x - centre.x) * float(pair[2])
			var score := (400.0 if outside else 0.0) + side * 0.5 - gap * 0.3
			if score > best_score:
				best_score = score
				best = candidate
		if not best.is_finite():
			best = Vector2(anchor.x, anchor.z) + Vector2(float(pair[2]) * 120.0, 0.0)
		_plan_sites[pair[0]] = Vector3(best.x, 0.17, best.y)


func _make_substation(node_id: String, location: Vector3) -> void:
	var box := POWER_BOX_SCENE.instantiate() as Node3D
	box.name = "Substation_%s" % node_id
	box.position = location
	box.add_to_group("power_sources" if false else "power_substations")
	add_child(box)
	_fit_asset_to_height(box, 3.0)


func _create_generation_hub(node_id: String, location: Vector3) -> void:
	_add_node(node_id, location, "source")
	_source_ids.append(node_id)
	var hub := Node3D.new()
	hub.name = "PowerHub_%s" % node_id
	hub.position = location
	hub.add_to_group("power_sources")
	hub.set_meta("kind", "renewable_generation")
	add_child(hub)
	var wind := WIND_SCENE.instantiate() as Node3D
	wind.name = "WindTurbine"
	wind.position = Vector3(-11.0, 0.0, 0.0)
	hub.add_child(wind)
	_fit_asset_to_height(wind, 24.0)
	var solar := SOLAR_SCENE.instantiate() as Node3D
	solar.name = "SolarArray"
	solar.position = Vector3(11.0, 0.0, 0.0)
	hub.add_child(solar)
	_fit_asset_to_width(solar, 14.0)
	var cabinet := POWER_BOX_SCENE.instantiate() as Node3D
	cabinet.name = "GenerationControlCabinet"
	cabinet.position = Vector3(0.0, 0.0, 9.0)
	hub.add_child(cabinet)
	_fit_asset_to_height(cabinet, 3.4)


func _cable(point: Vector3) -> Vector3:
	return Vector3(point.x, CABLE_HEIGHT, point.z)


# -- lines --------------------------------------------------------------------------------------------------------------
func _build_transmission_network() -> void:
	## Overhead lines run along the streets (poles on the building side of the pavement, spans across the junctions), from the
	## generation hubs to the substations and round the substations in a loop; the feeders are underground joins.
	_run_line("generation_1", "ring_2")
	_run_line("generation_2", "ring_4")
	_run_line("ring_1", "ring_2")
	_run_line("ring_2", "ring_3")
	_run_line("ring_3", "ring_4")
	_run_line("ring_4", "ring_1")
	for pair in [["ring_1", "feeder_1"], ["feeder_1", "core_1"], ["core_1", "ring_3"], ["ring_1", "core_2"], ["core_2", "feeder_2"], ["feeder_2", "ring_3"], ["ring_4", "core_2"], ["ring_4", "core_1"], ["core_1", "ring_2"]]:
		_add_connection(str(pair[0]), str(pair[1]), [], false)
	# Overhead service runs reach every part of the city along its other main streets.
	_build_service_runs()


func _street_graph() -> Dictionary:
	var map := NetMap.get_map()
	var graph: Dictionary = {}
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		var rev := str(street.rev)
		if rev != "" and rev < str(edge_id):
			continue
		var a := str(street["from"])
		var b := str(street["to"])
		if not graph.has(a):
			graph[a] = []
		if not graph.has(b):
			graph[b] = []
		(graph[a] as Array).append([b, str(edge_id), float(street.len)])
		(graph[b] as Array).append([a, str(edge_id), float(street.len)])
	return graph


func _nearest_node(position: Vector2) -> String:
	var map := NetMap.get_map()
	var best := ""
	var best_distance := INF
	for node_id in map.nodes:
		var distance: float = (map.nodes[node_id].pos as Vector2).distance_to(position)
		if distance < best_distance:
			best_distance = distance
			best = str(node_id)
	return best


func _route(from_node: String, to_node: String, graph: Dictionary) -> Array:
	## Shortest way along the streets: the list of [street id, from node, to node] to travel.
	var distance: Dictionary = {from_node: 0.0}
	var previous: Dictionary = {}
	var open: Array = [from_node]
	while not open.is_empty():
		open.sort_custom(func(a, b): return float(distance[a]) < float(distance[b]))
		var current: String = open.pop_front()
		if current == to_node:
			break
		for step in graph.get(current, []):
			var next_node := str(step[0])
			var total := float(distance[current]) + float(step[2])
			if not distance.has(next_node) or total < float(distance[next_node]):
				distance[next_node] = total
				previous[next_node] = [current, str(step[1])]
				if not open.has(next_node):
					open.append(next_node)
	var path: Array = []
	var cursor := to_node
	while previous.has(cursor):
		var entry: Array = previous[cursor]
		path.push_front([str(entry[1]), str(entry[0]), cursor])
		cursor = str(entry[0])
	return path


func _run_line(from_id: String, to_id: String) -> void:
	var a: Vector3 = (_nodes[from_id] as Dictionary).position
	var b: Vector3 = (_nodes[to_id] as Dictionary).position
	var points: Array = [_cable(a)]
	var graph := _street_graph()
	var start_node := _nearest_node(Vector2(a.x, a.z))
	var end_node := _nearest_node(Vector2(b.x, b.z))
	var route := _route(start_node, end_node, graph)
	var chain: Array[Vector3] = []
	# From the substation to the first street, along the route, then to the far substation.
	chain.append(Vector3(a.x, 0.17, a.z))
	var map := NetMap.get_map()
	chain.append(_pole_beside(start_node, map))
	for step in route:
		chain.append_array(_poles_along(str(step[0]), str(step[1])))
	chain.append(_pole_beside(end_node, map))
	chain.append(Vector3(b.x, 0.17, b.z))
	_add_connection(from_id, to_id, [], false)
	_span_chain(chain)


func _pole_beside(node_id: String, map: NetMap) -> Vector3:
	## A pole on the open ground at a junction's corner (just outside its box), where the line leaves the street.
	var position: Vector2 = (map.nodes[node_id].pos as Vector2)
	var layout := CityLayout.get_layout()
	for radius in [18.0, 24.0, 32.0]:
		for step in 12:
			var angle := TAU * float(step) / 12.0
			var candidate := position + Vector2(cos(angle), sin(angle)) * float(radius)
			if layout.traffic_clearance(candidate) > 6.0 and not layout.reserved_near(candidate, 8.0) and layout.lot_at(candidate, 1.5) < 0 and WorldPlan.is_land(get_tree(), candidate):
				return Vector3(candidate.x, 0.17, candidate.y)
	return Vector3(position.x, 0.17, position.y)


func _poles_along(edge_id: String, from_node: String) -> Array[Vector3]:
	## Pole sites along one street, from ``from_node`` to its other end, on the building side of the pavement.
	var edge := RoadGeometry.parse_edge(edge_id)
	var layout := CityLayout.get_layout()
	var length := float(edge.length)
	var forward := str(edge["from"]) == from_node
	var result: Array[Vector3] = []
	var s := JUNCTION_CLEARANCE
	while s <= length - JUNCTION_CLEARANCE:
		var at := RoadGeometry.side_point(edge, s, POLE_OFFSET)
		var p := Vector2(at.x, at.z)
		if WorldPlan.is_land(get_tree(), p) and layout.traffic_clearance(p) > 1.0 and layout.lot_at(p, 1.5) < 0 and not layout.reserved_near(p, 8.0):
			result.append(Vector3(at.x, 0.17, at.z))
		s += POLE_SPACING
	if not forward:
		result.reverse()
	return result


func _span_chain(chain: Array[Vector3]) -> void:
	var last := Vector3.INF
	for point in chain:
		if last.is_finite() and last.distance_to(point) > 1.0:
			var span := Vector3(last.x, 0.0, last.z).distance_to(Vector3(point.x, 0.0, point.z))
			# Never string a line across water: a gap that is not land at its middle is left unspanned.
			var middle := (last + point) * 0.5
			if (WorldPlan.is_land(get_tree(), Vector2(middle.x, middle.z)) or span < 60.0) and span < 160.0:
				# Poles stand only at the chain's own sites (never in a street between them); the cable spans the gap.
				_ensure_pole(Vector3(last.x, 0.17, last.z), false)
				_ensure_pole(Vector3(point.x, 0.17, point.z), false)
				_add_three_cables(_cable(last), _cable(point))
		last = point


func _build_service_runs() -> void:
	## Overhead feeders along the long main streets not already carrying a line, so the supply is seen all over the city.
	var map := NetMap.get_map()
	var ids := map.streets.keys()
	ids.sort()
	for edge_id in ids:
		var street: Dictionary = map.streets[edge_id]
		if float(street.len) < 45.0:
			continue
		var rev := str(street.rev)
		if rev != "" and rev < str(edge_id):
			continue
		var chain := _poles_along(str(edge_id), str(street["from"]))
		_span_chain(chain)


func _connect_water_reservoirs() -> void:
	for site_value in get_tree().get_nodes_in_group("water_reservoir_sites"):
		var site := site_value as Node3D
		var node_id := "reservoir_%s" % site.name
		_add_node(node_id, site.global_position, "consumer")
		_add_connection(node_id, _nearest_supply(site.global_position), [], false)


func _connect_power_switches() -> void:
	for switch_value in get_tree().get_nodes_in_group("power_switches"):
		var power_switch := switch_value as Node3D
		var node_id := "switch_%s" % power_switch.name
		_add_node(node_id, power_switch.global_position, "consumer")
		_add_connection(node_id, _nearest_supply(power_switch.global_position), [], false)


func _nearest_supply(position: Vector3) -> String:
	## The distribution node (a feeder or a core) nearest to a consumer.
	var best := "feeder_1"
	var best_distance := INF
	for node_id in ["feeder_1", "feeder_2", "core_1", "core_2"]:
		var distance := position.distance_to((_nodes[node_id] as Dictionary).position)
		if distance < best_distance:
			best_distance = distance
			best = node_id
	return best


func _add_node(node_id: String, location: Vector3, kind: String) -> void:
	_nodes[node_id] = {"position": location, "kind": kind, "powered": false}


func _add_connection(from_id: String, to_id: String, points: Array, visible := true) -> void:
	_edges.append({"from": from_id, "to": to_id, "enabled": true})
	if not visible:
		return
	for index in range(points.size() - 1):
		_add_line_span(points[index] as Vector3, points[index + 1] as Vector3, index == 0 or index == points.size() - 2)


func _add_line_span(start: Vector3, end: Vector3, is_anchor: bool) -> void:
	var distance := start.distance_to(end)
	var steps := maxi(1, ceili(distance / 47.5))
	for index in range(steps + 1):
		var point := start.lerp(end, float(index) / float(steps))
		_ensure_pole(Vector3(point.x, 0.17, point.z), is_anchor and (index == 0 or index == steps))
	for index in range(steps):
		var a := start.lerp(end, float(index) / float(steps))
		var b := start.lerp(end, float(index + 1) / float(steps))
		_add_three_cables(a, b)


func _ensure_pole(location: Vector3, transmission: bool) -> void:
	var key := "%d:%d" % [roundi(location.x * 10.0), roundi(location.z * 10.0)]
	if _poles_by_location.has(key):
		return
	var pole := (WIDE_POLE_SCENE if transmission else POLE_SCENE).instantiate() as Node3D
	pole.name = "PowerPole_%s" % key.replace(":", "_")
	pole.position = location
	pole.add_to_group("power_poles")
	pole.set_meta("network", "connected_power_grid")
	add_child(pole)
	_fit_asset_to_height(pole, 12.5 if transmission else 11.0)
	_poles_by_location[key] = pole


func _add_three_cables(start: Vector3, end: Vector3) -> void:
	## The cables of one span (two, hanging in a shallow curve) as one mesh: a thousand separate cylinders would be a thousand
	## draw calls.
	var direction := (end - start).normalized()
	var sideways := direction.cross(Vector3.UP).normalized()
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	for offset_value in [-0.16, 0.16]:
		var offset: float = float(offset_value)
		var a: Vector3 = start + sideways * offset
		var b: Vector3 = end + sideways * offset
		var sag := Vector3.DOWN * minf(0.7, a.distance_to(b) * 0.014)
		var points: Array[Vector3] = []
		for step in 5:
			var t := float(step) / 4.0
			points.append(a.lerp(b, t) + sag * (1.0 - pow(2.0 * t - 1.0, 2.0)))
		for index in 4:
			_cable_prism(tool, points[index], points[index + 1])
	var cable := MeshInstance3D.new()
	cable.name = "PowerLine"
	cable.add_to_group("power_lines")
	cable.mesh = tool.commit()
	cable.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	cable.material_override = _line_material
	add_child(cable)


func _cable_prism(tool: SurfaceTool, from_point: Vector3, to_point: Vector3) -> void:
	var along := (to_point - from_point).normalized()
	var perpendicular := along.cross(Vector3.UP)
	if perpendicular.length() < 0.1:
		perpendicular = along.cross(Vector3.RIGHT)
	perpendicular = perpendicular.normalized() * 0.03
	var other := along.cross(perpendicular).normalized() * 0.03
	var ring_a := [from_point + perpendicular, from_point + other, from_point - perpendicular, from_point - other]
	var ring_b := [to_point + perpendicular, to_point + other, to_point - perpendicular, to_point - other]
	for i in 4:
		var j := (i + 1) % 4
		var normal: Vector3 = ((ring_a[i] + ring_a[j]) * 0.5 - from_point).normalized()
		for corner in [ring_a[i], ring_b[i], ring_b[j], ring_a[i], ring_b[j], ring_a[j]]:
			tool.set_normal(normal)
			tool.add_vertex(corner)


func _evaluate_grid() -> void:
	var connected: Dictionary = {}
	var frontier: Array[String] = _source_ids.duplicate()
	for source_id in _source_ids:
		connected[source_id] = true
	while not frontier.is_empty():
		var current: String = frontier.pop_front()
		for edge_value in _edges:
			var edge := edge_value as Dictionary
			if not bool(edge.enabled):
				continue
			var next_id := ""
			if str(edge.from) == current:
				next_id = str(edge.to)
			elif str(edge.to) == current:
				next_id = str(edge.from)
			if not next_id.is_empty() and not connected.has(next_id):
				connected[next_id] = true
				frontier.append(next_id)
	for node_id in _nodes.keys():
		var node := _nodes[node_id] as Dictionary
		node.powered = connected.has(node_id)
		_nodes[node_id] = node
	_sync_consumer_state()
	var line_color := Color(0.018, 0.06, 0.16) if connected.size() == _nodes.size() else Color(0.10, 0.012, 0.008)
	if _line_material != null:
		_line_material.emission = line_color


func _make_line_material() -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = Color(0.035, 0.045, 0.06)
	material.metallic = 0.85
	material.roughness = 0.32
	material.emission_enabled = true
	material.emission = Color(0.018, 0.05, 0.12)
	material.emission_energy_multiplier = 0.35
	return material


func _sync_consumer_state() -> void:
	for site_value in get_tree().get_nodes_in_group("water_reservoir_sites"):
		var site := site_value as Node3D
		site.set_meta("power_online", bool((_nodes.get("reservoir_%s" % site.name, {}) as Dictionary).get("powered", false)))
	for switch_value in get_tree().get_nodes_in_group("power_switches"):
		var power_switch := switch_value as Node3D
		power_switch.set_meta("power_online", bool((_nodes.get("switch_%s" % power_switch.name, {}) as Dictionary).get("powered", false)))


func set_switch_enabled(switch_name: String, enabled: bool) -> void:
	var node_id := "switch_%s" % switch_name
	for edge_value in _edges:
		var edge := edge_value as Dictionary
		if str(edge.from) == node_id or str(edge.to) == node_id:
			edge.enabled = enabled
	_evaluate_grid()


func get_grid_status() -> Dictionary:
	var powered_consumers := 0
	for node_value in _nodes.values():
		var node := node_value as Dictionary
		if str(node.kind) == "consumer" and bool(node.powered):
			powered_consumers += 1
	return {"sources": _source_ids.size(), "nodes": _nodes.size(), "edges": _edges.size(), "powered_consumers": powered_consumers, "total_consumers": 9}


func _fit_asset_to_height(asset: Node3D, height_value: float) -> void:
	var bounds := _local_bounds(asset)
	if bounds.size.y > 0.001:
		asset.scale *= height_value / bounds.size.y
		asset.position.y = 0.17 - bounds.position.y * asset.scale.y


func _fit_asset_to_width(asset: Node3D, width_value: float) -> void:
	var bounds := _local_bounds(asset)
	var width := maxf(bounds.size.x, bounds.size.z)
	if width > 0.001:
		asset.scale *= width_value / width
		asset.position.y = 0.17 - bounds.position.y * asset.scale.y


func _local_bounds(target: Node3D) -> AABB:
	var result := AABB()
	var has_bounds := false
	for mesh_value in target.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_value as MeshInstance3D
		if mesh.mesh == null:
			continue
		for corner in _aabb_corners(mesh.mesh.get_aabb()):
			var point := target.to_local(mesh.to_global(corner))
			result = AABB(point, Vector3.ZERO) if not has_bounds else result.expand(point)
			has_bounds = true
	return result


func _aabb_corners(bounds: AABB) -> Array[Vector3]:
	var start := bounds.position
	var end := bounds.end
	return [Vector3(start.x, start.y, start.z), Vector3(end.x, start.y, start.z), Vector3(start.x, end.y, start.z), Vector3(end.x, end.y, start.z), Vector3(start.x, start.y, end.z), Vector3(end.x, start.y, end.z), Vector3(start.x, end.y, end.z), Vector3(end.x, end.y, end.z)]
