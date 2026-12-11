extends SceneTree

## Moving things must never enter anything else either. With the SUMO bridge streaming (python scripts/sumo_bridge.py), this
## samples every car and citizen twice a second for a while and counts the times one stands inside a building, a prop, a tree,
## or another car or citizen, and the times anything floats or sinks.
## godot --display-driver x11 --path src --script ../tests/audit_dynamic_overlaps.gd -- [seconds]

const FootprintsScript := preload("res://scripts/world_footprints.gd")
const GROUND := 0.16

var faults := {}
var samples := 0

func _init() -> void:
	call_deferred("_run")

func _note(kind: String, text: String) -> void:
	if not faults.has(kind):
		faults[kind] = {}
	(faults[kind] as Dictionary)[text] = true

func _describe(life: Node, node: Node) -> String:
	if life == null or node == null:
		return "?"
	var by_id: Variant = life.get("_sumo_nodes_by_id")
	if by_id is Dictionary:
		for key in by_id:
			var state: Dictionary = by_id[key]
			if state.node == node:
				var phase := "-"
				for holder in life.get_parent().find_children("*", "Node3D", true, false):
					var phases: Variant = holder.get("_car_phases")
					if phases is Dictionary and (phases as Dictionary).has(str(key)):
						phase = str((phases as Dictionary)[str(key)])
						break
				return "[%s v=%.1f claimed=%s phase=%s]" % [str(key), float(state.get("speed", 0.0)), str(state.get("claimed", false)), phase]
	return "[unassigned]"

func _run() -> void:
	root.size = Vector2i(800, 450)
	var duration := 60.0
	for argument in OS.get_cmdline_user_args():
		if argument.is_valid_float():
			duration = float(argument)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	for unused in 300:
		await process_frame
	# Static obstacles once.
	var obstacles: Array = []
	var seen := {}
	for group in ["buildings", "backdrop_buildings", "urban_props", "smart_city_devices", "garbage_bins", "power_poles", "water_valves", "power_switches", "water_reservoirs", "npc_activity_props", "npc_interaction_props"]:
		for value in get_nodes_in_group(group):
			if value is Node3D and (value as Node3D).visible and not seen.has(value):
				seen[value] = true
				var f := FootprintsScript.footprint(value as Node3D)
				if not f.is_empty():
					obstacles.append({"name": str(value.name), "poly": f.poly, "rect": FootprintsScript.bounds_of(f.poly), "low": f.low, "high": f.high, "kind": "building" if group.ends_with("buildings") else "prop"})
	for value in get_nodes_in_group("city_trees"):
		if value is Node3D and (value as Node3D).visible:
			var p := (value as Node3D).global_position
			var poly := FootprintsScript.point_poly(p, 0.35)
			obstacles.append({"name": str(value.name), "poly": poly, "rect": FootprintsScript.bounds_of(poly), "low": p.y, "high": p.y + 4.0, "kind": "prop"})
	var life := city.get_node_or_null("CityLife")
	var started := Time.get_ticks_msec()
	var connected_seen := false
	while float(Time.get_ticks_msec() - started) / 1000.0 < duration:
		for unused in 30:
			await process_frame
		var movers: Array = []
		for group in ["vehicles", "pedestrians"]:
			for value in get_nodes_in_group(group):
				if value is Node3D and (value as Node3D).visible and (value as Node3D).is_inside_tree():
					var node := value as Node3D
					var kind := "car" if group == "vehicles" else "person"
					var f: Dictionary = FootprintsScript.footprint(node) if kind == "car" else {"poly": FootprintsScript.point_poly(node.global_position, 0.25), "low": node.global_position.y, "high": node.global_position.y + 1.8}
					if not f.is_empty():
						movers.append({"name": str(node.name), "kind": kind, "poly": f.poly, "rect": FootprintsScript.bounds_of(f.poly), "low": f.low, "high": f.high, "pos": node.global_position, "node": node})
		samples += 1
		for mover in movers:
			var floating: float = float(mover.low) - GROUND
			if floating > 0.5 or floating < -0.4:
				_note("%s floating or sunk" % mover.kind, "%s y=%.2f" % [mover.name, float(mover.low)])
			for obstacle in obstacles:
				if not (mover.rect as Rect2).intersects(obstacle.rect):
					continue
				if float(mover.high) < float(obstacle.low) - 0.05 or float(mover.low) > float(obstacle.high) + 0.05:
					continue
				var area := FootprintsScript.overlap_area(mover.poly, obstacle.poly) if mover.kind == "car" else (0.01 if Geometry2D.is_point_in_polygon((mover.poly as PackedVector2Array)[0].lerp((mover.poly as PackedVector2Array)[2], 0.5), obstacle.poly) else 0.0)
				if mover.kind == "person" and str(obstacle.name).begins_with("ActivityProp"):
					continue   # a citizen at work stands at the prop it works on
				if area > 0.05 or (mover.kind == "person" and area > 0.0):
					_note("%s in %s" % [mover.kind, obstacle.kind], "%s x %s" % [mover.name, obstacle.name])
		for i in movers.size():
			for j in range(i + 1, movers.size()):
				var a: Dictionary = movers[i]
				var b: Dictionary = movers[j]
				if not (a.rect as Rect2).intersects(b.rect) or a.kind == "person" and b.kind == "person" and false:
					continue
				if absf(float(a.low) - float(b.low)) > 1.2:
					continue
				var area := FootprintsScript.overlap_area(a.poly, b.poly)
				var limit := 0.08 if a.kind == "car" and b.kind == "car" else 0.0
				if area > limit:
					_note("%s in %s" % [a.kind, b.kind], "%s x %s at (%.0f,%.0f) %.1f m2 %s %s" % [a.name, b.name, a.pos.x, a.pos.z, area, _describe(life, a.node), _describe(life, b.node)])
	var total := 0
	var keys := faults.keys()
	keys.sort()
	for key in keys:
		var list: Array = (faults[key] as Dictionary).keys()
		total += list.size()
		print("DYNAMIC %-26s %4d distinct   e.g. %s" % [key, list.size(), " ; ".join(PackedStringArray(list.slice(0, 5)))])
	print("DYNAMIC samples=%d faults=%d (distinct pairs)" % [samples, total])
	quit(1 if total > 0 else 0)
