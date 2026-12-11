extends SceneTree
## Which avatar each visible citizen wears and the job it has.
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 4:
		await process_frame
	for a in city.get_node("NpcAi")._agents:
		print("ROSTER %2d %-26s %s" % [int(a.index), str(a.role), (a.node as Node3D).scene_file_path.get_file()])
	quit()
