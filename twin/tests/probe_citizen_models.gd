extends SceneTree
func _init() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	await process_frame
	var i := 0
	for v in get_nodes_in_group("pedestrians"):
		var n := v as Node3D
		print("CIT ", i, " ", n.name, " ", n.scene_file_path.get_file(), " ", snappedf(n.global_position.x, 1.0), ",", snappedf(n.global_position.z, 1.0), " vis=", n.visible)
		i += 1
	quit()
