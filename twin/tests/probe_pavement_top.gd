extends SceneTree
## The top height of the road and pavement meshes, by material, and the height citizens stand at.
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var tops := {}
	var roads: Node = city.get_node_or_null("Roads")
	for n in (roads if roads != null else city).find_children("*", "MeshInstance3D", true, false):
		var m := n as MeshInstance3D
		if m.mesh == null:
			continue
		for s in m.mesh.get_surface_count():
			var mat := m.get_active_material(s)
			var name := "%s|%s" % [str(m.name).left(18), str((mat as StandardMaterial3D).albedo_color.to_html(false)) if mat is StandardMaterial3D else "mat"]
			var arrays := m.mesh.surface_get_arrays(s)
			if arrays.is_empty() or arrays[Mesh.ARRAY_VERTEX] == null:
				continue
			var top := -1e9
			for v in arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array:
				top = maxf(top, (m.global_transform * v).y)
			tops[name] = maxf(float(tops.get(name, -1e9)), top)
	print("TOPS ", tops)
	var ys := {}
	for a in city.get_node("NpcAi")._agents:
		ys[snappedf((a.node as Node3D).global_position.y, 0.001)] = true
	print("CITIZEN_Y ", ys.keys())
	quit()
