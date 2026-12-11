extends SceneTree
## Unforced check: no stop is assigned by hand. Prints what every lab-job citizen is doing as the city runs on its own.
##     godot --headless --fixed-fps 60 --path src --script ../tests/probe_lab_natural.gd
const SECONDS := 150.0
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var society: Node = npc._society
	print("LAB sites=%d ready=%s" % [npc._lab.sites.size(), str(npc._lab.ready_to_perform)])
	var lab_agents: Array = []
	for a in npc._agents:
		var has_lab := false
		for sid in a.stations:
			if (npc._stations[sid] as Dictionary).has("lab_job"):
				has_lab = true
		if has_lab:
			lab_agents.append(a)
			var profile: Dictionary = society.call("citizen_for_visible_index", int(a.index))
			print("LABAGENT %2d %-20s kernel_occ=%s stations=%s" % [int(a.index), str(a.role), str(profile.get("occupation", "?")), str(a.stations)])
	var t := 0.0
	var next_report := 0.0
	var seen_busy := {}
	while t < SECONDS:
		await process_frame
		t += 1.0 / 60.0
		for a in lab_agents:
			if bool(a.get("lab_busy", false)):
				seen_busy[int(a.index)] = true
		if t >= next_report:
			next_report += 15.0
			for a in lab_agents:
				var st: Dictionary = npc._stations.get(str(a.station_id), {})
				print("t=%3.0f %2d %-18s station=%-28s lab=%s busy=%s motion=%s reason=%s" % [t, int(a.index), str(a.role), str(a.station_id), str(st.has("lab_job")), str(a.get("lab_busy", false)), str(a.motion_state).left(26), str(a.last_block_reason)])
	print("SEEN_BUSY ", seen_busy.keys())
	quit()
