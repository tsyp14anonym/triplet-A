extends Node3D
## Humanoid with AnimationTree locomotion/pose states, per-limb TwoBoneIK3D, flat-foot modifier,
## LookAtModifier3D on the head and a velocity limiter. Time-stepped: every awaited frame lasts `step` seconds
## (run the engine with --fixed-fps 60 so engine delta matches).

const MocapRetarget := preload("res://lab/mocap_retarget.gd")
const FootLevel := preload("res://lab/foot_level.gd")
const GripModifier := preload("res://lab/grip_modifier.gd")
const HandAim := preload("res://lab/hand_aim.gd")
const HingeTwist := preload("res://lab/hinge_twist.gd")
const ArmClearance := preload("res://lab/arm_clearance.gd")

## Seconds one awaited frame lasts: the real frame time (set every frame by the characters), so the city can run at any frame rate.
## A headless test run at --fixed-fps 60 sees exactly 1/60 as before.
static var step := 1.0 / 60.0
const WALK_SPEED := 1.25
const PALM := 0.06
const ANKLE := 0.085
const BONES := ["Hips", "Spine", "Chest", "UpperChest", "Neck", "Head", "LeftShoulder", "LeftUpperArm", "LeftLowerArm", "LeftHand",
	"RightShoulder", "RightUpperArm", "RightLowerArm", "RightHand", "LeftUpperLeg", "LeftLowerLeg", "LeftFoot", "LeftToes",
	"RightUpperLeg", "RightLowerLeg", "RightFoot", "RightToes"]
const GRIP_FOR := {"slot_door_hand_R": "wrap", "slot_door_push_R": "side", "slot_chair_back_R": "wrap", "slot_drawer_hand_R": "wrap",
	"slot_drawer_push_L": "wrap", "slot_drawer_item_R": "pinch", "slot_cup_grip_R": "hook", "slot_cup_hold": "wrap",
	"slot_switch_hand_R": "point", "slot_crate_grip_L": "flat", "slot_crate_grip_R": "flat", "slot_lever_hand_R": "wrap",
	"slot_bucket_grip_R": "hook", "slot_pitcher_grip_R": "hook", "slot_book_pinch_R": "pinch",
	"slot_bin_lid_grip_R": "hook", "slot_water_grip_R": "hook", "slot_ball_grip_R": "wrap", "slot_tap_hand_R": "wrap", "slot_fire_log_grip_A": "wrap", "slot_fire_log_grip_B": "wrap"}
## handle axis the fingers close around, per slot: "up" (a vertical handle or pole) or "lat" (a bar across the body)
const AIM_FOR := {"slot_cup_grip_R": "up", "slot_pitcher_grip_R": "up", "slot_water_grip_R": "up", "slot_bucket_grip_R": "lat",
	"slot_flag_hand_R": "up", "slot_flag_hand_L": "up", "slot_chair_back_R": "lat", "slot_meadow_flower_R": "up"}
static func _all_bones() -> Array:
	var a: Array = BONES.duplicate()
	for side in ["Left", "Right"]:
		for f in ["Index", "Middle", "Ring", "Pinky", "Thumb"]:
			for p in ["Proximal", "Intermediate", "Distal"]:
				a.append(side + f + p)
	return a
const EFFECTORS := {
	"hand_L": ["LeftUpperArm", "LeftLowerArm", "LeftHand"], "hand_R": ["RightUpperArm", "RightLowerArm", "RightHand"],
	"foot_L": ["LeftUpperLeg", "LeftLowerLeg", "LeftFoot"], "foot_R": ["RightUpperLeg", "RightLowerLeg", "RightFoot"]}

var cname := "Alex"
var ankle_h := 0.085
var toe_h := 0.035
var tip_h := 0.03
var scale_k := 1.0                # height ratio vs Alex (hand extension etc.)
var model: Node3D
var skel: Skeleton3D
var player: AnimationPlayer
var tree: AnimationTree
var playback: AnimationNodeStateMachinePlayback
var clipinfo := {}
var ik := {}
var ik_target := {}
var ik_pole := {}
var ik_slot := {}                 # effector -> Node3D currently followed (or null)
var ik_rate := 2.2                # influence units per second
var att := {}
var grip_mod: GripModifier
var hand_aim: HandAim
var hinge: HingeTwist
var foot_level: FootLevel
## Height of the surface under a point (x, z) -> float. Unset (the lab showcase): a flat floor at 0. In the city it is Ground.surface,
## so the body, the planted feet and the foot-ground clamp all follow the real terrain, kerbs and slopes.
var ground_probe := Callable()
var look: LookAtModifier3D
var look_target: Marker3D
var gaze_node: Node3D = null
var limiter: LimitAngularVelocityModifier3D
var agent: NavigationAgent3D
var state := ""
var carry_marker: Marker3D
var holding = null
var event_log: Array = []
var sim_time := 0.0
var level_goal := 0.0
var root_follow: Callable = Callable()    # returns Transform3D for root each frame, or invalid
var hips_follow: Callable = Callable()   # returns Vector3 desired hips position
var movers := {}
var mover_follow := {}
var tags := {}                           # e.g. planted segment flags read by the validator

## The motion-capture clips that replace the lab's hand-posed gait: state name -> clip of the Rocketbox capture library.
const MOCAP_STATES := {"walk": "walk_neutral", "walk_slow": "walk_slow_01", "run": "run_neutral"}
var walk_natural := 1.4      # m/s the capture walk covers at its own pace
var run_natural := 3.0

## The lab's Alex and Sam are the two body builds (male and female skeleton) of every city avatar; any avatar name loads as itself.
const BUILD_ALIASES := {"Alex": "Construction_Male_01", "Sam": "Construction_Female_01"}
## Neck height of the female skeleton (scale_k = 1.0); the male skeleton's is 4.7 % higher.
const NECK_REFERENCE := 1.454
var avatar := ""

func _ready() -> void:
	avatar = str(BUILD_ALIASES.get(cname, cname))
	model = (load("res://assets/people/%s.glb" % avatar) as PackedScene).instantiate()
	add_child(model)
	skel = model.find_children("*", "Skeleton3D", true, false)[0]
	scale_k = skel.get_bone_global_rest(skel.find_bone("Neck")).origin.y / NECK_REFERENCE
	ankle_h = skel.get_bone_global_rest(skel.find_bone("LeftFoot")).origin.y
	toe_h = skel.get_bone_global_rest(skel.find_bone("LeftToes")).origin.y
	var tg := skel.get_bone_global_rest(skel.find_bone("LeftToes"))
	tip_h = (tg * Vector3(0, 0.09 * scale_k, 0)).y
	player = model.find_children("*", "AnimationPlayer", true, false)[0]
	_add_mocap_gait()
	clipinfo = JSON.parse_string(FileAccess.get_file_as_string("res://lab/data/clipinfo_%s.json" % avatar))
	for n in _all_bones():
		var a := BoneAttachment3D.new()
		a.bone_name = n
		skel.add_child(a)
		att[n] = a
	_build_tree()
	_build_modifiers()
	agent = NavigationAgent3D.new()
	agent.path_desired_distance = 0.05
	agent.target_desired_distance = 0.03
	add_child(agent)
	carry_marker = Marker3D.new()
	carry_marker.position = Vector3(-0.32 * scale_k, 1.17 * scale_k, 0.36 * scale_k)
	add_child(carry_marker)
	look_target = Marker3D.new()
	add_child(look_target)
	for e in EFFECTORS:
		var m := Marker3D.new()
		m.top_level = true
		add_child(m)
		movers[e] = m

func _add_mocap_gait() -> void:
	if OS.get_environment("CGZ_LAB_PROCEDURAL_GAIT") != "":
		return
	var build := "female" if "Female" in avatar else "male"
	var reference := str(player.get_animation("idle").track_get_path(0))
	var prefix := reference.split("/Skeleton3D")[0]
	var clips := MocapRetarget.clips_for(build, skel, prefix, MOCAP_STATES.values())
	var library := player.get_animation_library("")
	for state in MOCAP_STATES:
		var clip := str(MOCAP_STATES[state])
		if not clips.has(clip):
			continue
		if library.has_animation(state):
			library.remove_animation(state)
		library.add_animation(state, clips[clip])
	walk_natural = maxf(MocapRetarget.natural_speed(build, "walk_neutral"), 0.5)
	run_natural = maxf(MocapRetarget.natural_speed(build, "run_neutral"), 1.0)


func _build_tree() -> void:
	var names: Array = []
	for n in player.get_animation_list():
		if n == "RESET":
			continue
		names.append(n)
		player.get_animation(n).loop_mode = Animation.LOOP_LINEAR
	var ease_curve := Curve.new()
	for pt in [[0.0, 0.0], [0.1, 0.028], [0.2, 0.104], [0.4, 0.352], [0.6, 0.648], [0.8, 0.896], [0.9, 0.972], [1.0, 1.0]]:
		ease_curve.add_point(Vector2(pt[0], pt[1]))
	var sm := AnimationNodeStateMachine.new()
	var i := 0
	for n in names:
		var an := AnimationNodeAnimation.new()
		an.animation = n
		sm.add_node(n, an, Vector2(200 * (i % 4), 120 * (i / 4)))
		i += 1
	for a in names:
		for b in names:
			if a != b:
				var t := AnimationNodeStateMachineTransition.new()
				t.xfade_time = 1.0 if (a == "sit" or b == "sit" or a.begins_with("crouch") or b.begins_with("crouch")) else 0.5      # slow blend for the big pelvis move of sitting down / standing up / crouching
				t.xfade_curve = ease_curve      # smoothstep: the pelvis eases in and out, so the knee does not whip when the legs straighten or start to bend
				t.advance_mode = AnimationNodeStateMachineTransition.ADVANCE_MODE_ENABLED
				sm.add_transition(a, b, t)
	var st := AnimationNodeStateMachineTransition.new()
	st.xfade_time = 0.0
	sm.add_transition("Start", "idle", st)
	var bt := AnimationNodeBlendTree.new()
	bt.add_node("SM", sm, Vector2(0, 0))
	var ts := AnimationNodeTimeScale.new()
	bt.add_node("TS", ts, Vector2(300, 0))
	bt.connect_node("TS", 0, "SM")
	bt.connect_node("output", 0, "TS")
	tree = AnimationTree.new()
	tree.tree_root = bt
	model.add_child(tree)
	tree.anim_player = tree.get_path_to(player)
	tree.active = true
	playback = tree.get("parameters/SM/playback")
	state = "idle"

func _make_ik(eff: String) -> void:
	var b: Array = EFFECTORS[eff]
	var tgt := Marker3D.new()
	add_child(tgt)
	var pole := Marker3D.new()
	add_child(pole)
	var side := 1.0 if eff.ends_with("_L") else -1.0
	if eff.begins_with("hand"):
		pole.position = Vector3(side * 0.32, 0.3, -0.1) * scale_k
	else:
		pole.position = Vector3(side * 0.30, 0.55, 1.2) * scale_k
	var m := TwoBoneIK3D.new()
	skel.add_child(m)
	m.setting_count = 1
	m.set_root_bone_name(0, b[0])
	m.set_middle_bone_name(0, b[1])
	m.set_end_bone_name(0, b[2])
	if eff.begins_with("hand"):
		m.set_extend_end_bone(0, true)
		m.set_end_bone_direction(0, SkeletonModifier3D.BONE_DIRECTION_FROM_PARENT)
		m.set_end_bone_length(0, PALM * scale_k)
	m.set_target_node(0, m.get_path_to(tgt))
	m.set_pole_node(0, m.get_path_to(pole))
	m.influence = 0.0
	ik[eff] = m
	ik_target[eff] = tgt
	ik_pole[eff] = pole
	ik_slot[eff] = null

func _build_modifiers() -> void:
	for e in EFFECTORS:
		_make_ik(e)
	hinge = HingeTwist.new()
	skel.add_child(hinge)
	hinge.setup(skel, [["LeftUpperArm", "LeftLowerArm"], ["RightUpperArm", "RightLowerArm"], ["LeftUpperLeg", "LeftLowerLeg"], ["RightUpperLeg", "RightLowerLeg"]])
	foot_level = FootLevel.new()
	skel.add_child(foot_level)
	foot_level.setup(skel, ["LeftFoot", "RightFoot"])
	foot_level.influence = 0.0
	look = LookAtModifier3D.new()
	skel.add_child(look)
	look.bone_name = "Head"
	look.forward_axis = SkeletonModifier3D.BONE_AXIS_PLUS_Z
	look.primary_rotation_axis = Vector3.AXIS_Y
	look.use_secondary_rotation = true
	look.use_angle_limitation = true
	look.symmetry_limitation = true
	look.primary_limit_angle = deg_to_rad(55)
	look.secondary_limit_angle = deg_to_rad(35)
	look.influence = 0.0
	hand_aim = HandAim.new()
	skel.add_child(hand_aim)
	hand_aim.setup(skel)
	grip_mod = GripModifier.new()
	skel.add_child(grip_mod)
	grip_mod.setup(skel)
	limiter = LimitAngularVelocityModifier3D.new()
	skel.add_child(limiter)
	limiter.max_angular_velocity = deg_to_rad(520)
	limiter.chain_count = 5
	var chains := [["Spine", "Head"], ["LeftShoulder", "LeftHand"], ["RightShoulder", "RightHand"], ["LeftUpperLeg", "LeftToes"], ["RightUpperLeg", "RightToes"]]
	for i in chains.size():
		limiter.set_root_bone_name(i, chains[i][0])
		limiter.set_end_bone_name(i, chains[i][1])
	arm_clearance = ArmClearance.new()
	skel.add_child(arm_clearance)
	arm_clearance.setup(skel, scale_k)
	arm_clearance.influence = 0.0
	await get_tree().process_frame
	look.target_node = look.get_path_to(look_target)

# ---------------------------------------------------------------- per-frame
func _process(_d: float) -> void:
	step = clampf(_d, 1.0 / 240.0, 1.0 / 20.0)
	sim_time += step
	if root_follow.is_valid():
		var t: Transform3D = root_follow.call()
		global_transform = t
	if hips_follow.is_valid():
		global_position += (hips_follow.call() as Vector3) - att["Hips"].global_position
	for e in ik:
		if mover_follow.has(e) and ik_slot[e] == movers[e]:
			(movers[e] as Marker3D).global_position = (mover_follow[e] as Callable).call()
		var m: TwoBoneIK3D = ik[e]
		var s = ik_slot[e]
		if e.begins_with("hand"):
			s = _keep_hand_out_of_torso(e, s)
		var goal := 1.0 if (s != null and is_instance_valid(s)) else 0.0
		if goal > 0.0:
			ik_target[e].global_position = (s as Node3D).global_position
			if e.begins_with("hand"):
				ik_target[e].global_position = _out_of_torso(ik_target[e].global_position)
			if e.begins_with("hand") and hand_aim.weight["L" if e.ends_with("L") else "R"] > 0.001:
				# the aimed hand turns about the wrist, so shift the IK target by the palm's displacement to keep the palm on the slot
				var pre := "Left" if e.ends_with("L") else "Right"
				var hb: Node3D = att[pre + "Hand"]
				var fa := (hb.global_position - (att[pre + "LowerArm"] as Node3D).global_position).normalized()
				ik_target[e].global_position += (fa - hb.global_transform.basis.y.normalized()) * PALM * scale_k * 0.7 * float(hand_aim.weight["L" if e.ends_with("L") else "R"])
		m.influence = move_toward(m.influence, goal, step * (5.0 if e.begins_with("foot") else ik_rate))
	var lvl := level_goal
	if not (state in ["walk", "walk_slow", "run", "bed_lie", "bed_sit"]):
		lvl = 1.0
	foot_level.influence = move_toward(foot_level.influence, lvl, step * 8.0)
	# while walking the clip swings the arms freely (no hand IK): keep the elbows and hands out of the body
	if arm_clearance != null:
		arm_clearance.influence = move_toward(arm_clearance.influence, 1.0 if state in LOCOMOTION_STATES else 0.0, step * 4.0)
	if ground_probe.is_valid() and not tags.get("y_locked", false):
		# standing still or sliding: the body keeps following the surface under it
		global_position.y = move_toward(global_position.y, ground_y(global_position.x, global_position.z), 2.0 * step)
	_ground_clamp()
	var lg := 1.0 if gaze_node != null and is_instance_valid(gaze_node) else 0.0
	if lg > 0.0:
		look_target.global_position = gaze_node.global_position
	look.influence = move_toward(look.influence, lg, step * 2.0)
	if holding != null and holding.has_method("follow"):
		holding.follow(self)
	att_root_prev = global_position

var arm_clearance: SkeletonModifier3D
var auto_hand := {}            # eff -> [state, hand point in the body's frame]: a hand held out of the torso while that pose lasts

## A hand the animation clip itself drives (no slot) that sits inside the worker's own torso is held on the torso's surface until the pose changes.
func _keep_hand_out_of_torso(e: String, slot):
	## A hand the clip drives into the torso is held on its surface until the pose changes. The hold is kept in the body's own frame,
	## so it moves with the body; walking never holds a hand (the swing brushes the hips, and a hold left behind in the world pulled
	## both arms out sideways for the whole walk).
	if slot != null and slot != movers[e]:
		auto_hand.erase(e)
		return slot
	if state in LOCOMOTION_STATES:
		if auto_hand.has(e):
			auto_hand.erase(e)
			ik_slot[e] = null
		return null if slot == movers[e] else slot
	if slot == null and not auto_hand.has(e):
		var here := tip(e)
		if _out_of_torso(here).distance_to(here) < 0.02:
			return slot
		auto_hand[e] = [state, global_transform.affine_inverse() * here]
	if auto_hand.has(e):
		if str(auto_hand[e][0]) != state:
			auto_hand.erase(e)
			ik_slot[e] = null
			return null
		var m: Marker3D = movers[e]
		m.global_position = _out_of_torso(global_transform * (auto_hand[e][1] as Vector3))
		ik_slot[e] = m
		return m
	return slot


const LOCOMOTION_STATES := ["walk", "walk_slow", "run", "turn"]
## A walk that has not come any closer for this long gives up where it is.
const STALL_SECONDS := 3.0
const TORSO_RADIUS := 0.17      # a hand target never sits inside the body (metres at scale_k = 1)

## A point pushed out of the worker's own torso (the capsule from hips to neck), so a hand never ends up inside the chest or belly.
func _out_of_torso(point: Vector3) -> Vector3:
	var a: Vector3 = (att["Hips"] as Node3D).global_position
	var b: Vector3 = (att["Neck"] as Node3D).global_position
	var ab := b - a
	var t := clampf((point - a).dot(ab) / maxf(ab.length_squared(), 0.0001), 0.0, 1.0)
	var axis_point := a + ab * t
	var out := point - axis_point
	var radius := TORSO_RADIUS * scale_k
	if out.length() >= radius:
		return point
	if out.length() < 0.001:
		out = global_basis.z        # on the axis itself: out in front
	return axis_point + out.normalized() * radius

## Foot-ground adjust: if blending between clips sinks the lowest foot point below the floor, lift the model by
## that amount (smoothly, capped); the lift decays again once the feet are clear.
var att_root_prev := Vector3.ZERO
var ground_lift := 0.0
## attachments show last frame's skeleton; this is how far the root has moved since then
func att_lag() -> Vector3:
	return global_position - att_root_prev

func ground_y(x: float, z: float) -> float:
	return float(ground_probe.call(x, z)) if ground_probe.is_valid() else 0.0


func _ground_clamp() -> void:
	var k := scale_k
	var lowest := 9.0
	for n in ["LeftFoot", "RightFoot"]:
		var foot := (att[n] as Node3D).global_position
		lowest = minf(lowest, foot.y - ankle_h - ground_y(foot.x, foot.z))
	for n in ["LeftToes", "RightToes"]:
		var t: Transform3D = (att[n] as Node3D).global_transform
		lowest = minf(lowest, t.origin.y - toe_h - ground_y(t.origin.x, t.origin.z))
		var tip_point := t * Vector3(0, 0.09 * k, 0)
		lowest = minf(lowest, tip_point.y - tip_h - ground_y(tip_point.x, tip_point.z))
	var want := clampf(ground_lift - lowest + (0.012 if lowest < -0.004 else 0.0), 0.0, 0.06)
	if want < ground_lift and lowest > 0.02 and not tags.get("planted", false):
		want = 0.0 if lowest > 0.04 else want
	ground_lift = want if want > ground_lift else lerpf(ground_lift, want, 0.5)
	model.position.y = ground_lift

## Pole = animated (pre-IK) elbow/knee pushed away from the root-end line, so the IK keeps bending
## the joint in the plane the animation chose (hinge-valid) instead of an arbitrary one.
func _update_pole(e: String) -> void:
	var b: Array = EFFECTORS[e]
	var ia := skel.find_bone(b[0])
	var im := skel.find_bone(b[1])
	var ie := skel.find_bone(b[2])
	var pa := skel.get_bone_global_pose(ia).origin
	var pm := skel.get_bone_global_pose(im).origin
	var pe := skel.get_bone_global_pose(ie).origin
	var line := pe - pa
	var t := clampf((pm - pa).dot(line) / maxf(line.length_squared(), 1e-6), 0.0, 1.0)
	var off := pm - (pa + line * t)
	if off.length() < 0.004:
		off = skel.get_bone_global_pose(im).basis.z * (0.1 if e.begins_with("foot") else -0.1)
	var pole_pos := pm + off.normalized() * 0.5
	(ik_pole[e] as Node3D).global_position = skel.global_transform * pole_pos

# ---------------------------------------------------------------- animation / state
func set_state(n: String) -> void:
	if n == state:
		return
	state = n
	playback.travel(n)

func set_anim_speed(s: float) -> void:
	tree.set("parameters/TS/scale", s)

func hips_g(clip: String) -> Vector3:
	var h: Array = clipinfo[clip]["hips"]
	return Vector3(h[0], h[2], -h[1])

func yaw() -> float:
	return global_basis.z.x if false else atan2(global_basis.z.x, global_basis.z.z)

func set_yaw(a: float) -> void:
	global_basis = Basis(Vector3.UP, a)

# ---------------------------------------------------------------- waiting helpers
func wait(t: float) -> void:
	var left := t - 0.5 * step
	while left > 0.0:
		await get_tree().process_frame
		left -= step

func wait_reach(eff: String, tol := 0.012, timeout := 2.5) -> float:
	var left := timeout
	while left > 0.0:
		await get_tree().process_frame
		left -= step
		var s = ik_slot[eff]
		if s != null and tip_error(eff) < tol and ik[eff].influence > 0.99:
			break
	return tip_error(eff)

func tip(eff: String) -> Vector3:
	match eff:
		"hand_R": return (att["RightHand"] as Node3D).global_transform * Vector3(0, PALM * scale_k, 0)
		"hand_L": return (att["LeftHand"] as Node3D).global_transform * Vector3(0, PALM * scale_k, 0)
		"foot_R": return (att["RightFoot"] as Node3D).global_position
		_: return (att["LeftFoot"] as Node3D).global_position

func tip_error(eff: String) -> float:
	var s = ik_slot[eff]
	if s == null:
		return INF
	return tip(eff).distance_to((s as Node3D).global_position)

# ---------------------------------------------------------------- IK / gaze
func reach(eff: String, node) -> void:
	ik_slot[eff] = node
	if eff.begins_with("hand"):
		var side := "L" if eff.ends_with("L") else "R"
		grip_mod.target[side] = GRIP_FOR.get(str(node.name), "wrap") if node != null else "open"
		var am: String = AIM_FOR.get(str(node.name), "") if node != null else ""
		aim_hand(eff, (func() -> Vector3: return Vector3.UP) if am == "up" else ((func() -> Vector3: return global_basis.x) if am == "lat" else Callable()))

## Site gear: a hard hat on the head bone and a hi-vis vest around the chest (simple meshes riding the skeleton).
var dressed := false
func dress(hat: Color, vest: Color) -> void:
	dressed = true
	if avatar.begins_with("Construction"):
		return   # the construction avatars already wear their own helmet and hi-vis
	var mat := func(c: Color, rough := 0.55) -> StandardMaterial3D:
		var m := StandardMaterial3D.new()
		m.albedo_color = c
		m.roughness = rough
		return m
	var bh := BoneAttachment3D.new()
	bh.bone_name = "Head"
	skel.add_child(bh)
	var dome := MeshInstance3D.new()
	var sph := SphereMesh.new()
	sph.radius = 0.125
	sph.height = 0.2
	dome.mesh = sph
	dome.material_override = mat.call(hat, 0.35)
	dome.position = Vector3(0, 0.15, 0.015)
	bh.add_child(dome)
	var brim := MeshInstance3D.new()
	var cyl := CylinderMesh.new()
	cyl.top_radius = 0.15
	cyl.bottom_radius = 0.15
	cyl.height = 0.012
	brim.mesh = cyl
	brim.material_override = mat.call(hat, 0.35)
	brim.position = Vector3(0, 0.125, 0.04)
	bh.add_child(brim)
	var bc := BoneAttachment3D.new()
	bc.bone_name = "Chest"
	skel.add_child(bc)
	var vs := MeshInstance3D.new()
	var vc := CylinderMesh.new()
	vc.top_radius = 0.155
	vc.bottom_radius = 0.165
	vc.height = 0.34
	vc.cap_top = false
	vc.cap_bottom = false
	vs.mesh = vc
	vs.material_override = mat.call(vest, 0.7)
	vs.position = Vector3(0, 0.02, 0)
	vs.scale = Vector3(1.0, 1.0, 0.72)
	bc.add_child(vs)
	var strip := MeshInstance3D.new()
	var sc := CylinderMesh.new()
	sc.top_radius = 0.158
	sc.bottom_radius = 0.162
	sc.height = 0.04
	sc.cap_top = false
	sc.cap_bottom = false
	strip.mesh = sc
	strip.material_override = mat.call(Color(0.85, 0.88, 0.9), 0.3)
	strip.position = Vector3(0, 0.0, 0)
	strip.scale = Vector3(1.0, 1.0, 0.74)
	bc.add_child(strip)

## Orient the hand so its fingers close around a handle running along fn() (world axis); aim_hand(eff, Callable()) lets go.
func aim_hand(eff: String, fn: Callable) -> void:
	hand_aim.axis_fn["L" if eff.ends_with("L") else "R"] = fn

func set_grip(eff: String, g: String) -> void:
	grip_mod.target["L" if eff.ends_with("L") else "R"] = g

func release_all(except: Array = []) -> void:
	# hands only: the feet are released by unplant_feet() once the pose crossfade has finished
	for e in ik_slot:
		if e.begins_with("hand") and not except.has(e):
			ik_slot[e] = null
			mover_follow.erase(e)
			aim_hand(e, Callable())
			set_grip(e, "open")

func plant_feet(level := true, spread := 0.0) -> Dictionary:
	var made := {}
	for e in ["foot_L", "foot_R"]:
		var m := Marker3D.new()
		get_parent().add_child(m)
		# rest stance under the root: every planted clip keeps its ankles there by construction
		var bone := "LeftFoot" if e == "foot_L" else "RightFoot"
		var rest_pos := skel.get_bone_global_rest(skel.find_bone(bone)).origin
		var w := global_transform * (model.transform * (skel.transform * rest_pos))
		var side := 1.0 if e == "foot_L" else -1.0          # model +X is the character's left
		w += global_basis.x * (side * spread * scale_k)
		m.global_position = Vector3(w.x, ground_y(w.x, w.z) + ankle_h, w.z)
		ik_slot[e] = m
		made[e] = m
	if level:
		level_goal = 1.0
	tags["planted"] = true
	tags["plant_id"] = tags.get("plant_id", 0) + 1
	return made

## How far the root must move so the idle stance lands exactly on the pinned feet (flat, world space).
func rest_stance_offset() -> Vector3:
	var sum := Vector3.ZERO
	var n := 0
	for e in ["foot_L", "foot_R"]:
		var m = ik_slot[e]
		if m == null or not (m is Marker3D):
			continue
		var bone := "LeftFoot" if e == "foot_L" else "RightFoot"
		var rest_pos := skel.get_bone_global_rest(skel.find_bone(bone)).origin
		var w := global_transform * (model.transform * (skel.transform * rest_pos))
		var d: Vector3 = (m as Marker3D).global_position - w
		sum += Vector3(d.x, 0, d.z)
		n += 1
	return sum / maxf(n, 1)

## Re-pin the planted feet where they actually are (a pose that cannot reach the rest stance leaves them a little off it).
func replant_feet_here() -> void:
	for e in ["foot_L", "foot_R"]:
		var m = ik_slot[e]
		if m != null and is_instance_valid(m) and m is Marker3D:
			m.global_position = tip(e)

func unplant_feet() -> void:
	# keep the feet pinned until the current clip crossfade has finished, then release the IK
	if tags.get("planted", false):
		for i in 66:
			await get_tree().process_frame
	for e in ["foot_L", "foot_R"]:
		var s = ik_slot[e]
		if s != null and is_instance_valid(s) and s is Marker3D and s.get_parent() == get_parent():
			s.queue_free()
		ik_slot[e] = null
	level_goal = 0.0
	tags["planted"] = false
	for i in 40:
		await get_tree().process_frame
		if ik["foot_L"].influence < 0.01 and ik["foot_R"].influence < 0.01 and foot_level.influence < 0.01:
			break

func gaze(n) -> void:
	gaze_node = n

# ---------------------------------------------------------------- locomotion
## Where the current walk ends (set by walk_to): the physics guard lets a body come right up to its own bench at the end of the approach.
var walk_goal := Vector3.INF

func walk_to(p: Vector3, speed := WALK_SPEED, anim := "walk", stop_at := 0.0, slow_zone := 0.0) -> void:
	walk_goal = p
	agent.target_position = p
	set_state(anim)
	var path := NavigationServer3D.map_get_path(agent.get_navigation_map(), global_position, p, true)
	var wp := 1
	var t_walk := 0.0
	var best_left := INF
	var stalled := 0.0
	while true:
		await get_tree().process_frame
		t_walk += step
		var flat := Vector3(p.x - global_position.x, 0, p.z - global_position.z)
		if flat.length() <= max(0.02, stop_at):
			break
		# something solid in the way (the physics guard pushes the body back each frame, a lamp mast on the spot): the walk ends
		# where it got to instead of treading on the spot for ever
		if flat.length() < best_left - 0.05:
			best_left = flat.length()
			stalled = 0.0
		else:
			stalled += step
			if stalled > STALL_SECONDS:
				break
		while wp < path.size() - 1 and Vector2(path[wp].x - global_position.x, path[wp].z - global_position.z).length() < 0.1:
			wp += 1
		var nxt: Vector3 = path[wp] if wp < path.size() else p
		var d := Vector3(nxt.x - global_position.x, 0, nxt.z - global_position.z)
		if d.length() < 0.001:
			d = flat
		var sp := speed * clampf(t_walk / 1.0, 0.15, 1.0)        # ease out of standing so carried items do not jolt
		if slow_zone > 0.0 and flat.length() < slow_zone:
			sp = minf(sp, speed * 0.5)
			set_state("turn")
		if state == "walk":
			set_anim_speed(clampf(sp / walk_natural, 0.55, 1.3))      # the capture's feet keep pace with the ground
		var stride: float = min(sp * step, flat.length())
		global_position += d.normalized() * stride
		global_position.y = move_toward(global_position.y, ground_y(global_position.x, global_position.z), 1.2 * step)      # onto the ground under the feet (a kerb step or a slope is eased)
		var dyaw := angle_difference(yaw(), atan2(d.x, d.z))
		set_yaw(yaw() + clampf(dyaw * 0.2, -deg_to_rad(50.0) * step, deg_to_rad(50.0) * step))      # capped so carried items do not whip round
	set_anim_speed(1.0)

## Shuffle backwards (away from what the body faces) without turning, to clear a prop before pivoting.
func step_back(dist: float) -> void:
	var back := -Vector3(global_basis.z.x, 0, global_basis.z.z).normalized()
	set_state("turn")
	set_anim_speed(0.8)
	var left := dist
	while left > 0.0:
		await get_tree().process_frame
		var shuffle := minf(0.5 * step, left)
		global_position += back * shuffle
		left -= shuffle
	set_anim_speed(1.0)

func turn_to(a: float, rate_deg := 150.0) -> void:
	var prev := state
	set_state("turn")
	while absf(angle_difference(yaw(), a)) > deg_to_rad(0.8):
		await get_tree().process_frame
		var diff := angle_difference(yaw(), a)
		set_yaw(yaw() + clampf(diff, -deg_to_rad(rate_deg) * step, deg_to_rad(rate_deg) * step))
	set_yaw(a)
	set_state("idle" if prev in ["turn", "walk", "walk_slow", "run", "idle"] else prev)

func log_event(n: String) -> void:
	event_log.append({"t": sim_time, "name": n})

## Moves an IK target smoothly from the current tip to dest (Node3D, Vector3 or Callable->Vector3).
func slide_to(eff: String, dest, dur: float) -> void:
	var m: Marker3D = movers[eff]
	mover_follow.erase(eff)
	var a := tip(eff)
	m.global_position = a
	ik_slot[eff] = m
	var elapsed := 0.0
	while elapsed < dur:
		elapsed += step
		var i := minf(elapsed, dur) / dur
		var b: Vector3
		if dest is Node3D:
			b = (dest as Node3D).global_position
		elif dest is Callable:
			b = dest.call()
		else:
			b = dest
		m.global_position = a.lerp(b, smoothstep(0.0, 1.0, i))
		await get_tree().process_frame
	if dest is Node3D:
		reach(eff, dest)
	elif dest is Callable:
		mover_follow[eff] = dest      # keep tracking the moving target (e.g. a point in front of the chest)

func ease_loop(dur: float, cb: Callable) -> void:
	var elapsed := 0.0
	while elapsed < dur:
		elapsed += step
		cb.call(smoothstep(0.0, 1.0, minf(elapsed, dur) / dur))
		await get_tree().process_frame

# ---------------------------------------------------------------- reach-aware placement
var shoulder_local := {}   # clip -> {"R": Vector3, "L": Vector3} in yaw-free character frame (+Z forward, +X = character left)
var calibrated := false
var arm_reach := 0.0       # max palm distance from shoulder (upper + lower + palm extension)

func calibrate(clips: Array) -> void:
	arm_reach = ((att["RightUpperArm"] as Node3D).global_position.distance_to((att["RightLowerArm"] as Node3D).global_position)
		+ (att["RightLowerArm"] as Node3D).global_position.distance_to((att["RightHand"] as Node3D).global_position) + PALM * scale_k)
	plant_feet(true)          # measure the way the interactions run: feet pinned at the rest stance, so the pelvis sits where it will in use
	for c in clips:
		set_state(c)
		await wait(1.0)
		var inv := Basis(Vector3.UP, yaw()).inverse()
		shoulder_local[c] = {"R": inv * ((att["RightUpperArm"] as Node3D).global_position - global_position),
			"L": inv * ((att["LeftUpperArm"] as Node3D).global_position - global_position)}
	set_state("idle")
	calibrated = true
	await unplant_feet()

## Root position (y = 0) from which every [target, effector] pair is within frac * arm reach of its own shoulder.
## Scans standing spots along the facing direction from far to near and returns the farthest one that works,
## so the body keeps as much clearance from the prop as the arms allow. eff: "hand_R" | "hand_L".
func reach_stand_multi(clip: String, pairs: Array, dir: Vector3, frac := 0.88, lat_bias := 0.0) -> Vector3:
	var d := Vector3(dir.x, 0, dir.z).normalized()
	var B := Basis(Vector3.UP, atan2(d.x, d.z))
	var axis := B.x
	var r := arm_reach * frac
	var a0 := 0.0
	var l0 := 0.0
	for pr in pairs:
		var T: Vector3 = pr[0]
		a0 += T.x * d.x + T.z * d.z
		l0 += T.x * axis.x + T.z * axis.z
	a0 /= pairs.size()
	l0 = l0 / pairs.size() + lat_bias
	var best := Vector3.ZERO
	var best_m := INF
	var along := a0 - 1.0
	while along <= a0 + 0.25:
		var lat := l0 - 0.3
		var row_m := INF
		var row_p := Vector3.ZERO
		while lat <= l0 + 0.3:
			var root_xz := d * along + axis * lat
			var m := 0.0
			for pr in pairs:
				var T: Vector3 = pr[0]
				var sh: Vector3 = shoulder_local[clip]["R" if (pr[1] as String).ends_with("R") else "L"]
				var sw := root_xz + B * Vector3(sh.x, 0, sh.z) + Vector3(0, sh.y, 0)
				m = maxf(m, sw.distance_to(T))
			if m < row_m:
				row_m = m
				row_p = Vector3(root_xz.x, 0, root_xz.z)
			lat += 0.01
		if row_m <= r:
			return row_p
		if row_m < best_m:
			best_m = row_m
			best = row_p
		along += 0.01
	push_warning("reach_stand: no spot within reach for " + clip + " (closest %.3f vs %.3f)" % [best_m, r])
	return best

func reach_stand(clip: String, eff: String, targets: Array, dir: Vector3, frac := 0.88, lat_bias := 0.0) -> Vector3:
	var pairs := []
	for T in targets:
		pairs.append([T, eff])
	return reach_stand_multi(clip, pairs, dir, frac, lat_bias)
