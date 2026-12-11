extends Node
## The city's hard physical rule: nothing a person is made of may be inside anything solid. Movement code (walking, work approach,
## avoidance, animation root motion, the lab bodies) chooses where people go; this node runs after all of it, every frame, and
## takes every person out of whatever they ended up inside, along the shortest way out. It is the last word, so a bug upstream
## can show up as a person sliding along a wall, but never as a person standing in one.
##
## Solid things: building footprints, trees, poles, street furniture, job props (the lab's too, by their collision boxes),
## road vehicles, and other people. People: citizens, the lab bodies that stand in for them at a work site, responder crews.
##
## `audit()` is the same test without the push, for the tests: it lists every person currently inside something.

const BODY_RADIUS := 0.28
const PEOPLE_SEPARATION := 0.52
const CELL := 8.0
const PASSES := 8
const LAB_PROP_RADIUS := 0.12         # how close a lab body may stand to the lab's own props at the end of its approach and while it works (arm's length)
const LAB_PROP_RADIUS_PASSING := 0.22 # ...and while it walks past or away from them: a swinging foot must not cross a leg of the bench
const SKIN := 0.01                     # a person is put this far clear of a solid, so a rounding error never leaves them touching it
const TOLERANCE := 0.004               # the audit ignores overlaps smaller than this
const MAX_PUSH := 4.0                  # one frame never moves a body further than this (a body this deep was placed wrong)
const STEP_HEIGHT := 0.30              # a solid whose top is lower than this above the ground is stepped over (a kerb)

var npc: Node
var incidents: Node
var enabled := true
var stats := {"frames": 0, "pushes": 0, "max_push": 0.0, "bodies": 0, "worst": {}}
## Counted before the push, by what the person was inside and who moved them there (for the tests).
var found_inside := {}
## Per solid and person, only the meaningful overlaps (deeper than 2 cm): what the movement code systematically puts people into.
var offenders := {}
## Overlaps still present after the solve (person inside solid -> deepest overlap in metres). Always empty when the guard works.
var residual := {}

var _circles: Array = []               # [Vector2 centre, radius, label]
var _rects: Array = []                 # [Rect2 (x, z), label]
var _obbs: Array = []                  # oriented boxes ({centre: Vector3, yaw, length, width, label}): fences, frames, anything turned to the site
var _grid := {}                        # Vector2i cell -> {"c": [indices], "r": [indices], "o": [indices]}: each solid is listed in every cell a person touching it can stand in
const REACH_MARGIN := 1.0              # more than any person's radius plus skin: a solid is listed in the cells within this of its outline
var _built_for := -1
var _next_rebuild_msec := 0


func setup(npc_node: Node) -> void:
	name = "PhysicsGuard"
	npc = npc_node
	process_priority = 100000
	process_physics_priority = 100000


## Solved once per drawn frame, after every physics step and every other node's _process (process_priority): that is the position
## the frame shows and the next physics step starts from. Solving after each physics step too did the same work again, and on a
## slow frame Godot runs several physics steps, so the guard's cost grew exactly when the frame could least afford it.
func _process(_delta: float) -> void:
	_solve()
	# What is left after the solve is what the frame is drawn with. Checked every 20th frame, kept for the tests.
	if stats.frames % 20 == 0:
		for entry in audit():
			var key := "%s inside %s" % [str(((entry as Dictionary).node as Node).name), str((entry as Dictionary).label)]
			residual[key] = maxf(float(residual.get(key, 0.0)), float((entry as Dictionary).depth))


func _solve() -> void:
	if not enabled or npc == null:
		return
	_ensure_statics()
	var bodies := _bodies()
	stats.frames += 1
	stats.bodies = bodies.size()
	var vehicles := _vehicle_grid(_vehicles())
	var grid := {}
	for body in bodies:
		var key := _cell_of((body as Node3D).global_position.x, (body as Node3D).global_position.z)
		(grid.get_or_add(key, []) as Array).append(body)
	for body in bodies:
		var node := body as Node3D
		var radius := _radius_of(node)
		var moved := Vector2.ZERO
		var clear := false
		for pass_index in PASSES:
			var here := Vector2(node.global_position.x + moved.x, node.global_position.z + moved.y)
			var push := _push_out(here, radius, vehicles, node, grid, pass_index == 0)
			if push == Vector2.ZERO:
				clear = true
				break
			moved += push
		# Squeezed between two solids the pushes can disagree (the passes ran out with a push left): then the nearest spot that is clear of everything is taken.
		if not clear:
			var settled := Vector2(node.global_position.x + moved.x, node.global_position.z + moved.y)
			if _push_out(settled, radius, vehicles, node, grid) != Vector2.ZERO:
				moved = _free_spot(settled, radius, vehicles, node, grid) - Vector2(node.global_position.x, node.global_position.z)
		if moved != Vector2.ZERO:
			if moved.length() > MAX_PUSH:
				moved = moved.normalized() * MAX_PUSH
			node.global_position += Vector3(moved.x, 0.0, moved.y)
			stats.pushes += 1
			if moved.length() > float(stats.max_push):
				stats.max_push = moved.length()
				stats.worst = {"node": str(node.name), "push": moved.length(), "at": node.global_position}


## The nearest point to `p` (searching outwards in rings) where the disc overlaps nothing; `p` itself when there is none within 2.5 m.
func _free_spot(p: Vector2, radius: float, vehicles: Variant, self_node: Node3D, people_grid: Dictionary) -> Vector2:
	var ring := 0.1
	while ring <= 2.5:
		var steps := maxi(8, int(ring * 40.0))
		for i in steps:
			var angle := TAU * float(i) / float(steps)
			var candidate := p + Vector2(cos(angle), sin(angle)) * ring
			var clear := true
			for entry in _penetrations(candidate, radius, vehicles, self_node, people_grid):
				if float((entry as Dictionary).depth) > TOLERANCE:
					clear = false
					break
			if clear:
				return candidate
		ring += 0.1
	return p


## What every person is inside right now, without moving anyone: [{node, kind, label, depth}].
func audit() -> Array:
	_ensure_statics()
	var report: Array = []
	var bodies := _bodies()
	var vehicles := _vehicle_grid(_vehicles())
	var grid := {}
	for body in bodies:
		(grid.get_or_add(_cell_of((body as Node3D).global_position.x, (body as Node3D).global_position.z), []) as Array).append(body)
	for body in bodies:
		var node := body as Node3D
		var here := Vector2(node.global_position.x, node.global_position.z)
		var found := _penetrations(here, _radius_of(node), vehicles, node, grid)
		for entry in found:
			if float((entry as Dictionary).depth) > TOLERANCE:
				(entry as Dictionary)["node"] = node
				report.append(entry)
	return report


func _radius_of(node: Node3D) -> float:
	return float(node.get_meta("physics_radius", BODY_RADIUS))


## Every person the guard looks after: visible citizens, the lab bodies working in the city and the responder crews.
func _bodies() -> Array:
	var bodies: Array = []
	for value in get_tree().get_nodes_in_group("pedestrians"):
		if value is Node3D and (value as Node3D).visible and (value as Node3D).is_inside_tree():
			bodies.append(value)
	var lab: Node = npc.get("_lab")
	if lab != null:
		for body in (lab.get("_bodies") as Dictionary).values():
			if is_instance_valid(body) and (body as Node3D).visible:
				bodies.append(body)
	var incident_root := _incident_node()
	if incident_root != null:
		var crew := incident_root.get("crew_container") as Node3D
		if crew != null:
			for value in crew.get_children():
				if value is Node3D and (value as Node3D).visible:
					bodies.append(value)
	return bodies


func _incident_node() -> Node:
	if incidents == null or not is_instance_valid(incidents):
		incidents = npc.get_parent().get_node_or_null("Incidents")
	return incidents


func _vehicles() -> Array:
	var incidents := _incident_node()
	if incidents == null or not incidents.has_method("vehicle_boxes"):
		return []
	return incidents.call("vehicle_boxes") as Array


func _cell_of(x: float, z: float) -> Vector2i:
	return Vector2i(floori(x / CELL), floori(z / CELL))


## The cells a solid can be touched from: every cell within `reach` of the rectangle (x0, z0)-(x1, z1).
func _cells_around(x0: float, z0: float, x1: float, z1: float, reach: float) -> Array:
	var cells: Array = []
	for cx in range(floori((x0 - reach) / CELL), floori((x1 + reach) / CELL) + 1):
		for cz in range(floori((z0 - reach) / CELL), floori((z1 + reach) / CELL) + 1):
			cells.append(Vector2i(cx, cz))
	return cells


## Road vehicles by the cells they can be touched from (built once per solve: they move).
func _vehicle_grid(vehicles: Array) -> Dictionary:
	var by_cell := {}
	for vehicle_value in vehicles:
		var vehicle := vehicle_value as Dictionary
		var centre := vehicle.centre as Vector3
		var half := Vector2(float(vehicle.length), float(vehicle.width)).length() * 0.5 + 0.5
		for cell in _cells_around(centre.x - half, centre.z - half, centre.x + half, centre.z + half, REACH_MARGIN):
			(by_cell.get_or_add(cell, []) as Array).append(vehicle)
	return by_cell


func _index_obb(index: int) -> void:
	var box := _obbs[index] as Dictionary
	var centre := box.centre as Vector3
	var half := Vector2(float(box.length), float(box.width)).length() * 0.5 + 0.5
	for cell in _cells_around(centre.x - half, centre.z - half, centre.x + half, centre.z + half, maxf(REACH_MARGIN, LAB_PROP_RADIUS_PASSING + 0.5)):
		(_grid.get_or_add(cell, {"c": [], "r": [], "o": []}).o as Array).append(index)


# ------------------------------------------------------------------------------------------------ the solid things
func _ensure_statics() -> void:
	## The fixed solids are gathered again when the world's own obstacle lists change (props placed, a building collapsed).
	var signature := int((npc.get("_static_obstacles") as Array).size()) * 7919 + int((npc.get("_building_bounds") as Array).size()) * 31 + _lab_prop_count() + _lab_solid_count()
	if signature == _built_for and Time.get_ticks_msec() < _next_rebuild_msec:
		return
	_next_rebuild_msec = Time.get_ticks_msec() + 4000
	if signature == _built_for and not _circles.is_empty():
		return
	_built_for = signature
	_circles.clear()
	_rects.clear()
	_obbs.clear()
	_grid.clear()
	for box in npc.get("_building_bounds") as Array:
		_add_rect(box as AABB, 0.0, "building")
	for obstacle_value in npc.get("_static_obstacles") as Array:
		var obstacle := obstacle_value as Dictionary
		var node: Variant = obstacle.get("node")
		if not is_instance_valid(node) or not (node as Node3D).visible:
			continue
		var kind := str(obstacle.kind)
		if kind in ["tree", "pole"]:
			var at := obstacle.position as Vector3
			_add_circle(Vector2(at.x, at.z), float(obstacle.radius) * (0.55 if kind == "tree" else 0.8), "%s %s" % [kind, str((node as Node3D).name)])
		else:
			_add_rect(obstacle.bounds as AABB, 0.0, "prop %s" % str((node as Node3D).name))
	for obstacle_value in npc.get("_activity_prop_obstacles") as Array:
		var obstacle := obstacle_value as Dictionary
		if is_instance_valid(obstacle.get("node")) and ((obstacle.node as Node3D).visible):
			_add_rect(obstacle.bounds as AABB, 0.0, "job prop %s" % str((obstacle.node as Node3D).name))
	var lab: Node = npc.get("_lab")
	if lab != null and lab.get("world") != null:
		for key in ((lab.world as Node).get("props") as Dictionary):
			var prop := ((lab.world as Node).get("props") as Dictionary)[key] as Node3D
			if not is_instance_valid(prop):
				continue
			for shape_node in prop.find_children("*", "CollisionShape3D", true, false):
				var shape := shape_node as CollisionShape3D
				if shape.disabled or shape.shape == null:
					continue
				if shape.shape is BoxShape3D:
					# a box turned to any yaw is an oriented box, not the bigger axis-aligned one around it
					var size := (shape.shape as BoxShape3D).size
					var basis := shape.global_transform.basis
					var half := Vector2(basis.x.length() * size.x * 0.5, basis.z.length() * size.z * 0.5)
					var heading := atan2(basis.z.x, basis.z.z)
					var top := shape.global_position.y + basis.y.length() * size.y * 0.5
					if top >= STEP_HEIGHT - 0.2:
						var round_shape := str(shape.get_parent().name).contains("Log") or str(shape.get_parent().name).contains("Chopping") or str(shape.name).contains("Log") or str(shape.name).contains("Chopping")
						_obbs.append({"centre": Vector3(shape.global_position.x, 0.0, shape.global_position.z), "yaw": heading, "length": half.y * 2.0, "width": half.x * 2.0, "label": "lab prop %s" % str(key), "round": round_shape})
					continue
				var box := _shape_world_box(shape)
				if box.size != Vector3.ZERO:
					_add_rect(box, 0.0, "lab prop %s" % str(key))
		for solid_value in ((lab.world as Node).get("solids") as Array):
			var solid := solid_value as Dictionary
			var half := solid.half as Vector2
			var centre := solid.centre as Vector2
			_obbs.append({"centre": Vector3(centre.x, 0.0, centre.y), "yaw": float(solid.yaw), "length": half.y * 2.0, "width": half.x * 2.0, "label": "site structure"})
	for index in _obbs.size():
		_index_obb(index)


func _lab_solid_count() -> int:
	var lab: Node = npc.get("_lab")
	if lab == null or lab.get("world") == null:
		return 0
	return ((lab.world as Node).get("solids") as Array).size() * 13


func _lab_prop_count() -> int:
	var lab: Node = npc.get("_lab")
	if lab == null or lab.get("world") == null:
		return 0
	return ((lab.world as Node).get("props") as Dictionary).size()


func _shape_world_box(shape: CollisionShape3D) -> AABB:
	## The world-space box around a collision shape (for a box shape, exactly its footprint turned to the world).
	var local := AABB(Vector3.ZERO, Vector3.ZERO)
	if shape.shape is BoxShape3D:
		var size := (shape.shape as BoxShape3D).size
		local = AABB(-size * 0.5, size)
	elif shape.shape is CylinderShape3D:
		var cylinder := shape.shape as CylinderShape3D
		local = AABB(Vector3(-cylinder.radius, -cylinder.height * 0.5, -cylinder.radius), Vector3(cylinder.radius * 2.0, cylinder.height, cylinder.radius * 2.0))
	elif shape.shape is SphereShape3D:
		var radius := (shape.shape as SphereShape3D).radius
		local = AABB(Vector3(-radius, -radius, -radius), Vector3.ONE * radius * 2.0)
	elif shape.shape is CapsuleShape3D:
		var capsule := shape.shape as CapsuleShape3D
		local = AABB(Vector3(-capsule.radius, -capsule.height * 0.5, -capsule.radius), Vector3(capsule.radius * 2.0, capsule.height, capsule.radius * 2.0))
	else:
		local = shape.shape.get_debug_mesh().get_aabb()
	var world := shape.global_transform * local
	return world


func _add_circle(centre: Vector2, radius: float, label: String) -> void:
	var index := _circles.size()
	_circles.append([centre, radius, label])
	for cell in _cells_around(centre.x - radius, centre.y - radius, centre.x + radius, centre.y + radius, REACH_MARGIN):
		(_grid.get_or_add(cell, {"c": [], "r": [], "o": []}).c as Array).append(index)


func _add_rect(box: AABB, ground: float, label: String) -> void:
	if box.size.x < 0.05 or box.size.z < 0.05 or box.end.y < ground + STEP_HEIGHT:
		return
	var index := _rects.size()
	_rects.append([Rect2(box.position.x, box.position.z, box.size.x, box.size.z), label, box.end.y])
	for cell in _cells_around(box.position.x, box.position.z, box.end.x, box.end.z, REACH_MARGIN):
		(_grid.get_or_add(cell, {"c": [], "r": [], "o": []}).r as Array).append(index)


# ------------------------------------------------------------------------------------------------ the push
## [{kind, label, depth, push: Vector2}] for everything the disc (centre `p`, radius `radius`) overlaps.
## `vehicles` is the per-solve vehicle grid (_vehicle_grid) or a plain list of vehicle boxes.
func _penetrations(p: Vector2, radius: float, vehicles: Variant, self_node: Node3D, people_grid: Dictionary) -> Array:
	var found: Array = []
	var here_cell := _cell_of(p.x, p.y)
	var cell: Dictionary = _grid.get(here_cell, {})
	for index in cell.get("c", []):
		var circle := _circles[int(index)] as Array
		var offset: Vector2 = p - (circle[0] as Vector2)
		var reach := float(circle[1]) + radius + SKIN
		var distance := offset.length()
		if distance < reach - SKIN * 0.5:
			var direction := offset / distance if distance > 0.0001 else Vector2(1.0, 0.0)
			found.append({"kind": "circle", "label": str(circle[2]), "depth": reach - distance - SKIN, "push": direction * (reach - distance)})
	for index in cell.get("r", []):
		var entry := _rects[int(index)] as Array
		var push := _rect_push(p, radius, entry[0] as Rect2)
		if push != Vector2.ZERO:
			found.append({"kind": "rect", "label": str(entry[1]), "depth": maxf(push.length() - SKIN, 0.0), "push": push})
	var lab_body := self_node.get("cname") != null
	for box_index in cell.get("o", []):
		var oriented := _obbs[int(box_index)] as Dictionary
		# a lab body works right up against its bench: its feet and body are planned by the lab's own reach maths
		var reach := radius
		if lab_body and str(oriented.label).begins_with("lab prop"):
			reach = LAB_PROP_RADIUS_PASSING if _is_passing(self_node, p) else (0.0 if _at_goal(self_node, p) else LAB_PROP_RADIUS)
		var oriented_push := _box_push(p, reach, oriented)
		if oriented_push != Vector2.ZERO:
			found.append({"kind": "structure", "label": str(oriented.label), "depth": maxf(oriented_push.length() - SKIN, 0.0), "push": oriented_push})
	var nearby_vehicles: Array = (vehicles as Dictionary).get(here_cell, []) if vehicles is Dictionary else vehicles
	for vehicle_value in nearby_vehicles:
		var vehicle := vehicle_value as Dictionary
		var push := _box_push(p, radius, vehicle)
		if push != Vector2.ZERO:
			found.append({"kind": "vehicle", "label": str((vehicle.node as Node).name), "depth": maxf(push.length() - SKIN, 0.0), "push": push})
	var cx := floori(p.x / CELL)
	var cz := floori(p.y / CELL)
	for dx in [-1, 0, 1]:
		for dz in [-1, 0, 1]:
			for other in people_grid.get(Vector2i(cx + dx, cz + dz), []):
				if other == self_node:
					continue
				var other_node := other as Node3D
				var offset := p - Vector2(other_node.global_position.x, other_node.global_position.z)
				var distance := offset.length()
				if distance < PEOPLE_SEPARATION - SKIN * 0.5:
					var direction := offset / distance if distance > 0.0001 else Vector2(1.0, 0.0)
					found.append({"kind": "person", "label": str(other_node.name), "depth": PEOPLE_SEPARATION - distance, "push": direction * (PEOPLE_SEPARATION - distance) * 0.5})
	return found


func _push_out(p: Vector2, radius: float, vehicles: Variant, self_node: Node3D, people_grid: Dictionary, count := false) -> Vector2:
	## The push that takes the disc out of everything it overlaps: along each axis the largest single push (pushes of different
	## solids that point the same way do not add up, and opposite ones are settled by the following passes).
	var best := Vector2.ZERO
	for entry in _penetrations(p, radius, vehicles, self_node, people_grid):
		var found := entry as Dictionary
		if count:
			found_inside[found.kind] = int(found_inside.get(found.kind, 0)) + 1
			if float(found.depth) > 0.02:
				var who := "%s in %s" % [str(self_node.name), str(found.label)]
				var record: Dictionary = offenders.get_or_add(who, {"frames": 0, "deepest": 0.0})
				record.frames = int(record.frames) + 1
				record.deepest = maxf(float(record.deepest), float(found.depth))
		var push := found.push as Vector2
		if absf(push.x) > absf(best.x):
			best.x = push.x
		if absf(push.y) > absf(best.y):
			best.y = push.y
	return best


## How far the disc must move to leave the rectangle (zero when it is clear of it).
func _rect_push(p: Vector2, radius: float, rect: Rect2) -> Vector2:
	var closest := Vector2(clampf(p.x, rect.position.x, rect.end.x), clampf(p.y, rect.position.y, rect.end.y))
	var offset := p - closest
	var distance := offset.length()
	if distance > 0.0001:
		if distance >= radius - SKIN * 0.5:
			return Vector2.ZERO
		return offset / distance * (radius + SKIN - distance)
	# the centre is inside: out through the nearest side
	var left := p.x - rect.position.x
	var right := rect.end.x - p.x
	var top := p.y - rect.position.y
	var bottom := rect.end.y - p.y
	var smallest := minf(minf(left, right), minf(top, bottom))
	if smallest == left:
		return Vector2(-(left + radius + SKIN), 0.0)
	if smallest == right:
		return Vector2(right + radius + SKIN, 0.0)
	if smallest == top:
		return Vector2(0.0, -(top + radius + SKIN))
	return Vector2(0.0, bottom + radius + SKIN)


## The same for a vehicle's oriented footprint ({centre, yaw, length, width}).
func _box_push(p: Vector2, radius: float, box: Dictionary) -> Vector2:
	var centre := box.centre as Vector3
	var yaw := float(box.yaw)
	var forward := Vector2(sin(yaw), cos(yaw))
	var side := Vector2(cos(yaw), -sin(yaw))
	var local := p - Vector2(centre.x, centre.z)
	var u := local.dot(side)
	var v := local.dot(forward)
	var half_width := float(box.width) * 0.5
	var half_length := float(box.length) * 0.5
	if absf(u) > half_width + radius + 0.5 or absf(v) > half_length + radius + 0.5:
		return Vector2.ZERO
	var local_rect := Rect2(-half_width, -half_length, half_width * 2.0, half_length * 2.0)
	var push_local := _rect_push(Vector2(u, v), radius, local_rect)
	if push_local == Vector2.ZERO:
		return Vector2.ZERO
	return side * push_local.x + forward * push_local.y


## Where a point of the body (a hand, a foot, a tool tip) is inside something solid it must not be in: [{label, depth}] with the depth in metres
## from the nearest edge. `height` is the point's height above the ground (a hand held above a bench top is not inside the bench). `own` is a
## label prefix of the prop the person works at, which a hand legitimately touches.
func limb_inside(point: Vector3, ground: float, own := "") -> Array:
	_ensure_statics()
	var found: Array = []
	var p := Vector2(point.x, point.z)
	var cell: Dictionary = _grid.get(_cell_of(p.x, p.y), {})
	for index in cell.get("r", []):
		var entry := _rects[int(index)] as Array
		var rect := entry[0] as Rect2
		if not rect.has_point(p) or point.y > float(entry[2]) - 0.04 or point.y < ground + 0.02:
			continue
		var depth := minf(minf(p.x - rect.position.x, rect.end.x - p.x), minf(p.y - rect.position.y, rect.end.y - p.y))
		if own != "" and str(entry[1]).contains(own):
			continue
		found.append({"label": str(entry[1]), "depth": depth})
	for box_index in cell.get("o", []):
		var box := _obbs[int(box_index)] as Dictionary
		if Vector2(box.centre.x, box.centre.z).distance_to(p) > 6.0:
			continue
		var forward := Vector2(sin(float(box.yaw)), cos(float(box.yaw)))
		var side := Vector2(cos(float(box.yaw)), -sin(float(box.yaw)))
		var local := p - Vector2(box.centre.x, box.centre.z)
		var inside_u := float(box.width) * 0.5 - absf(local.dot(side))
		var inside_v := float(box.length) * 0.5 - absf(local.dot(forward))
		if bool(box.get("round", false)) and inside_u > 0.0 and inside_v > 0.0:
			# a log or a chopping block is round: its box overhangs at the corners, which is not inside the wood
			var radius := minf(float(box.width), float(box.length)) * 0.5
			var inside_round := radius - local.length()
			inside_u = inside_round
			inside_v = inside_round
		if inside_u > 0.0 and inside_v > 0.0 and point.y < ground + 0.9:
			if own != "" and str(box.label).contains(own):
				continue
			found.append({"label": str(box.label), "depth": minf(inside_u, inside_v)})
	return found


## A lab body that is walking and is not yet at the end of its walk (more than 1.3 m from where it is going).
func _is_passing(body: Node3D, p: Vector2) -> bool:
	if not str(body.get("state")) in ["walk", "walk_slow", "run"]:
		return false
	var goal: Vector3 = body.get("walk_goal")
	return goal.is_finite() and Vector2(goal.x, goal.z).distance_to(p) > 1.3


## A lab body within 60 cm of where its walk ends: the lab's reach maths chose that spot at arm's length from its bench, so only the body's
## centre has to stay out of the bench there (the end of the approach must be reachable).
func _at_goal(body: Node3D, p: Vector2) -> bool:
	var goal = body.get("walk_goal")
	if goal == null or not (goal as Vector3).is_finite():
		return false
	return Vector2((goal as Vector3).x, (goal as Vector3).z).distance_to(p) < 0.6
