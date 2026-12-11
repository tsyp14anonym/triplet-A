extends Node

## Puts the hand-authored street devices of the scene (sensors, valves, power switches, street props) onto the real
## streets. The scene files keep each device's identity (its name, type and meta); only the position and turn are
## taken from the street network, spread over the city the way the original layout spread them: one environment
## monitor in every sector, traffic detectors on busy streets, props in the block (district) they belong to.

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")
const Sectors := preload("res://scripts/city_sectors.gd")
const SPOT_SPACING := 20.0
const MIN_SEPARATION := 26.0
const DEVICE_Y := 0.15

var _spots: Array = []
var _used: Array = []


func _ready() -> void:
	name = "MapAdapter"
	_collect_spots()
	var city := get_parent()
	_relocate_traffic_sensors(city)
	_relocate_environment_sensors(city)
	_spread(city.get_node_or_null("Sensors/InfrastructureSensors"), 2)
	_spread(city.get_node_or_null("Actuators/WaterValves"), 5)
	_spread(city.get_node_or_null("Actuators/PowerSwitches"), 3)
	_relocate_props(city)


func _collect_spots() -> void:
	var map := NetMap.get_map()
	var layout := CityLayout.get_layout()
	var ids := map.streets.keys()
	ids.sort()
	for edge_id in ids:
		var street: Dictionary = map.streets[edge_id]
		if str(street.rev) != "" and str(street.rev) < str(edge_id):
			continue
		var length := float(street.len)
		if length < 40.0:
			continue
		var edge := RoadGeometry.parse_edge(str(edge_id))
		var side_flip := hash(str(edge_id)) % 2
		var position_along := 14.0
		var index := 0
		while position_along < length - 14.0:
			var side := 1.0 if (index + side_flip) % 2 == 0 else -1.0
			var centre := RoadGeometry.centreline_point(edge, position_along)
			var normal := RoadGeometry.right_at(edge, position_along) * side
			var spot := centre + normal * (float(edge.kerb) + 2.15)
			var flat := Vector2(spot.x, spot.z)
			if map.contains(spot, 12.0) and layout.lot_at(flat, 1.0) < 0 and not layout.reserved_near(flat, 12.0) and WorldPlan.is_land(get_tree(), flat):
				var direction := RoadGeometry.direction_at(edge, position_along)
				_spots.append({"pos": Vector3(spot.x, DEVICE_Y, spot.z), "yaw": atan2(direction.x, direction.z), "kind": str(street.kind)})
			position_along += SPOT_SPACING
			index += 1


func _free_spot(target: Vector3, within: Rect2 = Rect2(), prefer_busy := false, in_sector := "") -> Dictionary:
	var best := {}
	var best_distance := INF
	for spot in _spots:
		var p: Vector3 = spot.pos
		if within.has_area() and not within.has_point(Vector2(p.x, p.z)):
			continue
		if in_sector != "" and not Sectors.contains(in_sector, p.x, p.z):
			continue
		var taken := false
		for used in _used:
			if (used as Vector3).distance_to(p) < MIN_SEPARATION:
				taken = true
				break
		if taken:
			continue
		var distance := p.distance_to(target)
		if prefer_busy and not str(spot.kind) in ["primary", "secondary", "tertiary"]:
			distance += 80.0
		if distance < best_distance:
			best_distance = distance
			best = spot
	return best


func _place(device: Node3D, spot: Dictionary) -> void:
	var p: Vector3 = spot.pos
	WorldPlan.used.append(p)
	device.position = Vector3(p.x, device.position.y, p.z)
	device.rotation.y = float(spot.yaw)
	_used.append(p)


func _children(container: Node) -> Array:
	var result: Array = []
	if container == null:
		return result
	for child in container.get_children():
		if child is Node3D:
			result.append(child)
	return result


func _farthest_target(chosen: Array) -> Vector3:
	## The point of the city farthest from every position chosen so far (among street spots).
	var best := Vector3.ZERO
	var best_score := -1.0
	for spot in _spots:
		var p: Vector3 = spot.pos
		var nearest := INF
		for other in chosen:
			nearest = minf(nearest, (other as Vector3).distance_to(p))
		if chosen.is_empty():
			nearest = -p.length()
		if nearest > best_score:
			best_score = nearest
			best = p
	return best


func _spread(container: Node, count_hint: int) -> void:
	for device in _children(container):
		var target := _farthest_target(_used)
		var spot := _free_spot(target)
		if not spot.is_empty():
			_place(device as Node3D, spot)


func _relocate_traffic_sensors(city: Node) -> void:
	for device in _children(city.get_node_or_null("Sensors/TrafficSensors")):
		var target := _farthest_target(_used)
		var spot := _free_spot(target, Rect2(), true)
		if not spot.is_empty():
			_place(device as Node3D, spot)


func _relocate_environment_sensors(city: Node) -> void:
	## One monitor in every sector (the first eleven), the rest where the city is farthest from any monitor.
	var devices := _children(city.get_node_or_null("Sensors/EnvironmentalSensors"))
	for index in devices.size():
		var device := devices[index] as Node3D
		var spot := {}
		if index < Sectors.IDS.size():
			var sector := str(Sectors.IDS[index])
			spot = _free_spot(Sectors.centre(sector), Sectors.rect(sector), false, sector)
			if spot.is_empty():
				spot = _free_spot(Sectors.centre(sector))
		else:
			spot = _free_spot(_farthest_target(_used))
		if not spot.is_empty():
			_place(device, spot)


func _relocate_props(city: Node) -> void:
	var props := _children(city.get_node_or_null("UrbanProps"))
	var layout := CityLayout.get_layout()
	var map := layout.map
	var cell := Vector2(map.size.x / 8.0, map.size.y / 8.0)
	var by_cell: Dictionary = {}
	for spot in _spots:
		var p: Vector3 = spot.pos
		var key := Vector2i(clampi(floori((p.x + map.half.x) / cell.x), 0, 7), clampi(floori((p.z + map.half.y) / cell.y), 0, 7))
		if not by_cell.has(key):
			by_cell[key] = []
		(by_cell[key] as Array).append(spot)
	var taken: Dictionary = {}
	for prop in props:
		var district := str(prop.get_meta("district", "District_r1_c1")).trim_prefix("District_r").split("_c")
		var cell_key := Vector2i(clampi(int(district[1]) - 1, 0, 7), clampi(int(district[0]) - 1, 0, 7))
		var options: Array = by_cell.get(cell_key, [])
		if options.is_empty():
			# A block of the footprint without streets (open ground): use the nearest block that has some.
			var best_key := cell_key
			var best_distance := INF
			for key in by_cell:
				var distance := Vector2(key - cell_key).length()
				if distance < best_distance:
					best_distance = distance
					best_key = key
			options = by_cell.get(best_key, [])
		if options.is_empty():
			continue
		var start := int(hash(str(prop.name))) % options.size()
		for attempt in options.size():
			var spot: Dictionary = options[(start + attempt) % options.size()]
			var key := "%d:%d" % [roundi((spot.pos as Vector3).x), roundi((spot.pos as Vector3).z)]
			if taken.has(key):
				continue
			taken[key] = true
			var p: Vector3 = spot.pos
			prop.position = Vector3(p.x, prop.position.y, p.z)
			prop.rotation.y = float(spot.yaw) + (PI if int(hash(str(prop.name))) % 2 == 0 else 0.0)
			break
