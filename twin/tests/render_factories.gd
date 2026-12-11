extends SceneTree

## Frames of the factories and their gas clouds: a factory up close, the plume drifting off, and the whole city.
## Needs a display: godot --display-driver x11 --script tests/render_factories.gd

var OUTPUT_DIR := OS.get_environment("FACTORY_SHOTS") if OS.has_environment("FACTORY_SHOTS") else "/tmp/city_factories"

func _init() -> void:
	call_deferred("_run")

func _shot(camera: Camera3D, name: String, from: Vector3, to: Vector3) -> void:
	camera.look_at_from_position(from, to, Vector3.UP)
	for unused in 6:
		await process_frame
	root.get_texture().get_image().save_png("%s/%s.png" % [OUTPUT_DIR, name])

func _run() -> void:
	DirAccess.make_dir_recursive_absolute(OUTPUT_DIR)
	root.size = Vector2i(1280, 720)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	for unused in 30:
		await process_frame
	var system := city.get_node("Factories")
	system.call("set_mode", "", "on")
	system.call("simulate", 170.0)
	var camera := Camera3D.new()
	camera.fov = 52.0
	camera.far = 3000.0
	city.add_child(camera)
	camera.current = true
	var all := system.get("factories") as Array
	for index in all.size():
		var centre := (all[index] as Dictionary).centre as Vector3
		var outward := signf(centre.x)
		await _shot(camera, "%d_factory_close" % (index + 1), centre + Vector3(outward * 70.0, 26.0, 80.0), centre + Vector3(0.0, 12.0, 0.0))
		await _shot(camera, "%d_plume" % (index + 1), centre + Vector3(outward * 230.0, 110.0, 260.0), centre + Vector3(-outward * 60.0, 40.0, 0.0))
	await _shot(camera, "9_city", Vector3(0.0, 900.0, 900.0), Vector3(0.0, 0.0, 0.0))
	print("FACTORY_RENDER|clouds=", (system.get("puffs") as Array).size(), "|output=", OUTPUT_DIR)
	quit(0)
