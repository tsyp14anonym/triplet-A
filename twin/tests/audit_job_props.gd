extends SceneTree
## Lists every job station and street prop with where it stands: its kind, position, the nearest building (m) and the nearest road edge.
##     godot --headless --path src --script ../tests/audit_job_props.gd
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var buildings: Array = CitySpatialSafety.building_bounds(self)
	var kinds := {}
	for id in npc._stations:
		var st: Dictionary = npc._stations[id]
		var p := Vector3.ZERO
		var node := st.get("prop_node") as Node3D
		if node != null and is_instance_valid(node):
			p = node.global_position
		elif st.has("resolved_position"):
			p = st.resolved_position
		var near := 1e9
		for b in buildings:
			var bb := b as AABB
			var dx := maxf(maxf(bb.position.x - p.x, 0.0), p.x - (bb.position.x + bb.size.x))
			var dz := maxf(maxf(bb.position.z - p.z, 0.0), p.z - (bb.position.z + bb.size.z))
			near = minf(near, sqrt(dx * dx + dz * dz))
		print("STATION %-34s prop=%-16s owner=%-20s pos=(%7.1f,%7.1f) bld=%5.1f" % [id, str(st.prop), str(st.get("role", "")), p.x, p.z, near])
		kinds[str(st.prop)] = int(kinds.get(str(st.prop), 0)) + 1
	print("KINDS ", kinds)
	var groups := {}
	for node in get_nodes_in_group("urban_props"):
		groups["urban_props"] = int(groups.get("urban_props", 0)) + 1
	print("GROUPS ", groups)
	quit()
