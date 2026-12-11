extends SceneTree
## The fence painter at his house fence: his pavement point is moved to the fence's lane so he starts working at once, then three views.
func _initialize() -> void:
	call_deferred("_run")
func _shot(camera: Camera3D, from: Vector3, at: Vector3, name: String) -> void:
	camera.look_at_from_position(from, at)
	for i in 4:
		await process_frame
	await RenderingServer.frame_post_draw
	root.get_viewport().get_texture().get_image().save_png("/tmp/brush_shots/%s.png" % name)
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 40:
		await process_frame
	DirAccess.make_dir_recursive_absolute("/tmp/brush_shots")
	var camera := Camera3D.new()
	camera.fov = 55.0
	camera.far = 600.0
	root.add_child(camera)
	camera.make_current()
	var npc: Node = city.get_node("NpcAi")
	var worker: Dictionary = {}
	for a in npc._agents:
		if str(a.role) == "fence painter":
			worker = a
	var station: Dictionary = npc._stations[(worker.stations as Array)[0]]
	var site: Dictionary = npc._lab.sites[str(station.lab_site)]
	site.curb = site.lane
	(worker.node as Node3D).global_position = Vector3(site.lane.x, 0.16, site.lane.z)
	worker.stop_index = 0
	npc._assign_stop(int(worker.index), true)
	var t := 0.0
	var shots := 0
	var next_print := 0.0
	var prop_key := "%s:fence" % str(station.lab_site)
	var engaged_at := -1.0
	while t < 230.0 and not (engaged_at > 0.0 and t - engaged_at > 60.0):
		await process_frame
		t += 1.0 / 60.0
		var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
		if body != null and bool(body.tags.get("engage", false)) and engaged_at < 0.0:
			engaged_at = t
		if t >= next_print and body != null:
			next_print += 3.0
			var prop = npc._lab.world.props.get(prop_key)
			var gp: Vector3 = body.global_position
			for pen in npc._guard._penetrations(Vector2(gp.x, gp.z), 0.3, [], body, {}):
				print("PEN ", pen.label, " ", pen.depth, " ", pen.push)
			if prop != null and prop.has_meta("real_boards"):
				var rb: Array = prop.get_meta("real_boards")
				print("COL ", t, " ", (rb[3].material_override as StandardMaterial3D).albedo_color, " ", prop.state.values)
			print("TRACE t=%.0f state=%s engage=%s pos=%s prop_claims=%s goal=%s busy=%s" % [t, str(body.state), str(body.tags.get("engage", false)), str(body.global_position), str(prop.claims.keys()) if prop != null else "noprop", str(body.walk_goal), str(worker.get("lab_busy", false))])
		if body == null or not body.visible or not bool(body.tags.get("engage", false)) or shots >= 10 or engaged_at < 0.0 or t - engaged_at < 30.0 + float(shots) * 1.6:
			continue
		var at: Vector3 = body.global_position + Vector3(0, 1.0, 0)
		var facing: Vector3 = body.global_basis.z
		var side: Vector3 = facing.cross(Vector3.UP).normalized()
		await _shot(camera, at + side * 1.1 - facing * 0.3 + Vector3(0, 0.15, 0), at + facing * 0.45 + Vector3(0, 0.1, 0), "brush_%d" % shots)
		shots += 1
	var pr = npc._lab.world.props.get(prop_key)
	for m in pr.find_children("*", "MeshInstance3D", true, false):
		print("MESH ", m.name, " vis=", m.is_visible_in_tree(), " ", m.global_position)
	for b in pr.get_meta("real_boards"):
		print("BOARD ", (b.material_override as StandardMaterial3D).albedo_color if b != null else "none")
	print("VALUES ", pr.state.values, " t=", t, " engaged=", engaged_at)
	print("SHOTS ", shots)
	quit()
