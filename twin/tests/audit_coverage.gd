extends SceneTree

## Does the city's infrastructure cover the city, on dry ground, the way a real one would? Prints coverage of the streets by the
## power poles, where every kind of device stands (water, spread, per sector), and the signals. Exit 1 on a hard failure.
## godot --headless --path src --script ../tests/audit_coverage.gd

const CitySectors := preload("res://scripts/city_sectors.gd")

func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for unused in 200:
		await process_frame
	var failures := 0
	var map := NetMap.get_map()
	# Power: poles and the share of street length within 90 m of a pole.
	var poles: Array = []
	for value in get_nodes_in_group("power_poles"):
		poles.append((value as Node3D).global_position)
	var near := 0
	var total := 0
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		if str(street.rev) != "" and str(street.rev) < str(edge_id):
			continue
		var s := 0.0
		while s < float(street.len):
			var p: Vector3 = map.point(street, s)
			total += 1
			for pole in poles:
				if Vector2((pole as Vector3).x - p.x, (pole as Vector3).z - p.z).length() < 90.0:
					near += 1
					break
			s += 25.0
	var in_water := 0
	for pole in poles:
		if not WorldPlan.is_land(self, Vector2((pole as Vector3).x, (pole as Vector3).z), 0.0):
			in_water += 1
	print("COVERAGE power poles=%d  streets within 90 m of a pole: %d%%  poles in water: %d" % [poles.size(), 100 * near / maxi(1, total), in_water])
	failures += in_water
	# Every other device: on land, and how it is spread over the sectors.
	var groups := ["sensors", "water_valves", "power_switches", "actuators", "power_service_meters", "water_service_meters", "traffic_cameras", "garbage_bins", "water_reservoirs", "power_sources"]
	for group in groups:
		var count := 0
		var wet := 0
		var sectors := {}
		var nearest := INF
		var positions: Array = []
		for value in get_nodes_in_group(group):
			if not value is Node3D or not (value as Node3D).visible:
				continue
			var p := (value as Node3D).global_position
			count += 1
			if not WorldPlan.is_land(self, Vector2(p.x, p.z), 0.0):
				wet += 1
				print("COVERAGE   wet: %s (%s) at (%.0f, %.0f)" % [value.name, group, p.x, p.z])
			sectors[CitySectors.sector_of(p.x, p.z)] = true
			positions.append(p)
		for i in positions.size():
			for j in range(i + 1, positions.size()):
				nearest = minf(nearest, (positions[i] as Vector3).distance_to(positions[j]))
		print("COVERAGE %-22s count=%3d  sectors=%2d/16  in water=%d  closest pair=%.0f m" % [group, count, sectors.size(), wet, nearest if nearest < INF else 0.0])
		failures += wet
	print("COVERAGE signals=%d (of %d signalised junctions in the network)" % [get_nodes_in_group("traffic_signals").size(), map.signals.size()])
	print("COVERAGE_AUDIT %s" % ("OK" if failures == 0 else "FAILED %d" % failures))
	quit(0 if failures == 0 else 1)
