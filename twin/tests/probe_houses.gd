extends SceneTree
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var boxes: Array = preload("res://scripts/city_spatial_safety.gd").building_bounds(self)
	var houses := 0
	var samples := []
	for b in boxes:
		var a := b as AABB
		if a.size.x * a.size.z <= 260.0 and a.size.y <= 12.0:
			houses += 1
			if samples.size() < 5:
				samples.append("%.0fx%.0fx%.0f at (%.0f,%.0f)" % [a.size.x, a.size.y, a.size.z, a.get_center().x, a.get_center().z])
	print("HOUSES ", houses, " of ", boxes.size(), " ", samples)
	var sizes := {}
	for b in boxes:
		var a := b as AABB
		var key := "%d" % int(a.size.y / 4.0)
		sizes[key] = int(sizes.get(key, 0)) + 1
	print("HEIGHTS(x4m) ", sizes)
	quit()
