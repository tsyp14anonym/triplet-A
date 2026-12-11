extends SceneTree
## Renders the lab jobs in the running city: for every citizen with a lab job, a close and a wide picture at two moments of the work.
##     godot --display-driver x11 --fixed-fps 60 --resolution 1280x720 --path src --script ../tests/render_lab_jobs.gd -- <out_dir>

var out := "/tmp/lab_render"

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
	var lab_agents: Array = []
	for agent in npc._agents:
		for i in (agent.stations as Array).size():
			if (npc._stations[(agent.stations as Array)[i]] as Dictionary).has("lab_job"):
				agent.stop_index = i
				npc._assign_stop(int(agent.index), true)
				lab_agents.append(agent)
				break
	var elapsed := 0.0
	var taken := {}
	var engaged_since := {}
	while elapsed < 260.0 and taken.size() < lab_agents.size() * 3:
		await process_frame
		elapsed += 1.0 / 60.0
		for agent in lab_agents:
			var body = npc._lab._bodies.get((agent.node as Node3D).get_instance_id())
			if body == null or not agent.get("lab_busy", false) or not body.visible or not bool(body.tags.get("engage", false)):
				continue
			var key := str(agent.role).replace(" ", "_")
			if not engaged_since.has(key):
				engaged_since[key] = elapsed
			var held := elapsed - float(engaged_since[key])
			for mark in [2, 12, 24]:
				if held >= mark and not taken.has(key + str(mark)):
					taken[key + str(mark)] = true
					var at: Vector3 = body.global_position + Vector3(0, 1.0, 0)
					var facing: Vector3 = body.global_basis.z
					var side: Vector3 = facing.cross(Vector3.UP).normalized()
					await _shot(camera, at + facing * 3.0 + side * 1.4 + Vector3(0, 0.4, 0), at, "%s_close_%d" % [key, mark])
					await _shot(camera, at + facing * 8.0 + side * 5.0 + Vector3(0, 3.0, 0), at, "%s_wide_%d" % [key, mark])
					await _shot(camera, at - facing * 9.0 + side * 6.0 + Vector3(0, 3.5, 0), at, "%s_wideB_%d" % [key, mark])
	print("RENDERED ", taken.size() * 2, " pictures into ", out)
	quit()
