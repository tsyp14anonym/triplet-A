extends SceneTree
## Each sector's reservoir, people, buildings and power and water use, at night and at midday.
var _room: Node
func _init() -> void:
	call_deferred("_run")
func _run() -> void:
	_room = (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(_room)
	for i in 150:
		await process_frame
	await create_timer(22.0, true, false, true).timeout
	var city := _room.get("_city") as Node3D
	var utilities := city.get_node("UtilityResources")
	var environment := city.get_node("EnvironmentSystem")
	print("ELAPSED ", utilities.get("_elapsed_seconds"))
	for site in get_nodes_in_group("water_reservoir_sites"):
		print("SITE ", site.name, " ", (site as Node3D).global_position, " visible=", (site as Node3D).visible)
	utilities.call("_assign_reservoirs")
	for hour in [3.0, 11.0, 20.0]:
		environment.set("simulation_minute", hour * 60.0)
		utilities.call("_update_sector_usage", true)
		var status := utilities.call("get_utility_status") as Dictionary
		for block_value in status.blocks as Array:
			var b := block_value as Dictionary
			print("USAGE %02d:00 %s res=%s people=%d residents=%d jobs=%d bld=%d land=%.0f power=%.1f kW water=%.1f m3/h services=%s" % [int(hour), b.service_cluster, b.reservoir, b.people, b.residents, b.jobs, b.building_count, b.land_m2, b.power_kw, b.water_m3h, JSON.stringify(b.services)])
		for r in status.reservoirs as Array:
			print("RESERVOIR %02d:00 %s %.0f/%.0f m3 demand %.1f m3/h sectors %d" % [int(hour), r.name, r.current_m3, r.capacity_m3, r.demand_m3h, r.blocks])
	# A jump of the clock: the use glides to the new hour's value.
	environment.set("simulation_minute", 3.0 * 60.0)
	utilities.call("_update_sector_usage", true)
	environment.set("simulation_minute", 11.0 * 60.0)
	for t in [0.0, 1.0, 3.0, 8.0]:
		if t > 0.0:
			await create_timer(t - (0.0 if t == 1.0 else (1.0 if t == 3.0 else 3.0)), true, false, true).timeout
		var a := ((utilities.call("get_utility_status") as Dictionary).blocks as Array)[0] as Dictionary
		print("GLIDE t=%.0fs A power=%.1f water=%.1f people=%d" % [t, a.power_kw, a.water_m3h, a.people])
	quit()
