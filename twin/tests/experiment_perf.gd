extends SceneTree

## Which part of the city costs the frame: windows of 12 s with one thing switched off at a time, mean/p95 frame time of each.
##     godot --display-driver x11 --path src --script tests/experiment_perf.gd   (live SUMO bridge on the CITY_SUMO_* ports)

var _frames: Array = []
var _last := 0

func _init() -> void:
	call_deferred("_run")

func _window(label: String, seconds: float) -> void:
	_frames.clear()
	var started := Time.get_ticks_msec()
	_last = Time.get_ticks_usec()
	while Time.get_ticks_msec() - started < seconds * 1000.0:
		await process_frame
		var now := Time.get_ticks_usec()
		_frames.append(float(now - _last) / 1000.0)
		_last = now
	var sorted := _frames.duplicate()
	sorted.sort()
	var total := 0.0
	for value in sorted:
		total += float(value)
	print("EXPERIMENT %-34s mean=%.1fms p95=%.1fms fps=%.1f frames=%d" % [label, total / sorted.size(), float(sorted[int(sorted.size() * 0.95)]), 1000.0 * sorted.size() / total, sorted.size()])

func _set_visible_group(group: String, shown: bool) -> void:
	for node_value in get_nodes_in_group(group):
		var node := node_value as Node3D
		if node != null:
			node.visible = shown

func _run() -> void:
	var room := (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(room)
	await create_timer(45.0, true, false, true).timeout
	var city := room.get("_city") as Node3D
	var npc := city.get_node_or_null("NpcAi")
	var parking := city.get_node_or_null("ParkingLots")
	await _window("baseline", 12.0)
	# NPC citizens and everything they do
	_set_visible_group("pedestrians", false)
	if npc != null:
		npc.process_mode = Node.PROCESS_MODE_DISABLED
	await _window("citizens off (NpcAi)", 12.0)
	_set_visible_group("pedestrians", true)
	if npc != null:
		npc.process_mode = Node.PROCESS_MODE_INHERIT
	await _window("baseline again", 12.0)
	# the car parks: parked cars and their walking drivers
	if parking != null:
		parking.process_mode = Node.PROCESS_MODE_DISABLED
		(parking as Node3D).visible = false
	for agent in city.find_children("*", "Node3D", true, false):
		if agent.get_script() != null and str(agent.get_script().resource_path).ends_with("responder_agent.gd"):
			agent.process_mode = Node.PROCESS_MODE_DISABLED
	await _window("car parks off (cars + drivers)", 12.0)
	if parking != null:
		parking.process_mode = Node.PROCESS_MODE_INHERIT
		(parking as Node3D).visible = true
	for agent in city.find_children("*", "Node3D", true, false):
		if agent.get_script() != null and str(agent.get_script().resource_path).ends_with("responder_agent.gd"):
			agent.process_mode = Node.PROCESS_MODE_INHERIT
	await _window("baseline again", 12.0)
	_set_visible_group("vehicles", false)
	await _window("traffic cars hidden", 12.0)
	_set_visible_group("vehicles", true)
	await _window("baseline again", 12.0)
	var sun: DirectionalLight3D = null
	for light in city.find_children("*", "DirectionalLight3D", true, false):
		sun = light as DirectionalLight3D
	if sun != null:
		sun.shadow_enabled = false
		await _window("sun shadows off", 12.0)
		sun.shadow_enabled = true
	await _window("baseline again", 12.0)
	print("EXPERIMENT_DONE")
	quit()
