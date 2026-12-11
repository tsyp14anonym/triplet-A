extends SceneTree

## Do the citizens live all over the city, walk where people walk, and cross where the crosswalks are?
## godot --display-driver x11 --path src --script ../tests/audit_citizens.gd -- [seconds]

const CitySectors := preload("res://scripts/city_sectors.gd")

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	root.size = Vector2i(800, 450)
	var seconds := 90.0
	for argument in OS.get_cmdline_user_args():
		if argument.is_valid_float():
			seconds = float(argument)
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for canvas in city.find_children("*", "CanvasLayer", true, false):
		(canvas as CanvasLayer).visible = false
	for unused in 200:
		await process_frame
	var layout := CityLayout.get_layout()
	var npc: Node = get_nodes_in_group("world_listeners")[0]
	var sector_counts := {}
	var on_grass := 0
	var on_road_off_crosswalk := 0
	var in_building := 0
	var samples := 0
	var walkers := {}
	var travelled := {}
	var last_seen := {}
	var blocks_of := {}
	var started := Time.get_ticks_msec()
	Engine.time_scale = 4.0
	while float(Time.get_ticks_msec() - started) / 1000.0 < seconds:
		for unused in 20:
			await process_frame
		for state_value in npc.call("get_agent_debug"):
			var state: Dictionary = state_value
			var person := state.node as Node3D
			if person == null:
				continue
			var p := person.global_position
			var p2 := Vector2(p.x, p.z)
			samples += 1
			walkers[person.name] = true
			if last_seen.has(person.name):
				travelled[person.name] = float(travelled.get(person.name, 0.0)) + p.distance_to(last_seen[person.name])
			last_seen[person.name] = p
			blocks_of[person.name] = str(state.get("task", "")) + "|" + str(state.get("action_target", ""))
			var sector := CitySectors.sector_of(p.x, p.z)
			sector_counts[sector] = int(sector_counts.get(sector, 0)) + 1
			if layout.on_street_asphalt(p2):
				var near_crossing := false
				for crossing in npc.get("_walk_segments"):
					pass
				on_road_off_crosswalk += 1
			elif layout.lot_at(p2, -0.5) >= 0 and layout.distance_to_road(p2) < -14.0:
				on_grass += 1
	Engine.time_scale = 1.0
	for walker in walkers:
		print("W ", walker, " moved ", int(travelled.get(walker, 0.0)), " m at ", last_seen[walker], " ", blocks_of[walker])
	var occupied := 0
	var rows := ""
	for sector in CitySectors.IDS:
		var n: int = int(sector_counts.get(sector, 0))
		if n > 0:
			occupied += 1
		rows += "%s:%d " % [sector, n]
	print("CITIZENS walkers=%d samples=%d sectors_visited=%d/16  %s" % [walkers.size(), samples, occupied, rows])
	print("CITIZENS on the road: %d samples (%.1f%%), well off the pavement on lots: %d" % [on_road_off_crosswalk, 100.0 * float(on_road_off_crosswalk) / maxf(1.0, float(samples)), on_grass])
	quit()
