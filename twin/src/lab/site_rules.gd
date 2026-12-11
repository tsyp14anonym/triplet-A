extends RefCounted
## Where each kind of lab work may happen, so a job is only ever done where it makes sense. Every kind of site has a rule that
## looks at the real surroundings (water, buildings, trees, streets) and offers the spots that pass it, each with the way the
## site faces (yaw: the props' front is +Z turned by yaw; the walking lane runs in front of them).
##   fishing_spot    the real lake shore, facing the water
##   wood_yard       the outskirts: no buildings around, trees nearby
##   carpentry_yard  a workshop yard against the side of a real building
##   fence_yard      the fence in front of a real house, with the house behind it
##   sweep_yard      along a street's pavement, parallel to the street
##   building_lot    a fenced plot the size of a building lot, gate to the street, a building going up inside
## A kind with no passing spot gets no site: its job is not done anywhere else.

const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
const Ground := preload("res://lab/ground.gd")

## Where a site may stand by what the ground there is painted as: the quays and plazas ("paving") are the city's promenades, not a place
## to chop logs, build or keep a workshop yard; a wood yard wants bare ground.
const WOOD_GROUND := ["scrub", "earth", "sand"]
const YARD_GROUND := ["scrub", "earth", "sand", "rock", "park"]

const STEP := 8.0
const LANE_DEPTH := 5.2
const DIRECTIONS := [0.0, PI * 0.5, PI, PI * 1.5]

var layout: CityLayout
var buildings: Array = []              # AABB footprints
var trees := PackedVector2Array()
var kerbs: Array = []
var _segment_cells := {}               # cell -> [[Vector2 a, Vector2 b]]: the citizens' walking routes
var _objects: Array = []               # [Vector2 centre, radius]: trees, street furniture and infrastructure that stand in the open
var _houses: Array = []                # low-rise houses only: small footprint, a few storeys (their world AABB)
var _house_boxes: Array = []           # the same houses as they really stand: {centre: Vector2, yaw: float, half: Vector2 (side, front)}
var _paved_cells := {}                 # cell (8 m) -> raised road-mesh triangles [a, b, c, top]
var _paved: Array = []                 # [AABB-ish PackedVector2Array of 3 points + bounds]: the raised triangles of the road meshes (carriageway, pavement bands, footpaths)
var _grid: Array = []                  # [Vector2 point, building distance, direction to the nearest building (Vector2), ground]


func _init(tree: SceneTree, kerb_spots: Array, segments: Array = []) -> void:
	layout = CityLayout.get_layout()
	_index_segments(segments)
	_collect_objects(tree)
	_collect_paved(tree)
	buildings = CitySpatialSafety.building_bounds(tree)
	kerbs = kerb_spots
	for node in tree.get_nodes_in_group("buildings"):
		if not node is Node3D:
			continue
		var house := node as Node3D
		# only real houses: the house models (a house with a driveway, a townhouse), never shops, bars, offices or apartment blocks
		var is_house := false
		for child in house.get_children():
			if str(child.name).begins_with("HouseWithDriveway") or str(child.name).to_lower().begins_with("townhouse") or str(child.name).begins_with("Town"):
				is_house = true
		if not is_house:
			continue
		var local := _local_bounds(house, 1.5)
		if local.size == Vector3.ZERO or local.size.x * local.size.z > 700.0 or local.size.y > 22.0:
			continue
		var plot := _local_bounds(house)            # the whole plot of the house model: the house, its driveway and its lawn
		var centre3 := house.global_transform * plot.get_center()
		# the front is the side the driveway and lawn lie on (the model's flat ground pieces), measured from the body's middle
		# measured as how far the flat ground pieces reach past each wall of the body: the furthest is the front yard
		var reach := _flat_reach(house, local)
		var to_front := Vector3(0.0, 0.0, 0.0)
		var best_reach := -INF
		for entry in [[Vector3(1, 0, 0), float(reach.x)], [Vector3(-1, 0, 0), float(reach.y)], [Vector3(0, 0, 1), float(reach.z)], [Vector3(0, 0, -1), float(reach.w)]]:
			if float((entry as Array)[1]) > best_reach:
				best_reach = float((entry as Array)[1])
				to_front = (entry as Array)[0]
		var front_world := (house.global_transform.basis * to_front)
		_house_boxes.append({"centre": Vector2(centre3.x, centre3.z), "yaw": house.global_rotation.y, "half": Vector2(plot.size.x * 0.5, plot.size.z * 0.5), "front": Vector2(front_world.x, front_world.z).normalized()})
		_houses.append(CitySpatialSafety.world_bounds(house))
	for node in tree.get_nodes_in_group("city_trees"):
		if node is Node3D:
			trees.append(Vector2((node as Node3D).global_position.x, (node as Node3D).global_position.z))
	var rect := NetMap.get_map().city_rect.grow(160.0)
	var x := rect.position.x
	while x < rect.end.x:
		var z := rect.position.y
		while z < rect.end.y:
			var p := Vector2(x, z)
			if LandMask.is_land(p, 0.6):
				var near := nearest_building(p)
				_grid.append([p, float(near[0]), near[1], LandMask.height_at(p)])
			z += STEP
		x += STEP


## [distance, unit direction towards the nearest footprint] (1e9 when there is none).
func nearest_building(p: Vector2) -> Array:
	var best := 1.0e9
	var direction := Vector2.ZERO
	for building in buildings:
		var box := building as AABB
		var cx := clampf(p.x, box.position.x, box.position.x + box.size.x)
		var cz := clampf(p.y, box.position.z, box.position.z + box.size.z)
		var d := Vector2(cx - p.x, cz - p.y)
		var length := d.length()
		if length < best:
			best = length
			direction = d / length if length > 0.001 else Vector2.ZERO
	return [best, direction]


func buildings_within(p: Vector2, radius: float) -> int:
	var count := 0
	for building in buildings:
		var box := building as AABB
		if Vector2(box.position.x + box.size.x * 0.5 - p.x, box.position.z + box.size.z * 0.5 - p.y).length() < radius:
			count += 1
	return count


func tree_distance(p: Vector2) -> float:
	var best := 1.0e9
	for tree in trees:
		best = minf(best, p.distance_to(tree))
	return best


## The way a direction (towards a wall or the water) maps to the nearest of the four site yaws whose BACK (-Z) points that way.
static func yaw_with_back_to(direction: Vector2) -> float:
	var best_yaw := 0.0
	var best_dot := -2.0
	for yaw in DIRECTIONS:
		var back := Vector2(-sin(yaw), -cos(yaw))
		var d := back.dot(direction)
		if d > best_dot:
			best_dot = d
			best_yaw = yaw
	return best_yaw


static func front_of(yaw: float) -> Vector2:
	return Vector2(sin(yaw), cos(yaw))


func _road_clear(p: Vector2, margin: float) -> bool:
	return layout.traffic_clearance(p) >= margin and layout.lot_at(p, 3.0) < 0 and not layout.in_island(p)


## The spots that pass the rule of `type`: [{origin: Vector3, yaw, ground, hint}], the best (lowest hint) first.
func candidates(type: String) -> Array:
	var found: Array = []
	match type:
		"fishing_spot":
			found = _fishing()
		"wood_yard":
			found = _wood_yard()
		"carpentry_yard":
			found = _along_walls(2.2, 70.0, 9.0)
		"fence_yard":
			found = _house_fronts()
		"sweep_yard":
			found = _pavement()
		"building_lot":
			found = _building_lot()
	found.sort_custom(func(a, b): return float(a.hint) < float(b.hint))
	return found


func _fishing() -> Array:
	## Land a few metres from water with the water straight behind the prop (towards -Z): the fisherman stands on the bank.
	var found: Array = []
	for entry in _grid:
		var p: Vector2 = (entry as Array)[0]
		var ground := float((entry as Array)[3])
		if ground > 0.6 or ground < -0.9 or not _road_clear(p, 6.0):
			continue
		for yaw in DIRECTIONS:
			var back := Vector2(-sin(yaw), -cos(yaw))
			if not LandMask.is_land(p + back * 1.5, 0.3) or LandMask.is_land(p + back * 4.0, 0.0) or LandMask.is_land(p + back * 7.0, 0.0):
				continue
			var side := Vector2(back.y, -back.x)
			var wet := true
			for offset in [-3.0, 3.0]:
				wet = wet and not LandMask.is_land(p + back * 5.5 + side * offset, 0.0)
			if not wet:
				continue
			var lane := p + front_of(yaw) * LANE_DEPTH
			if not LandMask.is_land(lane, 0.6) or float((entry as Array)[1]) < 14.0:
				continue
			found.append({"origin": Vector3(p.x, 0.0, p.y), "yaw": yaw, "ground": ground, "hint": 0.0})
	return found


func _wood_yard() -> Array:
	## The outskirts: no building within 70 m, trees close by, level dry ground off the streets.
	var found: Array = []
	for entry in _grid:
		var p: Vector2 = (entry as Array)[0]
		var ground := float((entry as Array)[3])
		if ground > 0.0 or ground < -0.45 or float((entry as Array)[1]) < 30.0 or not _road_clear(p, 9.0):
			continue
		if buildings_within(p, 70.0) > 0:
			continue
		var wood := tree_distance(p)
		if wood > 70.0 or not Ground.ground_is(p.x, p.y, WOOD_GROUND, 6.0):
			continue
		if not area_clear(Vector3(p.x, 0.0, p.y), 0.0, Vector2(-8.0, 9.0), Vector2(-4.0, 7.0), 0.8):
			continue
		found.append({"origin": Vector3(p.x, 0.0, p.y), "yaw": 0.0, "ground": ground, "hint": wood})
	return found


func _along_walls(gap: float, min_area: float, min_wall: float, max_height := INF, max_area := INF) -> Array:
	## A spot right beside a real building's wall: `gap` metres out from the wall, the props' back to it, the lane in front clear.
	var found: Array = []
	for building in buildings:
		var box := building as AABB
		if box.size.x * box.size.z < min_area or box.size.x * box.size.z > max_area or box.size.y > max_height:
			continue
		var x0 := box.position.x
		var x1 := box.position.x + box.size.x
		var z0 := box.position.z
		var z1 := box.position.z + box.size.z
		# outward normal, start of the wall, its direction, its length
		for wall in [[Vector2(0, 1), Vector2(x0, z1), Vector2(1, 0), box.size.x], [Vector2(0, -1), Vector2(x0, z0), Vector2(1, 0), box.size.x],
				[Vector2(1, 0), Vector2(x1, z0), Vector2(0, 1), box.size.z], [Vector2(-1, 0), Vector2(x0, z0), Vector2(0, 1), box.size.z]]:
			var outward: Vector2 = (wall as Array)[0]
			var start: Vector2 = (wall as Array)[1]
			var along: Vector2 = (wall as Array)[2]
			var length := float((wall as Array)[3])
			if length < min_wall:
				continue
			var at := 2.5
			while at <= length - 2.5:
				var p: Vector2 = start + along * at + outward * gap
				at += 3.0
				var ground := Ground.terrain(p)
				if not LandMask.is_land(p, 0.6) or ground > 0.1 or ground < -0.5 or not _road_clear(p, 4.0) or not Ground.ground_is(p.x, p.y, YARD_GROUND, 3.0):
					continue
				var yaw := yaw_with_back_to(-outward)
				var lane := p + front_of(yaw) * LANE_DEPTH
				if not _road_clear(lane, 3.0) or not LandMask.is_land(lane, 0.6):
					continue
				# nothing else built within reach of the work spot or the lane in front of it (the wall behind is the only one)
				if float(nearest_building(lane)[0]) < 3.0:
					continue
				var side_ok := true
				for offset in [-3.0, 3.0]:
					var q: Vector2 = p + along * offset
					side_ok = side_ok and float(nearest_building(q)[0]) > gap * 0.6 and float(nearest_building(q)[0]) < gap + 1.5
				if not side_ok:
					continue
				found.append({"origin": Vector3(p.x, 0.0, p.y), "yaw": yaw, "ground": ground, "hint": -box.size.x * box.size.z})
	return found


## Local site-frame offset (x to the side, z to the front) to a world point, for a site at `p` facing `yaw`.
## The road meshes' raised triangles (top above 0.05): the ground map does not know the footpaths they carry.
func _collect_paved(tree: SceneTree) -> void:
	_paved.clear()
	_paved_cells.clear()
	var roads := tree.root.find_child("Roads", true, false)
	if roads == null:
		return
	for child in roads.get_children():
		var instance := child as MeshInstance3D
		if instance == null or instance.mesh == null:
			continue
		var faces := instance.mesh.get_faces()
		var xf := instance.global_transform
		for i in range(0, faces.size(), 3):
			var a := xf * faces[i]
			var b := xf * faces[i + 1]
			var c := xf * faces[i + 2]
			if maxf(a.y, maxf(b.y, c.y)) < 0.05:
				continue
			var tri := [Vector2(a.x, a.z), Vector2(b.x, b.z), Vector2(c.x, c.z), maxf(a.y, maxf(b.y, c.y))]
			var low := Vector2i(floori(minf(a.x, minf(b.x, c.x)) / 8.0), floori(minf(a.z, minf(b.z, c.z)) / 8.0))
			var high := Vector2i(floori(maxf(a.x, maxf(b.x, c.x)) / 8.0), floori(maxf(a.z, maxf(b.z, c.z)) / 8.0))
			if (high.x - low.x + 1) * (high.y - low.y + 1) > 400:
				continue
			for cx in range(low.x, high.x + 1):
				for cz in range(low.y, high.y + 1):
					var key := Vector2i(cx, cz)
					if not _paved_cells.has(key):
						_paved_cells[key] = []
					(_paved_cells[key] as Array).append(tri)


## Whether a point lies on a raised road-mesh triangle (a pavement, a footpath).
func on_paved(p: Vector2, footpath_only := false) -> bool:
	for tri in _paved_cells.get(Vector2i(floori(p.x / 8.0), floori(p.y / 8.0)), []):
		var t := tri as Array
		if footpath_only and float(t[3]) > 0.14:
			continue      # the carriageway tops (0.155) are not a footpath (pavement tops are 0.12)
		var a: Vector2 = t[0]
		var b: Vector2 = t[1]
		var c: Vector2 = t[2]
		var d1 := (p.x - b.x) * (a.y - b.y) - (a.x - b.x) * (p.y - b.y)
		var d2 := (p.x - c.x) * (b.y - c.y) - (b.x - c.x) * (p.y - c.y)
		var d3 := (p.x - a.x) * (c.y - a.y) - (c.x - a.x) * (p.y - a.y)
		if not ((d1 < 0.0 or d2 < 0.0 or d3 < 0.0) and (d1 > 0.0 or d2 > 0.0 or d3 > 0.0)):
			return true
	return false


static func site_point(p: Vector2, yaw: float, local: Vector2) -> Vector2:
	return p + Vector2(cos(yaw), -sin(yaw)) * local.x + Vector2(sin(yaw), cos(yaw)) * local.y


func _building_lot() -> Array:
	## A plot the size of a real building lot, level and dry, with a street a few metres in front of it (the gate faces the street) and
	## no building within a few metres of the fence: the kind of vacant plot a building goes up on.
	var found: Array = []
	for entry in _grid:
		var p: Vector2 = (entry as Array)[0]
		var ground := float((entry as Array)[3])
		var gap := float((entry as Array)[1])
		if ground > 0.0 or ground < -0.45 or gap < 12.0 or gap > 45.0:
			continue
		var clearance := layout.traffic_clearance(p)
		if clearance < 7.0 or clearance > 22.0:
			continue
		var toward: Vector2 = layout.nearest_road_point(p) - p
		if toward.length() < 0.5:
			continue
		var front := toward.normalized()
		var yaw := atan2(front.x, front.y)
		var fits := true
		for local in [Vector2(-15, -14), Vector2(15, -14), Vector2(-15, 11), Vector2(15, 11), Vector2(0, -14), Vector2(0, 11), Vector2(-15, 0), Vector2(15, 0), Vector2(0, 0)]:
			var w := site_point(p, yaw, local)
			if not LandMask.is_land(w, 0.8) or absf(LandMask.height_at(w) - ground) > 0.12 or not _road_clear(w, 2.5) or float(nearest_building(w)[0]) < 5.0 or not YARD_GROUND.has(Ground.texture_at(w.x, w.y)):
				fits = false
				break
		if not fits:
			continue
		if not area_clear(Vector3(p.x, 0.0, p.y), yaw, Vector2(-14.0, 14.0), Vector2(-13.0, 10.0), 1.0):
			continue
		found.append({"origin": Vector3(p.x, 0.0, p.y), "yaw": yaw, "ground": ground, "hint": gap})
		if found.size() >= 80:
			break
	return found


func _pavement() -> Array:
	## Along a street: on the kerb spots (the pavement beside the road), the lane running along the street.
	var found: Array = []
	for spot_value in kerbs:
		var spot := spot_value as Vector3
		var p := Vector2(spot.x, spot.z)
		if not LandMask.is_land(p, 0.8):
			continue
		var centre := Vector2.ZERO
		var nearest := 1.0e9
		# The street direction is the direction along which the road clearance stays about the same.
		for yaw in DIRECTIONS:
			var ahead := p + front_of(yaw) * LANE_DEPTH
			var behind := p - front_of(yaw) * 2.0
			if not LandMask.is_land(ahead, 0.6):
				continue
			var spread := absf(layout.traffic_clearance(ahead) - layout.traffic_clearance(p))
			if spread < nearest and layout.traffic_clearance(ahead) > 1.2 and float(nearest_building(ahead)[0]) > 1.5 and float(nearest_building(behind)[0]) > 1.0:
				nearest = spread
				centre = Vector2(yaw, 0.0)
		if nearest < 0.6:
			found.append({"origin": Vector3(p.x, 0.17, p.y), "yaw": centre.x, "ground": 0.0, "hint": nearest, "on_pavement": true})
	return found


## Whether the garden fence of a house (a front run 18 m long and a return of 6 m at each end) fits at this site: dry open ground all along it,
## no street within reach, nothing built across it.
func fence_footprint_ok(origin: Vector3, yaw: float, run := 18.0, depth := 6.5) -> bool:
	## The perimeter of the fenced plot: dry land all round, off the carriageway, not through another building, not through a tree or a pole.
	var p := Vector2(origin.x, origin.z)
	var half := run * 0.5
	var points: Array = []
	var x := -half
	while x <= half + 0.01:
		points.append(Vector2(x, 0.0))
		points.append(Vector2(x, -depth))
		x += 3.0
	var z := -depth
	while z <= 0.01:
		points.append(Vector2(-half, z))
		points.append(Vector2(half, z))
		z += 3.0
	var across := Vector2(cos(yaw), -sin(yaw))
	var forward := Vector2(sin(yaw), cos(yaw))
	for local in points:
		var w := site_point(p, yaw, local as Vector2)
		if not LandMask.is_land(w, 0.6) or layout.traffic_clearance(w) < 0.2:
			return false
		# another building across the fence line (the house inside the plot does not count: its centre is inside the plot)
		for building in buildings:
			var b := building as AABB
			var c := Vector2(b.get_center().x, b.get_center().z) - p
			var inside_u := absf(c.dot(across)) < half and c.dot(forward) < 1.0 and c.dot(forward) > -depth - 1.0
			if inside_u:
				continue
			if w.x > b.position.x - 0.3 and w.x < b.end.x + 0.3 and w.y > b.position.z - 0.3 and w.y < b.end.z + 0.3:
				return false
		for entry in _objects:
			if w.distance_to((entry as Array)[0]) < 0.9:
				return false
	# the painter's stance in front of the fence stays off every building's (axis-aligned) footprint, the guard's wall for a rotated house
	for stand_x in [-1.0, 0.0, 1.0]:
		for stand_z in [0.6, 1.2, 1.8]:
			var stance := site_point(p, yaw, Vector2(stand_x, stand_z))
			for building in buildings:
				var b := building as AABB
				# the plot's own house is behind the fence: its axis-aligned box (a turned house's covers its front garden) is not in the way
				var own := Vector2(b.get_center().x, b.get_center().z) - p
				if absf(own.dot(across)) < half and own.dot(forward) < 1.0 and own.dot(forward) > -depth - 1.0:
					continue
				if stance.x > b.position.x - 0.5 and stance.x < b.end.x + 0.5 and stance.y > b.position.z - 0.5 and stance.y < b.end.z + 0.5:
					return false
	return true


## Whether the workshop (a lean-to 7.6 m wide against the wall, bench and racks inside) fits: dry ground, clear of routes, streets and objects,
## and not inside a building.
func workshop_footprint_ok(origin: Vector3, yaw: float) -> bool:
	var p := Vector2(origin.x, origin.z)
	for x in range(-4, 5, 2):
		for z in [-1.4, 0.0, 1.4]:
			var w := site_point(p, yaw, Vector2(float(x), float(z)))
			if not LandMask.is_land(w, 0.6) or float(nearest_building(w)[0]) < 0.6:
				return false
	# no paved path under or within a metre of the shed, even one the walking network does not list
	for x in range(-5, 6, 1):
		for z in [-2.0, -0.5, 1.0, 2.5, 3.6]:
			var w := site_point(p, yaw, Vector2(float(x), float(z)))
			if Ground.texture_at(w.x, w.y) == "paving" or on_paved(w):
				return false      # paving, or the pavement band that runs along every carriageway (the road meshes carry it, the ground map does not)
	# a workshop people can walk to: it opens onto a footpath, straight ahead of the bench, a few metres out (never on it)
	# the nearest footpath lies in front of the bench (within 30 degrees of straight ahead), 3-9 m out, never to the side or behind
	var reached := false
	var ahead_limit := 6.0
	for ring in [3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0]:
		var nearest_angle := INF
		for step in range(-12, 13):
			var angle := float(step) * deg_to_rad(15.0)
			var probe := site_point(p, yaw, Vector2(sin(angle), cos(angle)) * float(ring))
			if on_paved(probe, true) and absf(angle) < absf(nearest_angle):
				nearest_angle = angle
		if nearest_angle != INF:
			reached = absf(nearest_angle) <= deg_to_rad(30.0)
			ahead_limit = float(ring)
			break
	if not reached:
		return false
	# the way in from the footpath is not blocked by a lamp post, a tree or a pole standing in the corridor in front of the bench
	for entry in _objects:
		var local := (entry as Array)[0] as Vector2 - p
		var u := local.dot(Vector2(cos(yaw), -sin(yaw)))
		var v := local.dot(front_of(yaw))
		if absf(u) < 2.4 + float((entry as Array)[1]) and v > 1.0 and v < float(ahead_limit) + 0.5:
			return false
	# ...and it lines up with that route as the buildings do: the bench's width runs along the path, not across it
	var along := walk_direction(site_point(p, yaw, Vector2(0.0, 5.0)))
	if along != Vector2.ZERO and absf(along.dot(front_of(yaw))) > 0.5:
		return false
	return area_clear(origin, yaw, Vector2(-4.6, 4.6), Vector2(-1.9, 2.6))


# -- location awareness -------------------------------------------------------------------------------------------------------------
const GATE_X_OFFSET := 1.8             # the gate stands this far in from the end of the front run
const WALK_MARGIN := 2.5               # no site is built within this of a walking route
const ROUTE_CELL := 16.0


func _index_segments(segments: Array) -> void:
	for segment in segments:
		var a := Vector2((segment[0] as Vector3).x, (segment[0] as Vector3).z)
		var b := Vector2((segment[1] as Vector3).x, (segment[1] as Vector3).z)
		var low := Vector2i(floori(minf(a.x, b.x) / ROUTE_CELL), floori(minf(a.y, b.y) / ROUTE_CELL))
		var high := Vector2i(floori(maxf(a.x, b.x) / ROUTE_CELL), floori(maxf(a.y, b.y) / ROUTE_CELL))
		for cx in range(low.x, high.x + 1):
			for cz in range(low.y, high.y + 1):
				(_segment_cells.get_or_add(Vector2i(cx, cz), []) as Array).append([a, b])


## Distance in metres from a point to the nearest walking route (INF when none is near).
func walk_nearest(p: Vector2) -> Vector2:
	var best := INF
	var point := p
	var cell := Vector2i(floori(p.x / ROUTE_CELL), floori(p.y / ROUTE_CELL))
	for dx in range(-1, 2):
		for dz in range(-1, 2):
			for segment in _segment_cells.get(Vector2i(cell.x + dx, cell.y + dz), []):
				var q := Geometry2D.get_closest_point_to_segment(p, (segment as Array)[0], (segment as Array)[1])
				if p.distance_to(q) < best:
					best = p.distance_to(q)
					point = q
	return point


## A workshop squared to the footpath it opens onto: the bench's width runs along the path, the open side faces it. The back then stands at an
## angle to the wall, so the shed is moved out until its nearer back corner just clears the wall. Returns {origin: Vector3, yaw: float}.
func square_to_path(origin: Vector3, yaw: float) -> Dictionary:
	var p := Vector2(origin.x, origin.z)
	var old_front := front_of(yaw)
	var along := walk_direction(p + old_front * 5.0)
	if along == Vector2.ZERO:
		return {"origin": origin, "yaw": yaw}
	var across := Vector2(-along.y, along.x)
	if across.dot(old_front) < 0.0:
		across = -across
	var new_yaw := atan2(across.x, across.y)
	var deviation := absf(old_front.angle_to(across))
	if deviation > deg_to_rad(50.0):
		return {"origin": origin, "yaw": yaw}
	var moved := p + old_front * (3.2 * sin(deviation))
	return {"origin": Vector3(moved.x, origin.y, moved.y), "yaw": new_yaw}


## The direction of the walking route nearest to `p` (a unit vector), or ZERO when none is within 12 m.
func walk_direction(p: Vector2) -> Vector2:
	var best := 12.0
	var direction := Vector2.ZERO
	var cell := Vector2i(floori(p.x / ROUTE_CELL), floori(p.y / ROUTE_CELL))
	for dx in range(-1, 2):
		for dz in range(-1, 2):
			for segment in _segment_cells.get(Vector2i(cell.x + dx, cell.y + dz), []):
				var a: Vector2 = (segment as Array)[0]
				var b: Vector2 = (segment as Array)[1]
				var q := Geometry2D.get_closest_point_to_segment(p, a, b)
				if p.distance_to(q) < best and a.distance_to(b) > 0.5:
					best = p.distance_to(q)
					direction = (b - a).normalized()
	return direction


func walk_distance(p: Vector2) -> float:
	var best := INF
	var cell := Vector2i(floori(p.x / ROUTE_CELL), floori(p.y / ROUTE_CELL))
	for dx in range(-1, 2):
		for dz in range(-1, 2):
			for segment in _segment_cells.get(Vector2i(cell.x + dx, cell.y + dz), []):
				best = minf(best, p.distance_to(Geometry2D.get_closest_point_to_segment(p, (segment as Array)[0], (segment as Array)[1])))
	return best


## Everything of the city that stands on the ground in the open and must not be built over.
func _collect_objects(tree: SceneTree) -> void:
	for group_name in ["city_trees", "urban_props", "power_poles", "traffic_signals", "smart_city_devices", "water_valves", "power_switches", "sensors"]:
		var radius := 1.2 if group_name == "city_trees" else 0.8
		for node in tree.get_nodes_in_group(group_name):
			if node is Node3D and (node as Node3D).visible:
				_objects.append([Vector2((node as Node3D).global_position.x, (node as Node3D).global_position.z), radius])


## Whether a site-frame rectangle (centred on x, z ranges) is clear of objects, walking routes and streets: `margin` is added all round.
func area_clear(origin: Vector3, yaw: float, x_range: Vector2, z_range: Vector2, margin := 0.5, walk_margin := WALK_MARGIN, road_margin := 2.5, own_lot := false) -> bool:
	var p := Vector2(origin.x, origin.z)
	# the corners and a grid of points over the area, each tested against routes and streets
	var x := x_range.x
	while x <= x_range.y + 0.01:
		var z := z_range.x
		while z <= z_range.y + 0.01:
			var w := site_point(p, yaw, Vector2(x, z))
			var road_ok := layout.traffic_clearance(w) >= road_margin if own_lot else _road_clear(w, road_margin)
			if walk_distance(w) < walk_margin or not road_ok:
				return false
			z += 2.0
		x += 2.0
	# objects: any whose centre lies inside the rectangle grown by its radius and the margin
	for entry in _objects:
		var c: Vector2 = (entry as Array)[0]
		var radius: float = float((entry as Array)[1]) + margin
		var local := c - p
		var forward := Vector2(sin(yaw), cos(yaw))
		var across := Vector2(cos(yaw), -sin(yaw))
		var u := local.dot(across)
		var v := local.dot(forward)
		if u > x_range.x - radius and u < x_range.y + radius and v > z_range.x - radius and v < z_range.y + radius:
			return false
	return true


## Distance in metres from a point to the nearest low-rise house (INF when none).
func house_distance(p: Vector2) -> float:
	var best := INF
	for house in _house_boxes:
		var yaw := float(house.yaw)
		var local: Vector2 = p - (house.centre as Vector2)
		var u := absf(local.dot(Vector2(cos(yaw), -sin(yaw)))) - (house.half as Vector2).x
		var v := absf(local.dot(Vector2(sin(yaw), cos(yaw)))) - (house.half as Vector2).y
		best = minf(best, Vector2(maxf(u, 0.0), maxf(v, 0.0)).length())
	return best


## The garden fences of the real low-rise houses: for each house and each side, the fence 6.5 m out from the wall, the house behind it,
## the best (nearest to a walking route) first.
func _house_fronts() -> Array:
	var found: Array = []
	for house in _house_boxes:
		var centre: Vector2 = house.centre
		var yaw := float(house.yaw)
		var half: Vector2 = house.half
		var front: Vector2 = house.front
		var forward := Vector2(sin(yaw), cos(yaw))
		var across := Vector2(cos(yaw), -sin(yaw))
		# the side the house faces: the model axis most in line with its front
		var axes := [[forward, half.y, half.x, half.y], [-forward, half.y, half.x, half.y], [across, half.x, half.y, half.x], [-across, half.x, half.y, half.x]]
		var best := {}
		for axis in axes:
			var outward: Vector2 = (axis as Array)[0]
			var score := outward.dot(front)
			if best.is_empty() or score > float(best.score):
				best = {"score": score, "outward": outward, "toward_wall": float((axis as Array)[1]), "width": float((axis as Array)[2]) * 2.0, "depth": float((axis as Array)[3]) * 2.0}
		var outward: Vector2 = best.outward
		var depth := float(best.depth) + 3.0
		var run := float(best.width) + 3.0
		var p: Vector2 = centre + outward * (float(best.toward_wall) + 1.5)
		var ground := Ground.terrain(p)
		if not LandMask.is_land(p, 0.6) or ground > 0.1 or ground < -0.5:
			continue
		var fence_yaw := atan2(outward.x, outward.y)
		var origin := Vector3(p.x, 0.0, p.y)
		if not fence_footprint_ok(origin, fence_yaw, run, depth):
			continue
		found.append({"origin": origin, "yaw": fence_yaw, "ground": ground, "hint": walk_distance(p), "run": run, "depth": depth, "closed": true})
	return found


## A building's own bounds in its own frame (so a house turned at an angle is measured along its walls, not along the map's axes).
static func _local_bounds(node: Node3D, min_height := 0.0) -> AABB:
	var inverse := node.global_transform.affine_inverse()
	var low := Vector3(INF, INF, INF)
	var high := Vector3(-INF, -INF, -INF)
	for mesh_node in node.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_node as MeshInstance3D
		if mesh.mesh == null or not mesh.visible or str(mesh.name).begins_with("InteriorWindow"):
			continue
		if min_height <= 0.0:
			var box := mesh.get_aabb()
			for corner in 8:
				var p := inverse * (mesh.global_transform * (box.position + box.size * Vector3(float(corner & 1), float((corner >> 1) & 1), float((corner >> 2) & 1))))
				low = low.min(p)
				high = high.max(p)
			continue
		# only the body of the building: the vertices above `min_height` (the driveway, lawn and paving of a house model lie flat on the ground)
		for surface in mesh.mesh.get_surface_count():
			var arrays := mesh.mesh.surface_get_arrays(surface)
			if arrays.is_empty() or arrays[Mesh.ARRAY_VERTEX] == null:
				continue
			for vertex in arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array:
				var p := inverse * (mesh.global_transform * vertex)
				if p.y >= min_height:
					low = low.min(p)
					high = high.max(p)
	if low.x == INF:
		return AABB()
	return AABB(low, high - low)


## The middle of the flat pieces of a house model (driveway, lawn, paving), in the model's own frame: the side of the house they lie on is its front.
static func _flat_centroid(node: Node3D) -> Vector3:
	var inverse := node.global_transform.affine_inverse()
	var sum := Vector3.ZERO
	var count := 0
	for mesh_node in node.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_node as MeshInstance3D
		if mesh.mesh == null or not mesh.visible or str(mesh.name).begins_with("InteriorWindow"):
			continue
		for surface in mesh.mesh.get_surface_count():
			var arrays := mesh.mesh.surface_get_arrays(surface)
			if arrays.is_empty() or arrays[Mesh.ARRAY_VERTEX] == null:
				continue
			for vertex in arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array:
				var p := inverse * (mesh.global_transform * vertex)
				if p.y < 0.3:
					sum += p
					count += 1
	return sum / float(maxi(count, 1))


## How far the flat ground pieces of a house model (driveway, lawn) reach past the body's four walls in the model's frame: (+X, -X, +Z, -Z).
static func _flat_reach(node: Node3D, body: AABB) -> Vector4:
	var inverse := node.global_transform.affine_inverse()
	var out := Vector4(-INF, -INF, -INF, -INF)
	for mesh_node in node.find_children("*", "MeshInstance3D", true, false):
		var mesh := mesh_node as MeshInstance3D
		if mesh.mesh == null or not mesh.visible or str(mesh.name).begins_with("InteriorWindow"):
			continue
		for surface in mesh.mesh.get_surface_count():
			var arrays := mesh.mesh.surface_get_arrays(surface)
			if arrays.is_empty() or arrays[Mesh.ARRAY_VERTEX] == null:
				continue
			for vertex in arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array:
				var p := inverse * (mesh.global_transform * vertex)
				if p.y < 0.3:
					out.x = maxf(out.x, p.x - body.end.x)
					out.y = maxf(out.y, body.position.x - p.x)
					out.z = maxf(out.z, p.z - body.end.z)
					out.w = maxf(out.w, body.position.z - p.z)
	return out
