extends SceneTree
## Which open-air trades each condition keeps indoors: rain, storm and night stop all of them; dense fog stops only the heavy tools (axe, saws,
## building hammers); a clear day stops none.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_weather_kinds.gd
var failures := 0
func _initialize() -> void:
	call_deferred("_run")
func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1
func _blocked_kinds(npc: Node) -> Dictionary:
	var kernel: Node = npc._society
	var kinds := {}
	for agent in npc._agents:
		for station_id in agent.stations:
			var station: Dictionary = npc._stations[station_id]
			if station.has("lab_job"):
				kinds[str(station.prop)] = bool(kernel.call("is_station_blocked", str(station_id)))
	return kinds
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var environment: Node = city.get_node("EnvironmentSystem")
	environment.set("automatic_weather", false)
	environment.call("set_time_of_day", 11 * 60)
	for condition in ["clear", "fog", "rain", "storm"]:
		environment.call("set_weather", condition, true)
		for i in 90:
			await process_frame
		var kinds := _blocked_kinds(npc)
		print("CONDITION ", condition, " ", kinds)
		var heavy_blocked := 0
		var quiet_blocked := 0
		for kind in kinds:
			var heavy: bool = ["lab_chop_wood", "lab_saw_log", "lab_saw_plank", "lab_hammer_nails", "lab_saw_site", "lab_hammer_site", "lab_hammer_fence"].has(kind)
			if bool(kinds[kind]):
				if heavy:
					heavy_blocked += 1
				else:
					quiet_blocked += 1
		match condition:
			"clear":
				_check(heavy_blocked + quiet_blocked == 0, "a clear day keeps nobody indoors")
			"fog":
				_check(heavy_blocked > 0 and quiet_blocked == 0, "dense fog stops the heavy tools (%d) and not the quiet trades (%d)" % [heavy_blocked, quiet_blocked])
			_:
				_check(heavy_blocked > 0 and quiet_blocked > 0, "%s stops every open-air trade (%d heavy, %d quiet)" % [condition, heavy_blocked, quiet_blocked])
	environment.call("set_weather", "clear", true)
	environment.call("set_time_of_day", 23 * 60 + 30)
	for i in 90:
		await process_frame
	var night := _blocked_kinds(npc)
	var night_open := 0
	for kind in night:
		if not bool(night[kind]):
			night_open += 1
	_check(night.size() > 0 and night_open == 0, "at night every open-air trade stays in (%d of %d still allowed)" % [night_open, night.size()])
	environment.call("set_time_of_day", 11 * 60)
	for i in 90:
		await process_frame
	var day := _blocked_kinds(npc)
	var day_blocked := 0
	for kind in day:
		if bool(day[kind]):
			day_blocked += 1
	_check(day_blocked == 0, "by day they are allowed again (%d blocked)" % day_blocked)
	print("WEATHER KINDS TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
