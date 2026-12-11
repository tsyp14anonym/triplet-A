extends SceneTree

## Sectors and earthquakes: the 11 sectors tile the city, every sector has a seismograph, a quake in one sector shakes that sector's
## sensors far more than distant ones and brings buildings of that sector down (animated, hidden originals), a whole-city quake
## shakes every sensor, and clearing restores every building exactly.

const Sectors := preload("res://scripts/city_sectors.gd")

func _init() -> void:
	call_deferred("_run")

func _fail(message: String) -> void:
	push_error("EARTHQUAKE TEST FAILED: " + message)
	print("EARTHQUAKE TEST FAILED: " + message)
	quit(1)

func _sensor(sector: String) -> Node3D:
	for value in get_nodes_in_group("seismic_sensors"):
		if str((value as Node).get_meta("sector")) == sector:
			return value as Node3D
	return null

func _wait(seconds: float) -> void:
	Engine.time_scale = 6.0
	await create_timer(seconds / 6.0, true, false, true).timeout
	Engine.time_scale = 1.0

func _run() -> void:
	# --- sectors
	var total_area := 0.0
	var smallest := INF
	var largest := 0.0
	for sector in Sectors.IDS:
		var centre := Sectors.centre(str(sector))
		if Sectors.sector_of(centre.x, centre.z) != str(sector) or Sectors.distance_to(str(sector), centre.x, centre.z) != 0.0:
			_fail("sector %s does not hold its own centre" % sector)
			return
		for other in Sectors.neighbours(str(sector)):
			if not str(sector) in Sectors.neighbours(str(other)):
				_fail("sector %s lists %s as a neighbour but not the other way round" % [sector, other])
				return
		total_area += Sectors.area(str(sector))
		smallest = minf(smallest, Sectors.area(str(sector)))
		largest = maxf(largest, Sectors.area(str(sector)))
	if Sectors.IDS.size() != 11 or (largest - smallest) / (total_area / 11.0) > 0.2:
		_fail("sectors are not of equal area: %.0f to %.0f m2" % [smallest, largest])
		return
	if Sectors.distance_to("A", Sectors.centre("K").x, Sectors.centre("K").z) < 100.0 or not Sectors.is_sector("K") or Sectors.is_sector("L"):
		_fail("sector geometry is wrong")
		return
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate() as Node3D
	root.add_child(city)
	for i in 20:
		await process_frame
	await create_timer(0.5).timeout
	var overlay := city.get_node("SectorOverlay")
	if (overlay.call("shown_sectors") as Array).size() != 0 or overlay.get_child_count() != Sectors.IDS.size() * 2:
		_fail("the sector overlay should start hidden with one wash and one letter per sector")
		return
	overlay.call("set_sector_visible", "C", true)
	overlay.call("set_sector_visible", "F", true)
	if overlay.call("shown_sectors") != ["C", "F"]:
		_fail("showing two sectors shows %s" % str(overlay.call("shown_sectors")))
		return
	overlay.call("set_all_visible", true)
	if (overlay.call("shown_sectors") as Array).size() != Sectors.IDS.size():
		_fail("show all failed")
		return
	overlay.call("set_all_visible", false)
	if (overlay.call("shown_sectors") as Array).size() != 0:
		_fail("hide all failed")
		return
	var buildings: Array = []
	for group_name in ["buildings", "backdrop_buildings"]:
		buildings.append_array(get_nodes_in_group(group_name))
	var per_sector := {}
	for building in buildings:
		var sector := Sectors.sector_of_position((building as Node3D).global_position)
		per_sector[sector] = int(per_sector.get(sector, 0)) + 1
	if per_sector.size() < 4 or buildings.size() < 200:
		_fail("%d buildings across %d sectors %s" % [buildings.size(), per_sector.size(), per_sector])
		return
	# --- seismographs
	if get_nodes_in_group("seismic_sensors").size() != Sectors.IDS.size():
		_fail("%d seismic sensors" % get_nodes_in_group("seismic_sensors").size())
		return
	for sector in Sectors.IDS:
		var sensor := _sensor(str(sector))
		if sensor == null or (Sectors.sector_of_position(sensor.global_position) != sector and _has_dry_ground(str(sector))):
			_fail("sector %s has no seismograph inside it" % sector)
			return
		if not bool(sensor.get_meta("device_site_spatially_safe", false)):
			_fail("seismograph of sector %s is not on a verified site" % sector)
			return
	var quakes := city.get_node("Earthquakes")
	await _wait(2.0)
	var quiet := float(_sensor("F").get_meta("seis_pga"))
	if quiet > 0.01:
		_fail("a quiet city reads %.4f m/s2" % quiet)
		return
	# --- one sector
	var event := quakes.call("trigger", "F", 6.8) as Dictionary
	if event.has("error") or int(event.buildings_planned) < 5:
		_fail("trigger failed: %s" % JSON.stringify(event))
		return
	await _wait(5.0)
	var near := float(_sensor("F").get_meta("seis_pga"))
	var far := float(_sensor("J").get_meta("seis_pga"))
	if near < 0.3 or far > near * 0.25:
		_fail("shaking near %.3f, far %.3f m/s2" % [near, far])
		return
	# Strength depends on the distance from the shaken sector, not from its middle: the same everywhere inside, then falling off.
	var live := quakes.call("active_events") as Array
	var inside_other := Sectors.centre("F")
	var edge_rect := Sectors.rect("F")
	for step_x in range(0, int(edge_rect.size.x), 10):
		for step_z in range(0, int(edge_rect.size.y), 10):
			var probe := Vector3(edge_rect.position.x + step_x, 0.0, edge_rect.position.y + step_z)
			if Sectors.contains("F", probe.x, probe.z) and probe.distance_to(Sectors.centre("F")) > 60.0:
				inside_other = probe
	var others: Array = []
	for other in Sectors.IDS:
		if other != "F":
			others.append(Sectors.centre(str(other)))
	others.sort_custom(func(a: Vector3, b: Vector3) -> bool: return Sectors.distance_to("F", a.x, a.z) < Sectors.distance_to("F", b.x, b.z))
	var inside_corner := float(quakes.call("peak_acceleration", live[0], inside_other))
	var inside_middle := float(quakes.call("peak_acceleration", live[0], Sectors.centre("F")))
	var next_door := float(quakes.call("peak_acceleration", live[0], others[0]))
	var two_away := float(quakes.call("peak_acceleration", live[0], others[5]))
	var across_city := float(quakes.call("peak_acceleration", live[0], others[others.size() - 1]))
	if absf(inside_corner - inside_middle) > 0.0001 or not (inside_middle > next_door and next_door > two_away and two_away > across_city and across_city > 0.0):
		_fail("attenuation is wrong: inside %.3f/%.3f, next door %.3f, farther %.3f, far %.3f" % [inside_corner, inside_middle, next_door, two_away, across_city])
		return
	if float(quakes.call("distance_to_affected", live[0], others[5])) < 90.0 or float(quakes.call("distance_to_affected", live[0], Sectors.centre("F"))) != 0.0:
		_fail("distance to the affected area is wrong")
		return
	var waveform := _sensor("F").get_meta("seis_waveform") as Dictionary
	if int(waveform.samplingRateHz) != 20 or (waveform.components.vertical as Array).size() != 40:
		_fail("waveform is malformed: %s" % JSON.stringify(waveform).substr(0, 200))
		return
	Engine.time_scale = 6.0
	var waited := 0.0
	while waited < 60.0:
		await create_timer(0.5, true, false, true).timeout
		waited += 0.5
		var unfinished := 0
		for child in quakes.get_children():
			unfinished += int(not bool(child.get("finished")))
		if unfinished == 0 and int(quakes.call("collapsed_count")) >= int(event.buildings_planned):
			break
	Engine.time_scale = 1.0
	var report := quakes.call("public_events") as Array
	var collapsed_names: Array = (report[0] as Dictionary).collapsed_buildings
	if collapsed_names.size() != int(event.buildings_planned) or int(quakes.call("collapsed_count")) != collapsed_names.size():
		_fail("planned %d, collapsed %d" % [int(event.buildings_planned), collapsed_names.size()])
		return
	for building in buildings:
		var node := building as Node3D
		if node.has_meta("cleared_for_parking") or node.has_meta("sanitized_hidden"):
			continue          # demolished for a car park, not by the quake
		var fallen := str(node.name) in collapsed_names
		if fallen and (node.visible or Sectors.sector_of_position(node.global_position) != "F"):
			_fail("%s fell but is still shown, or is not in sector F" % node.name)
			return
		if not fallen and not node.visible:
			_fail("%s is hidden though it did not fall" % node.name)
			return
	var ruins := 0
	for child in quakes.get_children():
		ruins += int(child.has_node("Rubble"))
		if not child.has_node("Rubble"):
			print("UNFINISHED ", child.name, " started=", child.get("started"), " clock=", child.get("_clock"), " finished=", child.get("finished"))
	if ruins != collapsed_names.size():
		_fail("%d ruins for %d fallen buildings" % [ruins, collapsed_names.size()])
		return
	# --- clean up
	var cleared := quakes.call("clear_all") as Dictionary
	await create_timer(0.3).timeout
	if int(cleared.restored_buildings) != collapsed_names.size() or int(quakes.call("collapsed_count")) != 0:
		_fail("clean-up restored %d of %d" % [int(cleared.restored_buildings), collapsed_names.size()])
		return
	for building in buildings:
		if (not (building as Node3D).visible and not (building as Node3D).has_meta("cleared_for_parking") and not (building as Node3D).has_meta("sanitized_hidden")) or (building as Node3D).has_meta("collapsed"):
			_fail("%s is not back after the clean-up" % (building as Node3D).name)
			return
	if quakes.get_child_count() != 0 or (quakes.call("public_events") as Array).size() != 0:
		_fail("traces of the earthquake remain")
		return
	# --- whole city
	var citywide := quakes.call("trigger", "ALL", 6.5) as Dictionary
	await _wait(5.0)
	for sector in ["A", "F", "J"]:
		if float(_sensor(sector).get_meta("seis_pga")) < 0.3:
			_fail("a whole-city quake barely registers in sector %s" % sector)
			return
	if int(citywide.buildings_planned) < 20:
		_fail("a whole-city quake plans only %d buildings" % int(citywide.buildings_planned))
		return
	quakes.call("clear_all")
	if not (quakes.call("trigger", "Z", 6.0) as Dictionary).has("error"):
		_fail("an unknown sector was accepted")
		return
	print("EARTHQUAKE TEST PASSED: 11 sectors and seismographs, sector quake near %.2f vs far %.2f m/s2, %d buildings fell and were restored, whole-city quake planned %d" % [near, far, collapsed_names.size(), int(citywide.buildings_planned)])
	quit(0)


func _has_dry_ground(sector: String) -> bool:
	## A sector of open water has no ground to put a seismograph on; its instrument sits on the nearest shore.
	var area: Rect2 = Sectors.rect(sector)
	var x := area.position.x
	while x < area.end.x:
		var z := area.position.y
		while z < area.end.y:
			if LandMask.is_land(Vector2(x, z), 1.0):
				return true
			z += 12.0
		x += 12.0
	return false
