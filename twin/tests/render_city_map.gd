extends SceneTree

## Frames of the generated city: the whole map from the air, then streets in the medina, on an avenue and at a junction.
## Needs a display: godot --display-driver x11 --path src --script tests/render_city_map.gd

var OUTPUT_DIR := "/tmp/city_map" if OS.get_cmdline_user_args().size() == 0 else "/tmp/city_map_t" + OS.get_cmdline_user_args()[0]

func _init() -> void:
	call_deferred("_run")

func _shot(camera: Camera3D, name: String, from: Vector3, to: Vector3) -> void:
	camera.look_at_from_position(from, to, Vector3.UP)
	for unused in 8:
		await process_frame
	root.get_texture().get_image().save_png("%s/%s.png" % [OUTPUT_DIR, name])

func _run() -> void:
	DirAccess.make_dir_recursive_absolute(OUTPUT_DIR)
	root.size = Vector2i(1400, 800)
	var started := Time.get_ticks_msec()
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	(city.get_node("EnvironmentSystem") as Node).call("set_time_of_day", int(OS.get_cmdline_user_args()[0]) if OS.get_cmdline_user_args().size() > 0 else 720)
	for unused in 40:
		await process_frame
	print("RENDER_MAP loaded in ", Time.get_ticks_msec() - started, " ms")
	var camera := Camera3D.new()
	camera.fov = 55.0
	camera.far = 4000.0
	city.add_child(camera)
	camera.current = true
	var layout := CityLayout.get_layout()
	print("RENDER_MAP lots=", layout.lots.size(), " trees=", layout.trees.size(), " buildings=", get_nodes_in_group("buildings").size(), "+", get_nodes_in_group("backdrop_buildings").size())
	camera.far = 12000.0
	var env := (city.get_node("WorldEnvironment") as WorldEnvironment).environment
	var square: Vector2 = layout.square
	await _shot(camera, "1_overview", Vector3(0.0, 4200.0, 1.0), Vector3(0.0, 0.0, 0.0))
	await _shot(camera, "2_oblique", Vector3(-900.0, 650.0, 900.0), Vector3(0.0, 0.0, 0.0))
	await _shot(camera, "3_lake", Vector3(0.0, 380.0, -1100.0), Vector3(0.0, 0.0, 600.0))
	await _shot(camera, "4_city_air", Vector3(square.x - 180.0, 210.0, square.y + 260.0), Vector3(square.x, 0.0, square.y))
	await _shot(camera, "5_roundabout", Vector3(square.x - 70.0, 40.0, square.y + 90.0), Vector3(square.x, 0.0, square.y))
	await _shot(camera, "6_street", Vector3(square.x - 150.0, 2.6, square.y + 20.0), Vector3(square.x - 20.0, 4.0, square.y - 10.0))
	print("RENDER_MAP_OK ", OUTPUT_DIR)
	quit(0)
