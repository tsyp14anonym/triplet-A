extends SceneTree
## Hands inside the worker's own torso, and soles below the ground, for every lab job in turn.
const Ground := preload("res://lab/ground.gd")
var worst := {}
var sunk := {}
var armed := false
var npc: Node
func _initialize() -> void:
	call_deferred("_run")
func _seg_dist(p: Vector3, a: Vector3, b: Vector3) -> float:
	var ab := b - a
	var t := clampf((p - a).dot(ab) / maxf(ab.length_squared(), 0.0001), 0.0, 1.0)
	return p.distance_to(a + ab * t)
func _sample() -> void:
	if not armed:
		return
	for key in npc._lab._bodies:
		var body = npc._lab._bodies[key]
		if not is_instance_valid(body) or not body.visible or not bool(body.tags.get("engage", false)):
			continue
		var hips: Vector3 = (body.att["Hips"] as Node3D).global_position
		var neck: Vector3 = (body.att["Neck"] as Node3D).global_position
		var chest: Vector3 = (body.att["Chest"] as Node3D).global_position
		var name := str(body.name).left(18)
		for hand in ["LeftHand", "RightHand", "LeftLowerArm", "RightLowerArm"]:
			var p: Vector3 = (body.att[hand] as Node3D).global_position
			var d := minf(_seg_dist(p, hips, chest), _seg_dist(p, chest, neck))
			var depth: float = 0.15 * float(body.scale_k) - d
			if depth > 0.0:
				var k := "%s %s" % [name, hand]
				worst[k] = maxf(float(worst.get(k, 0.0)), depth)
		for foot in ["LeftFoot", "RightFoot"]:
			var f: Vector3 = (body.att[foot] as Node3D).global_position
			var low: float = f.y - body.ankle_h - Ground.surface(f.x, f.z)
			if low < -0.03:
				var k2 := "%s %s" % [name, foot]
				sunk[k2] = minf(float(sunk.get(k2, 0.0)), low)
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 30:
		await process_frame
	npc = city.get_node("NpcAi")
	var sampler := Node.new()
	sampler.set_script(load("res://../tests/late_sampler.gd"))
	sampler.set("callback", Callable(self, "_sample"))
	root.add_child(sampler)
	var lab_agents: Array = []
	for agent in npc._agents:
		for i in (agent.stations as Array).size():
			if (npc._stations[(agent.stations as Array)[i]] as Dictionary).has("lab_job"):
				agent.stop_index = i
				npc._assign_stop(int(agent.index), true)
				lab_agents.append(agent)
				break
	armed = true
	var t := 0.0
	while t < 200.0:
		await process_frame
		t += 1.0 / 60.0
	for k in worst:
		print("HANDIN ", k, " ", snappedf(worst[k], 0.001))
	for k in sunk:
		print("SUNK ", k, " ", snappedf(sunk[k], 0.001))
	print("DONE")
	quit()
