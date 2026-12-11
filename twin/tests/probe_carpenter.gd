extends SceneTree
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 40:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var worker: Dictionary = {}
	var station: Dictionary = {}
	for a in npc._agents:
		for sid in a.stations:
			var st: Dictionary = npc._stations[sid]
			if str(st.get("lab_site", "")) == "carpentry_yard_1" and worker.is_empty():
				worker = a
				station = st
	if worker.is_empty():
		print("NOWORKER")
		quit()
		return
	var site: Dictionary = npc._lab.sites["carpentry_yard_1"]
	(worker.node as Node3D).global_position = Vector3(site.curb.x, 0.16, site.curb.z)
	worker.stop_index = 0
	npc._assign_stop(int(worker.index), true)
	var t := 0.0
	var engaged := -1.0
	while t < 90.0 and engaged < 0.0:
		await process_frame
		t += 1.0 / 60.0
		var body = npc._lab._bodies.get((worker.node as Node3D).get_instance_id())
		if body != null and bool(body.tags.get("engage", false)):
			engaged = t
		if int(t * 60) % 480 == 0 and body != null:
			print("TRACE t=%.0f state=%s pos=%s goal=%s" % [t, str(body.state), str(body.global_position), str(body.walk_goal)])
	print("RESULT engaged_at=", engaged, " site=", site.origin)
	quit()
