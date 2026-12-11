extends SceneTree
## Open-air lab trades do not start a job in rain or a storm: the next assignment of every lab worker is a station that is not a lab one,
## and in clear weather they get their lab job again.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_weather_gating.gd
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
	var environment: Node = city.get_node("EnvironmentSystem")
	environment.call("set_weather", "storm")      # the storm is there from the first frame: no job may have started before it
	for i in 5:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var kernel: Node = npc._society
	var workers: Array = []
	for agent in npc._agents:
		for station_id in agent.stations:
			if (npc._stations[station_id] as Dictionary).has("lab_job"):
				workers.append(agent)
				break
	_check(workers.size() >= 5, "lab workers found (%d)" % workers.size())
	# 1. the next assignment of a worker who has a sheltered stop is that stop in rain and a storm
	var sheltered_workers := 0
	for agent in workers:
		var has_other := false
		for station_id in agent.stations:
			if not (npc._stations[station_id] as Dictionary).has("lab_job"):
				has_other = true
		if has_other:
			sheltered_workers += 1
	environment.call("set_weather", "storm")
	for i in 90:
		await process_frame
	_check(bool(kernel.get("outdoor_work_blocked")), "outdoor work is blocked in a storm")
	for agent in workers:
		var has_other := false
		for station_id in agent.stations:
			if not (npc._stations[station_id] as Dictionary).has("lab_job"):
				has_other = true
		if not has_other:
			continue
		var assignment: Dictionary = kernel.call("request_next_assignment", str(agent.citizen_id), "", "")
		var station := npc._stations.get(str(assignment.get("station_id", "")), {}) as Dictionary
		_check(not station.has("lab_job"), "%s is sent to a sheltered stop in the storm" % str(agent.name))
	# 2. the jobs the city opened its day with finish on their own; the next lab stop of a worker, reached in the storm, is not started:
	# the worker waits at the spot, and starts once the weather clears
	var was_busy := {}
	for agent in workers:
		was_busy[int(agent.index)] = bool(agent.get("lab_busy", false))
	var started_in_storm := 0
	var waiting: Array = []
	var storm_time := 0.0
	while storm_time < 260.0 and waiting.is_empty():
		await process_frame
		storm_time += 1.0 / 60.0
		for agent in workers:
			var busy := bool(agent.get("lab_busy", false))
			if busy and not bool(was_busy[int(agent.index)]):
				started_in_storm += 1
			was_busy[int(agent.index)] = busy
			if str(agent.motion_state) == "sheltering_from_the_weather":
				waiting.append(agent)
	print("STORM after %.0f s: %d open-air jobs started, %d workers waiting in shelter" % [storm_time, started_in_storm, waiting.size()])
	_check(started_in_storm == 0, "nobody starts open-air work in the storm")
	_check(waiting.size() >= 1, "a worker whose next stop is open-air waits in shelter (%d)" % waiting.size())
	environment.call("set_weather", "clear")
	var elapsed_clear := 0.0
	var resumed := 0
	while elapsed_clear < 120.0 and resumed < waiting.size():
		await process_frame
		elapsed_clear += 1.0 / 60.0
		resumed = 0
		for agent in waiting:
			if str(agent.motion_state) != "sheltering_from_the_weather":
				resumed += 1
	_check(resumed == waiting.size() and waiting.size() > 0, "when the weather clears every waiting worker starts work (%d of %d after %.0f s)" % [resumed, waiting.size(), elapsed_clear])
	print("WEATHER GATING TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
