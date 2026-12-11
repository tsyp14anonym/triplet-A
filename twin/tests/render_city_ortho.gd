extends SceneTree

## North-up top-down view of a ground rectangle, for comparing the generated city with a real map of the same place.
## godot --display-driver x11 --path src --script tests/render_city_ortho.gd -- <centre_x> <centre_z> <height_m> <aspect> <out.png>

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	var args := OS.get_cmdline_user_args()
	var centre := Vector3(float(args[0]), 0.0, float(args[1]))
	var height := float(args[2])
	var aspect := float(args[3])
	var output := str(args[4])
	root.size = Vector2i(int(768.0 * aspect), 768)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	(city.get_node("EnvironmentSystem") as Node).call("set_time_of_day", 720)
	for unused in 30:
		await process_frame
	var camera := Camera3D.new()
	camera.projection = Camera3D.PROJECTION_ORTHOGONAL
	camera.size = height
	camera.near = 1.0
	camera.far = 4000.0
	city.add_child(camera)
	camera.current = true
	# Daylight, no fog, so the image reads like a map.
	var env := (city.get_node("WorldEnvironment") as WorldEnvironment).environment
	env.fog_enabled = false
	camera.look_at_from_position(centre + Vector3(0.0, 2500.0, 0.0), centre, Vector3(0.0, 0.0, -1.0))
	for unused in 8:
		await process_frame
	root.get_texture().get_image().save_png(output)
	print("ORTHO_OK ", output)
	quit(0)
