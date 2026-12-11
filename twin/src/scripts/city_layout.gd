class_name CityLayout
extends RefCounted

## Where the city's buildings, trees, footways and green areas stand, worked out once from the street network and the
## OpenStreetMap features (sumo/city_geo.json). The layout is deterministic: the same files always give the same city.
##
## A "lot" is an oriented rectangle on the ground: ``pos`` (world x, z), ``yaw`` (rotation about Y; the lot's local +z
## side is its front, facing the street), ``width`` (along local x), ``depth`` (along local z), a ``height`` to aim for
## and a ``zone``: "centre", "mid", "outer" or "medina".

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")

const GEO_PATH := "res://sumo/city_geo.json"
const SEED := 90210
## Pavement beside a street's kerb, and the gap kept between that pavement and a building front.
const SIDEWALK := 4.5
const SETBACK := 0.3
const CELL := 24.0
const PULL_OUT_LENGTH := 14.0
const BAY_GAP := 6.0
const ARRIVAL_CLEARANCE := 1.5
const APRON_HALF_DEPTH := 1.9
## Bay centres stand 13.6 m from the street centre line (7.85 m past the kerb): beyond the citizens walking line.
const APRON_FROM_KERB := 7.85
const STATION_LOT_DEPTH := 22.0
## Closest a building front may stand to a street's centre line.
const MIN_FRONT := 10.8
const MAX_LOTS := 800
## Plots of the old town (the footways and the infill together).
const MEDINA_MAX := 1200
## Lots reserved for the old town, filled before the rest so the budget cannot run out first.
const MEDINA_LOTS := 380
const MAP_MARGIN := 14.0
const FOOTWAY_WIDTH := {"pedestrian": 3.4, "living_street": 3.0, "footway": 1.9, "steps": 2.0, "path": 1.6, "track": 2.4}

static var _instance: CityLayout

var map: NetMap
var geo: Dictionary = {}
var lots: Array = []
var trees: Array = []
var walks: Array = []
var green: Array = []
var water: Array = []
var medina := PackedVector2Array()
var landmarks: Dictionary = {}
var islands: Array = []  # PackedVector2Array centre-line rings of the roundabouts: nothing is built on the green inside
## Emergency stations: {id, label, units, edge, positions (lane positions of the bays), apron (Rect2 of the ground), apron_centre, facility_lot}.
var stations: Array = []
## Water reservoir parcels: site name -> world position (Vector3).
var reservoirs: Dictionary = {}
## The two factories (factory_emissions.gd builds them): name -> {"centre": Vector3, "yaw": float, "size": Vector2 (width, depth)}.
var factories: Dictionary = {}
var square := Vector2.ZERO

var _seg_a := PackedVector2Array()
var _seg_b := PackedVector2Array()
var _seg_clear := PackedFloat32Array()
var _seg_kerb := PackedFloat32Array()
var _seg_grid: Dictionary = {}
var _junction_grid: Dictionary = {}
var _lot_grid: Dictionary = {}
var _tree_grid: Dictionary = {}
var _rng := RandomNumberGenerator.new()


static func get_layout() -> CityLayout:
	if _instance == null:
		_instance = CityLayout.new()
		_instance._build()
	return _instance


static func reset() -> void:
	_instance = null


func _build() -> void:
	var started := Time.get_ticks_msec()
	map = NetMap.get_map()
	_rng.seed = SEED
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(GEO_PATH))
	if parsed is Dictionary:
		geo = parsed
	_load_geo()
	_index_roads()
	_find_islands()
	var indexed := Time.get_ticks_msec()
	_reserve_stations()
	_reserve_reservoirs()
	_reserve_factories()
	_place_medina_buildings()
	_place_osm_buildings()
	var osm_done := Time.get_ticks_msec()
	_place_frontage_buildings()
	var fronts_done := Time.get_ticks_msec()
	_place_trees()
	_plant_islands()
	print("LAYOUT %d lots (%d from OSM), %d trees: index %d ms, osm %d ms, frontage %d ms, trees %d ms" % [lots.size(), lots.filter(func(l): return l.osm).size(), trees.size(), indexed - started, osm_done - indexed, fronts_done - osm_done, Time.get_ticks_msec() - fronts_done])


# -- data -------------------------------------------------------------------------------------------------------------
func _to_world(points: Array) -> PackedVector2Array:
	var result := PackedVector2Array()
	for p in points:
		result.append(Vector2(float(p[0]), float(p[1])) - map.half)
	return result


func _load_geo() -> void:
	for entry in geo.get("green", []):
		green.append(_to_world(entry.pts))
	for entry in geo.get("water", []):
		water.append(_to_world(entry.pts))
	for entry in geo.get("walks", []):
		var kind := str(entry.kind)
		var area := bool(entry.get("area", false))
		var points := _to_world(entry.pts)
		if area:
			if not _by_the_water(_centroid(points)):
				walks.append({"pts": points, "kind": kind, "width": float(FOOTWAY_WIDTH.get(kind, 2.0)), "area": true})
			continue
		for piece in _dry_pieces(points):
			walks.append({"pts": piece, "kind": kind, "width": float(FOOTWAY_WIDTH.get(kind, 2.0)), "area": false})
	for zone in geo.get("zones", []):
		if str(zone.kind) == "medina":
			medina = _to_world(zone.pts)
	for name in geo.get("landmarks", {}):
		var p: Array = geo.landmarks[name]
		landmarks[name] = Vector2(float(p[0]), float(p[1])) - map.half
	square = landmarks.get("square", Vector2.ZERO)


# -- obstacle index ---------------------------------------------------------------------------------------------------
func _cell_of(p: Vector2) -> Vector2i:
	return Vector2i(floori(p.x / CELL), floori(p.y / CELL))


func _add_segment(a: Vector2, b: Vector2, clearance: float, kerb: float = 0.0) -> void:
	var index := _seg_a.size()
	_seg_a.append(a)
	_seg_b.append(b)
	_seg_clear.append(clearance)
	_seg_kerb.append(kerb)
	var low := _cell_of(Vector2(minf(a.x, b.x), minf(a.y, b.y)) - Vector2.ONE * clearance)
	var high := _cell_of(Vector2(maxf(a.x, b.x), maxf(a.y, b.y)) + Vector2.ONE * clearance)
	for cx in range(low.x, high.x + 1):
		for cy in range(low.y, high.y + 1):
			var key := Vector2i(cx, cy)
			if not _seg_grid.has(key):
				_seg_grid[key] = []
			(_seg_grid[key] as Array).append(index)


func _index_junctions() -> void:
	for node_id in map.nodes:
		var shape: PackedVector2Array = map.nodes[node_id].shape
		if shape.size() < 3:
			continue
		var low := shape[0]
		var high := shape[0]
		for p in shape:
			low = Vector2(minf(low.x, p.x), minf(low.y, p.y))
			high = Vector2(maxf(high.x, p.x), maxf(high.y, p.y))
		var cell_low := _cell_of(low)
		var cell_high := _cell_of(high)
		for cx in range(cell_low.x, cell_high.x + 1):
			for cy in range(cell_low.y, cell_high.y + 1):
				var key := Vector2i(cx, cy)
				if not _junction_grid.has(key):
					_junction_grid[key] = []
				(_junction_grid[key] as Array).append(node_id)


func _in_junction(p: Vector2) -> bool:
	for node_id in _junction_grid.get(_cell_of(p), []):
		var shape: PackedVector2Array = map.nodes[node_id].shape
		if Geometry2D.is_point_in_polygon(p, shape):
			return true
	return false


func _index_roads() -> void:
	_index_junctions()
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		var rev: String = street.rev
		if rev != "" and rev < edge_id:
			continue  # one carriageway of a two-way street stands for the road
		var edge := RoadGeometry.parse_edge(edge_id)
		# Never closer than the citizens' walking line (9.5 m) plus the room their props and the stations need.
		var clear := maxf(float(edge.kerb) + SIDEWALK + SETBACK, MIN_FRONT)
		var points: PackedVector2Array = street.pts
		var offset := float(edge.lane_offset)
		for i in points.size() - 1:
			var a := _centre_of(points, i, offset)
			var b := _centre_of(points, i + 1, offset)
			if a.distance_to(b) > 0.01:
				_add_segment(a, b, clear, float(edge.kerb))
	for walk in walks:
		var points: PackedVector2Array = walk.pts
		for i in points.size() - 1:
			if points[i].distance_to(points[i + 1]) > 0.01:
				_add_segment(points[i], points[i + 1], float(walk.width) * 0.5 + 0.6)


## A footway is not laid within this many metres of the lake: OpenStreetMap's shore path follows the real coast, not the terrain's
## lake edge, and would run as a loose strip along (and over) the water.
const SHORE_KEEP_OFF := 7.0
const SHORE_STEP := 2.0


func _by_the_water(p: Vector2) -> bool:
	if not LandMask.is_land(p, 0.05):
		return true
	for k in 8:
		var a := TAU * k / 8.0
		if not LandMask.is_land(p + Vector2(cos(a), sin(a)) * SHORE_KEEP_OFF, 0.05):
			return true
	return false


func _centroid(points: PackedVector2Array) -> Vector2:
	var sum := Vector2.ZERO
	for p in points:
		sum += p
	return sum / maxf(1.0, float(points.size()))


func _dry_pieces(points: PackedVector2Array) -> Array:
	## The parts of a footway that stay off the lake shore (cut where it comes within SHORE_KEEP_OFF of the water).
	var pieces: Array = []
	var current := PackedVector2Array()
	var last_dry := Vector2.INF
	for i in points.size():
		var steps := 1 if i == 0 else maxi(1, ceili(points[i - 1].distance_to(points[i]) / SHORE_STEP))
		for j in range(1 if i > 0 else 0, steps + 1):
			var p := points[i] if i == 0 else points[i - 1].lerp(points[i], float(j) / float(steps))
			if _by_the_water(p):
				if not current.is_empty() and last_dry != current[current.size() - 1]:
					current.append(last_dry)
				if current.size() >= 2:
					pieces.append(current)
				current = PackedVector2Array()
				last_dry = Vector2.INF
				continue
			last_dry = p
			if j == steps or current.is_empty():
				current.append(p)
	if current.size() >= 2:
		pieces.append(current)
	return pieces.filter(func(piece: PackedVector2Array) -> bool: return _length(piece) > 4.0)


func _length(points: PackedVector2Array) -> float:
	var total := 0.0
	for i in points.size() - 1:
		total += points[i].distance_to(points[i + 1])
	return total


func _centre_of(points: PackedVector2Array, index: int, lane_offset: float) -> Vector2:
	## Road centre line point at a polyline vertex (the lane polyline moved ``lane_offset`` away from the kerb side).
	var before := points[maxi(index - 1, 0)]
	var after := points[mini(index + 1, points.size() - 1)]
	var heading := (after - before).normalized()
	return points[index] - Vector2(-heading.y, heading.x) * lane_offset


func distance_to_road(p: Vector2) -> float:
	## Smallest "clearance deficit": how far inside any road's keep-clear zone the point is (negative when clear).
	var worst := -INF
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			var list: Array = _seg_grid.get(Vector2i(cx, cy), [])
			for index in list:
				var closest := Geometry2D.get_closest_point_to_segment(p, _seg_a[index], _seg_b[index])
				worst = maxf(worst, _seg_clear[index] - p.distance_to(closest))
	return worst


func in_carriageway(p: Vector2) -> bool:
	## Whether a ground point lies on a street's asphalt or inside a junction box.
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			var list: Array = _seg_grid.get(Vector2i(cx, cy), [])
			for index in list:
				if _seg_kerb[index] <= 0.0:
					continue
				var closest := Geometry2D.get_closest_point_to_segment(p, _seg_a[index], _seg_b[index])
				if p.distance_to(closest) < _seg_kerb[index]:
					return true
	return _in_junction(p)


func on_street_asphalt(p: Vector2) -> bool:
	## Whether a ground point lies on the asphalt of a street itself (not the box of a junction).
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			for index in _seg_grid.get(Vector2i(cx, cy), []):
				if _seg_kerb[index] <= 0.0:
					continue
				var closest := Geometry2D.get_closest_point_to_segment(p, _seg_a[index], _seg_b[index])
				if p.distance_to(closest) < _seg_kerb[index]:
					return true
	return false


## Beyond a street's kerb the road band of the original city reached this far (a 15 m band for an 11.5 m carriageway).
const ROAD_BAND_EXTRA := 1.75


func traffic_clearance(p: Vector2) -> float:
	## Distance from a ground point to the nearest road band (negative inside it): a street's asphalt plus a margin,
	## or a junction box.
	var best := INF
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			var list: Array = _seg_grid.get(Vector2i(cx, cy), [])
			for index in list:
				if _seg_kerb[index] <= 0.0:
					continue
				var closest := Geometry2D.get_closest_point_to_segment(p, _seg_a[index], _seg_b[index])
				best = minf(best, p.distance_to(closest) - (_seg_kerb[index] + ROAD_BAND_EXTRA))
	if _in_junction(p):
		best = minf(best, -ROAD_BAND_EXTRA)
	return best


func box_overlaps_road(low: Vector2, high: Vector2, margin: float) -> bool:
	## Whether an axis-aligned ground rectangle touches a road band (closer than ``margin``).
	var step := 2.0
	var nx := maxi(1, ceili((high.x - low.x) / step))
	var nz := maxi(1, ceili((high.y - low.y) / step))
	for ix in nx + 1:
		for iz in nz + 1:
			var p := Vector2(lerpf(low.x, high.x, float(ix) / float(nx)), lerpf(low.y, high.y, float(iz) / float(nz)))
			if traffic_clearance(p) < margin:
				return true
	return false


func point_clear_of_roads(p: Vector2, shrink: float = 0.0) -> bool:
	return distance_to_road(p) <= -shrink


func nearest_road_point(p: Vector2) -> Vector2:
	var best := Vector2.INF
	var best_distance := INF
	var base := _cell_of(p)
	for radius in [1, 2, 3]:
		for cx in range(base.x - radius, base.x + radius + 1):
			for cy in range(base.y - radius, base.y + radius + 1):
				var list: Array = _seg_grid.get(Vector2i(cx, cy), [])
				for index in list:
					var closest := Geometry2D.get_closest_point_to_segment(p, _seg_a[index], _seg_b[index])
					var distance := p.distance_to(closest)
					if distance < best_distance:
						best_distance = distance
						best = closest
		if best_distance < INF:
			break
	return best


# -- oriented rectangles ----------------------------------------------------------------------------------------------
static func _corners(centre: Vector2, yaw: float, width: float, depth: float) -> PackedVector2Array:
	var across := Vector2(cos(yaw), -sin(yaw))  # local +x in the ground plane (world x, z)
	var front := Vector2(sin(yaw), cos(yaw))     # local +z
	var hx := across * (width * 0.5)
	var hz := front * (depth * 0.5)
	return PackedVector2Array([centre - hx - hz, centre + hx - hz, centre + hx + hz, centre - hx + hz])


func _sample_points(centre: Vector2, yaw: float, width: float, depth: float) -> PackedVector2Array:
	var across := Vector2(cos(yaw), -sin(yaw))
	var front := Vector2(sin(yaw), cos(yaw))
	var samples := PackedVector2Array()
	var nx := maxi(2, ceili(width / 5.0))
	var nz := maxi(2, ceili(depth / 5.0))
	for ix in nx + 1:
		for iz in nz + 1:
			var u := (float(ix) / float(nx) - 0.5) * width
			var v := (float(iz) / float(nz) - 0.5) * depth
			samples.append(centre + across * u + front * v)
	return samples


func _footprint_clear(centre: Vector2, yaw: float, width: float, depth: float, shrink: float) -> bool:
	for p in _sample_points(centre, yaw, width, depth):
		if distance_to_road(p) > -shrink or in_island(p):
			return false
	return true


func in_island(p: Vector2) -> bool:
	for ring in islands:
		if Geometry2D.is_point_in_polygon(p, ring):
			return true
	return false


func _find_islands() -> void:
	## Roundabouts: short, round, closed loops of one-way streets. Found as directed cycles of at most 260 m.
	var seen: Dictionary = {}
	for first_id in map.streets:
		var first: Dictionary = map.streets[first_id]
		var stack: Array = [[first_id]]
		while not stack.is_empty():
			var path: Array = stack.pop_back()
			var last: Dictionary = map.streets[path[path.size() - 1]]
			var length := 0.0
			for edge_id in path:
				length += float(map.streets[edge_id].len)
			if length > 260.0:
				continue
			if str(last.to) == str(first.from) and path.size() >= 3:
				var key := ",".join(PackedStringArray(_sorted_ids(path)))
				if seen.has(key):
					continue
				seen[key] = true
				var ring := PackedVector2Array()
				for edge_id in path:
					for point in (map.streets[edge_id].pts as PackedVector2Array):
						ring.append(point)
				var area := absf(_polygon_area(ring))
				var perimeter := 0.0
				for i in ring.size():
					perimeter += ring[i].distance_to(ring[(i + 1) % ring.size()])
				if area > 150.0 and 12.566 * area / (perimeter * perimeter) > 0.55:
					islands.append(ring)
				continue
			if path.size() >= 12:
				continue
			for next_id in map.outgoing(str(last.to)):
				if next_id in path or str(map.streets[next_id].rev) == str(path[path.size() - 1]):
					continue
				var next_path := path.duplicate()
				next_path.append(next_id)
				stack.append(next_path)


func _sorted_ids(path: Array) -> Array:
	var ids := path.duplicate()
	ids.sort()
	return ids


func _polygon_area(ring: PackedVector2Array) -> float:
	var total := 0.0
	for i in ring.size():
		total += ring[i].cross(ring[(i + 1) % ring.size()])
	return total * 0.5


func _plant_islands() -> void:
	for ring in islands:
		var centre := Vector2.ZERO
		for point in ring:
			centre += point
		centre /= float(ring.size())
		var radius := 1e9
		for point in ring:
			radius = minf(radius, point.distance_to(centre))
		radius -= 7.5
		if radius < 6.0:
			continue
		var count := clampi(int(radius / 3.5), 3, 9)
		for i in count:
			var angle := TAU * float(i) / float(count) + _rng.randf() * 0.3
			var at := centre + Vector2(cos(angle), sin(angle)) * radius * 0.55 * (1.0 if count > 3 else 0.0)
			if _tree_ok(at, 4.0):
				_add_tree(at, 0.9 + _rng.randf() * 0.4)


func _in_map(p: Vector2, margin: float) -> bool:
	return absf(p.x) <= map.half.x - margin and absf(p.y) <= map.half.y - margin


func _overlaps_lot(centre: Vector2, yaw: float, width: float, depth: float, gap: float) -> bool:
	var mine := _corners(centre, yaw, width + gap, depth + gap)
	var radius := 0.5 * sqrt(width * width + depth * depth) + gap
	var base := _cell_of(centre)
	var reach := ceili((radius + 30.0) / CELL)
	var seen := {}
	for cx in range(base.x - reach, base.x + reach + 1):
		for cy in range(base.y - reach, base.y + reach + 1):
			var list: Array = _lot_grid.get(Vector2i(cx, cy), [])
			for lot_index in list:
				if seen.has(lot_index):
					continue
				seen[lot_index] = true
				var other: Dictionary = lots[lot_index]
				var other_pos: Vector2 = other.pos
				var other_radius := 0.5 * sqrt(float(other.width) * float(other.width) + float(other.depth) * float(other.depth))
				if centre.distance_to(other_pos) > radius + other_radius:
					continue
				if not Geometry2D.intersect_polygons(mine, _corners(other_pos, float(other.yaw), float(other.width), float(other.depth))).is_empty():
					return true
	return false


func _register_lot(lot: Dictionary) -> void:
	var index := lots.size()
	lots.append(lot)
	var pos: Vector2 = lot.pos
	var radius := 0.5 * sqrt(float(lot.width) * float(lot.width) + float(lot.depth) * float(lot.depth))
	var low := _cell_of(pos - Vector2.ONE * radius)
	var high := _cell_of(pos + Vector2.ONE * radius)
	for cx in range(low.x, high.x + 1):
		for cy in range(low.y, high.y + 1):
			var key := Vector2i(cx, cy)
			if not _lot_grid.has(key):
				_lot_grid[key] = []
			(_lot_grid[key] as Array).append(index)


# -- emergency stations -----------------------------------------------------------------------------------------------
func _unit_length(visual_class: String, classes: Dictionary) -> float:
	return float((classes.get(visual_class, {}) as Dictionary).get("length", 5.0))


func _reserve_stations() -> void:
	var classes: Dictionary = (JSON.parse_string(FileAccess.get_file_as_string("res://sumo/vehicle_classes.json")) as Dictionary).get("classes", {})
	var ids: Array = map.streets.keys()
	ids.sort()
	for station in EmergencySites.STATIONS:
		var target := Vector2.ZERO
		if station.has("landmark"):
			target = landmarks.get(str(station.landmark), Vector2.ZERO)
		else:
			var fraction: Vector2 = station.near
			target = Vector2(-map.half.x + fraction.x * map.size.x, -map.half.y + fraction.y * map.size.y)
		var lengths: Array[float] = []
		for unit in station.units:
			if str((unit as Array)[2]) != "patrol":
				lengths.append(_unit_length(str((unit as Array)[1]), classes))
		var span := 0.0
		for length in lengths:
			span += length + BAY_GAP
		span -= BAY_GAP
		var has_building: bool = station.has("facility")
		var best := {}
		var best_score := INF
		var why := {"edges": 0, "far": 0, "clear": 0, "overlap": 0, "facility": 0, "ok": 0}
		for edge_id in ids:
			var street: Dictionary = map.streets[edge_id]
			if not street.straight or not street.standard:
				continue
			var needed := PULL_OUT_LENGTH * 2.0 + span + lengths[0] + ARRIVAL_CLEARANCE + 6.0
			if float(street.len) < needed:
				continue
			var edge := RoadGeometry.parse_edge(edge_id)
			var middle: Vector3 = RoadGeometry.centreline_point(edge, float(street.len) * 0.5)
			if map.border_distance(middle) < 110.0 or Vector2(middle.x, middle.z).distance_to(target) > 520.0:
				why.far += 1
				continue
			why.edges += 1
			var first_start := PULL_OUT_LENGTH + lengths[0] + ARRIVAL_CLEARANCE
			var last_start := float(street.len) - PULL_OUT_LENGTH - span + lengths[0] * 0.5 - 2.0
			var s_start := first_start
			while s_start <= last_start:
				var cursor := s_start - lengths[0] * 0.5
				var positions: Array = []
				for length in lengths:
					positions.append(cursor + length * 0.5)
					cursor += length + BAY_GAP
				var s_from: float = float(positions[0]) - lengths[0] * 0.5 - 1.0
				var s_to: float = float(positions[positions.size() - 1]) + lengths[lengths.size() - 1] * 0.5 + 1.0
				var s_mid := (s_from + s_to) * 0.5
				var offset := float(edge.kerb) + APRON_FROM_KERB
				var apron_centre := RoadGeometry.side_point(edge, s_mid, offset)
				var apron_2d := Vector2(apron_centre.x, apron_centre.z)
				var score := apron_2d.distance_to(target)
				if score < best_score:
					var yaw := atan2((edge.direction as Vector3).x, (edge.direction as Vector3).z)
					var apron_width := 2.0 * APRON_HALF_DEPTH + 1.0
					var length_along := s_to - s_from
					var clear_ok := _footprint_clear(apron_2d, yaw, apron_width - 1.0, length_along, -0.6)
					if not clear_ok:
						why.clear += 1
					elif _overlaps_lot(apron_2d, yaw, apron_width, length_along, 2.0):
						why.overlap += 1
					if clear_ok and not _overlaps_lot(apron_2d, yaw, apron_width, length_along, 2.0):
						var facility_lot := {}
						if has_building:
							var front := -(edge.right as Vector3)
							var width := clampf(length_along + 8.0, 24.0, 40.0)
							var lot_yaw := atan2(front.x, front.z)
							# A building turned to the street still has an axis-aligned bounding box that is wider than it:
							# stand the building back by the excess so that box stays off the apron.
							var half_x := 0.5 * (width * absf(cos(lot_yaw)) + STATION_LOT_DEPTH * absf(sin(lot_yaw)))
							var half_z := 0.5 * (width * absf(sin(lot_yaw)) + STATION_LOT_DEPTH * absf(cos(lot_yaw)))
							var extent_normal := absf((edge.right as Vector3).x) * half_x + absf((edge.right as Vector3).z) * half_z
							var excess := maxf(0.0, extent_normal - STATION_LOT_DEPTH * 0.5)
							var behind := RoadGeometry.side_point(edge, s_mid, offset + apron_width * 0.5 + 3.3 + excess + STATION_LOT_DEPTH * 0.5)
							var behind_2d := Vector2(behind.x, behind.z)
							if _footprint_clear(behind_2d, lot_yaw, width, STATION_LOT_DEPTH, 0.0) and not _overlaps_lot(behind_2d, lot_yaw, width, STATION_LOT_DEPTH, 1.5) and not _in_any(behind_2d, water):
								facility_lot = {"pos": behind_2d, "yaw": lot_yaw, "width": width, "depth": STATION_LOT_DEPTH, "zone": zone_at(behind_2d), "osm": false, "height": 18.0,
									"facility": str(station.facility), "model": str(station.model)}
						if not has_building or not facility_lot.is_empty():
							best_score = score
							best = {"edge": edge_id, "positions": positions, "apron_centre": apron_centre, "apron_yaw": yaw, "apron_width": apron_width,
								"apron_length": length_along, "facility_lot": facility_lot}
				s_start += 4.0
		if best.is_empty():
			push_error("CityLayout: no site for station %s %s" % [station.id, why])
			continue
		var apron_2d := Vector2((best.apron_centre as Vector3).x, (best.apron_centre as Vector3).z)
		# Keep the apron, a margin around it and the pavement strip in front of it (the units' pull-out and return
		# curves cross it) free of buildings, trees and street furniture.
		_register_lot({"pos": apron_2d, "yaw": best.apron_yaw, "width": float(best.apron_width) + 12.0, "depth": float(best.apron_length) + 10.0, "zone": "outer", "osm": false, "height": 0.0, "reserved": true})
		var station_edge := RoadGeometry.parse_edge(str(best.edge))
		var kerb := float(station_edge.kerb)
		var inner := kerb + APRON_FROM_KERB - APRON_HALF_DEPTH
		var strip_s: float = (float((best.positions as Array)[0]) + float((best.positions as Array)[(best.positions as Array).size() - 1])) * 0.5
		var strip_centre := RoadGeometry.side_point(station_edge, strip_s, (kerb + inner) * 0.5)
		_register_lot({"pos": Vector2(strip_centre.x, strip_centre.z), "yaw": best.apron_yaw, "width": inner - kerb + 1.0, "depth": float(best.apron_length) + 2.0 * (PULL_OUT_LENGTH + 3.0), "zone": "outer", "osm": false, "height": 0.0, "reserved": true})
		var facility_lot_index := -1
		if not (best.facility_lot as Dictionary).is_empty():
			facility_lot_index = lots.size()
			_register_lot(best.facility_lot)
		best["id"] = str(station.id)
		best["label"] = str(station.label)
		best["units"] = station.units
		best["facility_lot_index"] = facility_lot_index
		best["facility_id"] = str(station.get("facility", ""))
		stations.append(best)


# -- water reservoirs -------------------------------------------------------------------------------------------------
## Reservoir name -> the block (column, row) of the 8 x 8 grid it belongs to, as the names say (B.4 is sector B's fourth block).
const RESERVOIR_CELLS := {
	"Reservoir_B_4": Vector2i(3, 1), "Reservoir_O_1": Vector2i(4, 6), "Reservoir_A_1": Vector2i(0, 0),
	"Reservoir_D_2": Vector2i(7, 0), "Reservoir_M_3": Vector2i(0, 7), "Reservoir_P_4": Vector2i(7, 7),
}
const RESERVOIR_PARCEL := 46.0


func _parcel_dry(centre: Vector2, size: float) -> bool:
	## Dry ground under the whole parcel (the lake and its shore are not a site for a water tower).
	for dx in [-0.5, 0.0, 0.5]:
		for dz in [-0.5, 0.0, 0.5]:
			if not LandMask.is_land(centre + Vector2(dx, dz) * size, 1.0):
				return false
	return true


func _reserve_reservoirs() -> void:
	var cell_size := Vector2(map.size.x / 8.0, map.size.y / 8.0)
	var names := RESERVOIR_CELLS.keys()
	names.sort()
	for name in names:
		var cell: Vector2i = RESERVOIR_CELLS[name]
		var middle := Vector2(-map.half.x + (float(cell.x) + 0.5) * cell_size.x, -map.half.y + (float(cell.y) + 0.5) * cell_size.y)
		var best := Vector2.INF
		for tolerance in [0.0, 4.0, 9.0]:
			var best_distance := INF
			var step := 14.0
			var radius := 0.0
			while radius <= 700.0 and not best.is_finite():
				var count := maxi(1, ceili(TAU * radius / step))
				for index in count:
					var angle := TAU * float(index) / float(count)
					var candidate := middle + Vector2(cos(angle), sin(angle)) * radius
					if not _in_map(candidate, 45.0) or zone_at(candidate) == "medina" or _in_any(candidate, water) or not _parcel_dry(candidate, RESERVOIR_PARCEL):
						continue
					if not _footprint_clear(candidate, 0.0, RESERVOIR_PARCEL, RESERVOIR_PARCEL, -float(tolerance)) or _overlaps_lot(candidate, 0.0, RESERVOIR_PARCEL, RESERVOIR_PARCEL, 1.0):
						continue
					var distance := candidate.distance_to(middle)
					if distance < best_distance:
						best_distance = distance
						best = candidate
				radius += step
			if best.is_finite():
				break
		if not best.is_finite():
			push_error("CityLayout: no parcel for %s" % name)
			continue
		reservoirs[name] = Vector3(best.x, 0.0, best.y)
		_register_lot({"pos": best, "yaw": 0.0, "width": RESERVOIR_PARCEL + 4.0, "depth": RESERVOIR_PARCEL + 4.0, "zone": "outer", "osm": false, "height": 0.0, "reserved": true})


## The two factories stand at the two ends of the city, one on its west side and one on its east side, each on the parcel
## farthest out along the city's length that is dry, inside the city and clear of every street, square and station. They come
## before the OpenStreetMap and frontage buildings, which then leave the parcel alone (a factory takes the place of whatever
## would have stood there). Each turns with the street nearest to it, like the buildings around it.
const FACTORY_PARCEL := Vector2(74.0, 62.0)
const CityFootprint := preload("res://scripts/city_footprint.gd")


func _parcel_in_city(centre: Vector2, yaw: float, size: Vector2) -> bool:
	## The whole parcel on dry ground inside the built city (the wild ground beyond it carries nothing built).
	for p in _sample_points(centre, yaw, size.x, size.y):
		if not CityFootprint.contains(p, 0.0) or not LandMask.is_land(p, 1.0) or _in_any(p, water):
			return false
	return true


func street_yaw_near(p: Vector2) -> float:
	## The turn (radians, as a lot's yaw) that lines a building up with the street nearest to p, folded into -45..45 degrees.
	var best := INF
	var yaw := 0.0
	var base := _cell_of(p)
	for reach in [1, 3, 6]:
		for cx in range(base.x - reach, base.x + reach + 1):
			for cy in range(base.y - reach, base.y + reach + 1):
				for index in _seg_grid.get(Vector2i(cx, cy), []):
					var a := _seg_a[index]
					var b := _seg_b[index]
					if a.distance_squared_to(b) < 25.0:
						continue
					var gap := p.distance_to(Geometry2D.get_closest_point_to_segment(p, a, b))
					if gap < best:
						best = gap
						var along := b - a
						yaw = atan2(-along.y, along.x)
		if best < INF:
			break
	return fposmod(yaw + PI * 0.25, PI * 0.5) - PI * 0.25


func _reserve_factories() -> void:
	# The city's length runs along the avenue behind it; the factories go to its two ends.
	var length_axis := Vector2(1.0, CityFootprint.AVENUE_SLOPE).normalized()
	var best := {"west": {}, "east": {}}
	var step := 12.0
	var x := -map.half.x
	while x <= map.half.x:
		var z := -map.half.y
		while z <= map.half.y:
			var candidate := Vector2(x, z)
			z += step
			if not CityFootprint.contains(candidate, 0.0) or zone_at(candidate) == "medina" or distance_to_road(candidate) > -20.0:
				continue
			var yaw := street_yaw_near(candidate)
			if not _parcel_in_city(candidate, yaw, FACTORY_PARCEL) or not _footprint_clear(candidate, yaw, FACTORY_PARCEL.x, FACTORY_PARCEL.y, 0.0):
				continue
			if _overlaps_lot(candidate, yaw, FACTORY_PARCEL.x, FACTORY_PARCEL.y, 2.0):
				continue
			var along := candidate.dot(length_axis)
			var side := "east" if along > 0.0 else "west"
			var current := best[side] as Dictionary
			if current.is_empty() or absf(along) > absf(float(current.along)):
				best[side] = {"pos": candidate, "yaw": yaw, "along": along}
		x += step
	for side in ["east", "west"]:
		var site := best[side] as Dictionary
		if site.is_empty():
			push_error("CityLayout: no parcel for the %s factory" % side)
			continue
		var pos: Vector2 = site.pos
		factories[side] = {"centre": Vector3(pos.x, 0.0, pos.y), "yaw": float(site.yaw), "size": FACTORY_PARCEL}
		_register_lot({"pos": pos, "yaw": float(site.yaw), "width": FACTORY_PARCEL.x + 4.0, "depth": FACTORY_PARCEL.y + 4.0, "zone": "outer", "osm": false, "height": 0.0, "reserved": true})


# -- zones ------------------------------------------------------------------------------------------------------------
func zone_at(p: Vector2) -> String:
	if medina.size() >= 3 and Geometry2D.is_point_in_polygon(p, medina):
		return "medina"
	var distance := p.distance_to(square)
	if distance < 260.0:
		return "centre"
	if distance < 640.0:
		return "mid"
	return "outer"


func _target_height(zone: String, levels: int, height: float) -> float:
	if height > 0.0:
		return clampf(height, 4.0, 60.0)
	if levels > 0:
		return clampf(levels * 3.2, 4.0, 60.0)
	match zone:
		"centre":
			return float(_rng.randi_range(5, 11)) * 3.2
		"mid":
			return float(_rng.randi_range(3, 7)) * 3.2
		"medina":
			return float(_rng.randi_range(1, 2)) * 3.4 + 1.0
		_:
			return float(_rng.randi_range(2, 4)) * 3.2


func _in_any(p: Vector2, polygons: Array) -> bool:
	for polygon in polygons:
		if Geometry2D.is_point_in_polygon(p, polygon):
			return true
	return false


# -- OpenStreetMap buildings ------------------------------------------------------------------------------------------
static func oriented_box(points: PackedVector2Array) -> Dictionary:
	## Smallest-area rectangle around a polygon: {centre, axis (unit, the long side), length, breadth}.
	var hull := Geometry2D.convex_hull(points)
	if hull.size() < 3:
		return {}
	var best_area := INF
	var best := {}
	for i in hull.size() - 1:
		var axis := (hull[i + 1] - hull[i]).normalized()
		if axis.length() < 0.5:
			continue
		var normal := Vector2(-axis.y, axis.x)
		var min_u := INF
		var max_u := -INF
		var min_v := INF
		var max_v := -INF
		for p in hull:
			var u := p.dot(axis)
			var v := p.dot(normal)
			min_u = minf(min_u, u)
			max_u = maxf(max_u, u)
			min_v = minf(min_v, v)
			max_v = maxf(max_v, v)
		var area := (max_u - min_u) * (max_v - min_v)
		if area < best_area:
			best_area = area
			var length := max_u - min_u
			var breadth := max_v - min_v
			var centre := axis * ((min_u + max_u) * 0.5) + normal * ((min_v + max_v) * 0.5)
			best = {"centre": centre, "axis": axis, "length": length, "breadth": breadth}
	return best


func _place_osm_buildings() -> void:
	var entries: Array = geo.get("buildings", [])
	for entry in entries:
		if lots.size() >= MAX_LOTS:
			return
		var polygon := _to_world(entry.pts)
		var box := oriented_box(polygon)
		if box.is_empty():
			continue
		var length: float = box.length
		var breadth: float = box.breadth
		if breadth < 5.0 or length < 6.0 or length * breadth < 60.0 or length * breadth > 2600.0 or length > 70.0:
			continue
		var centre: Vector2 = box.centre
		if not _in_map(centre, MAP_MARGIN) or _in_any(centre, water):
			continue
		var axis: Vector2 = box.axis
		var normal := Vector2(-axis.y, axis.x)
		# Face the nearest street along one of the rectangle's four sides.
		var target := nearest_road_point(centre)
		var toward := (target - centre).normalized() if target.is_finite() else normal
		var candidates := [axis, -axis, normal, -normal]
		var front: Vector2 = candidates[0]
		for candidate in candidates:
			if (candidate as Vector2).dot(toward) > front.dot(toward):
				front = candidate
		var along_long := absf(front.dot(axis)) > 0.5
		var width := breadth if along_long else length
		var depth := length if along_long else breadth
		var yaw := atan2(front.x, front.y)
		# Hug the street: only keep the building off the carriageway itself, not out of the pavement.
		if not _footprint_clear(centre, yaw, width, depth, -SIDEWALK - SETBACK + 1.6):
			continue
		if _overlaps_lot(centre, yaw, width, depth, 0.4):
			continue
		var zone := zone_at(centre)
		_register_lot({
			"pos": centre, "yaw": yaw, "width": width, "depth": depth, "zone": zone, "osm": true,
			"height": _target_height(zone, int(entry.get("levels", 0)), float(entry.get("height", 0.0))),
		})


# -- frontage buildings -----------------------------------------------------------------------------------------------
func _lot_size(zone: String) -> Vector2:
	match zone:
		"centre":
			return Vector2(_rng.randf_range(16.0, 28.0), _rng.randf_range(16.0, 28.0))
		"mid":
			return Vector2(_rng.randf_range(12.0, 22.0), _rng.randf_range(14.0, 24.0))
		"medina":
			return Vector2(_rng.randf_range(7.0, 12.0), _rng.randf_range(8.0, 13.0))
		_:
			return Vector2(_rng.randf_range(10.0, 18.0), _rng.randf_range(12.0, 20.0))


func _fill_polyline(points: PackedVector2Array, offset_start: float, half_clear: float, normal_sign_list: Array, only_zone: String) -> void:
	## Walk a polyline and try a lot on each requested side at every step. ``half_clear`` is the distance from the
	## polyline to the front of a lot.
	var total := 0.0
	for i in points.size() - 1:
		total += points[i].distance_to(points[i + 1])
	if total < 10.0:
		return
	var t := offset_start
	while t < total:
		if lots.size() >= MAX_LOTS:
			return
		var at := _point_at(points, t)
		var heading := _direction_at(points, t)
		var zone := zone_at(at)
		if only_zone != "" and zone != only_zone:
			t += 8.0
			continue
		if only_zone == "" and zone == "medina":
			t += 12.0
			continue
		var size := _lot_size(zone)
		for side in normal_sign_list:
			if lots.size() >= MAX_LOTS:
				return
			var normal := Vector2(-heading.y, heading.x) * float(side)
			var centre := at + normal * (half_clear + size.y * 0.5)
			if not _in_map(centre, MAP_MARGIN):
				continue
			if _rng.randf() > {"centre": 0.8, "mid": 0.6, "outer": 0.4, "medina": 0.9}.get(zone, 0.4):
				continue
			var front := -normal
			var yaw := atan2(front.x, front.y)
			if _in_any(centre, water) or _in_any(centre, green):
				continue
			var shrink := 0.0 if zone != "medina" else 0.2
			var fitted := false
			# In the old town the alleys are close together: try ever smaller plots.
			var attempts := [1.0, 0.75, 0.55] if zone == "medina" else [1.0]
			for factor in attempts:
				var trial := Vector2(size.x * float(factor), size.y * float(factor))
				var trial_centre := at + normal * (half_clear + trial.y * 0.5)
				if not _in_map(trial_centre, MAP_MARGIN) or _in_any(trial_centre, green):
					continue
				if not _footprint_clear(trial_centre, yaw, trial.x, trial.y, shrink):
					continue
				if _overlaps_lot(trial_centre, yaw, trial.x, trial.y, 0.25 if zone == "medina" else 0.45):
					continue
				_register_lot({"pos": trial_centre, "yaw": yaw, "width": trial.x, "depth": trial.y, "zone": zone, "osm": false, "height": _target_height(zone, 0, 0.0)})
				fitted = true
				break
			if fitted:
				continue
		t += (_lot_size(zone).x if zone != "medina" else _rng.randf_range(7.0, 11.0)) + 1.0


func _point_at(points: PackedVector2Array, distance: float) -> Vector2:
	var left := distance
	for i in points.size() - 1:
		var span := points[i].distance_to(points[i + 1])
		if left <= span or i == points.size() - 2:
			return points[i].lerp(points[i + 1], clampf(left / maxf(span, 0.001), 0.0, 1.0))
		left -= span
	return points[points.size() - 1]


func _direction_at(points: PackedVector2Array, distance: float) -> Vector2:
	var left := distance
	for i in points.size() - 1:
		var span := points[i].distance_to(points[i + 1])
		if left <= span or i == points.size() - 2:
			return (points[i + 1] - points[i]).normalized()
		left -= span
	return Vector2.RIGHT


func _place_frontage_buildings() -> void:
	# Streets in a fixed, shuffled-by-seed order so no part of the city fills up first.
	var ids: Array = []
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		if str(street.rev) != "" and str(street.rev) < str(edge_id):
			continue
		if float(street.len) >= 14.0:
			ids.append(edge_id)
	ids.sort()
	for i in range(ids.size() - 1, 0, -1):
		var j := _rng.randi_range(0, i)
		var swap = ids[i]
		ids[i] = ids[j]
		ids[j] = swap
	for edge_id in ids:
		if lots.size() >= MAX_LOTS:
			break
		var edge := RoadGeometry.parse_edge(edge_id)
		var points := PackedVector2Array()
		var street: Dictionary = edge.street
		var raw: PackedVector2Array = street.pts
		for i in raw.size():
			points.append(_centre_of(raw, i, float(edge.lane_offset)))
		_fill_polyline(points, _rng.randf_range(2.0, 8.0), maxf(float(edge.kerb) + SIDEWALK + SETBACK, MIN_FRONT) + 0.15, [1, -1], "")
	# Second row, behind the street walls: the inside of the blocks is built up too.
	for edge_id in ids:
		if lots.size() >= MAX_LOTS:
			break
		var edge := RoadGeometry.parse_edge(edge_id)
		var points := PackedVector2Array()
		var street: Dictionary = edge.street
		var raw: PackedVector2Array = street.pts
		for i in raw.size():
			points.append(_centre_of(raw, i, float(edge.lane_offset)))
		_fill_polyline(points, _rng.randf_range(2.0, 8.0), maxf(float(edge.kerb) + SIDEWALK + SETBACK, MIN_FRONT) + 17.15, [1, -1], "")


func _place_medina_buildings() -> void:
	# The old town: lots along every footway.
	var walk_order: Array = range(walks.size())
	for i in range(walk_order.size() - 1, 0, -1):
		var j := _rng.randi_range(0, i)
		var swap = walk_order[i]
		walk_order[i] = walk_order[j]
		walk_order[j] = swap
	for index in walk_order:
		if lots.size() >= MEDINA_LOTS:
			break
		var walk: Dictionary = walks[index]
		if bool(walk.area) or str(walk.kind) in ["steps", "path", "track"]:
			continue
		_fill_polyline(walk.pts, _rng.randf_range(1.0, 5.0), float(walk.width) * 0.5 + 0.5, [1, -1], "medina")


# -- infill -----------------------------------------------------------------------------------------------------------
const INFILL_PITCH := 11.0


var medina_lots := 0


func _place_infill() -> void:
	medina_lots = 0
	for lot in lots:
		if lot.zone == "medina":
			medina_lots += 1
	## The rest of the ground between the streets: the blocks of a real city are built up inside too. Plots on a lattice,
	## each turned to face the nearest street.
	var x := -map.half.x + MAP_MARGIN
	while x < map.half.x - MAP_MARGIN:
		var z := -map.half.y + MAP_MARGIN
		while z < map.half.y - MAP_MARGIN:
			if lots.size() >= MAX_LOTS:
				return
			var centre := Vector2(x + _rng.randf_range(-4.0, 4.0), z + _rng.randf_range(-4.0, 4.0))
			z += INFILL_PITCH
			if _in_any(centre, water) or _in_any(centre, green) or lot_at(centre, 1.2) >= 0:
				continue
			var target := nearest_road_point(centre)
			if not target.is_finite():
				continue
			var toward := (target - centre).normalized()
			var yaw := atan2(toward.x, toward.y)
			var zone := zone_at(centre)
			if zone == "medina" and medina_lots >= MEDINA_MAX:
				continue
			var size := _lot_size(zone) * 0.85
			if _footprint_clear(centre, yaw, size.x, size.y, 0.0) and not _overlaps_lot(centre, yaw, size.x, size.y, 0.4):
				_register_lot({"pos": centre, "yaw": yaw, "width": size.x, "depth": size.y, "zone": zone, "osm": false, "height": _target_height(zone, 0, 0.0)})
				if zone == "medina":
					medina_lots += 1
		x += INFILL_PITCH


# -- trees ------------------------------------------------------------------------------------------------------------
func _tree_ok(p: Vector2, spacing: float) -> bool:
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			for other in _tree_grid.get(Vector2i(cx, cy), []):
				if (other as Vector2).distance_to(p) < spacing:
					return false
	return true


func _add_tree(p: Vector2, scale: float, kind: String = "broadleaf") -> void:
	var key := _cell_of(p)
	if not _tree_grid.has(key):
		_tree_grid[key] = []
	(_tree_grid[key] as Array).append(p)
	trees.append({"pos": p, "scale": scale, "yaw": _rng.randf() * TAU, "kind": kind})


func _inside_lot(p: Vector2, margin: float) -> bool:
	var base := _cell_of(p)
	for lot_index in _lot_grid.get(base, []):
		var lot: Dictionary = lots[lot_index]
		var local := (p - (lot.pos as Vector2)).rotated(float(lot.yaw))
		if absf(local.x) <= float(lot.width) * 0.5 + margin and absf(local.y) <= float(lot.depth) * 0.5 + margin:
			return true
	return false


func _place_trees() -> void:
	var junction_points: Array = []
	for node_id in map.nodes:
		junction_points.append((map.nodes[node_id].pos as Vector2))
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		if str(street.rev) != "" and str(street.rev) < str(edge_id):
			continue
		if float(street.len) < 30.0:
			continue
		var edge := RoadGeometry.parse_edge(edge_id)
		var kind := str(street.kind)
		var chance := 0.9 if kind in ["primary", "secondary", "tertiary"] else 0.4
		var raw: PackedVector2Array = street.pts
		var points := PackedVector2Array()
		for i in raw.size():
			points.append(_centre_of(raw, i, float(edge.lane_offset)))
		var total := 0.0
		for i in points.size() - 1:
			total += points[i].distance_to(points[i + 1])
		var t := 12.0
		while t < total - 12.0:
			var at := _point_at(points, t)
			var heading := _direction_at(points, t)
			for side in [1, -1]:
				if _rng.randf() > chance:
					continue
				var p := at + Vector2(-heading.y, heading.x) * float(side) * (float(edge.kerb) + 0.6)
				if not _in_map(p, 8.0) or zone_at(p) == "medina" or _inside_lot(p, 0.5) or not _tree_ok(p, 8.0):
					continue
				if distance_to_road(p) > 5.0:
					continue
				var palm := kind in ["primary", "secondary", "tertiary"] and _rng.randf() < 0.65
				_add_tree(p, _rng.randf_range(0.9, 1.2), "palm" if palm else "broadleaf")
			t += 14.0
	for polygon in green:
		var low := Vector2(INF, INF)
		var high := Vector2(-INF, -INF)
		for p in polygon:
			low = Vector2(minf(low.x, p.x), minf(low.y, p.y))
			high = Vector2(maxf(high.x, p.x), maxf(high.y, p.y))
		var step := 12.0
		var y := low.y
		while y < high.y:
			var x := low.x
			while x < high.x:
				var p := Vector2(x + _rng.randf_range(-3.0, 3.0), y + _rng.randf_range(-3.0, 3.0))
				if _rng.randf() < 0.55 and Geometry2D.is_point_in_polygon(p, polygon) and _in_map(p, 6.0) and not _inside_lot(p, 1.0) and distance_to_road(p) < -1.0 and _tree_ok(p, 7.0):
					_add_tree(p, _rng.randf_range(0.9, 1.4))
				x += step
			y += step


# -- queries for other systems ----------------------------------------------------------------------------------------
func reserved_rects() -> Array[Rect2]:
	## The ground rectangles (axis-aligned bounds) of the reserved areas: station aprons, pull-out strips, reservoir parcels.
	var rects: Array[Rect2] = []
	for lot in lots:
		if not bool(lot.get("reserved", false)):
			continue
		var low := Vector2(INF, INF)
		var high := Vector2(-INF, -INF)
		for corner in [Vector2(-1, -1), Vector2(1, -1), Vector2(1, 1), Vector2(-1, 1)]:
			var at: Vector2 = (lot.pos as Vector2) + (Vector2(corner.x * float(lot.width), corner.y * float(lot.depth)) * 0.5).rotated(-float(lot.yaw))
			low = Vector2(minf(low.x, at.x), minf(low.y, at.y))
			high = Vector2(maxf(high.x, at.x), maxf(high.y, at.y))
		rects.append(Rect2(low, high - low))
	return rects


func reserved_near(p: Vector2, margin: float) -> bool:
	## Whether a ground point is inside (or within ``margin`` of) a reserved area: a station apron, its pull-out strip or a
	## reservoir parcel.
	var base := _cell_of(p)
	for cx in range(base.x - 1, base.x + 2):
		for cy in range(base.y - 1, base.y + 2):
			for lot_index in _lot_grid.get(Vector2i(cx, cy), []):
				var lot: Dictionary = lots[lot_index]
				if not bool(lot.get("reserved", false)):
					continue
				var local := (p - (lot.pos as Vector2)).rotated(float(lot.yaw))
				if absf(local.x) <= float(lot.width) * 0.5 + margin and absf(local.y) <= float(lot.depth) * 0.5 + margin:
					return true
	return false


func lot_at(p: Vector2, margin: float = 0.0) -> int:
	## Index of the lot under a ground point, or -1.
	var base := _cell_of(p)
	for lot_index in _lot_grid.get(base, []):
		var lot: Dictionary = lots[lot_index]
		var local := (p - (lot.pos as Vector2)).rotated(float(lot.yaw))
		if absf(local.x) <= float(lot.width) * 0.5 + margin and absf(local.y) <= float(lot.depth) * 0.5 + margin:
			return lot_index
	return -1
