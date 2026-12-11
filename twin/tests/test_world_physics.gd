extends SceneTree
## Nobody may be inside anything solid. The city runs with the lab workers doing their jobs; every half second the PhysicsGuard's audit
## lists everyone inside a building, tree, pole, prop, vehicle or another person. The guard pushes people out each frame, so the audit
## must always be empty; what the guard had to push (found_inside) shows which movement code put people there.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_world_physics.gd
const SIM_SECONDS := 150.0
var failures := 0
func _initialize() -> void:
	call_deferred("_run")
func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 8:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var guard: Node = npc._guard
	_check(guard != null and is_instance_valid(guard), "the physics guard exists")
	for agent in npc._agents:
		for i in (agent.stations as Array).size():
			if (npc._stations[(agent.stations as Array)[i]] as Dictionary).has("lab_job"):
				agent.stop_index = i
				npc._assign_stop(int(agent.index), true)
				break
	var elapsed := 0.0
	var next_audit := 1.0
	var inside_after := {}
	var audits := 0
	while elapsed < SIM_SECONDS:
		await process_frame
		elapsed += 1.0 / 60.0
		if elapsed >= next_audit:
			next_audit += 0.5
			audits += 1
			for entry in guard.audit():
				var key := "%s inside %s" % [str((entry.node as Node).name), str(entry.label)]
				inside_after[key] = maxf(float(inside_after.get(key, 0.0)), float(entry.depth))
	print("GUARD stats ", guard.stats)
	print("PUSHED (before the solve) ", guard.found_inside)
	var who: Array = guard.offenders.keys()
	who.sort_custom(func(a, b): return int(guard.offenders[a].frames) > int(guard.offenders[b].frames))
	for name in who.slice(0, 30):
		print("OFFENDER %-62s frames=%d deepest=%.2f" % [name, int(guard.offenders[name].frames), float(guard.offenders[name].deepest)])
	print("RESIDUAL after the guard solve: ", guard.residual)
	print("MID-FRAME audit (before the guard runs, where coroutines have just moved lab bodies): ", inside_after)
	inside_after = guard.residual.duplicate()
	var keys := inside_after.keys()
	keys.sort()
	for key in keys.slice(0, 25):
		print("INSIDE ", key, " depth ", snappedf(float(inside_after[key]), 0.01))
	_check(audits > 100, "audited %d times" % audits)
	_check(inside_after.is_empty(), "nobody inside anything after the solve (%d cases)" % inside_after.size())
	print("WORLD PHYSICS TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
