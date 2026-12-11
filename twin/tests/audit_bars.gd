extends SceneTree
## Where each Bar building stands: nearest road distance, how far its footprint reaches into the road band.
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var layout := CityLayout.get_layout()
	var names := {}
	for node in get_nodes_in_group("buildings"):
		var first := str((node as Node).get_child(0).name) if (node as Node).get_child_count() > 0 else ""
		var path := str((node as Node).get_child(0).scene_file_path).get_file() if (node as Node).get_child_count() > 0 else ""
		names[path] = int(names.get(path, 0)) + 1
		if "bar" in path.to_lower() or "cafe" in path.to_lower() or "coffee" in path.to_lower():
			var bb := CitySpatialSafety.world_bounds(node as Node3D)
			var cc := Vector2(bb.get_center().x, bb.get_center().z)
			print("BARMODEL ", node.name, " ", path, " centre=", cc, " size=", bb.size, " road_clearance=", snappedf(layout.traffic_clearance(cc), 0.1), " in_carriageway=", layout.in_carriageway(cc))
		if "ar" in first.to_lower() and ("bar" in first.to_lower() or "cafe" in first.to_lower()):
			var b := CitySpatialSafety.world_bounds(node as Node3D)
			var c := Vector2(b.get_center().x, b.get_center().z)
			print("BAR ", node.name, " child=", first, " centre=", c, " size=", b.size, " road_clearance_at_centre=", snappedf(layout.traffic_clearance(c), 0.1), " in_carriageway=", layout.in_carriageway(c))
	print("MODELS ", names)
	quit()
