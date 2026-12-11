extends SceneTree

## Everything in the city must stand on its own ground: no building in a street, no prop, tree, car or citizen inside a
## building or inside another prop, nothing floating or sunk, no parking surface or station apron under a building.
## godot --display-driver x11 --path src --script ../tests/audit_world_overlaps.gd   (a display, so the scene settles as in the game)
## Prints one line per kind of fault with examples; exit code 1 if there is any.

const PROP_GROUPS := ["urban_props", "npc_activity_props", "smart_city_devices", "garbage_bins", "power_poles", "water_valves",
	"power_switches", "traffic_signals", "traffic_cameras", "power_service_meters", "water_service_meters", "water_reservoir_meters",
	"emergency_stations", "npc_interaction_props", "water_reservoirs"]
const GROUND := 0.16
const OVERHEAD := 2.6

var entries: Array = []          # {kind, node, poly, low, high, name}
var faults := {}

func _init() -> void:
	call_deferred("_run")

func _footprint(node: Node3D) -> Dictionary:
	## Oriented footprint (a rectangle in the node's own frame) and height range of everything the node draws.
	var inverse := node.global_transform.affine_inverse()
	var low := Vector3(INF, INF, INF)
	var high := Vector3(-INF, -INF, -INF)
	var found := false
	for value in [node] + node.find_children("*", "MeshInstance3D", true, false):
		var mesh_instance := value as MeshInstance3D
		if mesh_instance == null or mesh_instance.mesh == null or not mesh_instance.visible:
			continue
		var box := mesh_instance.get_aabb()
		# Parts that hang overhead (a signal's arm, a lamp's head, a canopy) do not stand in anyone's way.
		var part_low := (mesh_instance.global_transform * box.position).y
		var part_low_corner := minf(part_low, (mesh_instance.global_transform * (box.position + box.size)).y)
		if part_low_corner > OVERHEAD and mesh_instance != node:
			continue
		for i in 8:
			var corner := mesh_instance.global_transform * (box.position + box.size * Vector3(i & 1, (i >> 1) & 1, (i >> 2) & 1))
			var local := inverse * corner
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
	return {"poly": poly, "low": world_low.y, "high": world_low.y + (high.y - low.y) * node.global_transform.basis.get_scale().y}

func _add(kind: String, node: Node3D) -> void:
	var f := _footprint(node)
	if f.is_empty():
		return
	entries.append({"kind": kind, "node": node, "poly": f.poly, "low": f.low, "high": f.high, "name": str(node.name)})

func _overlap_area(a: PackedVector2Array, b: PackedVector2Array) -> float:
	var total := 0.0
	for piece in Geometry2D.intersect_polygons(a, b):
		var area := 0.0
		for i in piece.size():
			area += (piece[i] as Vector2).cross(piece[(i + 1) % piece.size()])
		total += absf(area) * 0.5
	return total

func _bounds(poly: PackedVector2Array) -> Rect2:
	var rect := Rect2(poly[0], Vector2.ZERO)
	for p in poly:
		rect = rect.expand(p)
	return rect

func _hits_road(layout: CityLayout, poly: PackedVector2Array, margin: float) -> bool:
	## Whether any point of the (oriented) footprint is inside a road band: sampled across the quadrilateral.
	var steps := 8
	for ix in steps + 1:
		var left := poly[0].lerp(poly[3], float(ix) / float(steps))
		var right := poly[1].lerp(poly[2], float(ix) / float(steps))
		for iz in steps + 1:
			if layout.traffic_clearance(left.lerp(right, float(iz) / float(steps))) < margin:
				return true
	return false

func _note(kind: String, text: String) -> void:
	if not faults.has(kind):
		faults[kind] = []
	(faults[kind] as Array).append(text)

func _run() -> void:
	root.size = Vector2i(800, 450)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	for unused in 240:
		await process_frame
	var layout := CityLayout.get_layout()
	var seen := {}
	for value in get_nodes_in_group("buildings") + get_nodes_in_group("backdrop_buildings"):
		if value is Node3D and not seen.has(value) and (value as Node3D).visible:
			seen[value] = true
			_add("building", value as Node3D)
	for value in get_nodes_in_group("traffic_signals"):
		if value is Node3D and (value as Node3D).visible and not seen.has(value):
			seen[value] = true
			for child in (value as Node3D).get_children():
				if child is Node3D and (child as Node3D).visible and not (child as Node3D).find_children("*", "MeshInstance3D", true, false).is_empty():
					seen[child] = true
					_add("prop", child as Node3D)
	for group in PROP_GROUPS:
		for value in get_nodes_in_group(group):
			if value is Node3D and not seen.has(value) and (value as Node3D).visible:
				seen[value] = true
				_add("prop", value as Node3D)
	# A prop made of nodes that are themselves props (a device and its parts) counts once.
	var tops: Array = []
	for entry in entries:
		if entry.kind != "prop":
			tops.append(entry)
			continue
		var nested := false
		var parent: Node = (entry.node as Node).get_parent()
		while parent != null:
			if seen.has(parent):
				nested = true
				break
			parent = parent.get_parent()
		if not nested:
			tops.append(entry)
	entries = tops
	for value in get_nodes_in_group("city_trees"):
		if value is Node3D and (value as Node3D).visible:
			var p := (value as Node3D).global_position
			var poly := PackedVector2Array([Vector2(p.x - 0.35, p.z - 0.35), Vector2(p.x + 0.35, p.z - 0.35), Vector2(p.x + 0.35, p.z + 0.35), Vector2(p.x - 0.35, p.z + 0.35)])
			entries.append({"kind": "tree", "node": value, "poly": poly, "low": p.y, "high": p.y + 4.0, "name": str(value.name)})
	for group in ["vehicles", "emergency_vehicles"]:
		for value in get_nodes_in_group(group):
			if value is Node3D and (value as Node3D).visible and (value as Node3D).is_inside_tree() and not seen.has(value):
				seen[value] = true
				var f := _footprint(value as Node3D)
				if not f.is_empty():
					entries.append({"kind": "vehicle", "node": value, "poly": f.poly, "low": f.low, "high": f.high, "name": str((value as Node3D).name)})
	for value in get_nodes_in_group("pedestrians"):
		if value is Node3D and (value as Node3D).visible:
			var p := (value as Node3D).global_position
			var poly := PackedVector2Array([Vector2(p.x - 0.25, p.z - 0.25), Vector2(p.x + 0.25, p.z - 0.25), Vector2(p.x + 0.25, p.z + 0.25), Vector2(p.x - 0.25, p.z + 0.25)])
			entries.append({"kind": "person", "node": value, "poly": poly, "low": p.y, "high": p.y + 1.8, "name": str(value.name)})
	# Parking surfaces and station aprons from the baked data.
	var lots: Array = (JSON.parse_string(FileAccess.get_file_as_string("res://sumo/parking_lots.json")) as Dictionary).get("lots", [])
	for lot in lots:
		var l := lot as Dictionary
		var yaw := float(l.yaw)
		var along := Vector2(sin(yaw), cos(yaw))        # the street's direction
		var inward := Vector2(-cos(yaw), sin(yaw))      # away from the road, to the kerb side
		var gate := Vector2(float(l.x), float(l.z))
		var poly := PackedVector2Array([gate - along * 11.0, gate + along * 11.0, gate + along * 11.0 + inward * 16.0, gate - along * 11.0 + inward * 16.0])
		entries.append({"kind": "parking", "node": null, "poly": poly, "low": GROUND, "high": GROUND, "name": str(l.id)})
	for station in layout.stations:
		var centre := Vector2((station.apron_centre as Vector3).x, (station.apron_centre as Vector3).z)
		var poly := CityLayout._corners(centre, float(station.apron_yaw), float(station.apron_width) - 1.0, float(station.apron_length))
		entries.append({"kind": "apron", "node": null, "poly": poly, "low": GROUND, "high": GROUND, "name": str(station.id)})
	# Spatial hash and pairwise checks.
	var grid := {}
	for index in entries.size():
		var rect := _bounds(entries[index].poly)
		for cx in range(floori(rect.position.x / 24.0), floori(rect.end.x / 24.0) + 1):
			for cy in range(floori(rect.position.y / 24.0), floori(rect.end.y / 24.0) + 1):
				var key := Vector2i(cx, cy)
				if not grid.has(key):
					grid[key] = []
				(grid[key] as Array).append(index)
	var checked := {}
	var rules := {
		"building|building": 0.3, "building|prop": 0.02, "building|tree": 0.02, "building|vehicle": 0.05, "building|person": 0.001,
		"building|parking": 0.5, "building|apron": 0.5, "prop|prop": 0.02, "prop|tree": 0.02, "prop|vehicle": 0.05,
		"prop|person": 0.001, "prop|parking": 0.05, "tree|parking": 0.02, "vehicle|vehicle": 0.05, "tree|vehicle": 0.02,
		"tree|tree": 0.2, "parking|parking": 0.5, "parking|apron": 0.5,
	}
	for key in grid:
		var members: Array = grid[key]
		for a in members.size():
			for b in range(a + 1, members.size()):
				var i := int(members[a])
				var j := int(members[b])
				var pair_key := "%d:%d" % [mini(i, j), maxi(i, j)]
				if checked.has(pair_key):
					continue
				checked[pair_key] = true
				var ea: Dictionary = entries[i]
				var eb: Dictionary = entries[j]
				var kinds := [str(ea.kind), str(eb.kind)]
				kinds.sort()
				var rule := "%s|%s" % kinds
				if not rules.has(rule):
					continue
				# Different heights do not collide (a canopy over a bench).
				if float(ea.high) < float(eb.low) - 0.05 or float(eb.high) < float(ea.low) - 0.05:
					continue
				if ea.node != null and ea.node == eb.node:
					continue
				if (str(ea.name).contains("_Apron") and eb.kind == "vehicle") or (str(eb.name).contains("_Apron") and ea.kind == "vehicle"):
					continue
				var area := _overlap_area(ea.poly, eb.poly)
				if area > float(rules[rule]):
					_note(rule, "%s x %s (%.2f m2) at %s" % [ea.name, eb.name, area, (_bounds(ea.poly).get_center())])
	# Against the streets.
	for entry in entries:
		var kind := str(entry.kind)
		if kind in ["building", "prop", "tree", "parking", "apron"]:
			if kind == "tree":
				continue
			if _hits_road(layout, entry.poly, 0.0):
				_note("%s|road" % kind, "%s at %s" % [entry.name, _bounds(entry.poly).get_center()])
		if kind in ["building", "prop", "vehicle", "person", "tree"]:
			var floating: float = float(entry.low) - GROUND
			if kind in ["prop", "vehicle", "person", "tree"] and (floating > 0.45 or floating < -0.35) and not str(entry.name).begins_with("Traffic") and not str(entry.name).contains("Camera") and not str(entry.name).contains("Luminaire"):
				_note("%s|floating or sunk" % kind, "%s y=%.2f" % [entry.name, float(entry.low)])
	# Where citizens walk: every walking segment, sampled each metre, must stay out of buildings, props and trees.
	var walkers := get_nodes_in_group("world_listeners")
	if not walkers.is_empty() and walkers[0].get("_walk_segments") != null:
		var building_polys: Array = []
		for entry in entries:
			if entry.kind == "building":
				building_polys.append([entry.poly, _bounds(entry.poly), entry.name])
		var blockers: Array = []
		for entry in entries:
			if entry.kind in ["prop", "tree"] and not str(entry.name).begins_with("ActivityProp"):
				blockers.append([entry.poly, _bounds(entry.poly).grow(0.25), entry.name])
		var walked := 0
		var segment_index := -1
		for segment in walkers[0].get("_walk_segments"):
			segment_index += 1
			var a: Vector3 = segment[0]
			var b: Vector3 = segment[1]
			var reported := false
			var steps := maxi(1, ceili(a.distance_to(b)))
			for step in steps + 1:
				var p3 := a.lerp(b, float(step) / float(steps))
				var p2 := Vector2(p3.x, p3.z)
				walked += 1
				for item in building_polys:
					if (item[1] as Rect2).has_point(p2) and Geometry2D.is_point_in_polygon(p2, item[0]):
						if not reported:
							_note("walkway|building", "segment %d (%.0f,%.0f)->(%.0f,%.0f) len %.0f through %s" % [segment_index, a.x, a.z, b.x, b.z, a.distance_to(b), item[2]])
							reported = true
						break
				for item in blockers:
					if (item[1] as Rect2).has_point(p2) and Geometry2D.is_point_in_polygon(p2, item[0]):
						if not reported:
							_note("walkway|prop", "segment %d through %s at %s" % [segment_index, item[2], p2])
							reported = true
						break
		print("AUDIT walked %d sample points" % walked)
	var total := 0
	var kinds_sorted := faults.keys()
	kinds_sorted.sort()
	for kind in kinds_sorted:
		var list: Array = faults[kind]
		total += list.size()
		print("AUDIT %-24s %4d   e.g. %s" % [kind, list.size(), " ; ".join(PackedStringArray(list.slice(0, 6)))])
	print("AUDIT entries=%d faults=%d" % [entries.size(), total])
	quit(1 if total > 0 else 0)
