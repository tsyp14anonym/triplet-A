extends SceneTree
## "Random Citizen" must be able to pick the citizens doing the lab's jobs (painter, carpenter, fisher...). While one of them works,
## the citizen's own body is hidden and the lab's body stands in for it; the button picks that visible body, and the camera follows
## the swap back to the citizen when the job ends.
##     godot --headless --path src --script ../tests/test_random_follow_lab_workers.gd
var failures := 0


func _initialize() -> void:
	call_deferred("_run")


func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1


func _run() -> void:
	var control_room := (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(control_room)
	await process_frame
	await process_frame
	var city := control_room.get("_city") as Node3D
	var npc := city.get_node("NpcAi")
	var camera := city.get_node("EstablishingCamera")
	# From the very start, before any lab body exists (the lab is still calibrating, the workers walk to their sites), the
	# citizens with a lab job are already picked, about half the time, and two clicks never land on the same person.
	var lab_roles := control_room.call("_lab_roles", npc) as Dictionary
	_check(lab_roles.has("lumberjack") and lab_roles.has("construction worker") and lab_roles.has("carpenter"), "the lab occupations are known: %s" % str(lab_roles.keys()))
	var early_lab := 0
	var repeats := 0
	var last: Node3D = null
	for i in 60:
		control_room.call("_follow_random_person")
		var target: Node3D = camera.get("_selected_target")
		if target == null:
			continue
		if target == last:
			repeats += 1
		last = target
		var state := npc.call("get_agent_state", target) as Dictionary
		if target.has_meta("stands_in_for") or lab_roles.has(str(state.get("role", ""))):
			early_lab += 1
	print("EARLY_LAB_PICKS ", early_lab, "/60 REPEATS ", repeats)
	_check(early_lab >= 15, "lab workers are picked from the start (%d/60)" % early_lab)
	_check(repeats == 0, "Random Citizen never picks the same person twice in a row (%d repeats)" % repeats)
	# wait for lab workers at their sites
	var working: Array = []
	var waited := 0.0
	Engine.time_scale = 4.0
	while waited < 240.0:
		await create_timer(1.0, true, false, true).timeout
		waited += 1.0
		working.clear()
		var lab: Node = npc.get("_lab")
		if lab != null:
			for body in (lab.get("_bodies") as Dictionary).values():
				if is_instance_valid(body) and (body as Node3D).is_visible_in_tree():
					working.append(body)
		if working.size() >= 2:
			break
	print("LAB_WORKERS_VISIBLE ", working.size(), " after ", waited, " s")
	_check(not working.is_empty(), "lab workers are at work")
	var picked := {}
	var lab_picks := 0
	for i in 200:
		control_room.call("_follow_random_person")
		var target: Node3D = camera.get("_selected_target")
		if target != null:
			picked[target.name] = true
			if target.has_meta("stands_in_for") or lab_roles.has(str((npc.call("get_agent_state", target) as Dictionary).get("role", ""))):
				lab_picks += 1
	print("DISTINCT_PICKED ", picked.size(), " LAB_PICKS ", lab_picks, "/200")
	_check(lab_picks >= 70, "about half the picks are lab workers, at work or on their way (%d/200)" % lab_picks)
	_check(picked.size() > working.size(), "Random Citizen also still picks ordinary active citizens")
	# follow one lab worker until its job ends: the camera must move to the citizen
	if not working.is_empty():
		var body := working[0] as Node3D
		var citizen := body.get_meta("stands_in_for", null) as Node3D
		_check(citizen != null, "the lab body knows which citizen it stands in for")
		camera.call("follow_target", body)
		var followed_citizen := false
		var t := 0.0
		while t < 400.0 and citizen != null:
			await create_timer(1.0, true, false, true).timeout
			t += 1.0
			if not body.is_visible_in_tree() and citizen.is_visible_in_tree():
				await process_frame
				await process_frame
				followed_citizen = camera.get("_selected_target") == citizen
				break
		print("SWAP_AFTER ", t, " s")
		_check(followed_citizen, "the camera follows the citizen once the job ends")
	Engine.time_scale = 1.0
	print("RANDOM FOLLOW LAB TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
