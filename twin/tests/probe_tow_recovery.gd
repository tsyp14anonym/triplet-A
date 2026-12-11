extends SceneTree

## Live check of a two-car crash's recovery against a running SUMO bridge: both wrecks must stay put until each is
## towed (or cleared), and every flatbed must be drawn where SUMO drives it from the moment it leaves with its load
## until it is home: never frozen at the scene while its SUMO body drives away (cars then drove through the drawn
## truck, and it later slid to its depot through buildings), and no other vehicle drawn inside it.
##     CITY_SUMO_UDP_PORT=8914 CITY_SUMO_CONTROL_PORT=8915 godot --display-driver x11 --path src --script ../tests/probe_tow_recovery.gd -- red_light_tbone out=/tmp/tow
##     (start  scripts/sumo_bridge.py --port 8914 --control-port 8915 --rate 15  first)

const LIMIT_SECONDS := 900.0
## A tow on its way home trails its newest packet by the render delay; this far behind it has stopped following.
const FROZEN_GAP := 15.0

var _room: Node
var _api: Node
var _city: Node3D
var _life: Node
var _out := "/tmp/tow_recovery"
var _shots := 0
var _failures: Array[String] = []


func _init() -> void:
	call_deferred("_run")


func _ask(method: String, params := {}) -> Dictionary:
	return _api.call("handle_request", {"id": 1, "method": method, "params": params}) as Dictionary


func _fail(message: String) -> void:
	if not _failures.has(message):
		_failures.append(message)
		print("  FAIL ", message)


func _shot(label: String, focus: Vector3, from_offset := Vector3(14.0, 11.0, 16.0)) -> void:
	var camera := _city.get_node("EstablishingCamera") as Camera3D
	camera.call("_clear_target_follow")
	camera.look_at_from_position(focus + from_offset, focus + Vector3(0, 1.0, 0), Vector3.UP)
	for unused in 4:
		await process_frame
	_shots += 1
	var path := "%s/%02d_%s.png" % [_out, _shots, label]
	(_room.get("_city_viewport") as SubViewport).get_texture().get_image().save_png(path)
	print("  shot ", path)


func _fleet_status() -> Dictionary:
	var output := {}
	for record_value in (_life.call("get_last_state") as Dictionary).get("fleet", []):
		var record := record_value as Dictionary
		output[str(record.get("unit", ""))] = str(record.get("status", ""))
	return output


func _drawn(key: String) -> Vector3:
	var pose := _life.call("get_keyed_pose", key) as Dictionary
	return pose.get("centre", Vector3.INF) as Vector3


func _run() -> void:
	var kind := "red_light_tbone"
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("out="):
			_out = argument.substr(4)
		else:
			kind = argument
	DirAccess.make_dir_recursive_absolute(_out)
	_room = (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(_room)
	for i in 150:
		await process_frame
	_api = _room.get("_sim_api")
	_city = _room.get("_city") as Node3D
	_life = _city.get_node("CityLife")
	_ask("command", {"id": "CLOCK", "command": "set_speed", "value": 4})
	_ask("command", {"id": "INCIDENTS", "command": "trigger", "value": kind})
	var started := Time.get_ticks_msec()
	var incident_id := ""
	var tows := {}            # unit id -> true
	var rest := {}            # wreck id -> drawn centre where it came to rest
	var wreck_status := {}
	var away_since := {}      # tow -> msec it left the scene
	var max_gap := {}         # tow -> worst drawn/SUMO gap after leaving
	var last_drawn := {}      # tow -> [[msec, drawn centre, SUMO speed], ...] over the last second
	var home := {}
	var shot_loading := false
	var shot_departed := {}
	var scene_focus := Vector3.ZERO
	var closed_at := -1
	var seen_notes := {}
	while Time.get_ticks_msec() - started < LIMIT_SECONDS * 1000.0:
		await create_timer(0.25, true, false, true).timeout
		var open := (_ask("list_incidents").get("result", {}) as Dictionary).get("incidents", []) as Array
		if incident_id.is_empty() and not open.is_empty():
			incident_id = str((open[0] as Dictionary).id)
		var record := {}
		for value in open:
			if str((value as Dictionary).id) == incident_id:
				record = value as Dictionary
		for note in record.get("timeline", []):
			var key := "%s|%s" % [str((note as Dictionary).t), str((note as Dictionary).text)]
			if not seen_notes.has(key):
				seen_notes[key] = true
				print("  %6.1f  %s" % [float((note as Dictionary).t), str((note as Dictionary).text)])
		for unit_value in record.get("units", []):
			var unit := unit_value as Dictionary
			if str(unit.get("role", "")) == "recovery":
				tows[str(unit.unit)] = true
		for participant_value in record.get("participants", []):
			var participant := participant_value as Dictionary
			var vehicle_id := str(participant.get("id", ""))
			var status := str(participant.get("status", ""))
			if status != str(wreck_status.get(vehicle_id, "")):
				print("  %s -> %s" % [vehicle_id, status])
				wreck_status[vehicle_id] = status
			if status == "wreck" and not bool(participant.get("drivable", false)) and not rest.has(vehicle_id):
				var centre := _drawn(vehicle_id)
				if centre != Vector3.INF and str(record.get("phase", "")) in ["responding", "working"]:
					rest[vehicle_id] = centre
					scene_focus = centre
			if rest.has(vehicle_id) and status in ["wreck", "released"]:
				var centre := _drawn(vehicle_id)
				if centre != Vector3.INF and Vector2(centre.x - (rest[vehicle_id] as Vector3).x, centre.z - (rest[vehicle_id] as Vector3).z).length() > 2.5:
					_fail("wreck %s moved %.1f m from where it came to rest while %s" % [vehicle_id, centre.distance_to(rest[vehicle_id] as Vector3), status])
			if bool(participant.get("cleared", false)) and rest.has(vehicle_id):
				_fail("wreck %s was cleared from the road, not towed" % vehicle_id)
			if status == "released" and rest.has(vehicle_id):
				_fail("wreck %s released to drive on" % vehicle_id)
			if status == "loading" and not shot_loading:
				shot_loading = true
				await _shot("winching", scene_focus)
		var fleet := _fleet_status()
		for tow_id in tows:
			var status := str(fleet.get(tow_id, ""))
			if status in ["departing", "returning"]:
				if not away_since.has(tow_id):
					away_since[tow_id] = Time.get_ticks_msec()
				var target := _life.call("get_keyed_render_target", tow_id) as Dictionary
				var drawn := _drawn(tow_id)
				if not target.is_empty() and drawn != Vector3.INF and bool(target.get("has_packet", false)) and status == "returning" and Time.get_ticks_msec() - int(away_since[tow_id]) > 3000:
					# The drawn truck trails the newest packet by the render delay (several metres at speed); frozen
					# means it stops following: the gap keeps growing, or it stands still while SUMO drives it.
					var gap := Vector2(drawn.x - (target.centre as Vector3).x, drawn.z - (target.centre as Vector3).z).length()
					max_gap[tow_id] = maxf(float(max_gap.get(tow_id, 0.0)), gap)
					if gap > FROZEN_GAP:
						_fail("%s drawn %.1f m from its SUMO body while %s (frozen at the scene?)" % [tow_id, gap, status])
					var trail := last_drawn.get(tow_id, []) as Array
					trail.append([Time.get_ticks_msec(), drawn, float(target.get("speed", 0.0))])
					while trail.size() > 0 and Time.get_ticks_msec() - int((trail[0] as Array)[0]) > 1000:
						trail.pop_front()
					last_drawn[tow_id] = trail
					if trail.size() >= 4 and Time.get_ticks_msec() - int((trail[0] as Array)[0]) >= 750:
						var moved := ((trail[0] as Array)[1] as Vector3).distance_to(drawn)
						var slowest := INF
						for sample in trail:
							slowest = minf(slowest, float((sample as Array)[2]))
						if slowest > 3.0 and moved < 0.5:
							_fail("%s drawn standing still while SUMO drives it at %.1f m/s" % [tow_id, slowest])
					# Nothing else drawn inside the moving flatbed.
					for entry_value in _life.call("get_vehicle_debug"):
						var entry := entry_value as Dictionary
						if str(entry.get("key", "")) == tow_id or str(entry.get("status", "")) == "leaving_city" or wreck_status.has(str(entry.get("vehicle_id", ""))):
							continue
						var position := entry.get("position", Vector3.INF) as Vector3
						if Vector2(position.x - drawn.x, position.z - drawn.z).length() < 2.0:
							_fail("%s drawn inside %s on its way home" % [str(entry.get("vehicle_id", "")), tow_id])
				if status == "returning" and not shot_departed.has(tow_id) and Time.get_ticks_msec() - int(away_since[tow_id]) > 6000:
					shot_departed[tow_id] = true
					await _shot("%s_leaving" % tow_id, drawn if drawn != Vector3.INF else scene_focus)
			elif status in ["entering_depot", "garaged", "stood_down"] and away_since.has(tow_id):
				home[tow_id] = true
		if not incident_id.is_empty() and record.is_empty() and closed_at < 0:
			closed_at = Time.get_ticks_msec()
			print("  incident closed after %.0f s" % ((closed_at - started) / 1000.0))
			await _shot("scene_cleared", scene_focus)
		if closed_at >= 0 and home.size() >= tows.size():
			break
	for vehicle_id in rest:
		if str(wreck_status.get(vehicle_id, "")) != "towed":
			_fail("wreck %s ended %s, not towed" % [vehicle_id, wreck_status.get(vehicle_id, "")])
	if tows.is_empty():
		_fail("no tow was dispatched")
	for tow_id in tows:
		if not home.has(tow_id):
			_fail("%s never got home (status %s)" % [tow_id, _fleet_status().get(tow_id, "")])
	print("  max drawn/SUMO gap on the way home: ", max_gap)
	if _failures.is_empty():
		print("TOW RECOVERY PROBE PASSED: %s, wrecks %s towed, tows %s home" % [kind, rest.keys(), tows.keys()])
		quit(0)
	else:
		print("TOW RECOVERY PROBE FAILED: ", _failures)
		quit(1)
