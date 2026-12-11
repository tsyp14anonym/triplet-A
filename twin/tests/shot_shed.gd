extends SceneTree
func _initialize() -> void:
	call_deferred("_run")
func _shot(camera: Camera3D, from: Vector3, at: Vector3, name: String) -> void:
	camera.look_at_from_position(from, at)
	for i in 5:
		await process_frame
	await RenderingServer.frame_post_draw
	root.get_viewport().get_texture().get_image().save_png("/tmp/shed_shots/%s.png" % name)
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 40:
		await process_frame
	DirAccess.make_dir_recursive_absolute("/tmp/shed_shots")
	var camera := Camera3D.new()
	camera.fov = 60.0
	camera.far = 600.0
	root.add_child(camera)
	camera.make_current()
	var site: Dictionary = city.get_node("NpcAi")._lab.sites["carpentry_yard_1"]
	var o: Vector3 = site.origin
	var yaw := float(site.yaw)
	var front := Vector3(sin(yaw), 0, cos(yaw))
	var side := Vector3(cos(yaw), 0, -sin(yaw))
	print("SITE ", o, " yaw=", yaw, " lane=", site.lane, " curb=", site.curb)
	var at := o + Vector3(0, 1.2, 0)
	await _shot(camera, at + front * 9.0 + Vector3(0, 4.0, 0), at, "front")
	await _shot(camera, at + side * 9.0 + Vector3(0, 2.5, 0), at, "side")
	await _shot(camera, at + front * 3.0 + side * 3.0 + Vector3(0, 12.0, 0), o, "above")
	await _shot(camera, at - front * 9.0 + Vector3(0, 4.0, 0), at, "behind")
	quit()
