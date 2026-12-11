extends SceneTree
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var start := {}
	for a in npc._agents:
		start[int(a.index)] = (a.node as Node3D).global_position
	Engine.time_scale = 1.0
	var t := 0.0
	while t < 100.0:
		await process_frame
		t += 1.0 / 60.0 * Engine.time_scale
	Engine.time_scale = 1.0
	var states := {}
	for a in npc._agents:
		var moved: float = (a.node as Node3D).global_position.distance_to(start[int(a.index)])
		states[str(a.motion_state).left(24)] = int(states.get(str(a.motion_state).left(24), 0)) + 1
		print("AG %2d %-26s %-22s moved=%5.0f lab=%s reason=%s" % [int(a.index), str(a.role), str(a.motion_state).left(30), moved, str((npc._stations[str(a.station_id)] as Dictionary).has("lab_job")), str(a.last_block_reason)])
	print("STATES ", states)
	quit()
