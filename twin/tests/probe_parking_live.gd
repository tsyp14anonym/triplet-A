extends SceneTree

## Live probe of the car parks against a running SUMO bridge (default ports): while traffic and parking run at 4x, samples every held
## car and every parking driver and reports cars that leave their lot's footprint, drivers who stand still while they should walk,
## and bodies (people, parked cars, traffic) that pass through each other.
##     python3 src/scripts/sumo_bridge.py --rate 15 &   then   godot --headless --path src --script tests/probe_parking_live.gd -- 300

var _room: Node
var _city: Node3D
var _presenter: Node
var _api: Node
var _offences := {}
var _stuck := {}
var _overlaps := {}
var _last_pos := {}
var _still_since := {}
var _phase_seen := {}
var _samples := 0

func _init() -> void:
	call_deferred("_run")

func _lot_frame(lot: Dictionary, point: Vector3) -> Vector2:
	var edge := lot.edge_info as Dictionary
	var origin := _presenter.call("world", lot, 0.0, 0.0) as Vector3
	var offset := point - origin
	return Vector2(offset.dot(edge.direction as Vector3), offset.dot(edge.right as Vector3))

func _nearest_lot(point: Vector3) -> Dictionary:
	var best := {}
	var best_distance := INF
	for lot_id in _presenter.get("lots"):
		var lot := (_presenter.get("lots") as Dictionary)[lot_id] as Dictionary
		var distance := (lot.node as Node3D).global_position.distance_to(point)
		if distance < best_distance:
			best_distance = distance
			best = lot
	return best

func _sim_time() -> float:
	return float(_presenter.call("sim_now"))

func _run() -> void:
	var seconds := 300.0
	for argument in OS.get_cmdline_user_args():
		seconds = float(argument)
	_room = (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(_room)
	for i in 150:
		await process_frame
	_api = _room.get("_sim_api")
	_city = _room.get("_city") as Node3D
	_presenter = _city.get_node("ParkingLots")
	_api.call("handle_request", {"id": 1, "method": "command", "params": {"id": "CLOCK", "command": "set_speed", "value": 4}})
	var started := Time.get_ticks_msec()
	while Time.get_ticks_msec() - started < seconds * 1000.0:
		await create_timer(0.25, true, false, true).timeout
		_sample()
	_report()
	quit(0)

func _sample() -> void:
	_samples += 1
	var now := _sim_time()
	var nodes := _presenter.get("_nodes") as Dictionary
	var phases := _presenter.get("_car_phases") as Dictionary
	for vehicle_id in nodes:
		var car := nodes[vehicle_id] as Node3D
		if car == null or not is_instance_valid(car) or not car.visible:
			continue
		var lot := _nearest_lot(car.global_position)
		if lot.is_empty():
			continue
		var frame := _lot_frame(lot, car.global_position)
		var phase := str(phases.get(vehicle_id, "?"))
		var outside := (frame.y > 11.0 and absf(frame.x) > 12.0) or frame.y > 30.0 or frame.y < -4.5
		if outside and not _offences.has(vehicle_id):
			_offences[vehicle_id] = "t=%.0f %s %s u=%.1f v=%.1f" % [now, lot.data.id, phase, frame.x, frame.y]
	var drivers := _presenter.get("_drivers") as Dictionary
	var people := get_nodes_in_group("pedestrians")
	var traffic := get_nodes_in_group("vehicles")
	for vehicle_id in drivers:
		var record := drivers[vehicle_id] as Dictionary
		var agent := record.agent as Node
		if agent == null or not is_instance_valid(agent):
			continue
		var position := agent.call("position") as Vector3
		var moving := bool(agent.call("is_moving")) and not bool(agent.call("is_transiting"))
		var previous := _last_pos.get(vehicle_id, position) as Vector3
		if moving and position.distance_to(previous) < 0.01:
			if not _still_since.has(vehicle_id):
				_still_since[vehicle_id] = now
			if now - float(_still_since[vehicle_id]) > 8.0 and not _stuck.has(vehicle_id):
				_stuck[vehicle_id] = "t=%.0f stood %.0f s at (%.1f, %.1f) returning=%s" % [now, now - float(_still_since[vehicle_id]), position.x, position.z, str(record.get("returning", false))]
		else:
			_still_since.erase(vehicle_id)
		_last_pos[vehicle_id] = position
		if not moving:
			continue
		for other in people:
			var body := other as Node3D
			if body != null and body.visible and body != agent.get("body") and body.global_position.distance_to(position) < 0.35:
				_overlaps["%s|person|%d" % [vehicle_id, int(now / 5.0)]] = "t=%.0f driver %s inside a person at (%.1f, %.1f)" % [now, vehicle_id, position.x, position.z]
		for car_value in traffic:
			var car := car_value as Node3D
			if car == null or not car.visible or car.has_meta("parking_vehicle_id"):
				continue
			var local := car.to_local(position)
			if absf(local.x) < 0.9 and absf(local.z) < 2.0 and str(car.name) != str(vehicle_id):
				var near_lot := _nearest_lot(position)
				var lot_frame := _lot_frame(near_lot, position) if not near_lot.is_empty() else Vector2.ZERO
				_overlaps["%s|car|%s" % [vehicle_id, car.name]] = "t=%.0f driver %s inside traffic car %s at (%.1f, %.1f) lot=%s u=%.1f v=%.1f car_local=(%.2f, %.2f) returning=%s" % [now, vehicle_id, car.name, position.x, position.z, str(near_lot.get("data", {}).get("id", "?")), lot_frame.x, lot_frame.y, local.x, local.z, str(record.get("returning", false))]
		for parked_id in nodes:
			if str(parked_id) == str(vehicle_id):
				continue
			var parked := nodes[parked_id] as Node3D
			if parked != null and is_instance_valid(parked) and parked.visible:
				var local_parked := parked.to_local(position)
				if absf(local_parked.x) < 0.9 and absf(local_parked.z) < 2.0:
					_overlaps["%s|parked|%s" % [vehicle_id, parked_id]] = "t=%.0f driver %s inside parked car %s local=(%.2f, %.2f) car_phase=%s own_phase=%s alighted=%s returning=%s" % [now, vehicle_id, parked_id, local_parked.x, local_parked.z, str(phases.get(parked_id, "?")), str(phases.get(vehicle_id, "?")), str(record.get("alighted", false)), str(record.get("returning", false))]

func _report() -> void:
	print("PARKING_PROBE samples=%d sim_t=%.0f held_cars_seen=%d drivers_seen=%d" % [_samples, _sim_time(), _offences.size(), _last_pos.size()])
	for key in _offences:
		print("  CAR OFF LOT  %s %s" % [key, _offences[key]])
	for key in _stuck:
		print("  DRIVER STUCK %s %s" % [key, _stuck[key]])
	for key in _overlaps:
		print("  OVERLAP      %s" % _overlaps[key])
	print("PARKING_PROBE_DONE off_lot=%d stuck=%d overlaps=%d" % [_offences.size(), _stuck.size(), _overlaps.size()])
