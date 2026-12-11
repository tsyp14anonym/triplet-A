extends SceneTree

## Close-ups of what stands in the streets (a car, a citizen, street furniture, a lamp, the road surface), to judge model and
## material quality. godot --display-driver x11 --path src --script ../tests/render_city_closeups.gd [-- minute_of_day]

var OUT := "/tmp/city_close"

func _init() -> void:
	call_deferred("_run")

func _shot(camera: Camera3D, name: String, from: Vector3, to: Vector3) -> void:
	camera.look_at_from_position(from, to, Vector3.UP)
	for unused in 10:
		await process_frame
	root.get_texture().get_image().save_png("%s/%s.png" % [OUT, name])

func _nearest(group: String, to: Vector3) -> Node3D:
	var best: Node3D = null
	var best_distance := INF
	for value in get_nodes_in_group(group):
		if value is Node3D and (value as Node3D).is_visible_in_tree():
			var distance := (value as Node3D).global_position.distance_to(to)
			if distance < best_distance:
				best_distance = distance
				best = value as Node3D
	return best

func _run() -> void:
	DirAccess.make_dir_recursive_absolute(OUT)
	root.size = Vector2i(1600, 900)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	var args := OS.get_cmdline_user_args()
	(city.get_node("EnvironmentSystem") as Node).call("set_time_of_day", int(args[0]) if args.size() > 0 else 720)
	for unused in 150:
		await process_frame
	var camera := Camera3D.new()
	camera.fov = 50.0
	camera.far = 3000.0
	city.add_child(camera)
	camera.current = true
	var square: Vector2 = CityLayout.get_layout().square
	var centre := Vector3(square.x, 0.0, square.y)
	var car := _nearest("vehicles", centre)
	if car != null:
		var p := car.global_position
		var side := car.global_transform.basis.x.normalized()
		await _shot(camera, "car_side", p + side * 6.5 + Vector3(0, 1.4, 0), p + Vector3(0, 0.8, 0))
		await _shot(camera, "car_rear", p - car.global_transform.basis.z * 7.0 + Vector3(0, 1.8, 0) + side * 1.5, p + Vector3(0, 0.9, 0))
	var citizen := _nearest("pedestrians", centre)
	if citizen != null:
		var p := citizen.global_position
		await _shot(camera, "citizen", p + Vector3(2.6, 1.5, 2.6), p + Vector3(0, 1.1, 0))
	var prop := _nearest("urban_props", centre)
	if prop != null:
		var p := prop.global_position
		await _shot(camera, "prop", p + Vector3(3.5, 1.8, 3.5), p + Vector3(0, 0.6, 0))
	await _shot(camera, "road", centre + Vector3(30, 1.7, 5), centre + Vector3(0, 0.0, 12))
	await _shot(camera, "road_down", centre + Vector3(14, 4.5, 6), centre + Vector3(0, 0.0, 12))
	print("CLOSEUPS_OK car=", car != null, " citizen=", citizen != null, " prop=", prop != null)
	quit()
