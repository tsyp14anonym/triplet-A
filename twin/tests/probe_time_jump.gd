extends SceneTree
## A clock jump empties the street (needs the SUMO bridge running): at 09:00 count people and cars and follow a car; jump to
## 02:00, the camera lets go, people and cars fade out; jump to 08:00, they come back. A screenshot at each stage.
##     godot --path src --script ../tests/probe_time_jump.gd -- <out dir>

var out := "/tmp"


func _initialize() -> void:
	call_deferred("_run")


func _count(city: Node3D) -> String:
	var people := 0
	for node in city.get_tree().get_nodes_in_group("pedestrians") + city.get_tree().get_nodes_in_group("backdrop_pedestrians"):
		if (node as Node3D).is_visible_in_tree():
			people += 1
	var drivers := 0
	var presenter := city.get_node_or_null("ParkingLots")
	if presenter != null:
		drivers = (presenter.get("_drivers") as Dictionary).size()
	var life := city.get_node("CityLife")
	var state := life.call("get_last_state") as Dictionary
	var moving := 0
	for vehicle in state.get("vehicles", []) as Array:
		if str((vehicle as Dictionary).get("id", "")).begins_with("civ_"):
			moving += 1
	var agenda := state.get("traffic_agenda", {}) as Dictionary
	var lab := 0
	var npc := city.get_node("NpcAi")
	var lab_node: Node = npc.get("_lab")
	if lab_node != null:
		for body in (lab_node.get("_bodies") as Dictionary).values():
			if is_instance_valid(body) and (body as Node3D).is_visible_in_tree():
				lab += 1
	return "people=%d lab_bodies=%d parking_drivers=%d cars_in_traffic=%d agenda=%s" % [people, lab, drivers, moving, str(agenda)]


func _shot(name: String) -> void:
	root.get_viewport().get_texture().get_image().save_png("%s/%s.png" % [out, name])


func _wait(seconds: float) -> void:
	var until := Time.get_ticks_msec() + int(seconds * 1000.0)
	while Time.get_ticks_msec() < until:
		await process_frame


func _run() -> void:
	if not OS.get_cmdline_user_args().is_empty():
		out = OS.get_cmdline_user_args()[0]
	var control_room := (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(control_room)
	await _wait(40.0)
	var city := control_room.get("_city") as Node3D
	var camera := city.get_node("EstablishingCamera")
	var environment := city.get_node("EnvironmentSystem")
	environment.call("set_time_of_day", 9 * 60)
	await _wait(25.0)
	print("JUMP 09:00 ", _count(city))
	control_room.call("_follow_random_car")
	await _wait(3.0)
	var followed: Node3D = camera.get("_selected_target")
	print("JUMP following ", followed.name if followed else "-", " tag=", (camera.get("_name_tag") as Label3D).text.replace("\n", " | ") if camera.get("_name_tag") else "-")
	_shot("t0900_car")
	environment.call("set_time_of_day", 2 * 60)
	await _wait(0.6)
	_shot("t0200_fading")
	await _wait(5.0)
	print("JUMP 02:00 +5s ", _count(city), " camera_target=", camera.get("_selected_target"), " status=", (city.get_parent().get_node_or_null("CameraControls/SelectionStatus") as Label).text if city.get_parent().get_node_or_null("CameraControls/SelectionStatus") else "")
	_shot("t0200")
	await _wait(20.0)
	print("JUMP 02:00 +25s ", _count(city))
	control_room.call("_follow_random_person")
	await _wait(1.0)
	print("JUMP random citizen at night: ", (control_room.get("_camera_status") as Label).text)
	environment.call("set_time_of_day", 8 * 60)
	await _wait(30.0)
	print("JUMP 08:00 +30s ", _count(city))
	_shot("t0800")
	control_room.call("_follow_random_person")
	await _wait(3.0)
	followed = camera.get("_selected_target")
	print("JUMP following person ", followed.name if followed else "-")
	environment.call("set_time_of_day", 23 * 60 + 30)
	await _wait(0.5)
	_shot("t2330_fading_person")
	await _wait(3.0)
	print("JUMP 23:30 camera_target=", camera.get("_selected_target"), " ", _count(city))
	quit(0)
