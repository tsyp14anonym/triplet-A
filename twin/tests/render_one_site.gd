extends SceneTree
## Renders one lab site (job key from the environment: PROBE_ROLE) in three views once its worker is engaged; short, for a quick look.
##     PROBE_ROLE=lumberjack godot --display-driver x11 --fixed-fps 60 --resolution 1280x720 --path src --script ../tests/render_one_site.gd -- <out_dir>
var out := "/tmp/one_site"
func _initialize() -> void:
	call_deferred("_run")
func _shot(camera: Camera3D, from: Vector3, at: Vector3, name: String) -> void:
	camera.look_at_from_position(from, at)
	await process_frame
	await process_frame
	await RenderingServer.frame_post_draw
	root.get_viewport().get_texture().get_image().save_png("%s/%s.png" % [out, name])
func _run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() > 0:
		out = args[0]
	DirAccess.make_dir_recursive_absolute(out)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 30:
		await process_frame
	var camera := Camera3D.new()
	camera.fov = 55.0
	camera.far = 600.0
	root.add_child(camera)
	camera.make_current()
	var npc: Node = city.get_node("NpcAi")
	var role := OS.get_environment("PROBE_ROLE")
	var worker: Dictionary = {}
	for agent in npc._agents:
		if str(agent.role) == role:
			worker = agent
	for i in (worker.stations as Array).size():
		if (npc._stations[(worker.stations as Array)[i]] as Dictionary).has("lab_job"):
			worker.stop_index = i
			npc._assign_stop(int(worker.index), true)
			break
	var t := 0.0
	var shots := 0
	while t < 500.0 and shots < 3:
		await process_frame
		t += 1.0 / 60.0
		var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
		if body == null or not bool(worker.get("lab_busy", false)) or not body.visible or not bool(body.tags.get("engage", false)):
			continue
		if t < 3.0 + float(shots) * 6.0:
			continue
		var at: Vector3 = body.global_position + Vector3(0, 1.0, 0)
		var facing: Vector3 = body.global_basis.z
		var side: Vector3 = facing.cross(Vector3.UP).normalized()
		if shots == 0:
			await _shot(camera, at + facing * 3.0 + side * 1.4 + Vector3(0, 0.4, 0), at, "close")
		elif shots == 1:
			await _shot(camera, at + facing * 9.0 + side * 6.0 + Vector3(0, 3.5, 0), at, "wide_front")
		else:
			await _shot(camera, at - facing * 10.0 + side * 7.0 + Vector3(0, 4.0, 0), at, "wide_behind")
		shots += 1
	print("RENDERED ", shots, " views into ", out)
	quit()
