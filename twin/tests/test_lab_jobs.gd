extends SceneTree
## The citizens whose jobs come from the people lab (lumberjack, fence painter, street sweeper, carpenter, lake fisherman) are
## watched in the running city: each swaps to its lab body at its work site, performs the job and gives the body back.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_lab_jobs.gd

const SIM_SECONDS := 480.0       # the wood yard is a long walk out on open ground (about 160 m each way)
var failures := 0

func _initialize() -> void:
	call_deferred("_run")

func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1

func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var lab: Node = npc._lab
	_check(lab != null and lab.sites.size() >= 5, "lab sites planned (%d)" % (lab.sites.size() if lab != null else 0))
	var lab_agents: Array = []
	for agent in npc._agents:
		for station_id in agent.stations:
			if (npc._stations[station_id] as Dictionary).has("lab_job"):
				lab_agents.append(agent)
				break
	_check(lab_agents.size() >= 5, "citizens with lab jobs (%d)" % lab_agents.size())
	var roles := {}
	for agent in lab_agents:
		roles[agent.role] = true
	print("ROLES ", roles.keys())
	# Start every lab worker on its first lab stop, as an opening "start active" assignment does.
	for agent in lab_agents:
		for i in (agent.stations as Array).size():
			if (npc._stations[(agent.stations as Array)[i]] as Dictionary).has("lab_job"):
				agent.stop_index = i
				npc._assign_stop(int(agent.index), true)
				break
	Engine.time_scale = 1.0
	var started := {}
	var finished := {}
	var swapped_ok := 0
	var elapsed := 0.0
	var last := Time.get_ticks_usec()
	while elapsed < SIM_SECONDS:
		await process_frame
		elapsed += 1.0 / 60.0 * Engine.time_scale
		for agent in lab_agents:
			var key := int(agent.index)
			var person := agent.node as Node3D
			if bool(agent.get("lab_busy", false)):
				if not started.has(key):
					started[key] = elapsed
					print("START  %-22s %-14s %s at %.0f s" % [str(agent.role), str(agent.name), str(agent.task), elapsed])
				if not person.visible:
					swapped_ok += 1
			elif started.has(key) and not finished.has(key):
				finished[key] = elapsed
				print("FINISH %-22s %-14s %s after %.0f s, body visible=%s" % [str(agent.role), str(agent.name), str(agent.task), elapsed - float(started[key]), person.visible])
				_check(person.visible, "%s is back in its own body" % str(agent.name))
	Engine.time_scale = 1.0
	for agent in lab_agents:
		var station: Dictionary = npc._stations[str(agent.station_id)]
		var where := (agent.node as Node3D).global_position
		print("STATE  %-22s %-14s %s reason=%s motion=%s station=%s route=%d/%d dist_to_curb=%.0f m" % [str(agent.role), str(agent.name), str(agent.task), str(agent.last_block_reason), str(agent.motion_state), str(agent.station_id),
			int(agent.route_index), (agent.route as PackedStringArray).size(), Vector2(where.x - station.resolved_position.x, where.z - station.resolved_position.z).length() if station.has("resolved_position") else -1.0])
	_check(started.size() >= 4, "lab workers that started a job (%d of %d)" % [started.size(), lab_agents.size()])
	_check(finished.size() >= started.size(), "every lab worker that started a job also finished one, none hangs (%d of %d)" % [finished.size(), started.size()])
	_check(swapped_ok > 0, "the citizen's own body was hidden while the lab body worked")
	print("LAB JOBS TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
