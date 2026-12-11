extends SceneTree
## Every building model whose footprint touches a carriageway or the road band, by model name (a bar in the middle of a street shows up here).
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var layout := CityLayout.get_layout()
	var total := 0
	var bad := {}
	var kinds := {}
	for node in get_nodes_in_group("buildings"):
		if not node is Node3D:
			continue
		var b := CitySpatialSafety.world_bounds(node as Node3D)
		if b.size == Vector3.ZERO:
			continue
		total += 1
		var model := str(node.get_meta("model_name", node.name))
		kinds[model.left(24)] = int(kinds.get(model.left(24), 0)) + 1
		var samples := 0
		var inside := 0
		for ix in 5:
			for iz in 5:
				var q := Vector2(lerpf(b.position.x, b.end.x, float(ix) / 4.0), lerpf(b.position.z, b.end.z, float(iz) / 4.0))
				samples += 1
				if layout.in_carriageway(q):
					inside += 1
		var child_names := []
		for child in (node as Node).get_children():
			child_names.append(str(child.name).left(22))
		if inside > 0:
			bad[node.name] = "%s at (%.0f,%.0f) size (%.0f x %.0f): %d of %d footprint points on the carriageway; children %s" % [model.left(30), b.get_center().x, b.get_center().z, b.size.x, b.size.z, inside, samples, str(child_names.slice(0, 3))]
	print("BUILDINGS total=", total, " touching roads=", bad.size())
	for k in bad:
		print("BAD ", k, " ", bad[k])
	print("KINDS ", kinds)
	quit()
