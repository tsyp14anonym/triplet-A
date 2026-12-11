class_name WalkBlocks
extends RefCounted

## The sixteen city blocks the citizens live and work around (named r1c1 .. r4c4 like the original 4 x 4 core), found
## in the real street network: contiguous blocks of the street grid (faces of the road graph) in the regular part of the
## city. Each block has a walking ring of eight points along its pavement (0 north side, 1 north-east corner, 2 east side,
## 3 south-east corner, 4 south side, 5 south-west corner, 6 west side, 7 north-west corner), exactly the node layout the
## citizen planner uses, and links to the blocks across each street.

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")
const WALK_FROM_CENTRELINE := 9.5
const MIN_AREA := 3500.0
const MAX_AREA := 26000.0
const BLOCK_COUNT := 16
const CROSS_LINK_DISTANCE := 34.0
const GROUND := 0.16

static var _instance: WalkBlocks

var map: NetMap
## name -> {name, centre (Vector3), ring (Array of 8 Vector3), rect (Rect2), polygon (PackedVector2Array), tangents (Array of 8 Vector3)}
var blocks: Dictionary = {}
## Pairs of "name:index" ring nodes that join two blocks across a street.
var cross_links: Array = []
## Every other block of the city that people can walk round (only the walking line: [Vector3] corners, closed): the streets the
## citizens cross and the places they walk to are not limited to the sixteen blocks that carry their work.
var extra_loops: Array = []
## Crosswalks: [Vector3 on one pavement, Vector3 on the other] at the end of every street.
var crossings: Array = []


static func get_blocks() -> WalkBlocks:
	if _instance == null:
		_instance = WalkBlocks.new()
		_instance._build()
	return _instance


static func reset() -> void:
	_instance = null


func _build() -> void:
	map = NetMap.get_map()
	var faces := _faces()
	var chosen := _choose_spread(faces)
	_name_and_ring(chosen)
	_collect_network(faces, chosen)
	_collect_crossings()


# -- faces of the road graph ------------------------------------------------------------------------------------------
func _road_ids() -> Array:
	var ids: Array = []
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		if str(street.rev) != "" and str(street.rev) < str(edge_id):
			continue
		ids.append(edge_id)
	ids.sort()
	return ids


func _centreline(edge_id: String) -> PackedVector2Array:
	var street: Dictionary = map.streets[edge_id]
	var points: PackedVector2Array = street.pts
	var offset := RoadGeometry.lane_offset_of(street)
	var result := PackedVector2Array()
	for i in points.size():
		var before := points[maxi(i - 1, 0)]
		var after := points[mini(i + 1, points.size() - 1)]
		var heading := (after - before).normalized()
		result.append(points[i] - Vector2(-heading.y, heading.x) * offset)
	return result


func _faces() -> Array:
	var ids := _road_ids()
	# Half-edge h = [road index, forward?]: forward runs from the street's start node to its end node.
	var outgoing: Dictionary = {}
	var polylines: Dictionary = {}
	for index in ids.size():
		var street: Dictionary = map.streets[ids[index]]
		var line := _centreline(ids[index])
		polylines[index] = line
		for forward in [true, false]:
			var node_id := str(street["from"]) if forward else str(street.to)
			var direction := (line[1] - line[0]).normalized() if forward else (line[line.size() - 2] - line[line.size() - 1]).normalized()
			if not outgoing.has(node_id):
				outgoing[node_id] = []
			(outgoing[node_id] as Array).append({"road": index, "forward": forward, "angle": atan2(direction.y, direction.x)})
	for node_id in outgoing:
		(outgoing[node_id] as Array).sort_custom(func(a, b): return a.angle < b.angle)
	var used: Dictionary = {}
	var faces: Array = []
	for start_road in ids.size():
		for start_forward in [true, false]:
			var start_key := "%d:%s" % [start_road, start_forward]
			if used.has(start_key):
				continue
			var polygon := PackedVector2Array()
			var roads: Array = []
			var road: int = start_road
			var forward: bool = start_forward
			var guard := 0
			var closed := false
			while guard < 400:
				guard += 1
				var key := "%d:%s" % [road, forward]
				if used.has(key) and key != start_key:
					break
				used[key] = true
				roads.append(road)
				var line: PackedVector2Array = polylines[road]
				if forward:
					for p in line:
						polygon.append(p)
				else:
					for i in range(line.size() - 1, -1, -1):
						polygon.append(line[i])
				var street: Dictionary = map.streets[ids[road]]
				var arrive_node := str(street.to) if forward else str(street["from"])
				polygon.append((map.nodes[arrive_node].pos as Vector2))
				# Next half-edge: the first one clockwise from the way back.
				var options: Array = outgoing[arrive_node]
				var back_index := -1
				for i in options.size():
					if int(options[i].road) == road and bool(options[i].forward) != forward:
						back_index = i
						break
				if back_index < 0 or options.size() < 2:
					break
				var next: Dictionary = options[(back_index - 1 + options.size()) % options.size()]
				road = int(next.road)
				forward = bool(next.forward)
				if "%d:%s" % [road, forward] == start_key:
					closed = true
					break
			if not closed or polygon.size() < 4:
				continue
			var area := _signed_area(polygon)
			faces.append({"polygon": polygon, "area": area, "roads": roads})
	return faces


func _signed_area(polygon: PackedVector2Array) -> float:
	var area := 0.0
	for i in polygon.size():
		area += polygon[i].cross(polygon[(i + 1) % polygon.size()])
	return area * 0.5


# -- choosing blocks --------------------------------------------------------------------------------------------------
func _usable(face: Dictionary) -> bool:
	var area := absf(float(face.area))
	if area < MIN_AREA or area > MAX_AREA:
		return false
	var polygon: PackedVector2Array = face.polygon
	var perimeter := 0.0
	for i in polygon.size():
		perimeter += polygon[i].distance_to(polygon[(i + 1) % polygon.size()])
	if 2.0 * area / maxf(perimeter, 1.0) < 30.0:
		return false  # a sliver between two streets: no room for the footpath and what stands on it
	var centroid := Vector2.ZERO
	for p in polygon:
		centroid += p
	centroid /= float(polygon.size())
	face["centroid"] = centroid
	var layout := CityLayout.get_layout()
	if layout.zone_at(centroid) == "medina":
		return false
	if absf(centroid.x) > map.half.x - 150.0 or absf(centroid.y) > map.half.y - 150.0:
		return false
	# The block is compact (buildings stand at least 12 m from every street's centre line, so the 9.5 m walking line is
	# clear on any kind of street).
	var bounds := Rect2(polygon[0], Vector2.ZERO)
	for p in polygon:
		bounds = bounds.expand(p)
	if bounds.size.x > 260.0 or bounds.size.y > 260.0:
		return false
	# The walking loop must exist and keep clear of station aprons and reservoir parcels.
	var block := _make_block("probe", face)
	if block.is_empty():
		return false
	var walk: PackedVector2Array = block.walk
	for i in walk.size():
		var a := walk[i]
		var b := walk[(i + 1) % walk.size()]
		var steps := maxi(1, ceili(a.distance_to(b) / 8.0))
		for step in steps + 1:
			if layout.reserved_near(a.lerp(b, float(step) / float(steps)), 5.0):
				return false
	return true


func _choose_cluster(faces: Array) -> Array:
	var usable: Array = []
	for face in faces:
		# Interior faces are traced the same way round; the outer face has the opposite sign and is huge.
		if _usable(face):
			usable.append(face)
	if usable.size() < BLOCK_COUNT:
		push_error("WalkBlocks: only %d usable blocks" % usable.size())
	# Greedy growth: the first block is the one nearest the central square, then always the usable block closest to
	# the cluster so far (the blocks stay contiguous).
	var layout := CityLayout.get_layout()
	var target := layout.square
	usable.sort_custom(func(a, b): return (a.centroid as Vector2).distance_to(target) < (b.centroid as Vector2).distance_to(target))
	var cluster: Array = []
	var seed_face: Dictionary = usable[0]
	cluster.append(seed_face)
	usable.remove_at(0)
	while cluster.size() < BLOCK_COUNT and not usable.is_empty():
		var best_index := 0
		var best_distance := INF
		for index in usable.size():
			var face: Dictionary = usable[index]
			var nearest := INF
			for member in cluster:
				nearest = minf(nearest, (face.centroid as Vector2).distance_to(member.centroid))
			# Prefer the block nearest the cluster centre of mass, so the cluster stays compact.
			var mass := Vector2.ZERO
			for member in cluster:
				mass += member.centroid
			mass /= float(cluster.size())
			var score := nearest + 0.25 * (face.centroid as Vector2).distance_to(mass)
			if score < best_distance:
				best_distance = score
				best_index = index
		cluster.append(usable[best_index])
		usable.remove_at(best_index)
	return cluster


# -- rings ------------------------------------------------------------------------------------------------------------
func _name_and_ring(cluster: Array) -> void:
	# Sort into a 4 x 4 arrangement: four rows by depth (z), each row west to east.
	cluster.sort_custom(func(a, b): return (a.centroid as Vector2).y < (b.centroid as Vector2).y)
	for row in 4:
		var row_faces: Array = cluster.slice(row * 4, row * 4 + 4)
		row_faces.sort_custom(func(a, b): return (a.centroid as Vector2).x < (b.centroid as Vector2).x)
		for column in 4:
			if column >= row_faces.size():
				continue
			var face: Dictionary = row_faces[column]
			var name := "r%dc%d" % [row + 1, column + 1]
			var block := _make_block(name, face)
			if not block.is_empty():
				blocks[name] = block


func _make_block(name: String, face: Dictionary) -> Dictionary:
	var polygon: PackedVector2Array = face.polygon
	var inset := Geometry2D.offset_polygon(polygon, -WALK_FROM_CENTRELINE if float(face.area) > 0.0 else WALK_FROM_CENTRELINE, Geometry2D.JOIN_MITER)
	var walk := PackedVector2Array()
	var best_area := 0.0
	for candidate in inset:
		var area := absf(_signed_area(candidate))
		if area > best_area:
			best_area = area
			walk = candidate
	if walk.size() < 4:
		return {}
	var centroid: Vector2 = face.centroid
	# Four corners: the vertex farthest from the centre, the one farthest from it, then the farthest on each side of
	# the line between them.
	var first := _farthest(walk, centroid)
	var third := _farthest_from_point(walk, walk[first])
	var line_a := walk[first]
	var line_b := walk[third]
	var side_best := [-1, -1]
	var side_distance := [0.0, 0.0]
	for i in walk.size():
		var signed := (walk[i] - line_a).cross((line_b - line_a).normalized())
		var side := 0 if signed > 0.0 else 1
		if absf(signed) > float(side_distance[side]):
			side_distance[side] = absf(signed)
			side_best[side] = i
	if int(side_best[0]) < 0 or int(side_best[1]) < 0:
		return {}
	var corner_points: Array = [walk[first], walk[int(side_best[0])], walk[third], walk[int(side_best[1])]]
	# Order the corners clockwise (x east, z south: increasing angle) starting with the north-west one.
	corner_points.sort_custom(func(a, b): return (a - centroid).angle() < (b - centroid).angle())
	var start := 0
	var best := INF
	for i in 4:
		var score := ((corner_points[i] as Vector2) - centroid).dot(Vector2(-1.0, -1.0).normalized())
		score = -score
		if score < best:
			best = score
			start = i
	var ordered: Array = []
	for i in 4:
		ordered.append(corner_points[(start + i) % 4])
	# ordered: NW, NE, SE, SW (clockwise on screen). Ring order: 0 N-mid, 1 NE, 2 E-mid, 3 SE, 4 S-mid, 5 SW, 6 W-mid, 7 NW.
	var nw: Vector2 = ordered[0]
	var ne: Vector2 = ordered[1]
	var se: Vector2 = ordered[2]
	var sw: Vector2 = ordered[3]
	var ring2d := [
		_side_middle(walk, nw, ne), ne, _side_middle(walk, ne, se), se,
		_side_middle(walk, se, sw), sw, _side_middle(walk, sw, nw), nw,
	]
	var ring: Array = []
	for p in ring2d:
		ring.append(Vector3(p.x, GROUND, p.y))
	var tangents: Array = []
	var side_pairs := [[nw, ne], null, [ne, se], null, [se, sw], null, [sw, nw], null]
	for i in 8:
		if side_pairs[i] == null:
			tangents.append(Vector3.RIGHT)
		else:
			var d: Vector2 = ((side_pairs[i][1] as Vector2) - (side_pairs[i][0] as Vector2)).normalized()
			tangents.append(Vector3(d.x, 0.0, d.y))
	var bounds := Rect2(polygon[0], Vector2.ZERO)
	for p in polygon:
		bounds = bounds.expand(p)
	return {"name": name, "centre": Vector3(centroid.x, GROUND, centroid.y), "ring": ring, "tangents": tangents, "rect": bounds, "polygon": polygon, "walk": walk, "via": _via_points(walk, ring2d)}


func _via_points(walk: PackedVector2Array, ring2d: Array) -> Array:
	## For each of the eight ring links, the corners of the walking line between its two ends: a block whose sides bend must
	## be walked along its pavement, not across its middle (the straight chord between two ring points).
	var count := walk.size()
	var cumulative := PackedFloat32Array([0.0])
	for i in count:
		cumulative.append(cumulative[i] + walk[i].distance_to(walk[(i + 1) % count]))
	var perimeter: float = cumulative[count]
	var params: Array = []
	for point in ring2d:
		var best := INF
		var best_s := 0.0
		for i in count:
			var nearest := Geometry2D.get_closest_point_to_segment(point, walk[i], walk[(i + 1) % count])
			var gap := nearest.distance_to(point)
			if gap < best:
				best = gap
				best_s = cumulative[i] + walk[i].distance_to(nearest)
		params.append(best_s)
	var forward := 0.0
	var backward := 0.0
	for i in params.size():
		forward += fposmod(float(params[(i + 1) % params.size()]) - float(params[i]), perimeter)
		backward += fposmod(float(params[i]) - float(params[(i + 1) % params.size()]), perimeter)
	var direction := 1.0 if absf(forward - perimeter) <= absf(backward - perimeter) else -1.0
	var result: Array = []
	for i in params.size():
		var start: float = params[i]
		var finish: float = params[(i + 1) % params.size()]
		var length := fposmod((finish - start) * direction, perimeter)
		var between: Array = []
		for k in count:
			var offset := fposmod((cumulative[k] - start) * direction, perimeter)
			if offset > 0.6 and offset < length - 0.6:
				between.append([offset, Vector3(walk[k].x, GROUND, walk[k].y)])
		between.sort_custom(func(a, b): return float(a[0]) < float(b[0]))
		var points: Array = []
		for item in between:
			points.append(item[1])
		result.append(points)
	return result


func _farthest(points: PackedVector2Array, from: Vector2) -> int:
	var best := 0
	var best_distance := -1.0
	for i in points.size():
		var distance := points[i].distance_to(from)
		if distance > best_distance:
			best_distance = distance
			best = i
	return best


func _farthest_from_point(points: PackedVector2Array, from: Vector2) -> int:
	return _farthest(points, from)


func _side_middle(walk: PackedVector2Array, a: Vector2, b: Vector2) -> Vector2:
	## The point of the walking loop halfway (by arc length) between two of its corners, along the shorter way round.
	var index_a := walk.find(a)
	var index_b := walk.find(b)
	if index_a < 0 or index_b < 0:
		return (a + b) * 0.5
	var forward := PackedVector2Array()
	var i := index_a
	while true:
		forward.append(walk[i])
		if i == index_b:
			break
		i = (i + 1) % walk.size()
	var backward := PackedVector2Array()
	i = index_a
	while true:
		backward.append(walk[i])
		if i == index_b:
			break
		i = (i - 1 + walk.size()) % walk.size()
	var path := forward if _length(forward) <= _length(backward) else backward
	return _at_half(path)


func _length(path: PackedVector2Array) -> float:
	var total := 0.0
	for i in path.size() - 1:
		total += path[i].distance_to(path[i + 1])
	return total


func _at_half(path: PackedVector2Array) -> Vector2:
	var half := _length(path) * 0.5
	for i in path.size() - 1:
		var span := path[i].distance_to(path[i + 1])
		if half <= span:
			return path[i].lerp(path[i + 1], half / maxf(span, 0.001))
		half -= span
	return path[path.size() - 1]


# -- links ------------------------------------------------------------------------------------------------------------
func _choose_spread(faces: Array) -> Array:
	## The sixteen blocks that carry the citizens' work are spread over the whole built-up area (farthest-point sampling over the
	## usable blocks), not gathered round the square: every part of the city has people in it.
	var usable: Array = []
	for face in faces:
		if _usable(face):
			usable.append(face)
	if usable.size() < BLOCK_COUNT:
		push_error("WalkBlocks: only %d usable blocks" % usable.size())
	var layout := CityLayout.get_layout()
	var middle := NetMap.get_map().city_rect.get_center()
	usable.sort_custom(func(a, b): return (a.centroid as Vector2).distance_to(middle) < (b.centroid as Vector2).distance_to(middle))
	var chosen: Array = []
	if usable.is_empty():
		return chosen
	chosen.append(usable[0])
	usable.remove_at(0)
	while chosen.size() < BLOCK_COUNT and not usable.is_empty():
		var best_index := 0
		var best_gap := -1.0
		for index in usable.size():
			var gap := INF
			for member in chosen:
				gap = minf(gap, ((usable[index] as Dictionary).centroid as Vector2).distance_to((member as Dictionary).centroid))
			if gap > best_gap:
				best_gap = gap
				best_index = index
		chosen.append(usable[best_index])
		usable.remove_at(best_index)
	return chosen


func _collect_network(faces: Array, chosen: Array) -> void:
	## Walking loops of all the other blocks (inset from the street centre lines like the sixteen).
	for face in faces:
		if chosen.has(face):
			continue
		var area := absf(float(face.area))
		if area < 600.0 or area > 90000.0 or float(face.area) <= 0.0:
			continue
		var polygon: PackedVector2Array = face.polygon
		var inset := Geometry2D.offset_polygon(polygon, -WALK_FROM_CENTRELINE if float(face.area) > 0.0 else WALK_FROM_CENTRELINE, Geometry2D.JOIN_MITER)
		var walk := PackedVector2Array()
		var best_area := 0.0
		for candidate in inset:
			var candidate_area := absf(_signed_area(candidate))
			if candidate_area > best_area:
				best_area = candidate_area
				walk = candidate
		if walk.size() < 3:
			continue
		var loop: Array = []
		for p in walk:
			loop.append(Vector3(p.x, GROUND, p.y))
		extra_loops.append(loop)


func _collect_crossings() -> void:
	## A crosswalk across every street at both its ends, a few metres before the junction: from the pavement on one side to the
	## pavement on the other.
	for edge_id in _road_ids():
		var street: Dictionary = map.streets[edge_id]
		var length := float(street.len)
		if length < 24.0:
			continue
		var edge := RoadGeometry.parse_edge(str(edge_id))
		var reach := float(edge.kerb) + 1.3
		for s in [5.0, length - 5.0]:
			var centre := RoadGeometry.centreline_point(edge, s)
			var right := RoadGeometry.right_at(edge, s)
			crossings.append([Vector3(centre.x, GROUND, centre.z) - right * reach, Vector3(centre.x, GROUND, centre.z) + right * reach])


func _link_blocks() -> void:
	var names := blocks.keys()
	names.sort()
	for i in names.size():
		for j in range(i + 1, names.size()):
			var a: Dictionary = blocks[names[i]]
			var b: Dictionary = blocks[names[j]]
			var candidates: Array = []
			for ia in 8:
				for ib in 8:
					var distance := (a.ring[ia] as Vector3).distance_to(b.ring[ib])
					if distance < CROSS_LINK_DISTANCE:
						candidates.append([distance, "%s:%d" % [names[i], ia], "%s:%d" % [names[j], ib]])
			candidates.sort_custom(func(x, y): return x[0] < y[0])
			var used_a := {}
			var used_b := {}
			for candidate in candidates:
				if used_a.has(candidate[1]) or used_b.has(candidate[2]) or cross_links.size() > 400:
					continue
				used_a[candidate[1]] = true
				used_b[candidate[2]] = true
				cross_links.append([candidate[1], candidate[2]])
				if used_a.size() >= 3:
					break


# -- queries ----------------------------------------------------------------------------------------------------------
func centre_of(block_name: String, y: float) -> Vector3:
	var block: Dictionary = blocks.get(block_name, {})
	if block.is_empty():
		return Vector3.ZERO
	var centre: Vector3 = block.centre
	return Vector3(centre.x, y, centre.z)


func ring_point(block_name: String, index: int) -> Vector3:
	var block: Dictionary = blocks.get(block_name, {})
	return (block.ring as Array)[index] if not block.is_empty() else Vector3.ZERO


func tangent_of(block_name: String, index: int) -> Vector3:
	var block: Dictionary = blocks.get(block_name, {})
	return (block.tangents as Array)[index] if not block.is_empty() else Vector3.RIGHT


func rect_at(world_point: Vector3) -> Rect2:
	## The ground area of the block a point belongs to (a fixed square around it when it is outside every block).
	for block in blocks.values():
		var rect: Rect2 = block.rect
		if rect.has_point(Vector2(world_point.x, world_point.z)):
			return rect
	return Rect2(world_point.x - 47.5, world_point.z - 47.5, 95.0, 95.0)
