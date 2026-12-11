extends RefCounted

## Street furniture laid out by rules, not scattered. Every block is ringed by a
## footpath whose kerb is 40 m from the block centre. Furniture follows the kerb:
## seating comes in pairs with a bin at the end and planters flanking it, hydrants sit
## a few metres before the corners, cabinets and bike racks stand where people can
## reach them from the path. Each piece faces the footpath, is aligned to the edge,
## stands on the pavement and is rejected if it touches a building, the road or
## another piece.

const PropFactory := preload("res://scripts/props/prop_factory.gd")
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")

const PAVEMENT_Y := 0.16
const BLOCK_PITCH := 95.0
const BLOCK_ORIGIN := -142.5
const KERB := 40.0
const PIECE_GAP := 0.25

## (kind, distance of the piece's centre from the block centre line, along-edge offset,
## front direction: "in" = toward the footpath/building, "out" = toward the road)
const AMENITY_SIDE := [
	["bench", 39.45, -11.0, "in"], ["trash", 39.55, -9.1, "in"], ["planter", 39.35, -14.2, "in"],
	["bench", 39.45, 11.0, "in"], ["trash", 39.55, 13.0, "in"],
	["planter", 39.35, 19.5, "in"],
	["drinking_fountain", 39.5, 2.0, "in"], ["vending_machine", 39.4, -21.0, "in"],
	["picnic_table", 35.2, 25.0, "out"],
]
const UTILITY_SIDE := [
	["hydrant", 39.6, -31.0, "in"], ["power", 39.45, 23.0, "in"], ["trash", 39.55, 6.0, "in"],
	["bicycle", 39.3, -9.0, "in"], ["bicycle", 39.3, -3.6, "in"],
	["parking_meter", 39.75, -22.0, "in"], ["parking_meter", 39.75, -16.0, "in"],
	["payphone", 39.45, 14.0, "in"], ["sandwich_board", 36.4, 10.0, "out"], ["market_counter", 36.2, -1.5, "out"],
]

## Pieces that only make sense in front of a building (a counter or a cart needs a shop, a phone box a wall, a cabinet a building to
## serve): the gap in metres allowed between the piece and the nearest building. A piece with none that close is not put out.
const NEEDS_BUILDING := {"market_counter": [1.5, 14.0], "sandwich_board": [1.0, 12.0], "vending_machine": [1.0, 14.0],
	"payphone": [1.0, 14.0], "power": [1.0, 16.0]}


static func _building_gap(bounds: AABB, buildings: Array[AABB]) -> float:
	var best := INF
	for building in buildings:
		var dx := maxf(maxf(building.position.x - bounds.end.x, 0.0), bounds.position.x - building.end.x)
		var dz := maxf(maxf(building.position.z - bounds.end.z, 0.0), bounds.position.z - building.end.z)
		best = minf(best, dx * dx + dz * dz)
	return sqrt(best)


static func populate(tree: SceneTree, parent: Node3D, buildings: Array[AABB]) -> Dictionary:
	for old in tree.get_nodes_in_group("urban_props"):
		if old is Node:
			(old as Node).queue_free()
	var placed: Array[AABB] = []
	var report := {"placed": 0, "rejected": 0, "by_kind": {}}
	var blocks := WalkBlocks.get_blocks().blocks
	var layout := CityLayout.get_layout()
	var names := blocks.keys()
	names.sort()
	for block_seed in names.size():
		var block: Dictionary = blocks[names[block_seed]]
		var walk: PackedVector2Array = block.walk
		var centroid := Vector2((block.centre as Vector3).x, (block.centre as Vector3).z)
		var perimeter := _perimeter(walk)
		if perimeter < 40.0:
			continue
		for side in 4:
			# The middle of the block's N, E, S and W side along the footpath ring, as the old layout had it.
			var mid_point := Vector2((block.ring[2 * side] as Vector3).x, (block.ring[2 * side] as Vector3).z)
			var mid := _distance_along(walk, mid_point)
			var amenity := (side + block_seed) % 2 == 0
			var layout_rows := AMENITY_SIDE if amenity else UTILITY_SIDE
			var mirror := 1.0 if ((block_seed + side) / 2) % 2 == 0 else -1.0
			for entry in layout_rows:
				var kind := str(entry[0])
				var piece := PropFactory.build(kind)
				if piece == null:
					continue
				var along := fposmod(mid + float(entry[2]) * mirror, perimeter)
				var base := _point_along(walk, along)
				var ahead := _point_along(walk, fposmod(along + 1.0, perimeter))
				var tangent := (ahead - base).normalized()
				var inward := Vector2(-tangent.y, tangent.x)
				if inward.dot(centroid - base) < 0.0:
					inward = -inward
				var at := base + inward * (KERB - float(entry[1]) + 1.35)   # a stride and a half off the walking line
				var position := Vector3(at.x, PAVEMENT_Y, at.y)
				var front_2d := -inward if str(entry[3]) == "out" else inward
				var front := Vector3(front_2d.x, 0.0, front_2d.y)
				piece.name = "Street_%s_%d_%s" % [kind, block_seed * 4 + side, str(int(entry[2]))]
				piece.add_to_group("urban_props")
				piece.set_meta("urban_prop_kind", kind)
				parent.add_child(piece)
				piece.global_position = position
				piece.rotation.y = atan2(front.x, front.z)
				var bounds := CitySpatialSafety.world_bounds(piece)
				if bounds.size == Vector3.ZERO or layout.reserved_near(at, 6.0) or layout.in_island(at) or _blocked(bounds, buildings, placed):
					piece.queue_free()
					report.rejected = int(report.rejected) + 1
					continue
				if NEEDS_BUILDING.has(kind):
					var allowed := NEEDS_BUILDING[kind] as Array
					var gap := _building_gap(bounds, buildings)
					if gap < float(allowed[0]) or gap > float(allowed[1]):
						piece.queue_free()
						report.rejected = int(report.rejected) + 1
						continue
				placed.append(bounds)
				piece.set_meta("collision_safe_placement", true)
				report.placed = int(report.placed) + 1
				var by_kind := report.by_kind as Dictionary
				by_kind[kind] = int(by_kind.get(kind, 0)) + 1
	return report

static func _blocked(bounds: AABB, buildings: Array[AABB], placed: Array[AABB]) -> bool:
	if CitySpatialSafety.overlaps_road(bounds, 0.05):
		return true
	for building in buildings:
		if CitySpatialSafety.horizontal_intersects(bounds, building, 0.15):
			return true
	for other in placed:
		if CitySpatialSafety.horizontal_intersects(bounds, other, PIECE_GAP):
			return true
	return false

## Smart-city devices (street lights, sensors) register after the furniture exists, so a second
## pass removes any piece that ended up inside one.
static func prune_device_overlaps(tree: SceneTree) -> int:
	var removed := 0
	var devices: Array[AABB] = []
	for value in tree.get_nodes_in_group("smart_city_devices"):
		if value is Node3D and (value as Node3D).visible:
			var box := CitySpatialSafety.world_bounds(value as Node3D)
			if box.size != Vector3.ZERO:
				devices.append(box)
	for piece in tree.get_nodes_in_group("urban_props"):
		if not piece is Node3D or (piece as Node3D).is_queued_for_deletion():
			continue
		var box := CitySpatialSafety.world_bounds(piece as Node3D)
		for device in devices:
			if CitySpatialSafety.horizontal_intersects(box, device, 0.2):
				(piece as Node3D).queue_free()
				removed += 1
				break
	return removed


static func _perimeter(path: PackedVector2Array) -> float:
	var total := 0.0
	for i in path.size():
		total += path[i].distance_to(path[(i + 1) % path.size()])
	return total


static func _distance_along(path: PackedVector2Array, point: Vector2) -> float:
	## Distance along the closed path to the path point nearest ``point``.
	var best := INF
	var best_distance := 0.0
	var walked := 0.0
	for i in path.size():
		var a := path[i]
		var b := path[(i + 1) % path.size()]
		var nearest := Geometry2D.get_closest_point_to_segment(point, a, b)
		var gap := nearest.distance_to(point)
		if gap < best:
			best = gap
			best_distance = walked + a.distance_to(nearest)
		walked += a.distance_to(b)
	return best_distance


static func _point_along(path: PackedVector2Array, distance: float) -> Vector2:
	var walked := 0.0
	for i in path.size():
		var a := path[i]
		var b := path[(i + 1) % path.size()]
		var length := a.distance_to(b)
		if distance <= walked + length:
			return a.lerp(b, (distance - walked) / maxf(length, 0.0001))
		walked += length
	return path[0]
