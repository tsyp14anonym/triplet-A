class_name WorldFootprints
extends RefCounted

## Ground footprints of what stands in the city: an oriented rectangle in a node's own frame, found from the meshes it draws
## (parts that hang overhead are left out: a signal's arm or a lamp's head stands in nobody's way), and the plain geometry on
## those rectangles. Used by WorldSanitizer and by tests/audit_world_overlaps.gd.

const OVERHEAD := 2.6


static func footprint(node: Node3D, overhead: float = OVERHEAD) -> Dictionary:
	## {poly: PackedVector2Array (4 world points), low: float, high: float}, or {} when the node draws nothing.
	var inverse := node.global_transform.affine_inverse()
	var low := Vector3(INF, INF, INF)
	var high := Vector3(-INF, -INF, -INF)
	var found := false
	var parts: Array = [node]
	parts.append_array(node.find_children("*", "MeshInstance3D", true, false))
	for value in parts:
		var mesh_instance := value as MeshInstance3D
		if mesh_instance == null or mesh_instance.mesh == null or not mesh_instance.visible:
			continue
		var box := mesh_instance.get_aabb()
		var part_low := INF
		for i in 8:
			var corner: Vector3 = mesh_instance.global_transform * (box.position + box.size * Vector3(i & 1, (i >> 1) & 1, (i >> 2) & 1))
			part_low = minf(part_low, corner.y)
		if part_low > overhead and mesh_instance != node:
			continue
		for i in 8:
			var corner: Vector3 = mesh_instance.global_transform * (box.position + box.size * Vector3(i & 1, (i >> 1) & 1, (i >> 2) & 1))
			var local: Vector3 = inverse * corner
			low = Vector3(minf(low.x, local.x), minf(low.y, local.y), minf(low.z, local.z))
			high = Vector3(maxf(high.x, local.x), maxf(high.y, local.y), maxf(high.z, local.z))
			found = true
	if not found:
		return {}
	var poly := PackedVector2Array()
	for corner in [Vector3(low.x, 0, low.z), Vector3(high.x, 0, low.z), Vector3(high.x, 0, high.z), Vector3(low.x, 0, high.z)]:
		var world: Vector3 = node.global_transform * corner
		poly.append(Vector2(world.x, world.z))
	var world_low: Vector3 = node.global_transform * Vector3(0, low.y, 0)
	var scale_y: float = node.global_transform.basis.get_scale().y
	return {"poly": poly, "low": world_low.y, "high": world_low.y + (high.y - low.y) * scale_y}


static func point_poly(p: Vector3, half: float) -> PackedVector2Array:
	return PackedVector2Array([Vector2(p.x - half, p.z - half), Vector2(p.x + half, p.z - half), Vector2(p.x + half, p.z + half), Vector2(p.x - half, p.z + half)])


static func area_of(poly: PackedVector2Array) -> float:
	var total := 0.0
	for i in poly.size():
		total += poly[i].cross(poly[(i + 1) % poly.size()])
	return absf(total) * 0.5


static func overlap_area(a: PackedVector2Array, b: PackedVector2Array) -> float:
	var total := 0.0
	for piece in Geometry2D.intersect_polygons(a, b):
		total += area_of(piece)
	return total


static func bounds_of(poly: PackedVector2Array) -> Rect2:
	var rect := Rect2(poly[0], Vector2.ZERO)
	for p in poly:
		rect = rect.expand(p)
	return rect


static func shifted(poly: PackedVector2Array, delta: Vector2) -> PackedVector2Array:
	var result := PackedVector2Array()
	for p in poly:
		result.append(p + delta)
	return result


static func hits_carriageway(layout: CityLayout, poly: PackedVector2Array) -> bool:
	## Whether any point of the footprint lies on a street's asphalt or in a junction box.
	var steps := 6
	for ix in steps + 1:
		var left := poly[0].lerp(poly[3], float(ix) / float(steps))
		var right := poly[1].lerp(poly[2], float(ix) / float(steps))
		for iz in steps + 1:
			if layout.in_carriageway(left.lerp(right, float(iz) / float(steps))):
				return true
	return false


static func hits_road_band(layout: CityLayout, poly: PackedVector2Array) -> bool:
	## Whether any point of the footprint is inside a street's road band: the asphalt, its kerb and the strip beside the kerb
	## that traffic, plough and pull-out space need (CityLayout.traffic_clearance < 0), or a junction box.
	var steps := 6
	for ix in steps + 1:
		var left := poly[0].lerp(poly[3], float(ix) / float(steps))
		var right := poly[1].lerp(poly[2], float(ix) / float(steps))
		for iz in steps + 1:
			if layout.traffic_clearance(left.lerp(right, float(iz) / float(steps))) < 0.0:
				return true
	return false
