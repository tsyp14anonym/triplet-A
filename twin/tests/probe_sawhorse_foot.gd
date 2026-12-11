extends SceneTree
## Where the lumberjack's feet are against the sawhorses' collision boxes and legs (mesh bounds), during the log-sawing job.
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 8:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var lab: Node = npc._lab
	var worker: Dictionary = {}
	for a in npc._agents:
		if str(a.role) == "lumberjack":
			worker = a
	var t := 0.0
	var worst := 0.0
	var report := ""
	var sampler := Node.new()
	sampler.set_script(load("res://../tests/late_sampler.gd"))
	root.add_child(sampler)
	var state := {"worst": 0.0, "text": ""}
	sampler.set("callback", func():
		var body = lab._bodies.get((worker.node as Node3D).get_instance_id())
		if body == null or not body.visible:
			return
		for id in lab.sites:
			var prop = lab.world.props.get("%s:sawhorses" % str(id))
			if prop == null:
				continue
			for shape_node in prop.find_children("*", "CollisionShape3D", true, false):
				var shape := shape_node as CollisionShape3D
				if not (shape.shape is BoxShape3D):
					continue
				var local: Vector3 = shape.global_transform.affine_inverse() * (body.att["LeftFoot"] as Node3D).global_position
				var size := (shape.shape as BoxShape3D).size
				var inside := Vector3(size.x * 0.5 - absf(local.x), size.y * 0.5 - absf(local.y), size.z * 0.5 - absf(local.z))
				if inside.x > 0.0 and inside.z > 0.0 and inside.y > -0.2:
					var depth := minf(inside.x, inside.z)
					if depth > float(state.worst):
						state.worst = depth
						state.text = "shape %s size %s local foot %s state=%s" % [shape.name, size, local, str(body.state)])
	while t < 160.0:
		await process_frame
		t += 1.0 / 60.0
	print("SAWHORSE worst depth ", state.worst, " ", state.text)
	for id in lab.sites:
		var prop = lab.world.props.get("%s:sawhorses" % str(id))
		if prop != null:
			for n in prop.find_children("*", "MeshInstance3D", true, false):
				var m := n as MeshInstance3D
				print("MESH ", m.name, " local aabb ", m.get_aabb(), " at ", m.position)
	quit()
