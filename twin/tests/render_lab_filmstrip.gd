extends SceneTree
## For every citizen with a lab job: a filmstrip of the walk to the site (6 frames) and of the work itself (10 frames), plus two wide
## shots of the site, from cameras that stay put. Used by the benchmark raters.
##     godot --display-driver x11 --fixed-fps 60 --resolution 1280x720 --path src --script ../tests/render_lab_filmstrip.gd -- <out_dir> [roles...]

var out := "/tmp/lab_film"
const WALK_FRAMES := 6
const WORK_FRAMES := 10
const WALK_GAP := 1.3
const WORK_GAP := 1.7

func _initialize() -> void:
	call_deferred("_run")

func _shot(camera: Camera3D, from: Vector3, at: Vector3, name: String) -> void:
	camera.look_at_from_position(from, at)
	await process_frame
	await RenderingServer.frame_post_draw
	root.get_viewport().get_texture().get_image().save_png("%s/%s.png" % [out, name])

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() > 0:
		out = args[0]
	var only := args.slice(1)
	DirAccess.make_dir_recursive_absolute(out)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 30:
		await process_frame
	for layer in city.find_children("*", "CanvasLayer", true, false):
		(layer as CanvasLayer).visible = false
	for control in root.find_children("*", "Control", true, false):
		if control.get_parent() is Window or control.get_parent() == root:
			(control as Control).visible = false
	var camera := Camera3D.new()
	camera.fov = 50.0
	camera.far = 600.0
	root.add_child(camera)
	camera.make_current()
	var npc: Node = city.get_node("NpcAi")
	var agents: Array = []
	for agent in npc._agents:
		if not only.is_empty() and not (str(agent.role) in only):
			continue
		for i in (agent.stations as Array).size():
			if (npc._stations[(agent.stations as Array)[i]] as Dictionary).has("lab_job"):
				agent.stop_index = i
				npc._assign_stop(int(agent.index), true)
				agents.append(agent)
				break
	var state := {}
	for agent in agents:
		state[str(agent.role)] = {"walk": 0, "work": 0, "next": 0.0, "cam": Vector3.ZERO, "wide": false, "done": false}
	var elapsed := 0.0
	var finished := 0
	while elapsed < 420.0 and finished < agents.size():
		await process_frame
		elapsed += 1.0 / 60.0
		for agent in agents:
			var key := str(agent.role).replace(" ", "_")
			var s: Dictionary = state[str(agent.role)]
			if s.done:
				continue
			var body = npc._lab._bodies.get((agent.node as Node3D).get_instance_id())
			if body == null or not bool(agent.get("lab_busy", false)) or not body.visible:
				continue
			var at: Vector3 = body.global_position + Vector3(0, 0.95, 0)
			var facing: Vector3 = body.global_basis.z
			var side: Vector3 = facing.cross(Vector3.UP).normalized()
			if bool(body.tags.get("engage", false)):
				if int(s.work) == 0:
					s.cam = at + side * 3.3 - facing * 0.9 + Vector3(0, 0.5, 0)
					s.focus = at
				if elapsed >= float(s.next) and int(s.work) < WORK_FRAMES:
					await _shot(camera, s.cam, s.focus, "%s_work_%02d" % [key, int(s.work)])
					s.work = int(s.work) + 1
					s.next = elapsed + WORK_GAP
				if int(s.work) == WORK_FRAMES / 2 and not s.wide:
					s.wide = true
					await _shot(camera, s.focus + facing * 9.0 + side * 6.0 + Vector3(0, 3.5, 0), s.focus, "%s_wide" % key)
				if int(s.work) >= WORK_FRAMES:
					s.done = true
					finished += 1
			elif int(s.work) == 0 and str(body.state) in ["walk", "walk_slow"] and elapsed >= float(s.next) and int(s.walk) < WALK_FRAMES:
				await _shot(camera, at + side * 4.0 + facing * 1.5 + Vector3(0, 0.5, 0), at, "%s_walk_%02d" % [key, int(s.walk)])
				s.walk = int(s.walk) + 1
				s.next = elapsed + WALK_GAP
	print("FILMSTRIP done for ", agents.size(), " workers in ", snappedf(elapsed, 1.0), " s into ", out)
	quit()
