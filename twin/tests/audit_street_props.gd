extends SceneTree
## Every street prop (benches, carts, bins, ...) by kind: how many stand on the carriageway, and how many stand far from any building or pavement.
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var layout := CityLayout.get_layout()
	var per_kind := {}
	var on_road := []
	for node in get_nodes_in_group("urban_props"):
		if not node is Node3D or not (node as Node3D).visible:
			continue
		var kind := str(node.name).rstrip("0123456789_").left(26)
		var p := (node as Node3D).global_position
		var c := Vector2(p.x, p.z)
		var entry: Dictionary = per_kind.get_or_add(kind, {"n": 0, "on_road": 0, "road_band": 0})
		entry.n += 1
		if layout.in_carriageway(c):
			entry.on_road += 1
			on_road.append("%s at (%.0f,%.0f)" % [node.name, p.x, p.z])
		elif layout.traffic_clearance(c) < 0.0:
			entry.road_band += 1
	for kind in per_kind:
		print("PROP %-28s n=%3d on_carriageway=%d in_road_band=%d" % [kind, per_kind[kind].n, per_kind[kind].on_road, per_kind[kind].road_band])
	print("ON_ROAD ", on_road.slice(0, 30))
	quit()
