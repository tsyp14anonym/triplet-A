extends SceneTree
## One worker of ROLE at his site, shot from two sides while he works: ROLE=lumberjack|"lake fisherman" godot ... --script ../tests/shot_role.gd
func _initialize() -> void:
	call_deferred("_run")
func _shot(camera: Camera3D, from: Vector3, at: Vector3, name: String) -> void:
	camera.look_at_from_position(from, at)
	for i in 4:
		await process_frame
	await RenderingServer.frame_post_draw
	root.get_viewport().get_texture().get_image().save_png("/tmp/role_shots/%s.png" % name)
func _run() -> void:
	var role := OS.get_environment("ROLE")
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 40:
		await process_frame
	DirAccess.make_dir_recursive_absolute("/tmp/role_shots")
	var camera := Camera3D.new()
	camera.fov = 55.0
	root.add_child(camera)
	camera.make_current()
	var npc: Node = city.get_node("NpcAi")
	var worker: Dictionary = {}
	for a in npc._agents:
		if str(a.role) == role:
			worker = a
	var station: Dictionary = npc._stations[(worker.stations as Array)[0]]
	var site: Dictionary = npc._lab.sites[str(station.lab_site)]
	site.curb = site.lane
	(worker.node as Node3D).global_position = Vector3(site.lane.x, 0.16, site.lane.z)
	worker.stop_index = 0
	npc._assign_stop(int(worker.index), true)
	var t := 0.0
	var engaged := -1.0
	var shots := 0
	while t < 100.0 and shots < 12:
		await process_frame
		t += 1.0 / 60.0
		var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
		if int(t * 60) % 600 == 0:
			print("TRACE t=%.0f body=%s state=%s pos=%s goal=%s" % [t, str(body != null), str(body.state) if body != null else "-", str(body.global_position) if body != null else "-", str(body.walk_goal) if body != null else "-"])
		if body == null or not body.visible or not bool(body.tags.get("engage", false)):
			continue
		if engaged < 0.0:
			engaged = t
		if t - engaged < 3.0 + float(shots) * 1.1:
			continue
		var at: Vector3 = body.global_position + Vector3(0, 0.9, 0)
		var facing: Vector3 = body.global_basis.z
		var side: Vector3 = facing.cross(Vector3.UP).normalized()
		await _shot(camera, at + facing * 2.2 + side * 1.0 + Vector3(0, 0.3, 0), at, "front_%d" % shots)
		shots += 1
	print("SHOTS ", shots, " engaged=", engaged)
	quit()
