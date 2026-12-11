extends SceneTree
## Puts the camera in front of two house fences of the running city and saves what it sees (no waiting for anyone to arrive).
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 40:
		await process_frame
	var camera := Camera3D.new()
	camera.fov = 60.0
	camera.far = 600.0
	root.add_child(camera)
	camera.make_current()
	var lab: Node = city.get_node("NpcAi")._lab
	var ids: Array = []
	for id in lab.sites:
		if str(lab.sites[id].type) in OS.get_environment("SITE_TYPES").split(","):
			ids.append(id)
	ids.sort()
	DirAccess.make_dir_recursive_absolute("/tmp/site_shots")
	for k in mini(3, ids.size()):
		var s: Dictionary = lab.sites[ids[k]]
		var o: Vector3 = s.origin
		var yaw := float(s.yaw)
		var front := Vector3(sin(yaw), 0.0, cos(yaw))
		var side := Vector3(cos(yaw), 0.0, -sin(yaw))
		var depth := float(s.get("depth", 6.5))
		camera.look_at_from_position(o + front * (depth * 0.5 + 9.0) + side * 3.0 + Vector3(0, 5.0, 0), o - front * (depth * 0.3) + Vector3(0, 1.0, 0))
		for i in 6:
			await process_frame
		await RenderingServer.frame_post_draw
		root.get_viewport().get_texture().get_image().save_png("/tmp/site_shots/%s.png" % str(ids[k]))
		print("SHOT ", ids[k], " at ", o)
	quit()
