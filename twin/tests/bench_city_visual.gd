extends SceneTree

## Frame cost of the city from six fixed viewpoints, so a change to the look can be weighed against its price.
## Needs a display: godot --display-driver x11 --path src --script ../tests/bench_city_visual.gd [-- label]
## Prints one line per viewpoint (average and 95th percentile frame time, draw calls) and appends a summary to /tmp/city_bench.txt.

const WARMUP_FRAMES := 40
const SAMPLE_FRAMES := 120

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	DisplayServer.window_set_vsync_mode(DisplayServer.VSYNC_DISABLED)
	root.size = Vector2i(1600, 900)
	var label := "run"
	for argument in OS.get_cmdline_user_args():
		if argument != "novehicles":
			label = argument
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	(city.get_node("EnvironmentSystem") as Node).call("set_time_of_day", 720)
	for unused in 60:
		await process_frame
	var hide_vehicles := OS.get_cmdline_user_args().has("novehicles")
	if hide_vehicles:
		for group in ["vehicles", "emergency_vehicles", "backdrop_vehicles"]:
			for value in get_nodes_in_group(group):
				if value is Node3D:
					(value as Node3D).visible = false
	var camera := Camera3D.new()
	camera.fov = 60.0
	camera.far = 12000.0
	city.add_child(camera)
	camera.current = true
	var square: Vector2 = CityLayout.get_layout().square
	var views := {
		"overview": [Vector3(-900.0, 650.0, 900.0), Vector3.ZERO],
		"lake": [Vector3(0.0, 380.0, -1100.0), Vector3(0.0, 0.0, 600.0)],
		"city_air": [Vector3(square.x - 180.0, 210.0, square.y + 260.0), Vector3(square.x, 0.0, square.y)],
		"roundabout": [Vector3(square.x - 70.0, 40.0, square.y + 90.0), Vector3(square.x, 0.0, square.y)],
		"street": [Vector3(square.x - 150.0, 2.6, square.y + 20.0), Vector3(square.x - 20.0, 4.0, square.y - 10.0)],
		"quay": [Vector3(square.x + 20.0, 3.0, square.y + 480.0), Vector3(square.x + 60.0, 6.0, square.y + 700.0)],
	}
	var lines: Array = []
	var total := 0.0
	print("BENCH adapter=", RenderingServer.get_video_adapter_name(), " label=", label)
	for name in views:
		camera.look_at_from_position(views[name][0], views[name][1], Vector3.UP)
		for unused in WARMUP_FRAMES:
			await process_frame
		var times: Array = []
		for unused in SAMPLE_FRAMES:
			var started := Time.get_ticks_usec()
			await process_frame
			times.append(float(Time.get_ticks_usec() - started) / 1000.0)
		times.sort()
		var mean := 0.0
		for value in times:
			mean += float(value)
		mean /= float(times.size())
		var p95: float = times[int(times.size() * 0.95)]
		var draws := int(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TOTAL_DRAW_CALLS_IN_FRAME))
		total += mean
		lines.append("%-11s avg %6.2f ms  p95 %6.2f ms  draws %5d" % [name, mean, p95, draws])
		print("BENCH ", lines[lines.size() - 1])
	var summary := "[%s] mean of views %.2f ms (%.0f fps), texture memory %.0f MB" % [label, total / float(views.size()), 1000.0 / (total / float(views.size())), float(RenderingServer.get_rendering_info(RenderingServer.RENDERING_INFO_TEXTURE_MEM_USED)) / 1048576.0]
	print("BENCH ", summary)
	var file := FileAccess.open("/tmp/city_bench.txt", FileAccess.READ_WRITE) if FileAccess.file_exists("/tmp/city_bench.txt") else FileAccess.open("/tmp/city_bench.txt", FileAccess.WRITE)
	file.seek_end()
	file.store_line(summary)
	for line in lines:
		file.store_line("   " + str(line))
	file.close()
	quit(0)
