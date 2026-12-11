extends SceneTree
## Follows the construction worker from the start of his shift: where his lab body is, its state, and the site's gate and lane.
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 4:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var worker: Dictionary = {}
	for a in npc._agents:
		if str(a.role) == OS.get_environment("PROBE_ROLE"):
			worker = a
	var station: Dictionary = npc._stations[(worker.stations as Array)[0]]
	var site: Dictionary = npc._lab.sites[str(station.lab_site)]
	print("SITE ", site.origin, " yaw ", snappedf(float(site.yaw), 0.01), " lane ", site.lane, " curb ", site.curb)
	worker.stop_index = 0
	npc._assign_stop(int(worker.index), true)
	var t := 0.0
	var next := 0.0
	while t < 160.0:
		await process_frame
		t += 1.0 / 60.0
		if t >= next:
			next += 5.0
			var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
			var info := "no body yet"
			if body != null:
				info = "pos=(%.2f,%.2f,%.2f) state=%s engage=%s goal=(%.2f,%.2f) station=%s" % [body.global_position.x, body.global_position.y, body.global_position.z, str(body.state), str(body.tags.get("engage", false)), body.walk_goal.x if body.walk_goal.is_finite() else 0.0, body.walk_goal.z if body.walk_goal.is_finite() else 0.0, str(worker.station_id).right(14)]
			print("T %3.0f busy=%s %s citizen=%s" % [t, str(worker.get("lab_busy", false)), info, str((worker.node as Node3D).global_position)])
	var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
	var p := Vector2(body.global_position.x, body.global_position.z)
	print("PENETRATIONS_AT_BODY ", npc._guard._penetrations(p, 0.28, [], body, {}))
	for box in npc._guard._obbs:
		if Vector2(box.centre.x, box.centre.z).distance_to(p) < 4.0:
			print("OBB_NEAR ", box)
	for r in npc._guard._rects:
		if (r[0] as Rect2).grow(2.5).has_point(p):
			print("RECT_NEAR ", r)
	print("STATE ", body.state, " tags ", body.tags, " yaw ", body.yaw())
	var goal: Vector3 = body.walk_goal
	print("GOAL ", goal, " body ", body.global_position, " dist ", Vector2(goal.x - body.global_position.x, goal.z - body.global_position.z).length())
	print("PEN_AT_GOAL(0.12) ", npc._guard._penetrations(Vector2(goal.x, goal.z), 0.12, [], body, {}))
	print("PEN_AT_GOAL(0.28) ", npc._guard._penetrations(Vector2(goal.x, goal.z), 0.28, [], body, {}))
	quit()
