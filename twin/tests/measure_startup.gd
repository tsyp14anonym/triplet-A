extends SceneTree

## Where the start-up time goes while the city is built: every node's own _ready that took a noticeable time.
##     godot --display-driver x11 --path src --script tests/measure_startup.gd

var _ready_log: Array = []

func _on_ready(node: Node) -> void:
	_ready_log.append([str(node.get_path()), Time.get_ticks_msec(), node.get_script().resource_path.get_file() if node.get_script() != null else node.get_class()])

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	var begin := Time.get_ticks_msec()
	print("STARTUP engine up at %d ms" % begin)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	var instantiated := Time.get_ticks_msec()
	print("STARTUP city scene loaded and instantiated: %d ms" % (instantiated - begin))
	var pending: Array = [city]
	while not pending.is_empty():
		var node: Node = pending.pop_back()
		pending.append_array(node.get_children())
		node.ready.connect(_on_ready.bind(node), CONNECT_ONE_SHOT)
	root.add_child(city)
	var built := Time.get_ticks_msec()
	print("STARTUP all _ready functions: %d ms" % (built - instantiated))
	var previous := instantiated
	var rows := []
	for entry in _ready_log:
		var spent: int = int(entry[1]) - previous
		previous = int(entry[1])
		if spent >= 150:
			rows.append([spent, entry[0], entry[2]])
	rows.sort_custom(func(a, b): return a[0] > b[0])
	for row in rows.slice(0, 25):
		print("STARTUP   %5d ms  %s  (%s)" % [row[0], row[1], row[2]])
	var dump_path := OS.get_environment("CGZ_DUMP")
	if not dump_path.is_empty():
		var lines: Array = []
		for node_value in get_nodes_in_group("building_night_lights"):
			var node := node_value as Node3D
			lines.append("%s %.3f %.3f %.3f" % [node.name, node.global_position.x, node.global_position.y, node.global_position.z])
		lines.sort()
		var file := FileAccess.open(dump_path, FileAccess.WRITE)
		file.store_string("\n".join(lines))
		file.close()
		print("STARTUP dumped %d lanterns" % lines.size())
	var props_path := OS.get_environment("CGZ_DUMP_PROPS")
	if not props_path.is_empty():
		var prop_rows: Array = []
		for group_name in ["urban_props", "npc_activity_props", "npc_interaction_props"]:
			for node_value in get_nodes_in_group(group_name):
				var node := node_value as Node3D
				if node == null:
					continue
				var detail := ""
				for mesh_value in node.find_children("*", "MeshInstance3D", true, false):
					var mesh_node := mesh_value as MeshInstance3D
					if mesh_node.mesh != null:
						var size := mesh_node.mesh.get_aabb().size
						detail += " [%d %.2f %.2f %.2f]" % [mesh_node.mesh.get_surface_count(), size.x, size.y, size.z]
				prop_rows.append("%s %s %.3f %.3f %.3f vis=%s%s" % [group_name, node.name, node.global_position.x, node.global_position.y, node.global_position.z, str(node.visible), detail])
		prop_rows.sort()
		var props_file := FileAccess.open(props_path, FileAccess.WRITE)
		props_file.store_string("\n".join(prop_rows))
		props_file.close()
		print("STARTUP dumped %d props" % prop_rows.size())
	var frames := 0
	var frame_started := Time.get_ticks_msec()
	while frames < 700 and city.get_node_or_null("StaticBatches") == null:
		await process_frame
		frames += 1
		print("STARTUP   frame %d took %d ms" % [frames, Time.get_ticks_msec() - frame_started])
		frame_started = Time.get_ticks_msec()
	print("STARTUP static batching finished %d ms after the world was built (%d frames)" % [Time.get_ticks_msec() - built, frames])
	quit()
