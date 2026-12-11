class_name WorldPlan
extends RefCounted

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")
const CitySectors := preload("res://scripts/city_sectors.gd")

## Where things can go in the city, worked out from the map and the terrain: dry ground, and open parcels (land with no
## street, pavement, building, lot or water near it). The power grid, the water works, the sensors and the stations choose
## their sites from here instead of from fixed coordinates.

static var _parcels: Dictionary = {}


static func terrain_node(tree: SceneTree) -> Node:
	return tree.get_first_node_in_group("terrain_world")


static func is_land(tree: SceneTree, p: Vector2, margin: float = 0.6) -> bool:
	return LandMask.is_land(p, margin)


static func line_on_land(tree: SceneTree, a: Vector2, b: Vector2, step: float = 12.0) -> bool:
	## Whether a straight line stays on dry ground from end to end.
	var length := a.distance_to(b)
	var count := maxi(1, ceili(length / step))
	for i in count + 1:
		if not is_land(tree, a.lerp(b, float(i) / float(count))):
			return false
	return true


static func parcels(tree: SceneTree, size: float, step: float = 18.0) -> Array:
	## Open parcels of at least ``size`` metres square (their centres), by scanning the ground in and around the city.
	var key := "%d:%d" % [int(size), int(step)]
	if _parcels.has(key):
		return _parcels[key]
	var layout := CityLayout.get_layout()
	var rect := NetMap.get_map().city_rect.grow(520.0)
	var found: Array = []
	var x := rect.position.x
	while x < rect.end.x:
		var z := rect.position.y
		while z < rect.end.y:
			var centre := Vector2(x, z)
			if _open(tree, layout, centre, size):
				found.append(centre)
			z += step
		x += step
	_parcels[key] = found
	return found


static func _open(tree: SceneTree, layout: CityLayout, centre: Vector2, size: float) -> bool:
	var half := size * 0.5
	for dx in [-1.0, 0.0, 1.0]:
		for dz in [-1.0, 0.0, 1.0]:
			var p: Vector2 = centre + Vector2(dx * half, dz * half)
			if not is_land(tree, p, 0.8):
				return false
			if layout.traffic_clearance(p) < 9.0 or layout.lot_at(p, 4.0) >= 0 or layout.in_island(p):
				return false
	return not layout.reserved_near(centre, half)


static func reset() -> void:
	_parcels.clear()
	used.clear()
	_kerb_spots.clear()


# -- street-side sites for devices ----------------------------------------------------------------------------------------
## Every device placed so far (sensors, valves, switches, meters): new ones are spread away from these.
static var used: Array = []
static var _kerb_spots: Array = []


static func kerb_spots() -> Array:
	## Sites every 20 m along every street, beside the pavement (just past the road band), alternating sides: Vector3.
	if not _kerb_spots.is_empty():
		return _kerb_spots
	var map := NetMap.get_map()
	var ids := map.streets.keys()
	ids.sort()
	for edge_id in ids:
		var street: Dictionary = map.streets[edge_id]
		var rev := str(street.rev)
		if rev != "" and rev < str(edge_id):
			continue
		var length := float(street.len)
		if length < 40.0:
			continue
		var edge := RoadGeometry.parse_edge(str(edge_id))
		var side := 1.0 if hash(str(edge_id)) % 2 == 0 else -1.0
		var index := 0
		var s := 14.0
		while s < length - 14.0:
			var at: Vector3 = RoadGeometry.centreline_point(edge, s) + RoadGeometry.right_at(edge, s) * side * (float(edge.kerb) + 2.15)
			_kerb_spots.append(Vector3(at.x, 0.17, at.z))
			side = -side
			s += 20.0
			index += 1
	return _kerb_spots


static func take(tree: SceneTree, count: int, min_gap: float = 70.0, inside: Rect2 = Rect2()) -> Array[Vector3]:
	## ``count`` sites spread as far from each other and from everything placed so far as the streets allow (farthest-point
	## sampling over the kerb sites that are dry ground and free of lots), each recorded as used.
	var layout := CityLayout.get_layout()
	var chosen: Array[Vector3] = []
	var candidates: Array = []
	for spot in kerb_spots():
		var p := Vector2((spot as Vector3).x, (spot as Vector3).z)
		if inside.has_area() and not inside.has_point(p):
			continue
		if is_land(tree, p) and layout.lot_at(p, 0.5) < 0:
			candidates.append(spot)
	if candidates.is_empty():
		return chosen
	for unused in count:
		var best := Vector3.INF
		var best_score := -1.0
		for spot in candidates:
			var nearest := 1e9
			for other in used:
				nearest = minf(nearest, (other as Vector3).distance_to(spot))
			if nearest < min_gap * 0.4:
				continue
			# Farthest from everything so far; with nothing placed, closest to the middle of the streets.
			var score := nearest if not used.is_empty() else 1e6 - (spot as Vector3).length()
			if score > best_score:
				best_score = score
				best = spot
		if not best.is_finite():
			break
		chosen.append(best)
		used.append(best)
	return chosen


static func nearest_to(tree: SceneTree, target: Vector3, inside: Rect2 = Rect2(), in_sector: String = "") -> Vector3:
	## The free street-side site nearest a point (inside a rectangle when given), recorded as used.
	var layout := CityLayout.get_layout()
	var best := Vector3.INF
	var best_distance := INF
	for spot in kerb_spots():
		var p := Vector2((spot as Vector3).x, (spot as Vector3).z)
		if inside.has_area() and not inside.has_point(p):
			continue
		if in_sector != "" and not CitySectors.contains(in_sector, p.x, p.y):
			continue
		if not is_land(tree, p) or layout.lot_at(p, 0.5) >= 0:
			continue
		var distance: float = (spot as Vector3).distance_to(target)
		if distance < best_distance:
			var crowded := false
			for other in used:
				if (other as Vector3).distance_to(spot) < 18.0:
					crowded = true
					break
			if not crowded:
				best_distance = distance
				best = spot
	if best.is_finite():
		used.append(best)
	return best
