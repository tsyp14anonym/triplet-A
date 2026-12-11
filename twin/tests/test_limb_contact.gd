extends SceneTree
## Hands and feet of working people against what is solid: a hand or a foot may touch the prop it works at (at its surface) but not be deeper than
## a few centimetres inside it, nor inside anything else (a wall, a fence, a tree, a bench of another job); and every standing person's soles are
## on the ground under them (not sunk, not floating). Sampled by a node that runs after every other one, i.e. on the poses that are rendered.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_limb_contact.gd
const Ground := preload("res://lab/ground.gd")
const SIM_SECONDS := 200.0
const OWN_DEPTH_LIMIT := 0.08        # into the prop the person works at: a hand or foot may touch its surface, not pass through it
const OTHER_DEPTH_LIMIT := 0.05      # into anything else
const SUNK_LIMIT := -0.045            # soles below the ground
const FLOAT_LIMIT := 0.045            # soles above the ground

var failures := 0
var npc: Node
var guard: Node
var worst_other := {}
var worst_own := {}
var feet_low := {}
var feet_high := {}
var feet_context := {}
var feet_bad_samples := {}
var feet_samples := {}
var samples := 0
var armed := false
var next_sample_frame := 0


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
	npc = city.get_node("NpcAi")
	guard = npc._guard
	var sampler := Node.new()
	sampler.set_script(load("res://../tests/late_sampler.gd"))
	sampler.set("callback", Callable(self, "_sample"))
	root.add_child(sampler)
	armed = true
	next_sample_frame = Engine.get_process_frames() + 120
	var t := 0.0
	while t < SIM_SECONDS:
		await process_frame
		t += 1.0 / 60.0
	armed = false
	_report()


func _note_foot(name: String, value: float, info: String) -> void:
	feet_samples[name] = int(feet_samples.get(name, 0)) + 1
	if value < SUNK_LIMIT or value > FLOAT_LIMIT:
		feet_bad_samples[name] = int(feet_bad_samples.get(name, 0)) + 1
	if value < float(feet_low.get(name, 9.0)):
		feet_low[name] = value
		feet_context[name + "_low"] = info
	if value > float(feet_high.get(name, -9.0)):
		feet_high[name] = value
		feet_context[name + "_high"] = info


func _sample() -> void:
	if not armed or Engine.get_process_frames() < next_sample_frame:
		return
	next_sample_frame = Engine.get_process_frames() + 15
	samples += 1
	var lab: Node = npc._lab
	for key in lab._bodies:
		var body = lab._bodies[key]
		if not is_instance_valid(body) or not body.visible:
			continue
		var site_tag := ""
		for id in lab.sites:
			if (lab.sites[id].origin as Vector3).distance_to(body.global_position) < 14.0:
				site_tag = "%s:" % str(id)
		for bone in ["LeftHand", "RightHand", "LeftFoot", "RightFoot"]:
			var point: Vector3 = (body.att[bone] as Node3D).global_position
			var ground := Ground.surface(point.x, point.z)
			for hit in guard.limb_inside(point, ground, site_tag):
				var k := "%s %s in %s" % [str(body.name).left(24), bone, str(hit.label)]
				worst_other[k] = maxf(float(worst_other.get(k, 0.0)), float(hit.depth))
			if site_tag != "":
				for hit in guard.limb_inside(point, ground, ""):
					if str(hit.label).contains(site_tag):
						var k2 := "%s %s in its own %s" % [str(body.name).left(24), bone, str(hit.label)]
						worst_own[k2] = maxf(float(worst_own.get(k2, 0.0)), float(hit.depth))
		if str(body.state) in ["idle"] or bool(body.tags.get("planted", false)):
			var lowest := 9.0
			for foot in ["LeftFoot", "RightFoot"]:
				var f: Vector3 = (body.att[foot] as Node3D).global_position
				lowest = minf(lowest, f.y - body.ankle_h - Ground.surface(f.x, f.z))
			_note_foot(str(body.name), lowest, "lab state=%s" % str(body.state))
	for agent in npc._agents:
		var person := agent.node as Node3D
		if not person.visible:
			continue
		var skeleton := agent.skeleton as Skeleton3D
		for bone_name in ["Bip01 L Hand", "Bip01 R Hand"]:
			var bone := skeleton.find_bone(bone_name)
			if bone < 0:
				continue
			var point := skeleton.global_transform * skeleton.get_bone_global_pose(bone).origin
			for hit in guard.limb_inside(point, float(agent.ground_y), "ActivityProp_%s" % str(agent.station_id)):
				var k := "%s %s in %s" % [str(agent.name).left(20), bone_name.right(6), str(hit.label)]
				worst_other[k] = maxf(float(worst_other.get(k, 0.0)), float(hit.depth))
		if str(agent.motion_state).begins_with("performing_") or str(agent.motion_state).begins_with("interacting_"):
			var ik = agent.ik
			if ik != null:
				# the citizens' own measure (as test_npc_pose_prop_grounding.gd): a pinned sole against the walking plane, otherwise the lowest contact
				var support := float(ik.final_state.get("support", 0.0))
				if bool(ik.is_foot_pinned("L")):
					support = (ik.final_state["sole_L"] as Vector3).y - float(agent.ground_y)
				var info := "%s clip=%s station=%s plane=%.3f" % [str(agent.motion_state).left(34), str(agent.selected_clip), str(agent.station_id).left(26), float(agent.ground_y)]
				_note_foot(str(agent.name), support, info)


func _report() -> void:
	print("SAMPLES ", samples)
	var bad_other := 0
	for k in worst_other:
		if float(worst_other[k]) > OTHER_DEPTH_LIMIT:
			bad_other += 1
			print("LIMB_OTHER ", k, " depth ", snappedf(float(worst_other[k]), 0.01))
	var bad_own := 0
	for k in worst_own:
		if float(worst_own[k]) > OWN_DEPTH_LIMIT:
			bad_own += 1
			print("LIMB_OWN ", k, " depth ", snappedf(float(worst_own[k]), 0.01))
	var sunk := 0
	var floating := 0
	for name in feet_low:
		if float(feet_low[name]) < SUNK_LIMIT:
			sunk += 1
			print("FEET_SUNK ", name, " ", snappedf(float(feet_low[name]), 0.01), " bad samples ", int(feet_bad_samples.get(name, 0)), "/", int(feet_samples.get(name, 0)), " ", feet_context.get(str(name) + "_low", ""))
		if float(feet_high[name]) > FLOAT_LIMIT:
			floating += 1
			print("FEET_FLOAT ", name, " ", snappedf(float(feet_high[name]), 0.01), " bad samples ", int(feet_bad_samples.get(name, 0)), "/", int(feet_samples.get(name, 0)), " ", feet_context.get(str(name) + "_high", ""))
	_check(samples > 100, "sampled %d rendered frames" % samples)
	_check(bad_other == 0, "no hand or foot deeper than %.0f cm inside something it does not work at (%d cases)" % [OTHER_DEPTH_LIMIT * 100.0, bad_other])
	_check(bad_own == 0, "no hand or foot deeper than %.0f cm inside its own work prop (%d cases)" % [OWN_DEPTH_LIMIT * 100.0, bad_own])
	_check(sunk == 0, "no standing person has soles sunk more than %.0f cm into the ground (%d cases)" % [-SUNK_LIMIT * 100.0, sunk])
	_check(floating == 0, "no standing person floats more than %.0f cm above the ground (%d cases)" % [FLOAT_LIMIT * 100.0, floating])
	print("LIMB CONTACT TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
