extends SceneTree
## Runs the real control room (the scene the launcher opens) and reports, every 10 s, the clock, the weather and what
## the citizens with lab jobs are doing, then saves pictures of a lab worker and of a few citizens close up.
## godot --display-driver x11 --path src --script ../tests/probe_live_lab_jobs.gd -- seconds=180 out=/tmp/live

var out := "/tmp/live"
var seconds := 180.0

func _initialize() -> void:
	for arg in OS.get_cmdline_user_args():
		if arg.begins_with("seconds="):
			seconds = float(arg.get_slice("=", 1))
		elif arg.begins_with("out="):
			out = arg.get_slice("=", 1)
	DirAccess.make_dir_recursive_absolute(out)
	change_scene_to_file("res://scenes/ControlRoom.tscn")
	call_deferred("_run")

func _city() -> Node:
	for node in root.find_children("*", "Node3D", true, false):
		if node.get_node_or_null("NpcAi") != null:
			return node
	return null

func _run() -> void:
	var city: Node = null
	while city == null:
		await process_frame
		city = _city()
	var npc: Node = city.get_node("NpcAi")
	var env: Node = city.get_node_or_null("EnvironmentSystem")
	var start := Time.get_ticks_msec()
	var shot_done := false
	var next_report := 0.0
	while (Time.get_ticks_msec() - start) / 1000.0 < seconds:
		await process_frame
		var t := (Time.get_ticks_msec() - start) / 1000.0
		if t < next_report:
			continue
		next_report = t + 10.0
		var conditions: Dictionary = env.call("get_conditions") if env != null else {}
		var with_lab := 0
		var busy := 0
		var heading := 0
		var roles := {}
		var lab_station_count := 0
		for value in npc._stations.values():
			if (value as Dictionary).has("lab_job"):
				lab_station_count += 1
		for agent in npc._agents:
			var has_lab := false
			for station_id in agent.get("stations", []):
				if (npc._stations.get(station_id, {}) as Dictionary).has("lab_job"):
					has_lab = true
			if has_lab:
				with_lab += 1
				var role := str(agent.get("role", agent.get("job", "?")))
				roles[role] = int(roles.get(role, 0)) + 1
				if bool(agent.get("lab_busy", false)):
					busy += 1
				elif (npc._stations.get(str(agent.get("station_id", "")), {}) as Dictionary).has("lab_job"):
					heading += 1
		print("LIVE t=%.0f s clock=%s weather=%s agents=%d lab_stations=%d with_lab=%d heading=%d working=%d lab_ready=%s roles=%s" % [
			t, conditions.get("time_text", "?"), conditions.get("weather_label", "?"), npc._agents.size(), lab_station_count,
			with_lab, heading, busy, str(npc._lab.get("ready_to_perform")) if npc._lab != null else "no lab", roles])
		var shown := 0
		for body in (npc._lab._bodies as Dictionary).values():
			if (body as Node3D).is_visible_in_tree():
				shown += 1
		print("LIVE   lab bodies shown=%d time_scale=%.2f conditions=%s" % [shown, Engine.time_scale, conditions])
		if shown >= 3 and t > 20.0 and not shot_done:
			shot_done = true
			await _shoot_workers(city, npc)
	quit()

func _shoot_workers(city: Node, npc: Node) -> void:
	var camera := Camera3D.new()
	camera.fov = 50.0
	city.add_child(camera)
	var previous := city.get_viewport().get_camera_3d()
	camera.make_current()
	var index := 0
	for body in (npc._lab._bodies as Dictionary).values():
		var node := body as Node3D
		if node == null or not node.is_visible_in_tree():
			continue
		var at := node.global_position + Vector3(0, 1.0, 0)
		camera.look_at_from_position(at + Vector3(3.0, 1.2, 3.0), at)
		for i in 3:
			await process_frame
		await RenderingServer.frame_post_draw
		city.get_viewport().get_texture().get_image().save_png("%s/lab_%d.png" % [out, index])
		print("LIVE shot lab_%d at %s" % [index, node.global_position])
		index += 1
		if index >= 6:
			break
	# The coffee carts (and whoever serves at one) and a few citizens walking, close up.
	var carts := 0
	for value in root.find_children("*", "Node3D", true, false):
		var node := value as Node3D
		if carts < 2 and node.name.begins_with("CoffeeCart") and node.is_visible_in_tree():
			var at := node.global_position + Vector3(0, 1.0, 0)
			camera.look_at_from_position(at + Vector3(4.0, 2.0, 4.0), at)
			for i in 3:
				await process_frame
			await RenderingServer.frame_post_draw
			city.get_viewport().get_texture().get_image().save_png("%s/cart_%d.png" % [out, carts])
			print("LIVE shot cart_%d %s at %s" % [carts, node.get_path(), node.global_position])
			carts += 1
	var walkers := 0
	for agent in npc._agents:
		var person := agent.node as Node3D
		if walkers >= 4 or person == null or not person.is_visible_in_tree() or float(agent.get("last_speed", 0.0)) < 0.3:
			continue
		var at := person.global_position + Vector3(0, 0.9, 0)
		var forward := -person.global_transform.basis.z
		camera.look_at_from_position(at + forward * 2.6 + Vector3(0.8, 0.4, 0.0), at)
		for i in 2:
			await process_frame
		await RenderingServer.frame_post_draw
		city.get_viewport().get_texture().get_image().save_png("%s/walker_%d.png" % [out, walkers])
		print("LIVE shot walker_%d %s role=%s" % [walkers, person.name, str(agent.get("role", "?"))])
		walkers += 1
	if previous != null:
		previous.make_current()
	camera.queue_free()
