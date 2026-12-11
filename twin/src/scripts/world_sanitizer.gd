class_name WorldSanitizer
extends Node

## Nothing in the city may stand inside anything else. Once every system has placed its scenery, this walks all of it and
## settles each conflict by priority: streets and buildings stay where they are; parking surfaces and station aprons clear
## outer-district buildings; devices, bins and furniture are moved to the nearest free ground (hidden only when there is none);
## trees give way to everything; props that float or sank are set back on the pavement. The same checks are made in
## tests/audit_world_overlaps.gd, which must report nothing afterwards.

const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
const CityFootprint := preload("res://scripts/city_footprint.gd")
const StartupCache := preload("res://scripts/startup_cache.gd")
const GROUND := 0.16
const SETTLE_FRAME := 6
const SEARCH_RADII := [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.5, 7.0, 9.0, 12.0, 16.0, 20.0, 26.0]
## A citizen walking the pavement line needs this much room beside a prop (a stride and a half).
const WALK_MARGIN := 1.2
## A street light's mast is a thin post: walkers pass it at a step's width, as they pass lamp posts (see test_city_spatial_safety).
const MAST_WALK_MARGIN := 0.35
const DIRECTIONS := 16
const MIN_AREA := 0.004
## Props and what they are worth when two of them collide: the cheaper one moves.
const WEIGHTS := {"water_reservoirs": 9, "npc_activity_props": 9, "npc_meter_work_props": 9, "emergency_stations": 9, "traffic_signals": 5, "smart_city_devices": 4,
	"power_poles": 4, "traffic_cameras": 4, "water_valves": 4, "power_switches": 4, "power_service_meters": 3, "water_service_meters": 3,
	"water_reservoir_meters": 3, "garbage_bins": 2, "npc_interaction_props": 2, "urban_props": 1}

var report := {"moved": 0, "hidden": 0, "grounded": 0, "buildings_hidden": 0, "trees_hidden": 0}
var _layout: CityLayout
var _entries: Array = []   # {kind, node, poly, low, high, weight, live}
var _grid: Dictionary = {}
var _segments: Array = []        # citizens' walking segments [Vector2, Vector2]
var _segment_grid: Dictionary = {}


func _ready() -> void:
	name = "WorldSanitizer"
	for unused in SETTLE_FRAME:
		await get_tree().process_frame
	run()


func run() -> void:
	var started := Time.get_ticks_msec()
	_layout = CityLayout.get_layout()
	var before := _snapshot()
	var key := _cache_key(before)
	var stored: Variant = StartupCache.fetch(CACHE_NAME, key)
	if stored is Dictionary and _replay(before, stored):
		_clear_outside_city()
		get_tree().call_group("world_listeners", "world_changed")
		print("WORLD_SANITIZER replayed from the cache in %d ms: moved %d, hidden %d props, %d trees, %d buildings, grounded %d" % [Time.get_ticks_msec() - started, report.moved, report.hidden, report.trees_hidden, report.buildings_hidden, report.grounded])
		return
	_collect()
	_index()
	_fetch_walkways()
	_settle_buildings()
	_building_boxes.clear()
	for entry_value in _entries:
		var entry: Dictionary = entry_value
		if entry.kind == "building" and entry.live:
			var node_box: AABB = CitySpatialSafety.world_bounds(entry.node as Node3D)
			_building_boxes.append(Rect2(node_box.position.x, node_box.position.z, node_box.size.x, node_box.size.z))
	_settle_walkways()
	_settle_props()
	_settle_trees()
	StartupCache.store(CACHE_NAME, key, _changes_since(before))
	get_tree().call_group("world_listeners", "world_changed")
	print("WORLD_SANITIZER %d entries in %d ms: moved %d, hidden %d props, %d trees, %d buildings, grounded %d" % [_entries.size(), Time.get_ticks_msec() - started, report.moved, report.hidden, report.trees_hidden, report.buildings_hidden, report.grounded])


# -- cache -------------------------------------------------------------------------------------------------------------
## The result of a run is only a handful of changes to existing nodes (moved, lowered, hidden), so it is stored as those changes.
const CACHE_NAME := "world_sanitizer"
## Vehicles and walkers are on the move by now, so where they are is not part of a cached result: they are left out of it, and
## every launch (cached or not) removes whatever stands outside the city, which is cheap.
const MOVING_GROUPS := ["vehicles", "backdrop_vehicles", "backdrop_pedestrians"]
const SNAPSHOT_GROUPS := ["buildings", "backdrop_buildings", "city_trees", "urban_props", "npc_activity_props", "npc_meter_work_props",
	"smart_city_devices", "power_poles", "power_switches", "water_valves", "water_reservoirs", "emergency_stations",
	"garbage_bins", "sensors", "traffic_cameras", "traffic_signals", "parking_lots", "water_service_meters",
	"water_reservoir_meters", "power_service_meters", "utility_telemetry_sensors", "power_sources", "actuators", "emission_sources"]
const CACHE_INPUTS := ["res://sumo/city_map.json", "res://sumo/city_geo.json", "res://sumo/parking_lots.json", "res://terrain/terrain.json", "res://terrain/city_footprint.png",
	"res://terrain/height.f32.gz", "res://scripts/world_sanitizer.gd", "res://scripts/world_footprints.gd", "res://scripts/startup_cache.gd",
	"res://scripts/city_layout.gd", "res://scripts/city_spatial_safety.gd"]


func _snapshot() -> Array:
	## Every node the sanitizer may touch: [node, path, transform, visible], parents before their children.
	var seen := {}
	var rows: Array = []
	for group in SNAPSHOT_GROUPS:
		for value in get_tree().get_nodes_in_group(group):
			if value is Node3D and not seen.has(value) and not _is_moving(value as Node3D):
				seen[value] = true
				rows.append(value)
				if group == "traffic_signals":
					for child in (value as Node3D).get_children():
						if child is Node3D and not seen.has(child):
							seen[child] = true
							rows.append(child)
	var result: Array = []
	for node in rows:
		var node3d := node as Node3D
		result.append([node3d, str(node3d.get_path()), node3d.global_transform, node3d.visible])
	result.sort_custom(func(a, b): return (a[1] as String).count("/") < (b[1] as String).count("/"))
	return result


func _is_moving(node: Node3D) -> bool:
	for group in MOVING_GROUPS:
		if node.is_in_group(group):
			return true
	return false


func _cache_key(before: Array) -> String:
	var parts: Array = []
	for row in before:
		parts.append("%s|%s|%s" % [row[1], row[2], row[3]])
	var walk := 0
	for node in get_tree().get_nodes_in_group("world_listeners"):
		var raw: Variant = node.get("_walk_segments")
		if raw != null:
			walk += str(raw).hash()
	parts.append(walk)
	return StartupCache.fingerprint(parts, CACHE_INPUTS)


func _changes_since(before: Array) -> Dictionary:
	var changes: Array = []
	for row in before:
		var node: Node3D = row[0]
		if node.visible != row[3] or not node.global_transform.is_equal_approx(row[2]):
			changes.append({"path": row[1], "transform": node.global_transform, "visible": node.visible,
				"hidden": node.get_meta("sanitized_hidden", ""), "moved": node.get_meta("sanitized_moved", -1.0)})
	return {"changes": changes, "report": report.duplicate()}


func _replay(before: Array, stored: Dictionary) -> bool:
	var by_path := {}
	for row in before:
		by_path[row[1]] = row[0]
	var changes: Array = stored.get("changes", [])
	for change in changes:
		if not by_path.has(change.path):
			return false
	for change in changes:
		var node: Node3D = by_path[change.path]
		node.global_transform = change.transform
		node.visible = change.visible
		if str(change.hidden) != "":
			node.set_meta("sanitized_hidden", change.hidden)
		if float(change.moved) >= 0.0:
			node.set_meta("sanitized_moved", change.moved)
	for field in (stored.report as Dictionary):
		report[field] = stored.report[field]
	return true


# -- collecting -------------------------------------------------------------------------------------------------------
func _clear_outside_city(only_groups: Array = []) -> void:
	## The wild ground beyond the city (its back is the avenue, its sides the lawns) carries nothing built: buildings, trees and
	## props out there are removed before anything else looks at them.
	var hidden := 0
	for group in only_groups if not only_groups.is_empty() else ["buildings", "backdrop_buildings", "city_trees", "urban_props", "npc_activity_props", "npc_meter_work_props", "smart_city_devices", "power_poles", "power_switches", "water_valves", "water_reservoirs", "emergency_stations", "backdrop_vehicles", "backdrop_pedestrians", "garbage_bins", "sensors", "traffic_cameras", "traffic_signals", "parking_lots", "water_service_meters", "water_reservoir_meters", "power_service_meters", "utility_telemetry_sensors", "power_sources", "actuators", "emission_sources"]:
		for value in get_tree().get_nodes_in_group(group):
			if value is Node3D and (value as Node3D).visible:
				var p := (value as Node3D).global_position
				if not CityFootprint.contains(Vector2(p.x, p.z), 0.0):
					(value as Node3D).visible = false
					(value as Node3D).set_meta("sanitized_hidden", "outside_city")
					hidden += 1
	print("WORLD_SANITIZER outside the city: ", hidden, " buildings, trees and props removed")



func _collect() -> void:
	var seen := {}
	_clear_outside_city()
	for group in ["buildings", "backdrop_buildings"]:
		for value in get_tree().get_nodes_in_group(group):
			if value is Node3D and (value as Node3D).visible and not seen.has(value):
				seen[value] = true
				_add("building", value as Node3D, 100, group)
	# A junction's signal is two pole assemblies on opposite corners: each stands (and is moved) on its own.
	for value in get_tree().get_nodes_in_group("traffic_signals"):
		if value is Node3D and (value as Node3D).visible and not seen.has(value):
			seen[value] = true
			for child in (value as Node3D).get_children():
				if child is Node3D and (child as Node3D).visible and not (child as Node3D).find_children("*", "MeshInstance3D", true, false).is_empty():
					seen[child] = true
					_add("prop", child as Node3D, 5, "traffic_signals")
	var prop_nodes: Array = []
	for group in WEIGHTS:
		for value in get_tree().get_nodes_in_group(group):
			if value is Node3D and (value as Node3D).visible and not seen.has(value):
				seen[value] = true
				prop_nodes.append([value, int(WEIGHTS[group]), group])
	for entry in prop_nodes:
		var node: Node3D = entry[0]
		var nested := false
		var parent := node.get_parent()
		while parent != null:
			if seen.has(parent) and parent != node:
				nested = true
				break
			parent = parent.get_parent()
		if not nested:
			_add("prop", node, int(entry[1]), str(entry[2]))
	for value in get_tree().get_nodes_in_group("city_trees"):
		if value is Node3D and (value as Node3D).visible:
			var p := (value as Node3D).global_position
			_entries.append({"kind": "tree", "node": value, "poly": WorldFootprints.point_poly(p, 0.35), "low": p.y, "high": p.y + 4.0, "weight": 0, "group": "city_trees", "live": true})
	var lots: Array = (JSON.parse_string(FileAccess.get_file_as_string("res://sumo/parking_lots.json")) as Dictionary).get("lots", [])
	for lot in lots:
		var l := lot as Dictionary
		var yaw := float(l.yaw)
		var along := Vector2(sin(yaw), cos(yaw))
		var inward := Vector2(-cos(yaw), sin(yaw))
		var gate := Vector2(float(l.x), float(l.z))
		var poly := PackedVector2Array([gate - along * 11.0, gate + along * 11.0, gate + along * 11.0 + inward * 16.0, gate - along * 11.0 + inward * 16.0])
		_entries.append({"kind": "parking", "node": null, "poly": poly, "low": GROUND, "high": GROUND, "weight": 100, "group": "parking", "live": true, "id": str(l.id)})
	for station in _layout.stations:
		var centre := Vector2((station.apron_centre as Vector3).x, (station.apron_centre as Vector3).z)
		var poly := CityLayout._corners(centre, float(station.apron_yaw), float(station.apron_width) - 1.0, float(station.apron_length))
		_entries.append({"kind": "apron", "node": null, "poly": poly, "low": GROUND, "high": GROUND, "weight": 100, "group": "apron", "live": true})


func _add(kind: String, node: Node3D, weight: int, group: String) -> void:
	# A device counts with every part it has, wall- or pole-mounted heads included; a street light only with its mast and base:
	# its arm and head hang over the pavement and the road, above every vehicle and walker, as street lights do.
	var whole := group == "smart_city_devices" and not node.is_in_group("smart_street_lights")
	var f := WorldFootprints.footprint(node, 99.0 if whole else WorldFootprints.OVERHEAD)
	if f.is_empty():
		return
	_entries.append({"kind": kind, "node": node, "poly": f.poly, "low": f.low, "high": f.high, "weight": weight, "group": group, "live": true,
		"walk_margin": MAST_WALK_MARGIN if node.is_in_group("smart_street_lights") else WALK_MARGIN})


func _index() -> void:
	_grid.clear()
	for index in _entries.size():
		_insert(index)


func _cells(poly: PackedVector2Array) -> Array:
	var rect := WorldFootprints.bounds_of(poly)
	var cells: Array = []
	for cx in range(floori(rect.position.x / 20.0), floori(rect.end.x / 20.0) + 1):
		for cy in range(floori(rect.position.y / 20.0), floori(rect.end.y / 20.0) + 1):
			cells.append(Vector2i(cx, cy))
	return cells


func _insert(index: int) -> void:
	for cell in _cells(_entries[index].poly):
		if not _grid.has(cell):
			_grid[cell] = []
		(_grid[cell] as Array).append(index)


func _remove(index: int) -> void:
	for cell in _cells(_entries[index].poly):
		if _grid.has(cell):
			(_grid[cell] as Array).erase(index)


func _neighbours(poly: PackedVector2Array, ignore: int) -> Array:
	var found := {}
	for cell in _cells(poly):
		for other in _grid.get(cell, []):
			if int(other) != ignore and bool(_entries[int(other)].live):
				found[int(other)] = true
	return found.keys()


func _same_height(a: Dictionary, b: Dictionary) -> bool:
	return not (float(a.high) < float(b.low) - 0.05 or float(b.high) < float(a.low) - 0.05)


# -- settling ---------------------------------------------------------------------------------------------------------
func _conflicts_with(index: int, poly: PackedVector2Array) -> Array:
	## The entries a footprint at ``poly`` would overlap, as indices.
	var mine: Dictionary = _entries[index]
	var result: Array = []
	for other_index in _neighbours(poly, index):
		var other: Dictionary = _entries[other_index]
		if mine.node != null and other.node == mine.node:
			continue
		if not _same_height(mine, other):
			continue
		var limit := MIN_AREA
		if mine.kind == "building" and other.kind == "building":
			limit = 0.3
		elif other.kind in ["parking", "apron"] and mine.kind in ["building"]:
			limit = 0.5
		elif other.kind in ["parking", "apron"]:
			if mine.kind == "prop" and str(mine.group) == "emergency_stations":
				continue
			limit = 0.05 if mine.kind == "prop" else 0.02
		if mine.kind == "prop" and other.kind == "building":
			# The project's own spatial test compares axis-aligned bounds of a prop and of a building: keep to that, which
			# also leaves a little more air around buildings that stand at an angle.
			if WorldFootprints.bounds_of(poly).grow(0.05).intersects(WorldFootprints.bounds_of(other.poly)):
				result.append(other_index)
			continue
		if WorldFootprints.overlap_area(poly, other.poly) > limit:
			result.append(other_index)
	return result


func _settle_buildings() -> void:
	for index in _entries.size():
		var entry: Dictionary = _entries[index]
		if entry.kind != "building" or not entry.live:
			continue
		for other_index in _conflicts_with(index, entry.poly):
			var other: Dictionary = _entries[other_index]
			if not entry.live:
				break
			if other.kind == "building" and other.live:
				# Two buildings: the outer-district one goes, else the smaller.
				var loser_index: int = index if _building_rank(entry) < _building_rank(other) else other_index
				_hide_building(loser_index)
			elif other.kind in ["parking", "apron"] and (str(entry.group) == "backdrop_buildings" or _is_infill(entry)):
				_hide_building(index)


func _is_infill(entry: Dictionary) -> bool:
	## A building the city made up to fill a plot along a street (not an OpenStreetMap building, not a facility): it gives way
	## to a car park or a station apron as the outer-district ones do. Which plots exist follows the street network, so one
	## can come to stand on a car park when the streets change.
	var node: Node3D = entry.node
	if node == null or node.has_meta("facility") or not node.has_meta("lot"):
		return false
	var lot := int(node.get_meta("lot"))
	return lot >= 0 and lot < _layout.lots.size() and not bool((_layout.lots[lot] as Dictionary).get("osm", false))


func _building_rank(entry: Dictionary) -> float:
	var node: Node3D = entry.node
	var facility: bool = node.has_meta("facility")
	return (1000.0 if facility else 0.0) + (100.0 if str(entry.group) == "buildings" else 0.0) + WorldFootprints.area_of(entry.poly) * 0.001


func _hide_building(index: int) -> void:
	var entry: Dictionary = _entries[index]
	if not entry.live:
		return
	entry.live = false
	(entry.node as Node3D).visible = false
	(entry.node as Node3D).set_meta("sanitized_hidden", "overlap")
	report.buildings_hidden += 1


func _settle_props() -> void:
	# Cheapest first: when two props collide the cheaper one is the one that moves.
	var order: Array = []
	for index in _entries.size():
		if _entries[index].kind == "prop":
			order.append(index)
	order.sort_custom(func(a, b): return int(_entries[a].weight) < int(_entries[b].weight))
	for index in order:
		var entry: Dictionary = _entries[index]
		if not entry.live:
			continue
		_ground(entry)
		if int(entry.weight) >= 9 or str(entry.group) == "emergency_stations":
			entry.settled = true
			continue   # placed and checked by their own system
		if _in_trouble(index, entry.poly, true):
			_relocate(index)
		entry.settled = true


var _building_boxes: Array = []
var _lenient := false   # a device that has nowhere clear to go may stand on the pavement edge, but never in a building


func _in_trouble(index: int, poly: PackedVector2Array, count_lighter_props: bool) -> bool:
	var mine: Dictionary = _entries[index]
	if not _lenient and _on_walkway(poly, float(mine.get("walk_margin", WALK_MARGIN))):
		return true
	var middle := WorldFootprints.bounds_of(poly).get_center()
	if str(_entries[index].kind) != "building" and not LandMask.is_land(middle, 0.3):
		return true   # nothing is moved into the lake
	# Axis-aligned bounds against the road band, as the project's spatial test measures a prop.
	var box := WorldFootprints.bounds_of(poly)
	# The project's own spatial test measures a prop by its bounding box against a building's: keep clear of those too.
	if str(mine.kind) != "building" and int(mine.weight) >= 3:
		for other_value in _building_boxes:
			var building_box: Rect2 = other_value
			if building_box.grow(0.05).intersects(box):
				return true
	if WorldFootprints.hits_road_band(_layout, PackedVector2Array([box.position, Vector2(box.end.x, box.position.y), box.end, Vector2(box.position.x, box.end.y)])):
		return true
	for other_index in _conflicts_with(index, poly):
		var other: Dictionary = _entries[other_index]
		# A lighter prop that has not been settled yet will move for us; one that has settled (or an equal or heavier one)
		# stands where it is.
		if other.kind == "prop" and not bool(other.get("settled", false)) and int(other.weight) < int(mine.weight):
			continue
		return true
	return false


func _relocate(index: int) -> void:
	var entry: Dictionary = _entries[index]
	var node: Node3D = entry.node
	_remove(index)
	for radius in SEARCH_RADII:
		for step in DIRECTIONS:
			var angle := TAU * float(step) / float(DIRECTIONS)
			var delta := Vector2(cos(angle), sin(angle)) * float(radius)
			var moved := WorldFootprints.shifted(entry.poly, delta)
			var saved: PackedVector2Array = entry.poly
			entry.poly = moved
			var trouble := _in_trouble(index, moved, false)
			entry.poly = saved
			if not trouble:
				node.global_position += Vector3(delta.x, 0.0, delta.y)
				entry.poly = moved
				_insert(index)
				report.moved += 1
				node.set_meta("sanitized_moved", float(radius))
				# A camera moved off its mast still looks at the junction it was set to watch.
				if node.has_meta("traffic_target"):
					var watched: Vector3 = node.get_meta("traffic_target")
					if node.global_position.distance_to(watched) > 0.5:
						node.look_at(watched, Vector3.UP)
				return
	if int(entry.weight) >= 3:
		_lenient = true
		for radius in [0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 5.5, 7.0, 9.0, 12.0]:
			for step in DIRECTIONS:
				var angle := TAU * float(step) / float(DIRECTIONS)
				var delta := Vector2(cos(angle), sin(angle)) * float(radius)
				var moved := WorldFootprints.shifted(entry.poly, delta)
				var saved: PackedVector2Array = entry.poly
				entry.poly = moved
				var trouble := _in_trouble(index, moved, false)
				entry.poly = saved
				if not trouble:
					_lenient = false
					node.global_position += Vector3(delta.x, 0.0, delta.y)
					entry.poly = moved
					_insert(index)
					report.moved += 1
					node.set_meta("sanitized_moved", float(radius))
					return
		_lenient = false
		# Poles, devices, signals and meters belong to networks (power lines, controllers): they stay where they were.
		_insert(index)
		return
	entry.live = false
	node.visible = false
	node.set_meta("sanitized_hidden", "no free ground")
	report.hidden += 1
	if OS.is_stdout_verbose() or OS.get_environment("CGZ_SANITIZER_VERBOSE") != "":
		print("WORLD_SANITIZER hid %s (%s)" % [node.name, entry.group])


func _ground(entry: Dictionary) -> void:
	var node: Node3D = entry.node
	if str(entry.group) in ["traffic_cameras", "smart_city_devices"] and float(entry.low) > GROUND + 0.45:
		return   # wall- or pole-mounted by design
	var gap: float = float(entry.low) - GROUND
	if gap > 0.4 or gap < -0.3:
		node.global_position.y -= gap
		entry.low = float(entry.low) - gap
		entry.high = float(entry.high) - gap
		report.grounded += 1


func _settle_trees() -> void:
	for index in _entries.size():
		var entry: Dictionary = _entries[index]
		if entry.kind != "tree" or not entry.live:
			continue
		var gone := WorldFootprints.hits_carriageway(_layout, entry.poly) or _near_junction((entry.node as Node3D).global_position)
		if not gone:
			for other_index in _conflicts_with(index, entry.poly):
				var other: Dictionary = _entries[other_index]
				if other.kind in ["building", "prop", "parking", "apron"] or (other.kind == "tree" and other_index < index):
					gone = true
					break
		if gone:
			entry.live = false
			(entry.node as Node3D).visible = false
			report.trees_hidden += 1


# -- where citizens walk ------------------------------------------------------------------------------------------------
func _fetch_walkways() -> void:
	_segments.clear()
	_segment_grid.clear()
	for node in get_tree().get_nodes_in_group("world_listeners"):
		var raw: Variant = node.get("_walk_segments")
		if raw == null:
			continue
		for segment in raw:
			var a: Vector3 = segment[0]
			var b: Vector3 = segment[1]
			var index := _segments.size()
			_segments.append([Vector2(a.x, a.z), Vector2(b.x, b.z)])
			var rect := Rect2(Vector2(a.x, a.z), Vector2.ZERO).expand(Vector2(b.x, b.z))
			for cx in range(floori(rect.position.x / 20.0), floori(rect.end.x / 20.0) + 1):
				for cy in range(floori(rect.position.y / 20.0), floori(rect.end.y / 20.0) + 1):
					var key := Vector2i(cx, cy)
					if not _segment_grid.has(key):
						_segment_grid[key] = []
					(_segment_grid[key] as Array).append(index)


func _on_walkway(poly: PackedVector2Array, margin: float = WALK_MARGIN) -> bool:
	## Whether a walking segment passes through (or within ``margin`` of) a footprint.
	var rect := WorldFootprints.bounds_of(poly).grow(margin)
	var seen := {}
	for cell in _cells(poly):
		for index in _segment_grid.get(cell, []):
			if seen.has(index):
				continue
			seen[index] = true
			var segment: Array = _segments[int(index)]
			var a: Vector2 = segment[0]
			var b: Vector2 = segment[1]
			var steps := maxi(1, ceili(a.distance_to(b) / 0.4))
			for step in steps + 1:
				var p := a.lerp(b, float(step) / float(steps))
				if rect.has_point(p) and (Geometry2D.is_point_in_polygon(p, poly) or _near_polygon(p, poly, margin)):
					return true
	return false


func _near_polygon(p: Vector2, poly: PackedVector2Array, within: float) -> bool:
	for i in poly.size():
		if p.distance_to(Geometry2D.get_closest_point_to_segment(p, poly[i], poly[(i + 1) % poly.size()])) < within:
			return true
	return false


func _settle_walkways() -> void:
	## A building that a walking segment cuts through gives way (facilities never do: their walkway is the one that is wrong).
	for index in _entries.size():
		var entry: Dictionary = _entries[index]
		if entry.kind != "building" or not entry.live or (entry.node as Node3D).has_meta("facility"):
			continue
		var rect := WorldFootprints.bounds_of(entry.poly)
		var hit := false
		var seen := {}
		for cell in _cells(entry.poly):
			for segment_index in _segment_grid.get(cell, []):
				if seen.has(segment_index):
					continue
				seen[segment_index] = true
				var segment: Array = _segments[int(segment_index)]
				var a: Vector2 = segment[0]
				var b: Vector2 = segment[1]
				for step in maxi(1, ceili(a.distance_to(b))) + 1:
					var p := a.lerp(b, float(step) / float(maxi(1, ceili(a.distance_to(b)))))
					if rect.has_point(p) and Geometry2D.is_point_in_polygon(p, entry.poly):
						hit = true
						break
				if hit:
					break
			if hit:
				break
		if hit:
			_hide_building(index)


func _near_junction(position: Vector3) -> bool:
	## A tree beside a junction box stands where turning vehicles sweep: it goes.
	var centre := Vector2(position.x, position.z)
	if _layout._in_junction(centre):
		return true
	for step in 8:
		var angle := TAU * float(step) / 8.0
		if _layout._in_junction(centre + Vector2(cos(angle), sin(angle)) * 2.5):
			return true
	return false
