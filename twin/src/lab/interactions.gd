extends RefCounted
## Eight prop interactions. Each runs the five phases: Claim, Approach, Engage, Effect, Release.
## `w` is the showcase world; `w.hook` (optional coroutine) is called at every labelled phase for screenshots/recording.

const Character := preload("res://lab/character.gd")
const Prop := preload("res://lab/prop.gd")

var w
var results := {}
var quiet := false      # the city runs the library silent; the validation prints every engagement

func _init(world) -> void:
	w = world

# ------------------------------------------------------------------ helpers
func phase(ch: Character, label: String) -> void:
	ch.log_event(w.current + ":" + label)
	if w.hook.is_valid():
		await w.hook.call(ch, w.current, label)

## run coroutine lambdas concurrently and wait for all of them
func par(calls: Array) -> void:
	var n := [calls.size()]
	for c in calls:
		var runner := func() -> void:
			await c.call()
			n[0] -= 1
		runner.call()
	while n[0] > 0:
		await frame()

func frame() -> void:
	await w.get_tree().process_frame

func yaw_of(n: Node3D) -> float:
	return atan2(n.global_basis.z.x, n.global_basis.z.z)

func fwd_of(n: Node3D) -> Vector3:
	return Vector3(n.global_basis.z.x, 0, n.global_basis.z.z).normalized()

func flat(v: Vector3) -> Vector3:
	return Vector3(v.x, 0, v.z)

func claim(p: Prop, ch: Character, names: Array) -> void:
	while not p.try_claim(names, ch):
		ch.log_event("waiting_for_slot")
		ch.set_state("idle")
		await frame()

func approach(ch: Character, pos: Vector3, yaw: float) -> void:
	# walk along the lane first, then turn in towards the station (keeps paths clear of other props)
	if w.has_method("site_frame"):
		# A site may face any way: the lane is a line in front of its props, measured in the site's own frame.
		var frame: Dictionary = w.site_frame(pos)
		var origin: Vector3 = frame.origin
		var front := Vector3(sin(float(frame.yaw)), 0, cos(float(frame.yaw)))
		var side := Vector3(cos(float(frame.yaw)), 0, -sin(float(frame.yaw)))
		var cu := side.dot(ch.global_position - origin)
		var cv := front.dot(ch.global_position - origin)
		var tu := side.dot(pos - origin)
		var lane_v: float = w.LANE_DEPTH
		if absf(cu - tu) > 2.0:
			if cv < lane_v - 1.2:
				await ch.walk_to(origin + side * cu + front * (lane_v - 0.2))
			await ch.walk_to(origin + side * tu + front * (lane_v - 0.2))
	else:
		var lane: float = w.lane_z_for(pos)
		if absf(ch.global_position.x - pos.x) > 2.0:
			if ch.global_position.z < lane - 1.2:
				await ch.walk_to(Vector3(ch.global_position.x, 0, lane - 0.2))      # step out to the lane before crossing the world
			await ch.walk_to(Vector3(pos.x, 0, lane - 0.2))
	var mid := flat(ch.global_position).lerp(flat(pos), 0.5)
	await ch.walk_to(mid)
	await phase(ch, "approach_mid")
	await ch.walk_to(pos, Character.WALK_SPEED, "walk", 0.0, 0.8)
	await ch.turn_to(yaw)
	ch.set_state("idle")
	await ch.wait(0.4)
	await phase(ch, "arrival")

## Engage: base clip + IK targets, feet planted. Records 50% and 100% captures.
func engage(ch: Character, clip: String, targets: Dictionary, plant := true) -> void:
	ch.tags["engage"] = true
	if ch.state in ["walk", "walk_slow", "run", "turn"]:
		ch.set_state("idle")
		await ch.wait(0.5)
	for e in targets:
		if (e as String).begins_with("hand") and targets[e] is Node3D:
			ch.set_grip(e, Character.GRIP_FOR.get(str((targets[e] as Node3D).name), "wrap"))   # close the fingers before the hand arrives
	if plant:
		ch.plant_feet(true, 0.14 if clip.begins_with("crouch") else 0.0)
		await ch.wait(0.3)
	ch.set_state(clip)
	# arrive from above: hover over the slot first so the fingers do not scrape the surface on the way in
	var hover := []
	for e in targets:
		if (e as String).begins_with("hand") and targets[e] is Node3D:
			var ee: String = e
			var node: Node3D = targets[e]
			hover.append(func():
				await ch.slide_to(ee, node.global_position + Vector3(0, 0.06, 0), 0.5)
				await ch.slide_to(ee, node, 0.4))
		else:
			ch.reach(e, targets[e])
	if hover.size() > 0:
		await par(hover)
	else:
		await ch.wait(0.45)
	await phase(ch, "engage_50")
	for e in targets:
		await ch.wait_reach(e)
	await ch.wait(0.15)
	for e in targets:
		if not quiet:
			print("ENGAGE ", w.current, " ", ch.cname, " ", clip, " ", e, " err_cm=%.2f infl=%.2f" % [ch.tip_error(e) * 100.0, ch.ik[e].influence])
	await phase(ch, "engage_100")

func finish(ch: Character, p: Prop, detour := Vector3.ZERO, faces_prop := true) -> void:
	await phase(ch, "release")
	# pull the hands away from the surface before letting go, so they do not swing through the prop on release
	var back := -Vector3(ch.global_basis.z.x, 0, ch.global_basis.z.z).normalized() * (0.14 if p.kind == "door" else 0.08)
	var moves := []
	for e in ["hand_L", "hand_R"]:
		if ch.ik_slot[e] != null and ch.holding == null:
			var ee: String = e
			# away from the surface, and outward so the folded arm does not drag across the chest
			var out: Vector3 = ch.global_basis.x * (1.0 if e == "hand_L" else -1.0) * (0.0 if p.kind == "door" else 0.12)
			moves.append(func(): await ch.slide_to(ee, ch.tip(ee) + back + out + Vector3(0, 0.05, 0), 0.35))
	if moves.size() > 0:
		await par(moves)
	ch.release_all()
	ch.gaze(null)
	ch.holding = null
	ch.root_follow = Callable()
	ch.hips_follow = Callable()
	ch.set_anim_speed(1.0)
	ch.set_state("idle")
	await ch.unplant_feet()          # feet stay pinned until the stand-up crossfade has finished
	ch.tags["engage"] = false
	await ch.wait(0.3)
	p.release_claim(ch)
	if faces_prop:
		await ch.step_back(0.75 if detour == Vector3.ZERO else 0.6)
		await ch.turn_to(ch.yaw() + PI)
	if detour != Vector3.ZERO:
		await ch.walk_to(ch.global_position + detour)
	await ch.walk_to(Vector3(ch.global_position.x, 0, w.lane_z_for(ch.global_position) + (0.0 if ch == w.alex else 1.0)))
	ch.set_state("idle")
	await phase(ch, "locomotion")

func tween_state(ch: Character, p: Prop, key: String, a: float, b: float, dur: float) -> void:
	await ch.ease_loop(dur, func(t): p.state.set_v(key, lerpf(a, b, t)))

# ------------------------------------------------------------------ 1. door
func door_try(ch: Character, p: Prop, ok_expected: bool) -> bool:
	w.current = "door_locked" if not ok_expected else "door"
	var panel: Node3D = p.parts["Door_Panel"]
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var ap := p.s("door_approach")
	var hand := p.s("door_hand_R")
	var stand_p := ch.reach_stand("reach_mid", "hand_R", [hand.global_position], fwd_of(ap), 0.9, 0.10)
	var off_local: Vector3 = panel.global_transform.affine_inverse() * stand_p
	await approach(ch, stand_p, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hand})
	ch.gaze(p.s("door_gaze"))
	ch.log_event("grip")
	if p.state.get_v("locked"):
		await phase(ch, "effect_mid")
		for i in 2:
			await tween_state(ch, p, "handle_angle", 0.0, 7.0, 0.18)
			await tween_state(ch, p, "handle_angle", 7.0, 0.0, 0.18)
		ch.log_event("aborted_locked")
		await phase(ch, "effect_end")
		await finish(ch, p)
		return false
	await tween_state(ch, p, "handle_angle", 0.0, 35.0, 0.5)
	p.state.set_v("latch", 0.03)
	await phase(ch, "effect_mid")
	# pull: body follows the handle at a constant offset (backing away), legs walk at reduced speed
	await ch.unplant_feet()
	ch.set_state("turn")
	ch.set_anim_speed(0.7)
	ch.root_follow = func() -> Transform3D:
		var t: Transform3D = panel.global_transform
		var pos: Vector3 = t * off_local
		var n := t.basis.z
		return Transform3D(Basis(Vector3.UP, atan2(-n.x, -n.z)), Vector3(pos.x, 0, pos.z))
	await tween_state(ch, p, "door_angle", 0.0, 90.0, 3.0)
	ch.log_event("door_open")
	await phase(ch, "effect_end")
	ch.root_follow = Callable()
	ch.set_anim_speed(1.0)
	await tween_state(ch, p, "handle_angle", 35.0, 0.0, 0.3)
	p.state.set_v("latch", 0.0)
	await finish(ch, p)
	return true

func door_close(ch: Character, p: Prop) -> void:
	w.current = "door_close"
	var panel: Node3D = p.parts["Door_Panel"]
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var push := p.s("door_push_R")
	var n0 := panel.global_basis.z
	var face0 := Vector3(-n0.x, 0, -n0.z).normalized()
	var stand := ch.reach_stand("reach_mid", "hand_R", [push.global_position], face0, 0.85)
	var off_local: Vector3 = panel.global_transform.affine_inverse() * stand
	var spot := func() -> Transform3D:
		var t: Transform3D = panel.global_transform
		var pos: Vector3 = t * off_local
		var n := t.basis.z
		return Transform3D(Basis(Vector3.UP, atan2(-n.x, -n.z)), Vector3(pos.x, 0, pos.z))
	await approach(ch, stand, atan2(face0.x, face0.z))
	await engage(ch, "reach_mid", {"hand_R": push})
	ch.gaze(p.s("door_gaze"))
	await phase(ch, "effect_mid")
	await ch.unplant_feet()
	ch.set_state("turn")
	ch.set_anim_speed(0.7)
	ch.root_follow = spot
	await tween_state(ch, p, "door_angle", 90.0, 0.0, 4.5)
	ch.log_event("door_closed")
	await phase(ch, "effect_end")
	ch.root_follow = Callable()
	await finish(ch, p)

# ------------------------------------------------------------------ 2. chair
func chair(ch: Character, p: Prop) -> void:
	w.current = "chair"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hip"])
	# stand at the chair's side (+X) facing it and pull it out by the top of the backrest
	var back := p.s("chair_back_R")
	var side_dir := Vector3(-1, 0, 0)
	var stand_c := ch.reach_stand("reach_table", "hand_R", [back.global_position, back.global_position + Vector3(0, 0, 0.2)], side_dir)
	var side_yaw := atan2(side_dir.x, side_dir.z)
	var ap := p.s("chair_approach")
	await ch.walk_to(Vector3(stand_c.x, 0, 1.0))
	await approach(ch, stand_c, side_yaw)
	await engage(ch, "reach_table", {"hand_R": back})
	ch.log_event("grip")
	await tween_state(ch, p, "pulled", 0.0, 1.0, 1.2)       # chair slides out, hand follows
	await phase(ch, "effect_mid")
	ch.release_all()
	await ch.unplant_feet()
	ch.set_state("idle")
	await ch.wait(0.5)
	await ch.step_back(0.35)
	# turn around, stand in front of the seat, then back up and lower onto it
	var hip := p.s("chair_hip")
	var yaw := yaw_of(hip)
	var sit_root := hip.global_position - Basis(Vector3.UP, yaw) * ch.hips_g("sit")
	await ch.walk_to(Vector3(stand_c.x, 0, sit_root.z + 0.45))      # round the front of the chair, not through it
	await ch.walk_to(flat(sit_root), Character.WALK_SPEED, "walk", 0.0, 0.6)
	await ch.turn_to(yaw)
	ch.tags["engage"] = true
	ch.plant_feet()
	await ch.wait(0.3)
	ch.set_state("sit")
	await ch.ease_loop(1.0, func(t): ch.global_position.y = lerpf(0.0, sit_root.y, t))
	await phase(ch, "engage_50")
	await ch.wait(1.0)
	await phase(ch, "engage_100")
	ch.replant_feet_here()
	p.state.set_v("occupied", true)
	ch.log_event("seated")
	await ch.wait(1.0)
	await phase(ch, "effect_mid")
	await ch.wait(1.0)
	await phase(ch, "effect_end")
	# stand up: first slide the seated body so the standing stance lands on the pinned feet, then rise
	var stand_shift := ch.rest_stance_offset()
	var stand_from := ch.global_position
	await ch.ease_loop(0.4, func(t): ch.global_position = Vector3(stand_from.x, ch.global_position.y, stand_from.z) + stand_shift * t)
	ch.set_state("idle")
	await ch.ease_loop(1.0, func(t): ch.global_position.y = lerpf(sit_root.y, -0.02, t))
	await ch.wait(0.2)
	await ch.ease_loop(0.2, func(t): ch.global_position.y = lerpf(-0.02, 0.0, t))
	p.state.set_v("occupied", false)
	await ch.unplant_feet()
	# face the chair and push it back in
	await ch.walk_to(Vector3(ch.global_position.x, 0, sit_root.z + 0.85))          # forward, away from the seat, before turning
	await ch.walk_to(Vector3(stand_c.x, 0, sit_root.z + 0.85))
	await ch.walk_to(stand_c)
	await ch.turn_to(side_yaw)
	await engage(ch, "reach_table", {"hand_R": back})
	await tween_state(ch, p, "pulled", 1.0, 0.0, 1.2)
	ch.log_event("pushed_in")
	await finish(ch, p)

# ------------------------------------------------------------------ 3. bed
func bed(ch: Character, p: Prop) -> void:
	w.current = "bed"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hip"])
	var hs := p.s("bed_hip_sit")
	var hl := p.s("bed_hip_lie")
	var yaw := yaw_of(hs)
	var sit_root := hs.global_position - Basis(Vector3.UP, yaw) * ch.hips_g("bed_sit")
	var pre := flat(p.s("bed_approach").global_position)
	await approach(ch, pre, yaw + PI)
	await ch.walk_to(flat(sit_root))
	await ch.turn_to(yaw)
	ch.tags["engage"] = true
	ch.plant_feet()
	await ch.wait(0.3)
	ch.set_state("bed_sit")
	await ch.ease_loop(1.0, func(t): ch.global_position.y = lerpf(0.0, sit_root.y, t))
	await phase(ch, "engage_50")
	await ch.wait(1.0)
	await phase(ch, "engage_100")
	# swing legs up and lie back; hips travel from the sitting slot to the lying slot
	await ch.unplant_feet()
	await tween_state(ch, p, "cover", 0.0, 1.0, 0.8)
	ch.set_state("bed_lie")
	var hips_a := hs.global_position
	var hips_b := hl.global_position
	var hips_m := Vector3(hips_a.x, hips_b.y, hips_a.z + (hips_b.z - hips_a.z) * 0.25)
	var prog := [0.0]
	ch.hips_follow = func() -> Vector3:
		var t: float = prog[0]
		return hips_a.lerp(hips_m, t / 0.25) if t < 0.25 else hips_m.lerp(hips_b, (t - 0.25) / 0.75)
	ch.set_state("bed_sit")
	await ch.ease_loop(0.8, func(t): prog[0] = 0.25 * t)
	ch.set_state("bed_lie")
	await ch.ease_loop(2.2, func(t): prog[0] = 0.25 + 0.75 * t)
	p.state.set_v("occupied", true)
	ch.log_event("lying")
	await phase(ch, "effect_mid")
	await ch.wait(2.0)
	await phase(ch, "effect_end")
	# get up again
	await ch.ease_loop(2.0, func(t): prog[0] = 1.0 - 0.75 * t)
	ch.set_state("bed_sit")
	await ch.ease_loop(0.8, func(t): prog[0] = 0.25 * (1.0 - t))
	ch.hips_follow = Callable()
	var from_pos := ch.global_position
	await ch.ease_loop(0.4, func(t): ch.global_position = from_pos.lerp(sit_root, t))
	p.state.set_v("occupied", false)
	await tween_state(ch, p, "cover", 1.0, 0.0, 0.8)
	ch.plant_feet()
	ch.set_state("idle")
	await ch.ease_loop(0.5, func(t): ch.global_position.y = lerpf(sit_root.y, 0.0, t))          # same length as the bed_sit -> idle crossfade: the pelvis must not outrun the legs
	await finish(ch, p, Vector3.ZERO, false)

# ------------------------------------------------------------------ 4. drawer
func drawer(ch: Character, p: Prop) -> void:
	w.current = "drawer"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var ap := p.s("drawer_approach")
	var knob := p.s("drawer_hand_R")
	var ext_v := Vector3(0, 0, 0.18)
	var stand_d := ch.reach_stand_multi("reach_table", [[knob.global_position, "hand_R"], [p.s("drawer_item_R").global_position + ext_v, "hand_R"], [p.s("drawer_push_L").global_position, "hand_L"], [p.s("drawer_push_L").global_position + ext_v, "hand_L"]], fwd_of(ap), 0.95)
	await approach(ch, stand_d, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": knob, "hand_L": p.s("drawer_push_L")})
	ch.gaze(p.s("drawer_gaze"))
	ch.log_event("grip")
	await tween_state(ch, p, "extension", 0.0, 0.18, 1.2)
	await phase(ch, "effect_mid")
	var item: Node3D = p.parts["Drawer_Item"]
	var above := Vector3(0, 0.14, 0)
	await ch.slide_to("hand_R", func() -> Vector3: return p.s("drawer_item_R").global_position + above, 0.8)
	await ch.slide_to("hand_R", p.s("drawer_item_R"), 0.6)
	ch.log_event("grip_item")
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		item.global_position = c.tip("hand_R")
	var lifted: Vector3 = ch.tip("hand_R") + Vector3(0, 0.14, 0)
	await ch.slide_to("hand_R", lifted, 0.8)
	ch.log_event("item_retrieved")
	await phase(ch, "effect_end")
	var push := p.s("drawer_push_L")
	ch.reach("hand_L", push)
	await ch.wait_reach("hand_L")
	await tween_state(ch, p, "extension", 0.18, 0.0, 1.0)
	ch.log_event("drawer_closed")
	p.state.set_v("item_taken", true)
	p.holder = null
	p.follow_fn = Callable()
	await finish(ch, p)

# ------------------------------------------------------------------ 5. cup and table
func cup(ch: Character, p: Prop, label := "cup") -> void:
	w.current = label
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "cup"])
	var cupn: Node3D = p.parts["Cup"]
	var grip := p.s("cup_grip_R")
	var grip_off := grip.global_position - cupn.global_position
	var ap := p.s("table_approach")
	var restB := p.s("table_rest_B")
	var stand_a := ch.reach_stand("reach_table", "hand_R", [grip.global_position], fwd_of(ap))
	var stand_b := ch.reach_stand("reach_table", "hand_R", [restB.global_position + grip_off], fwd_of(ap))
	await approach(ch, stand_a, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("table_gaze"))
	ch.log_event("grip")
	p.holder = ch
	p.holder_eff = "hand_R"
	p.grip_slot = "slot_cup_grip_R"
	p.cup_yaw = ch.yaw() + PI
	p.follow_fn = func(c: Character) -> void:
		cupn.global_basis = Basis(Vector3.UP, c.yaw() + PI)
		cupn.global_position += c.tip("hand_R") - grip.global_position
	ch.holding = p
	p.state.set_v("on_table", false)
	p.state.set_v("holder", ch.cname)
	var up := ch.tip("hand_R") + Vector3(0, 0.12, 0)
	await ch.slide_to("hand_R", up, 0.6)
	await phase(ch, "effect_mid")
	ch.set_state("carry_cup")
	await ch.slide_to("hand_R", ch.carry_marker, 0.7)
	await ch.unplant_feet()
	# carry the cup a few steps along the lane and back
	var here := flat(ch.global_position)
	await ch.walk_to(Vector3(here.x + 0.6, 0, w.lane_z_for(here) - 1.0))
	await ch.walk_to(stand_b)
	await ch.turn_to(yaw_of(ap))
	await phase(ch, "effect_end")
	# set down on the right-hand spot
	var target := restB.global_position + grip_off
	await engage(ch, "reach_table", {}, true)
	await ch.slide_to("hand_R", target + Vector3(0, 0.08, 0), 0.8)
	await ch.slide_to("hand_R", target, 0.5)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	cupn.global_position = restB.global_position
	cupn.global_basis = Basis.IDENTITY
	p.state.set_v("holder", "")
	p.state.set_v("on_table", true)
	ch.log_event("cup_set_down")
	await ch.wait(0.3)
	await finish(ch, p)

# ------------------------------------------------------------------ 6. light switch and lamp
func light_switch(ch: Character, p: Prop, turn_on := true, label := "") -> void:
	w.current = label if label != "" else ("switch" if turn_on else "switch_off")
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var ap := p.s("switch_approach")
	var hand := p.s("switch_hand_R")
	await approach(ch, ch.reach_stand("reach_mid", "hand_R", [hand.global_position + Vector3(0, 0, -0.02)], fwd_of(ap)), yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hand})
	ch.gaze(p.s("switch_gaze"))
	ch.log_event("press_start")
	var press := hand.global_position + Vector3(0, 0, -0.02)
	await ch.slide_to("hand_R", press, 0.35)
	p.state.set_v("switch_on", turn_on)
	await phase(ch, "effect_mid")
	await tween_state(ch, p, "light_level", 0.0 if turn_on else 1.0, 1.0 if turn_on else 0.0, 0.9)
	ch.log_event("lamp_on" if turn_on else "lamp_off")
	await phase(ch, "effect_end")
	await ch.slide_to("hand_R", hand, 0.3)
	await finish(ch, p)

# ------------------------------------------------------------------ 7. crate
func crate(ch: Character, p: Prop) -> void:
	w.current = "crate"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "grip"])
	var cr: Node3D = p.parts["Crate"]
	var ap := p.s("crate_approach")
	var gl := p.s("crate_grip_L")
	var gr := p.s("crate_grip_R")
	var clip := "reach_table"
	var gl_off := gl.global_position - cr.global_position
	var gr_off := gr.global_position - cr.global_position
	var stand_k := ch.reach_stand_multi(clip, [[gl.global_position, "hand_L"], [gr.global_position, "hand_R"]], fwd_of(ap), 0.95)
	stand_k += (flat(stand_k) - flat(cr.global_position)).normalized() * 0.04          # hands hanging at the sides clear the crate corners
	await approach(ch, stand_k, yaw_of(ap))
	await engage(ch, clip, {"hand_L": gl, "hand_R": gr})
	ch.log_event("grip")
	# lift: the crate moves relative to the shoulders so the arms stay within reach
	var sh_mid := func() -> Vector3:
		return ((ch.att["RightUpperArm"] as Node3D).global_position + (ch.att["LeftUpperArm"] as Node3D).global_position) * 0.5
	var yaw_pick := ch.yaw()
	var floor_t := cr.global_transform
	var off_pick: Vector3 = Basis(Vector3.UP, yaw_pick).inverse() * (cr.global_position - sh_mid.call())
	var off_carry: Vector3 = Vector3(0, -0.32 * ch.scale_k - gl_off.y, 0.37 * ch.scale_k)          # grips carried 0.32 below the shoulders
	var prog := [0.0]
	var cur_a := [off_pick]
	var cur_b := [off_carry]
	p.follow_fn = func(c: Character) -> void:
		var Bc := Basis(Vector3.UP, c.yaw())
		var off: Vector3 = (cur_a[0] as Vector3).lerp(cur_b[0], prog[0])
		cr.global_transform = Transform3D(Basis(Vector3.UP, c.yaw() - yaw_pick) * floor_t.basis, sh_mid.call() + c.att_lag() + Bc * off)
	p.holder = ch
	ch.holding = p
	p.state.set_v("carried", true)
	ch.set_state("carry_crate")
	await ch.ease_loop(1.8, func(t): prog[0] = t)
	await phase(ch, "effect_mid")
	await ch.unplant_feet()
	ch.reach("hand_L", gl)
	ch.reach("hand_R", gr)
	# destination: second pallet. Stand where both grips of the landed crate are within reach.
	var pal := p.s("crate_pallet_B")
	var land := pal.global_position
	var face := Vector3(0, 0, 1)
	# the crate lands turned round (yaw PI): the grip offsets from the crate origin swap sides
	var low_pairs := [[land + Vector3(-gl_off.x, gl_off.y, 0), "hand_L"], [land + Vector3(-gr_off.x, gr_off.y, 0), "hand_R"]]
	var stand_low := ch.reach_stand_multi(clip, low_pairs, face, 0.88)
	await ch.turn_to(0.0, 28.0)
	await ch.walk_to(flat(stand_low) + Vector3(0, 0, -0.9), 0.45, "walk", 0.0, 0.0)
	await ch.walk_to(flat(stand_low), 0.45, "walk", 0.0, 0.0)
	await ch.turn_to(0.0)
	await phase(ch, "effect_end")
	# lower onto the pallet (stay in the carry pose until the feet are pinned, then lean in). From here the crate follows its own smooth path in the
	# world to the pallet instead of riding the shoulders: shoulder-relative targets move too fast while the body leans for the arm limiter to follow.
	await ch.wait(0.5)
	ch.plant_feet()
	await ch.wait(0.3)
	var p0 := cr.global_position
	var tw := [0.0]
	p.follow_fn = func(c: Character) -> void:
		var k: float = 1.0 - pow(1.0 - tw[0], 2.0)          # ease-out: clears the chest early, settles gently
		cr.global_transform = Transform3D(Basis(Vector3.UP, c.yaw() - yaw_pick) * floor_t.basis, p0.lerp(land, k))
	ch.set_state(clip)
	await ch.ease_loop(2.4, func(t): tw[0] = t)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("carried", false)
	cr.global_position = land
	cr.global_rotation = Vector3(0, PI, 0) if absf(angle_difference(cr.global_rotation.y, PI)) < 0.01 else Vector3.ZERO
	ch.log_event("crate_set_down")
	await ch.wait(0.3)
	await finish(ch, p, Vector3(-1.2, 0, 0))

# ------------------------------------------------------------------ 8. hand-over
func handover(a: Character, b: Character, p: Prop) -> void:
	w.current = "handover"
	var cupn: Node3D = p.parts["Cup"]
	var grip := p.s("cup_grip_R")
	var hold := p.s("cup_hold")
	var x: float = p.global_position.x
	a.set_yaw(0.0)
	await phase(a, "idle")
	await claim(p, a, ["cup"])
	# A walks in holding the cup (already in hand), B walks in facing A
	var gz := 2.7
	var gpos := Vector3(x, 1.12, gz)
	var handle_off := grip.global_position - hold.global_position
	var pa := a.reach_stand("give_cup", "hand_R", [gpos], Vector3(0, 0, 1))
	var pb := b.reach_stand("reach_cup", "hand_R", [gpos + handle_off], Vector3(0, 0, -1))
	pb += Vector3(0, 0, 0.04)          # step back a touch so the receiving arm is not folded into the chest
	var cup_in_hand := func(c: Character) -> void:
		cupn.global_basis = Basis.IDENTITY
		cupn.global_position += c.tip("hand_R") - hold.global_position
	p.follow_fn = cup_in_hand
	a.holding = p
	p.holder = a
	p.state.set_v("holder", a.cname)
	a.set_state("carry_cup")
	a.reach("hand_R", a.carry_marker)
	await a.walk_to(pa)
	await a.turn_to(0.0)
	await b.walk_to(pb + Vector3(0, 0, 0.3))
	await phase(a, "approach_mid")
	await b.walk_to(pb)
	await b.turn_to(PI)
	a.set_state("idle")
	a.set_state("carry_cup")
	b.set_state("idle")
	await a.wait(0.4)
	await phase(a, "arrival")
	# Engage: both reach to a point between them, chest height
	a.tags["engage"] = true
	b.tags["engage"] = true
	a.plant_feet()
	b.plant_feet()
	await a.wait(0.3)
	a.set_state("give_cup")
	b.set_state("reach_cup")
	await par([func(): await a.slide_to("hand_R", gpos, 1.2), func(): await b.slide_to("hand_R", func() -> Vector3: return gpos + handle_off, 1.4)])
	await phase(a, "engage_50")
	await a.wait_reach("hand_R")
	await b.wait_reach("hand_R")
	b.reach("hand_R", grip)
	await phase(a, "engage_100")
	b.log_event("grip")
	await a.wait(0.4)
	await phase(a, "effect_mid")
	# transfer: B now holds, A lets go
	p.follow_fn = func(c: Character) -> void:
		cupn.global_basis = Basis.IDENTITY
		cupn.global_position += c.tip("hand_R") - grip.global_position
	a.holding = null
	b.holding = p
	p.holder = b
	p.state.set_v("holder", b.cname)
	a.log_event("release_cup")
	a.release_all()
	a.set_state("idle")
	await a.wait(0.8)
	await phase(a, "effect_end")
	await b.slide_to("hand_R", b.carry_marker, 1.0)
	b.set_state("carry_cup")
	await b.wait(0.5)
	await phase(b, "release")
	b.release_all()
	b.reach("hand_R", b.carry_marker)
	await a.unplant_feet()
	await b.unplant_feet()
	a.tags["engage"] = false
	b.tags["engage"] = false
	await b.wait(0.5)
	p.release_claim(a)
	await phase(a, "locomotion")


# ------------------------------------------------------------------ 9. wall lever
func lever(ch: Character, p: Prop) -> void:
	w.current = "lever"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var arm: Node3D = p.parts["Lever_Arm"]
	var hand := p.s("lever_hand_R")
	var ap := p.s("lever_approach")
	var pivot := arm.global_position
	var start := hand.global_position
	var end_pos: Vector3 = Basis(Vector3.RIGHT, deg_to_rad(50.0)) * (start - pivot) + pivot
	var stand := ch.reach_stand("reach_mid", "hand_R", [start, end_pos], fwd_of(ap), 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hand})
	ch.gaze(p.s("lever_gaze"))
	ch.log_event("grip")
	await tween_state(ch, p, "lever_angle", 0.0, 50.0, 1.5)
	p.state.set_v("indicator", true)
	ch.log_event("indicator_on")
	await phase(ch, "effect_mid")
	await ch.wait(0.6)
	await phase(ch, "effect_end")
	await finish(ch, p)

# ------------------------------------------------------------------ 10. bucket (bail grip, carried between pallets)
func bucket(ch: Character, p: Prop) -> void:
	w.current = "bucket"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "grip"])
	var bk: Node3D = p.parts["Bucket"]
	var grip := p.s("bucket_grip_R")
	var ap := p.s("bucket_approach")
	var hang: Vector3 = grip.global_position - bk.global_position
	var palB := p.s("bucket_pallet_B")
	var gripB: Vector3 = palB.global_position + hang
	var stand := ch.reach_stand("reach_mid", "hand_R", [grip.global_position, grip.global_position + Vector3(0, 0.2, 0)], fwd_of(ap), 0.95)
	var away := flat(stand) - flat(grip.global_position)
	stand += away.normalized() * 0.03          # toes clear of the pallet edge
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": grip})
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.state.set_v("carried", true)
	p.follow_fn = func(c: Character) -> void:
		bk.global_position = c.tip("hand_R") - hang
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.2, 0), 0.8)
	await phase(ch, "effect_mid")
	var carry := func() -> Vector3:
		return ch.global_position + Basis(Vector3.UP, ch.yaw()) * Vector3(-0.2 * ch.scale_k, 0.95 * ch.scale_k, 0.08 * ch.scale_k)
	await ch.slide_to("hand_R", carry, 0.6)
	await ch.unplant_feet()
	await ch.step_back(0.3)          # clear the pallet before turning round
	var stand_b := ch.reach_stand("reach_mid", "hand_R", [gripB + Vector3(0, 0.2, 0), gripB], Vector3(0, 0, 1), 0.95)
	stand_b += Vector3(0, 0, -0.09)          # toes clear of pallet B
	await ch.turn_to(0.0, 45.0)
	await ch.walk_to(flat(stand_b) + Vector3(0, 0, -0.9), 1.0, "walk", 0.0, 0.0)
	await ch.walk_to(flat(stand_b), 0.6, "turn", 0.0, 0.0)
	await ch.turn_to(0.0)
	await phase(ch, "effect_end")
	ch.set_state("idle")
	await ch.wait(0.4)
	ch.plant_feet()
	await ch.wait(0.3)
	ch.set_state("reach_mid")
	await ch.slide_to("hand_R", gripB + Vector3(0, 0.2, 0), 0.6)
	await ch.slide_to("hand_R", gripB, 0.8)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("carried", false)
	bk.global_position = palB.global_position
	ch.log_event("bucket_set_down")
	await ch.wait(0.3)
	await finish(ch, p, Vector3(-1.2, 0, 0))

# ------------------------------------------------------------------ 11. pitcher pours into a glass
func pitcher(ch: Character, p: Prop) -> void:
	w.current = "pitcher"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "grip"])
	var pit: Node3D = p.parts["Pitcher"]
	var grip := p.s("pitcher_grip_R")
	var spout := p.s("pitcher_spout")
	var gtop := p.s("pitcher_glass_top")
	var ap := p.s("pitcher_approach")
	var f := fwd_of(ap)
	var spout_l: Vector3 = spout.global_position - pit.global_position
	var grip_l: Vector3 = grip.global_position - pit.global_position
	var rest_t := pit.global_transform
	var spout_target := gtop.global_position + Vector3(0, 0.03, 0)
	var tilt := [0.0]
	var hand_for := func(th: float) -> Vector3:
		var Rb := Basis(f, -th)
		return spout_target - Rb * (spout_l - grip_l)
	var pour_hi: Vector3 = hand_for.call(deg_to_rad(70.0))
	var stand := ch.reach_stand("reach_table", "hand_R", [grip.global_position, pour_hi, hand_for.call(0.0)], f, 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("pitcher_glass_top"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.state.set_v("holder", ch.cname)
	p.follow_fn = func(c: Character) -> void:
		var Rb := Basis(f, -(tilt[0] as float))
		pit.global_transform = Transform3D(Rb, c.tip("hand_R") - Rb * grip_l)
	var rest_tip: Vector3 = ch.tip("hand_R")
	await ch.slide_to("hand_R", rest_tip + Vector3(0, 0.12, 0), 0.6)
	await phase(ch, "effect_mid")
	await ch.slide_to("hand_R", func() -> Vector3: return hand_for.call(tilt[0]), 0.9)
	await ch.ease_loop(1.2, func(t): tilt[0] = deg_to_rad(70.0) * t)
	ch.log_event("pouring")
	await ch.ease_loop(1.4, func(t): p.state.set_v("glass_level", t))
	await phase(ch, "effect_end")
	await ch.ease_loop(1.0, func(t): tilt[0] = deg_to_rad(70.0) * (1.0 - t))
	await ch.slide_to("hand_R", rest_tip + Vector3(0, 0.05, 0), 0.9)
	await ch.slide_to("hand_R", rest_tip, 0.4)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("holder", "")
	pit.global_transform = rest_t
	ch.log_event("pitcher_set_down")
	await finish(ch, p)

# ------------------------------------------------------------------ 12. pull a book from a shelf (pinch grip)
func book(ch: Character, p: Prop) -> void:
	w.current = "book"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "pinch"])
	var bk: Node3D = p.parts["Book"]
	var slot := p.s("book_pinch_R")
	var ap := p.s("shelf_approach")
	var off: Vector3 = slot.global_position - bk.global_position
	var rest_pos := bk.global_position
	var pull := Vector3(0, 0, 0.14)
	var stand := ch.reach_stand("reach_mid", "hand_R", [slot.global_position, slot.global_position + pull], fwd_of(ap), 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": slot})
	ch.gaze(p.s("shelf_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		bk.global_position = c.tip("hand_R") - off
	await ch.slide_to("hand_R", slot.global_position + pull, 0.9)
	p.state.set_v("pulled", 1.0)
	await phase(ch, "effect_mid")
	var reading := func() -> Vector3:
		var smid: Vector3 = ((ch.att["RightUpperArm"] as Node3D).global_position + (ch.att["LeftUpperArm"] as Node3D).global_position) * 0.5
		return smid + ch.att_lag() + Basis(Vector3.UP, ch.yaw()) * Vector3(-0.10 * ch.scale_k, -0.20 * ch.scale_k, 0.32 * ch.scale_k) + off * 0.0
	await ch.slide_to("hand_R", reading, 0.9)
	await ch.wait(0.9)
	await phase(ch, "effect_end")
	await ch.slide_to("hand_R", rest_pos + off + pull, 0.9)
	await ch.slide_to("hand_R", rest_pos + off, 0.8)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	bk.global_position = rest_pos
	p.state.set_v("pulled", 0.0)
	ch.log_event("book_returned")
	await finish(ch, p)

# ------------------------------------------------------------------ 12. park bench (two seats, back up and sit)
const BENCH_NUDGE := 0.0
func bench_sit(ch: Character, p: Prop, seat: String, label := "bench", hold := 3.5) -> void:
	w.current = label
	await phase(ch, "idle")
	await claim(p, ch, ["seat_" + seat])
	var hip := p.s("bench_hip_" + seat)
	var yaw := yaw_of(hip)
	var sit_root := hip.global_position - Basis(Vector3.UP, yaw) * ch.hips_g("sit")
	await approach(ch, Vector3(sit_root.x, 0, sit_root.z + 0.45), yaw + PI)
	await ch.walk_to(flat(sit_root), Character.WALK_SPEED, "walk", 0.0, 0.6)
	await ch.turn_to(yaw)
	ch.tags["engage"] = true
	ch.plant_feet()
	await ch.wait(0.3)
	ch.set_state("sit")
	await ch.ease_loop(1.0, func(t): ch.global_position.y = lerpf(0.0, sit_root.y, t))
	await phase(ch, "engage_50")
	await ch.wait(1.0)
	await phase(ch, "engage_100")
	ch.replant_feet_here()
	ch.gaze(p.s("bench_gaze"))
	p.state.set_v("occupant_" + seat, ch.cname)
	ch.log_event("seated")
	await phase(ch, "effect_mid")
	await ch.wait(hold)
	await phase(ch, "effect_end")
	ch.gaze(null)
	var stand_shift := ch.rest_stance_offset() + Basis(Vector3.UP, yaw) * Vector3(0, 0, BENCH_NUDGE)
	var stand_from := ch.global_position
	await ch.ease_loop(0.4, func(t): ch.global_position = Vector3(stand_from.x, ch.global_position.y, stand_from.z) + stand_shift * t)
	ch.set_state("idle")
	await ch.ease_loop(1.5, func(t): ch.global_position.y = lerpf(sit_root.y, -0.02, t))
	await ch.wait(0.2)
	await ch.ease_loop(0.8, func(t): ch.global_position.y = lerpf(-0.02, 0.0, t))
	p.state.set_v("occupant_" + seat, "")
	await ch.unplant_feet()
	await finish(ch, p, Vector3.ZERO, false)

# ------------------------------------------------------------------ 13. bin: drop the litter in, then put the lid back on
func bin_trash(ch: Character, p: Prop) -> void:
	w.current = "bin"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "bin"])
	var item: Node3D = p.parts["Bin_Item"]
	var lid: Node3D = p.parts["Bin_Lid"]
	var drop := p.s("bin_drop")
	var lid_slot := p.s("bin_lid_grip_R")
	var lid_on := p.s("bin_lid_on")
	var ap := p.s("bin_approach")
	item.visible = true
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		item.global_position = c.tip("hand_R")
	ch.set_state("carry_cup")
	ch.reach("hand_R", ch.carry_marker)
	var stand := ch.reach_stand_multi("reach_mid", [[drop.global_position, "hand_R"], [lid_slot.global_position, "hand_R"], [lid_on.global_position + Vector3(0.0, 0.1, 0), "hand_R"]], fwd_of(ap), 0.9)
	stand -= fwd_of(ap) * 0.2          # keep the idle-hanging hand clear of the can when the arm drops back
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {}, true)
	ch.gaze(p.s("bin_gaze"))
	await ch.slide_to("hand_R", drop.global_position, 0.9)
	await phase(ch, "effect_mid")
	# let go: the litter falls into the bin
	ch.set_grip("hand_R", "open")
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	var a := item.global_position
	var b := p.global_position + Vector3(0, 0.12, 0)
	await ch.ease_loop(0.5, func(t): item.global_position = a.lerp(b, t * t))
	p.state.set_v("item_in", true)
	ch.log_event("item_dropped")
	await ch.wait(0.4)
	# the lid is resting ajar on the rim: take it by the edge and set it square on the can
	await ch.slide_to("hand_R", lid_slot, 0.9)
	ch.log_event("grip_lid")
	var gp_local: Vector3 = lid.global_transform.affine_inverse() * lid_slot.global_position
	var rest_g: Transform3D = lid.global_transform
	var closed_g := Transform3D(Basis.IDENTITY, lid_on.global_position)
	var prog := [0.0]
	var lid_at := func(t: float) -> Transform3D:
		var x: Transform3D = rest_g.interpolate_with(closed_g, t)
		x.origin += Vector3(0, 0.12 * sin(PI * t), 0)
		return x
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		lid.global_transform = lid_at.call(prog[0])
	await ch.slide_to("hand_R", func() -> Vector3: return (lid_at.call(prog[0]) as Transform3D) * gp_local, 0.1)
	await ch.ease_loop(2.2, func(t): prog[0] = t)
	p.state.set_v("lid_t", 1.0)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	ch.log_event("lid_on")
	await phase(ch, "effect_end")
	ch.gaze(null)
	# open the fingers, lift the hand clear of the can and draw it back before letting go
	ch.set_grip("hand_R", "open")
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.12, 0) - fwd_of(ap) * 0.22, 0.6)
	await finish(ch, p)

# ------------------------------------------------------------------ 14. fire pit: crouch low and light the stacked logs with a match
func fire_light(ch: Character, p: Prop) -> void:
	w.current = "fire"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "fire"])
	var centre := p.s("fire_centre").global_position
	var ap := p.s("fire_approach")
	var clip := "crouch_deep"
	var stand := ch.reach_stand(clip, "hand_R", [centre, centre + Vector3(0, 0.1, 0)], fwd_of(ap), 0.9)
	await approach(ch, stand, yaw_of(ap))
	var match_n := Node3D.new()
	var stick := MeshInstance3D.new()
	var bm := BoxMesh.new()
	bm.size = Vector3(0.012, 0.012, 0.07)
	stick.mesh = bm
	var sm := StandardMaterial3D.new()
	sm.albedo_color = Color(0.8, 0.65, 0.4)
	stick.material_override = sm
	var head := MeshInstance3D.new()
	var hm := SphereMesh.new()
	hm.radius = 0.012
	hm.height = 0.024
	head.mesh = hm
	var hmat := StandardMaterial3D.new()
	hmat.albedo_color = Color(0.7, 0.1, 0.05)
	head.material_override = hmat
	head.position = Vector3(0, 0, 0.04)
	match_n.add_child(stick)
	match_n.add_child(head)
	p.add_child(match_n)
	match_n.visible = false
	var above := centre + Vector3(0, 0.1, 0)
	await engage(ch, clip, {"hand_R": p.s("fire_centre")})
	ch.gaze(p.s("fire_gaze"))
	ch.log_event("match_struck")
	match_n.visible = true
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		match_n.global_position = c.tip("hand_R")
		match_n.look_at(match_n.global_position + Vector3(0, -0.7, -0.7))
	await ch.slide_to("hand_R", above, 0.7)
	await phase(ch, "effect_mid")
	await ch.slide_to("hand_R", centre, 0.5)
	ch.log_event("lit")
	await tween_state(ch, p, "fire", 0.0, 1.0, 2.5)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	match_n.queue_free()
	await phase(ch, "effect_end")
	ch.gaze(null)
	await finish(ch, p)

# ------------------------------------------------------------------ 18. watering can: lift it off the potting bench and pour over the planter
func water_plants(ch: Character, p: Prop) -> void:
	w.current = "water"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "grip"])
	var can: Node3D = p.parts["Can"]
	var grip := p.s("water_grip_R")
	var spout := p.s("water_spout")
	var target := p.s("water_target")
	var ap := p.s("water_approach")
	var f := fwd_of(ap)
	var spout_l: Vector3 = spout.global_position - can.global_position
	var grip_l: Vector3 = grip.global_position - can.global_position
	var rest_t := can.global_transform
	var tilt := [0.0]
	var max_tilt := deg_to_rad(42.0)
	var hand_for := func(th: float) -> Vector3:
		var Rb := Basis(f, -th)
		# the can travels over the bench edge raised, then drops into the pour as it tilts
		return target.global_position - Rb * (spout_l - grip_l) + Vector3(0, 0.40 * (1.0 - th / max_tilt), 0)
	var pour_hi: Vector3 = hand_for.call(max_tilt)
	var stand := ch.reach_stand("reach_table", "hand_R", [grip.global_position, pour_hi, hand_for.call(0.0)], f, 0.88)
	stand += Vector3(-0.14, 0, 0)          # stand a little left of the pour so the arm swings out, not across the chest
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("water_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.state.set_v("holder", ch.cname)
	p.follow_fn = func(c: Character) -> void:
		var Rb := Basis(f, -(tilt[0] as float))
		can.global_transform = Transform3D(Rb, c.tip("hand_R") - Rb * grip_l)
	var rest_tip: Vector3 = ch.tip("hand_R")
	await ch.slide_to("hand_R", rest_tip + Vector3(0, 0.12, 0), 0.6)
	await phase(ch, "effect_mid")
	await ch.slide_to("hand_R", func() -> Vector3: return hand_for.call(tilt[0]), 1.0)
	await ch.ease_loop(1.4, func(t): tilt[0] = max_tilt * t)
	ch.log_event("pouring")
	await ch.ease_loop(2.2, func(t):
		p.state.set_v("wet", t)
		p.state.set_v("plant", t))
	await phase(ch, "effect_end")
	await ch.ease_loop(1.0, func(t): tilt[0] = max_tilt * (1.0 - t))
	await ch.slide_to("hand_R", rest_tip + Vector3(0, 0.05, 0), 0.9)
	await ch.slide_to("hand_R", rest_tip, 0.4)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("holder", "")
	can.global_transform = rest_t
	ch.log_event("can_set_down")
	await finish(ch, p)

# ------------------------------------------------------------------ 19. wall tap: open the lever, let the water run, close it again
func tap_run(ch: Character, p: Prop) -> void:
	w.current = "tap"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var arm: Node3D = p.parts["Tap_Handle"]
	var hand := p.s("tap_hand_R")
	var ap := p.s("tap_approach")
	var pivot := arm.global_position
	var start := hand.global_position
	var end_pos: Vector3 = Basis(Vector3.RIGHT, deg_to_rad(60.0)) * (start - pivot) + pivot
	var stand := ch.reach_stand("reach_mid", "hand_R", [start, end_pos], fwd_of(ap), 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hand})
	ch.gaze(p.s("tap_gaze"))
	ch.log_event("grip")
	await ch.ease_loop(1.3, func(t):
		p.state.set_v("tap_angle", 60.0 * t)
		p.state.set_v("flow", clampf((t - 0.3) / 0.7, 0.0, 1.0)))
	ch.log_event("water_on")
	await phase(ch, "effect_mid")
	await ch.wait(2.0)
	await phase(ch, "effect_end")
	await ch.ease_loop(1.3, func(t):
		p.state.set_v("tap_angle", 60.0 * (1.0 - t))
		p.state.set_v("flow", clampf(1.0 - t / 0.7, 0.0, 1.0)))
	ch.log_event("water_off")
	await finish(ch, p)

# ------------------------------------------------------------------ 20. ball: lift it off the stand and lob it through the hoop
func ball_shoot(ch: Character, p: Prop) -> void:
	w.current = "ball"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "grip"])
	var ball: Node3D = p.parts["Ball"]
	var grip := p.s("ball_grip_R")
	var ap := p.s("ball_approach")
	var rim := p.s("ball_rim")
	var f := fwd_of(ap)
	var hang: Vector3 = grip.global_position - ball.global_position
	var stand := ch.reach_stand("reach_table", "hand_R", [grip.global_position], f, 0.9)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("ball_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.state.set_v("holder", ch.cname)
	p.follow_fn = func(c: Character) -> void:
		ball.global_position = c.tip("hand_R") - hang
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.15, 0), 0.6)
	await phase(ch, "effect_mid")
	# underhand lob: a short wind-up low in front, then the arm swings up and forward
	var chest := Vector3(stand.x, 0.95 * ch.scale_k, stand.z) + f * 0.34 + f.cross(Vector3.UP) * 0.2
	await ch.slide_to("hand_R", chest, 0.7)
	var release := Vector3(stand.x, 1.15 * ch.scale_k, stand.z) + f * 0.55 + f.cross(Vector3.UP) * 0.2
	await ch.slide_to("hand_R", release, 0.7)
	# release: ballistic lob into the rim
	var p0: Vector3 = ball.global_position
	var T := 1.1
	var g := Vector3(0, -9.8, 0)
	var v0: Vector3 = (rim.global_position + Vector3(0, -0.02, 0) - p0 - 0.5 * g * T * T) / T
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("holder", "")
	ch.log_event("ball_released")
	await phase(ch, "effect_end")
	var t := 0.0
	while t < T:
		t += Character.step
		ball.global_position = p0 + v0 * t + 0.5 * g * t * t
		await frame()
	p.state.set_v("scored", true)
	ch.log_event("scored")
	var drop0: Vector3 = ball.global_position
	var floor_y: float = p.global_position.y + 0.111
	var t2 := 0.0
	while t2 < 0.67:
		t2 += Character.step
		ball.global_position = Vector3(drop0.x, maxf(drop0.y - 0.5 * 9.8 * t2 * t2, floor_y), drop0.z)
		await frame()
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, -0.4, 0), 0.7)
	await finish(ch, p)

# ------------------------------------------------------------------ outdoor: flagpole (two-handed pull on the halyard raises the flag)
func flagpole(ch: Character, p: Prop) -> void:
	w.current = "flag"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var hr := p.s("flag_hand_R")
	var hl := p.s("flag_hand_L")
	var ap := p.s("flag_approach")
	var drop := Vector3(0, -0.32, 0)
	var pairs := [[hr.global_position, "hand_R"], [hl.global_position, "hand_L"], [hr.global_position + drop, "hand_R"], [hl.global_position + drop, "hand_L"]]
	var stand := ch.reach_stand_multi("reach_mid", pairs, fwd_of(ap), 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hr, "hand_L": hl})
	ch.gaze(p.s("flag_gaze"))
	ch.log_event("grip")
	await ch.ease_loop(3.2, func(t):
		p.state.set_v("handle", t)
		p.state.set_v("flag", t))
	ch.log_event("flag_raised")
	await phase(ch, "effect_mid")
	await ch.wait(1.2)
	await phase(ch, "effect_end")
	await finish(ch, p)

# ------------------------------------------------------------------ outdoor: orchard (reach up, pick the apple, carry it to the basket, drop it in)
func orchard(ch: Character, p: Prop) -> void:
	w.current = "orchard"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "apple"])
	var apple: Node3D = p.parts["Apple"]
	var grip := p.s("orch_apple_R")
	var drop := p.s("orch_basket_drop")
	var ap := p.s("orch_approach")
	var apb := p.s("orch_basket_approach")
	var stand_a := ch.reach_stand("reach_high", "hand_R", [grip.global_position], fwd_of(ap), 0.9)
	var stand_b := ch.reach_stand("reach_table", "hand_R", [drop.global_position], fwd_of(apb), 0.97)
	await approach(ch, stand_a, yaw_of(ap))
	await engage(ch, "reach_high", {"hand_R": grip})
	ch.gaze(p.s("orch_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		apple.global_position = c.tip("hand_R")
	p.state.set_v("picked", true)
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, -0.10, 0.07), 0.9)          # a twist and pull
	await phase(ch, "effect_mid")
	ch.set_state("carry_cup")
	await ch.slide_to("hand_R", ch.carry_marker, 0.9)
	await ch.unplant_feet()
	await ch.walk_to(Vector3(stand_a.x + 0.9, 0, stand_a.z + 0.8))
	await ch.walk_to(stand_b)
	await ch.turn_to(yaw_of(apb))
	await phase(ch, "effect_end")
	await engage(ch, "reach_table", {}, true)
	await ch.slide_to("hand_R", drop.global_position + Vector3(0, 0.04, 0), 0.9)
	ch.set_grip("hand_R", "open")
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	var from := apple.global_position
	var rest_pos := drop.global_position + Vector3(0, -0.15, 0)
	await ch.ease_loop(0.4, func(t): apple.global_position = from.lerp(rest_pos, t * t))
	p.state.set_v("in_basket", true)
	ch.log_event("apple_in_basket")
	await ch.wait(0.4)
	await finish(ch, p)

# ------------------------------------------------------------------ outdoor: bell (three pulls on the rope, the bell swings and decays)
func bell_ring(ch: Character, p: Prop) -> void:
	w.current = "bell"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "hand"])
	var hand := p.s("bell_hand_R")
	var ap := p.s("bell_approach")
	var drop := Vector3(0, -0.25, 0)
	var stand := ch.reach_stand("reach_mid", "hand_R", [hand.global_position, hand.global_position + drop], fwd_of(ap), 0.88)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": hand})
	ch.gaze(p.s("bell_gaze"))
	ch.log_event("grip")
	var pulls := func() -> void:
		for i in 3:
			# pull down, let the rope rise again
			await ch.ease_loop(0.45, func(t): p.state.set_v("pull", t))
			p.state.set_v("rings", i + 1)
			if i == 0:
				await phase(ch, "effect_mid")
			await ch.ease_loop(0.55, func(t): p.state.set_v("pull", 1.0 - t))
			await ch.wait(0.35)
	var swing := func() -> void:
		# the bell swings while it is rung and fades out afterwards (about 6 s in all)
		await ch.ease_loop(6.0, func(t): p.state.set_v("swing", 26.0 * minf(t * 6.0, 1.0) * (1.0 - t) * sin(t * 6.0 * TAU * 1.1)))
		p.state.set_v("swing", 0.0)
	await par([pulls, swing])
	ch.log_event("bell_rung")
	await phase(ch, "effect_end")
	await finish(ch, p)

# ------------------------------------------------------------------ nature: meadow (crouch, pluck a flower, stand, smell it, put it in the jar)
func meadow_flower(ch: Character, p: Prop) -> void:
	w.current = "meadow"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "flower"])
	var flower: Node3D = p.parts["Flower"]
	var grip := p.s("meadow_flower_R")
	var jar := p.s("meadow_jar_drop")
	var ap := p.s("meadow_approach")
	var apj := p.s("meadow_jar_approach")
	var hang: Vector3 = grip.global_position - flower.global_position
	var clip := "crouch_deep"
	var stand_a := ch.reach_stand(clip, "hand_R", [grip.global_position, grip.global_position + Vector3(0, 0.12, 0)], fwd_of(ap), 0.9)
	var stand_b := ch.reach_stand("reach_table", "hand_R", [jar.global_position + Vector3(0, 0.1, 0), jar.global_position], fwd_of(apj), 0.9)
	await approach(ch, stand_a, yaw_of(ap))
	var balance := Marker3D.new()          # the free hand reaches out to the side for balance, clear of the thigh
	p.add_child(balance)
	balance.global_position = Vector3(stand_a.x, 0.58 * ch.scale_k, stand_a.z) - fwd_of(ap).cross(Vector3.UP) * 0.25 * ch.scale_k + fwd_of(ap) * 0.3 * ch.scale_k
	await engage(ch, clip, {"hand_R": grip, "hand_L": balance})
	ch.gaze(p.s("meadow_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		flower.global_position = c.tip("hand_R") - hang
	p.state.set_v("picked", true)
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.13, 0.02), 0.8)          # a gentle pluck
	await phase(ch, "effect_mid")
	# stand up and bring it to the nose
	var sniff := [0.0]
	var nose := func() -> Vector3:
		var hd: Vector3 = (ch.att["Head"] as Node3D).global_position
		return hd + ch.global_basis.z * (0.27 + sniff[0]) * ch.scale_k + Vector3(0, -0.08, 0) - ch.global_basis.x * 0.08
	var side_pt := func() -> Vector3:
		return ch.global_position + ch.global_basis.x * 0.25 * ch.scale_k + ch.global_basis.z * 0.30 * ch.scale_k + Vector3(0, 0.58 * ch.scale_k, 0)          # braced just above the knee, travels with the body
	await ch.slide_to("hand_L", side_pt, 0.5)
	ch.set_state("idle")
	ch.gaze(flower)
	await par([func(): await ch.slide_to("hand_R", nose, 1.7), func(): await ch.unplant_feet()])
	ch.reach("hand_L", null)
	ch.log_event("smell")
	await ch.ease_loop(2.4, func(t): sniff[0] = 0.025 * sin(t * TAU * 1.5))
	await ch.slide_to("hand_R", ch.carry_marker, 0.9)
	ch.gaze(null)
	# carry it to the jar
	await ch.walk_to(Vector3(stand_a.x + 0.5, 0, stand_a.z + 0.5))
	await ch.walk_to(stand_b)
	await ch.turn_to(yaw_of(apj))
	await phase(ch, "effect_end")
	await engage(ch, "reach_table", {}, true)
	await ch.slide_to("hand_R", jar.global_position + Vector3(0, 0.10, 0), 0.9)
	await ch.slide_to("hand_R", jar.global_position, 0.7)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	flower.global_position = jar.global_position - hang
	p.state.set_v("in_jar", true)
	ch.log_event("flower_in_jar")
	await ch.wait(0.4)
	balance.queue_free()
	await finish(ch, p)

# ------------------------------------------------------------------ nature: pond (crouch for a pebble on the rock, underhand throw, ripples spread)
func pond_pebble(ch: Character, p: Prop) -> void:
	w.current = "pond"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "pebble"])
	var pebble: Node3D = p.parts["Pebble"]
	var grip := p.s("pond_pebble_R")
	var tgt := p.s("pond_target")
	var ap := p.s("pond_approach")
	var f := fwd_of(ap)
	var hang: Vector3 = grip.global_position - pebble.global_position
	var clip := "crouch_deep"
	var stand := ch.reach_stand(clip, "hand_R", [grip.global_position, grip.global_position + Vector3(0, 0.1, 0)], f, 0.9)
	await approach(ch, stand, yaw_of(ap))
	var balance := Marker3D.new()
	p.add_child(balance)
	balance.global_position = Vector3(stand.x, 0.58 * ch.scale_k, stand.z) - f.cross(Vector3.UP) * 0.25 * ch.scale_k + f * 0.3 * ch.scale_k
	await engage(ch, clip, {"hand_R": grip, "hand_L": balance})
	ch.gaze(p.s("pond_gaze"))
	ch.log_event("grip")
	p.holder = ch
	ch.holding = p
	p.state.set_v("holder", ch.cname)
	p.follow_fn = func(c: Character) -> void:
		pebble.global_position = c.tip("hand_R") - hang
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.1, 0.02), 0.7)
	await phase(ch, "effect_mid")
	var side_pt := func() -> Vector3:
		return ch.global_position + ch.global_basis.x * 0.25 * ch.scale_k + ch.global_basis.z * 0.30 * ch.scale_k + Vector3(0, 0.58 * ch.scale_k, 0)          # braced just above the knee, travels with the body
	await ch.slide_to("hand_L", side_pt, 0.5)
	ch.set_state("idle")
	await par([func(): await ch.slide_to("hand_R", ch.carry_marker, 1.1), func(): await ch.unplant_feet()])
	ch.reach("hand_L", null)
	await ch.wait(0.3)
	# underhand throw: low wind-up, the arm swings up and forward, the pebble leaves the hand and drops into the pond
	var right := f.cross(Vector3.UP)
	var k := ch.scale_k
	await ch.slide_to("hand_R", Vector3(stand.x, 0.95 * k, stand.z) + f * 0.34 + right * 0.2, 0.7)
	await ch.slide_to("hand_R", Vector3(stand.x, 1.12 * k, stand.z) + f * 0.55 + right * 0.2, 0.6)
	var p0 := pebble.global_position
	var T := 0.95
	var g := Vector3(0, -9.8, 0)
	var v0: Vector3 = (tgt.global_position - p0 - 0.5 * g * T * T) / T
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	p.state.set_v("holder", "")
	ch.log_event("pebble_released")
	await phase(ch, "effect_end")
	var t := 0.0
	while t < T:
		t += Character.step
		pebble.global_position = p0 + v0 * t + 0.5 * g * t * t
		await frame()
	p.state.set_v("thrown", true)
	ch.log_event("splash")
	await par([func(): await tween_state(ch, p, "ripple", 0.0, 1.0, 2.6), func(): await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, -0.4, 0), 0.9)])
	await ch.wait(0.4)
	balance.queue_free()
	await finish(ch, p)

# ------------------------------------------------------------------ nature: feed the birds (a handful of seed from the bowl, scatter it, three birds hop in and peck)
func feed_birds(ch: Character, p: Prop) -> void:
	w.current = "birds"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "bowl"])
	var bowl := p.s("bird_bowl_R")
	var scat := p.s("bird_scatter")
	var ap := p.s("bird_approach")
	var f := fwd_of(ap)
	var stand := ch.reach_stand("reach_mid", "hand_R", [bowl.global_position], f, 0.9)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": bowl})
	ch.gaze(p.s("bird_gaze"))
	ch.log_event("grip")
	await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, 0.06, 0.04), 0.6)          # a handful of seed
	await phase(ch, "effect_mid")
	var right := f.cross(Vector3.UP)
	await ch.slide_to("hand_R", Vector3(stand.x, 1.1 * ch.scale_k, stand.z) + f * 0.3 + right * 0.15, 0.7)
	# a sweep out to the right; the hand opens at the end and the seed lands
	var scat_pos := Vector3(stand.x, 0.9 * ch.scale_k, stand.z) + f * 0.05 + right * 0.55
	await ch.slide_to("hand_R", scat_pos, 0.8)
	ch.set_grip("hand_R", "open")
	ch.log_event("seed_scattered")
	await par([func(): await tween_state(ch, p, "scattered", 0.0, 1.0, 0.5), func(): await tween_state(ch, p, "hop", 0.0, 1.0, 3.8),
		func(): await ch.slide_to("hand_R", ch.tip("hand_R") + Vector3(0, -0.2, 0.02) - right * 0.1, 1.2)])
	await phase(ch, "effect_end")
	await ch.wait(2.6)          # watch them peck
	ch.log_event("birds_fed")
	await finish(ch, p)

# ------------------------------------------------------------------ work: lumberjack (pull the axe from the block, three overhead strikes, the log splits)
## A two-handed tool is one shared pose: g = the point midway between the hands, d = the shaft direction towards the head, e = the way the bit leads.
## Both hand targets follow that pose every frame (mover_follow), and the tool is drawn from it, so the hands never come off the handle.
func chop_wood(ch: Character, p: Prop) -> void:
	w.current = "wood"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "axe"])
	var axe: Node3D = p.parts["Axe"]
	var sr := p.s("wood_axe_R")
	var sl := p.s("wood_axe_L")
	var head := p.s("wood_axe_head")
	var target := p.s("wood_target")
	var ap := p.s("wood_approach")
	var f := fwd_of(ap)
	var k := ch.scale_k
	var inv := axe.global_transform.affine_inverse()
	var r_off: float = (inv * sr.global_position).y
	var l_off: float = (inv * sl.global_position).y
	var lh: float = (inv * head.global_position).y
	var g0 := axe.global_position
	var d0 := axe.global_basis.y.normalized()
	var e0 := axe.global_basis.z.normalized()
	var up := Vector3.UP
	var phi_w := deg_to_rad(-20.0)
	var phi_s := deg_to_rad(125.0)
	var d_w := (up * cos(phi_w) + f * sin(phi_w)).normalized()
	var e_w := (-up * sin(phi_w) + f * cos(phi_w)).normalized()
	var d_s := (up * cos(phi_s) + f * sin(phi_s)).normalized()
	var e_s := (-up * sin(phi_s) + f * cos(phi_s)).normalized()
	var t_hit := target.global_position + Vector3(0, -0.02, 0)
	var g_s := t_hit - d_s * lh
	var g_w := g_s + Vector3(0, 0.38 * k, 0) + f * 0.05
	var stand_a := ch.reach_stand_multi("reach_mid", [[sr.global_position, "hand_R"], [sl.global_position, "hand_L"]], f, 0.95)
	var pairs := [[g_s + d_s * r_off, "hand_R"], [g_s + d_s * l_off, "hand_L"], [g_w + d_w * r_off, "hand_R"], [g_w + d_w * l_off, "hand_L"]]
	# at the moment of impact the arms are almost fully stretched: a person with shorter arms needs 97% of the reach, not 93%
	var stand_b := ch.reach_stand_multi("reach_mid", pairs, f, 0.975)
	# centre each stance laterally on the hands (the planner only minimises distance and would cross an arm over the chest)
	var lat := f.cross(Vector3.UP).normalized()
	stand_a += lat * (((sr.global_position + sl.global_position) * 0.5 - stand_a).dot(lat))
	stand_b += lat * ((g_s - stand_b).dot(lat))
	stand_b -= f * 0.06          # a little farther back: the hand at the end of the handle needs room in front of the chest
	await approach(ch, stand_a, yaw_of(ap))
	await engage(ch, "reach_mid", {"hand_R": sr, "hand_L": sl})
	ch.gaze(p.s("wood_gaze"))
	ch.log_event("grip")
	var ts := {"g": g0, "d": d0, "e": e0}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		if ts.has("driver"):
			(ts["driver"] as Callable).call()
		var hp := held_pose(c, ts, r_off, l_off)
		var y: Vector3 = hp[1]
		var e: Vector3 = ts["e"]
		var z: Vector3 = (e - y * e.dot(y)).normalized()
		axe.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * r_off, 0.06)
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off, 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ch.aim_hand("hand_L", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, e_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		var e_a: Vector3 = ts["e"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized()
			ts["e"] = e_a.lerp(e_to, t).normalized())
	await go.call(g0 - d0 * 0.16, d0, e0, 0.8)          # work it out of the stump
	# carry it to the block in the right hand at the side, head down; the left hand rejoins on the handle at the block
	var carry_d := (-up * 0.95 + f * 0.3).normalized()
	var carry_e := (up * 0.3 + f * 0.95).normalized()
	var carry_hand := func() -> Vector3:
		return ch.global_position - ch.global_basis.x * 0.26 * k + Vector3(0, 0.85 * k, 0) + ch.global_basis.z * 0.08 * k
	ts["two"] = false
	await ch.slide_to("hand_L", ch.tip("hand_L") + ch.global_basis.x * 0.28 * k + ch.global_basis.z * 0.12 * k, 0.5)          # out and away from the chest first
	await ch.slide_to("hand_L", func() -> Vector3: return ch.global_position + ch.global_basis.x * 0.26 * k + Vector3(0, 0.8 * k, 0) + ch.global_basis.z * 0.1 * k, 0.6)
	await go.call(carry_hand.call() - carry_d * r_off, carry_d, carry_e, 1.0)
	ts["driver"] = func() -> void:
		ts["d"] = carry_d
		ts["e"] = carry_e
		ts["g"] = carry_hand.call() - carry_d * r_off
	await ch.unplant_feet()
	await ch.step_back(0.5)          # back away from the stump first, then turn towards the block and walk
	var to_b := flat(stand_b) - flat(ch.global_position)
	await ch.turn_to(atan2(to_b.x, to_b.z))
	await ch.walk_to(stand_b - f * 0.9, 0.6)          # to a point straight behind the chopping stance, then walk up to the block facing it
	await ch.walk_to(stand_b, 0.45)
	await ch.turn_to(yaw_of(ap))
	ts.erase("driver")
	await engage(ch, "reach_mid", {}, true)
	var g_r := Vector3(stand_b.x, 1.1 * k, stand_b.z) + f * 0.4 * k
	var d_r := (up * 0.5 + f * 0.85).normalized()
	await go.call(g_r, d_r, (-up * 0.85 + f * 0.5).normalized(), 0.9)          # raise it in front of the chest
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off + ch.global_basis.x * 0.22 * k, 0.5)          # in from the side, not across the chest
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off, 0.5)          # second hand back on the handle
	ch.aim_hand("hand_L", func() -> Vector3: return ts["d"])
	ts["two"] = true
	await go.call(g_w, d_w, e_w, 1.0)          # up and back over the shoulder
	await phase(ch, "effect_mid")
	for i in 3:
		await go.call(g_s, d_s, e_s, 0.5)          # the strike
		p.state.set_v("strikes", i + 1)
		ch.log_event("strike_%d" % (i + 1))
		if i < 2:
			await par([func(): await tween_state(ch, p, "shake", 1.0, 0.0, 0.4), func(): await ch.wait(0.3)])
			await go.call(g_w, d_w, e_w, 0.9)
		else:
			await par([func(): await tween_state(ch, p, "split", 0.0, 1.0, 0.9), func(): await tween_state(ch, p, "shake", 1.0, 0.0, 0.4)])
	await phase(ch, "effect_end")
	ch.log_event("log_split")
	# work the axe out of the block, carry it back to the rest stump in the right hand and drive it in there
	ts["two"] = false
	await ch.slide_to("hand_L", ch.tip("hand_L") + ch.global_basis.x * 0.30 * k, 0.5)          # the left hand lets go and moves out to the side
	await ch.slide_to("hand_L", func() -> Vector3: return ch.global_position + ch.global_basis.x * 0.26 * k + Vector3(0, 0.8 * k, 0) + ch.global_basis.z * 0.1 * k, 0.6)
	ch.aim_hand("hand_L", Callable())
	await go.call(carry_hand.call() - carry_d * r_off, carry_d, carry_e, 1.0)
	ts["driver"] = func() -> void:
		ts["d"] = carry_d
		ts["e"] = carry_e
		ts["g"] = carry_hand.call() - carry_d * r_off
	await ch.unplant_feet()
	await ch.step_back(0.5)
	await approach(ch, stand_a, yaw_of(ap))
	ts.erase("driver")
	await engage(ch, "reach_mid", {}, true)
	await go.call(g0 - d0 * 0.16, d0, e0, 1.3)          # bring it to the stump
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off + ch.global_basis.x * 0.22 * k, 0.5)
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off, 0.5)
	ch.aim_hand("hand_L", func() -> Vector3: return ts["d"])
	ts["two"] = true
	await go.call(g0, d0, e0, 1.0)          # drive it into the stump
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	axe.global_transform = Transform3D(Basis(d0.cross(e0), d0, e0), g0)
	var side := f.cross(Vector3.UP)
	await par([func(): await ch.slide_to("hand_R", Vector3(stand_a.x, 0.85 * k, stand_a.z) + f * 0.1 * k + side * 0.28 * k, 1.3),
		func(): await ch.slide_to("hand_L", Vector3(stand_a.x, 0.85 * k, stand_a.z) + f * 0.1 * k - side * 0.28 * k, 1.3)])
	await finish(ch, p)

# ------------------------------------------------------------------ work: fence painter (dip the brush, paint five pickets top to bottom)
func paint_fence(ch: Character, p: Prop) -> void:
	w.current = "fence"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "brush"])
	var brush: Node3D = p.parts["Brush"]
	var grip := p.s("fence_brush_R")
	var dip := p.s("fence_dip")
	var ap := p.s("fence_approach")
	var f := fwd_of(ap)
	var up := Vector3.UP
	var d_p := (f * 0.6 - up * 0.55).normalized()          # hand -> bristles while painting
	var tip_l := 0.145
	var hand_for := func(tp: Vector3) -> Vector3:
		return tp - d_p * tip_l
	var pairs := [[grip.global_position, "hand_R"], [hand_for.call(dip.global_position), "hand_R"]]
	for i in [2, 3, 4]:
		pairs.append([hand_for.call(p.s("fence_p%d_top" % i).global_position), "hand_R"])
		pairs.append([hand_for.call(p.s("fence_p%d_bot" % i).global_position), "hand_R"])
	var stand := ch.reach_stand_multi("reach_table", pairs, f, 1.0)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("fence_gaze"))
	ch.log_event("grip")
	var g0 := brush.global_position
	var d0 := brush.global_basis.y.normalized()
	var ts := {"g": g0, "d": d0}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		var hp := held_pose(c, ts, 0.0, 0.0)
		var y: Vector3 = hp[1]
		var z: Vector3 = (up - y * up.dot(y)).normalized()
		brush.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return ts["g"], 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized())
	await go.call(g0 + up * 0.10, d0, 0.5)
	await phase(ch, "effect_mid")
	for j in [2, 3, 4]:
		if j != 3:
			var dp: Vector3 = hand_for.call(dip.global_position)
			await go.call(dp + up * 0.08, d_p, 0.9)
			await go.call(dp, d_p, 0.5)
			await ch.wait(0.3)
			ch.log_event("dipped")
			await go.call(dp + up * 0.08, d_p, 0.5)
		var top: Vector3 = hand_for.call(p.s("fence_p%d_top" % j).global_position)
		var bot: Vector3 = hand_for.call(p.s("fence_p%d_bot" % j).global_position)
		await go.call(top + up * 0.06 - f * 0.08, d_p, 0.8)
		await go.call(top, d_p, 0.3)
		await par([func(): await go.call(bot, d_p, 1.0), func(): await tween_state(ch, p, "paint%d" % j, 0.0, 1.0, 1.0)])
		await go.call(bot - f * 0.08, d_p, 0.25)
	ch.log_event("fence_painted")
	await phase(ch, "effect_end")
	await go.call(g0 + up * 0.10, d0, 1.1)
	await go.call(g0, d0, 0.6)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	brush.global_transform = Transform3D(Basis(d0.cross((up - d0 * up.dot(d0)).normalized()), d0, (up - d0 * up.dot(d0)).normalized()), g0)
	await finish(ch, p)

# ------------------------------------------------------------------ work: street sweeper (fetch the broom, four long strokes push the leaves into a pile)
func sweep_street(ch: Character, p: Prop) -> void:
	w.current = "sweep"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "broom"])
	var broom: Node3D = p.parts["Broom"]
	var sr := p.s("sweep_broom_R")
	var sl := p.s("sweep_broom_L")
	var head := p.s("sweep_head")
	var start := p.s("sweep_start")
	var ap := p.s("sweep_approach")
	var f := fwd_of(ap)
	var k := ch.scale_k
	var up := Vector3.UP
	var inv := broom.global_transform.affine_inverse()
	var r_off: float = (inv * sr.global_position).y
	var l_off: float = (inv * sl.global_position).y
	var lh: float = (inv * head.global_position).y
	var g0 := broom.global_position
	var d0 := broom.global_basis.y.normalized()
	var e0 := broom.global_basis.z.normalized()
	var d_s := (-up * 0.82 + f * 0.57).normalized()          # shaft, hands -> head, while sweeping
	var e_s := f
	var lat := f.cross(Vector3.UP).normalized()
	var side_off := lat * 0.0          # sweep beside the body, so the shaft does not run through the chest
	var p_back := start.global_position + f * 0.12 + side_off
	var p_fwd := start.global_position + f * 0.40 + side_off
	var g_of := func(pp: Vector3) -> Vector3:
		return pp - d_s * lh
	var pairs := []
	for pp in [p_back, p_fwd]:
		pairs.append([g_of.call(pp) + d_s * (r_off + 0.04), "hand_R"])
		pairs.append([g_of.call(pp) + d_s * (l_off + 0.04), "hand_L"])
	var stand_a := ch.reach_stand_multi("reach_table", [[sr.global_position, "hand_R"], [sl.global_position, "hand_L"]], f, 0.85)
	var stand_b := ch.reach_stand_multi("reach_table", pairs, f, 1.0)
	stand_a += lat * (((sr.global_position + sl.global_position) * 0.5 - stand_a).dot(lat))
	stand_b += lat * ((start.global_position - stand_b).dot(lat))
	await approach(ch, stand_a, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": sr, "hand_L": sl})
	ch.gaze(p.s("sweep_gaze"))
	ch.log_event("grip")
	var ts := {"g": g0, "d": d0, "e": e0, "ro": r_off, "lo": l_off}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		if ts.has("driver"):
			(ts["driver"] as Callable).call()
		var hp := held_pose(c, ts, (ts["ro"] as float), (ts["lo"] as float))
		var y: Vector3 = hp[1]
		var e: Vector3 = ts["e"]
		var z: Vector3 = (e - y * e.dot(y)).normalized()
		broom.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * (ts["ro"] as float), 0.06)
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * (ts["lo"] as float), 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ch.aim_hand("hand_L", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, e_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		var e_a: Vector3 = ts["e"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized()
			ts["e"] = e_a.lerp(e_to, t).normalized())
	await go.call(g0 + (-d0) * 0.10, d0, e0, 0.7)
	# carry it in both hands in front of the body, nearly upright with the head just off the ground, and walk to the sweeping spot
	var carry_pose := func() -> Array:
		var cf := Vector3(ch.global_basis.z.x, 0, ch.global_basis.z.z).normalized()
		return [ch.global_position + cf * 0.52 * k + Vector3(0, 1.0 * k, 0), (-up * 0.97 + cf * 0.22).normalized(), cf]
	var cp: Array = carry_pose.call()
	await go.call(cp[0], cp[1], cp[2], 1.0)
	ts["driver"] = func() -> void:
		var q: Array = carry_pose.call()
		ts["g"] = q[0]
		ts["d"] = q[1]
		ts["e"] = q[2]
	await ch.unplant_feet()
	await ch.step_back(0.4)
	var to_b := flat(stand_b) - flat(ch.global_position)
	await ch.turn_to(atan2(to_b.x, to_b.z))
	await ch.walk_to(stand_b - f * 0.7, 0.6)
	await ch.walk_to(stand_b, 0.45)
	await ch.turn_to(yaw_of(ap))
	ts.erase("driver")
	await par([func(): await engage(ch, "reach_table", {}, true), func(): await go.call(g_of.call(p_back) + up * 0.02, d_s, e_s, 1.4)])
	await ch.ease_loop(0.7, func(t):
		ts["ro"] = lerpf(r_off, r_off + 0.04, t)
		ts["lo"] = lerpf(l_off, l_off + 0.04, t))          # hands slide down the handle: farther out in front of the chest
	await phase(ch, "effect_mid")
	for i in 4:
		await go.call(g_of.call(p_back), d_s, e_s, 0.4)
		await par([func(): await go.call(g_of.call(p_fwd), d_s, e_s, 0.8), func(): await tween_state(ch, p, "swept", i * 0.25, (i + 1) * 0.25, 0.8)])
		await go.call(g_of.call(p_fwd) + up * 0.05, d_s, e_s, 0.2)
		if i < 3:
			await go.call(g_of.call(p_back) + up * 0.05, d_s, e_s, 0.6)
	ch.log_event("swept")
	await phase(ch, "effect_end")
	await go.call(g_of.call(p_fwd) + up * 0.12, d_s, e_s, 0.6)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	var side := f.cross(Vector3.UP)
	await par([func(): await ch.slide_to("hand_R", Vector3(stand_b.x, 0.8 * k, stand_b.z) + f * 0.2 * k + side * 0.3 * k, 0.9),
		func(): await ch.slide_to("hand_L", Vector3(stand_b.x, 0.8 * k, stand_b.z) + f * 0.2 * k - side * 0.3 * k, 0.9)])
	await finish(ch, p)

# ------------------------------------------------------------------ work: fisherman (take the rod, cast, a bite, reel in, lift the fish into the bucket)
func fish_pond(ch: Character, p: Prop) -> void:
	w.current = "fishing"
	await phase(ch, "idle")
	await claim(p, ch, ["approach", "rod"])
	var rod: Node3D = p.parts["Rod"]
	var sr := p.s("fish_rod_R")
	var sl := p.s("fish_rod_L")
	var tipn := p.s("fish_tip")
	var ap := p.s("fish_approach")
	var f := fwd_of(ap)
	var k := ch.scale_k
	var up := Vector3.UP
	var inv := rod.global_transform.affine_inverse()
	var r_off: float = (inv * sr.global_position).y
	var l_off: float = (inv * sl.global_position).y
	var g0 := rod.global_position
	var d0 := rod.global_basis.y.normalized()
	var e0 := rod.global_basis.z.normalized()
	var stand := ch.reach_stand_multi("reach_table", [[sr.global_position, "hand_R"], [sl.global_position, "hand_L"]], f, 0.92)
	var lat := f.cross(Vector3.UP).normalized()
	stand += lat * (((sr.global_position + sl.global_position) * 0.5 - stand).dot(lat))
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": sr, "hand_L": sl})
	ch.gaze(p.s("fish_gaze"))
	ch.log_event("grip")
	var ts := {"g": g0, "d": d0, "e": e0}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		var hp := held_pose(c, ts, r_off, l_off)
		var y: Vector3 = hp[1]
		var e: Vector3 = ts["e"]
		var z: Vector3 = (e - y * e.dot(y)).normalized()
		rod.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * r_off, 0.06)
	await ch.slide_to("hand_L", func() -> Vector3: return (ts["g"] as Vector3) + (ts["d"] as Vector3).normalized() * l_off, 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ch.aim_hand("hand_L", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized())
	var base := Vector3(stand.x, 1.1 * k, stand.z) + f * 0.46 * k
	var d_ready := (f * 0.75 + up * 0.55).normalized()
	var d_back := (-f * 0.6 + up * 0.8).normalized()
	var d_fwd := (f * 0.93 + up * 0.35).normalized()
	ch.set_state("reach_mid")
	await go.call(base, d_ready, 1.0)          # raise it, pointing out over the water
	await phase(ch, "effect_mid")
	# cast: back over the shoulder, a smooth flick forward, the float flies out
	await go.call(base + Vector3(0, 0.04, 0), d_back, 0.9)
	await par([func(): await go.call(base + f * 0.12, d_fwd, 0.45), func(): await tween_state(ch, p, "cast", 0.0, 1.0, 1.1)])
	await go.call(base, d_ready, 0.6)
	ch.log_event("cast")
	await ch.wait(1.4)
	# a bite: the float dips twice, the rod lifts sharply
	await par([func(): await tween_state(ch, p, "bite", 0.0, 1.0, 1.0), func(): await ch.wait(0.7)])
	await go.call(base + Vector3(0, 0.1, 0), (up * 0.9 + f * 0.4).normalized(), 0.3)
	ch.log_event("hooked")
	# reel in: the second hand cranks beside the reel while the rod stays up
	var crank := [0.0]
	var reel_node := p.s("fish_reel")
	await par([func(): await tween_state(ch, p, "reel", 0.0, 1.0, 3.0),
		func(): await ch.ease_loop(3.0, func(t): crank[0] = t),
		func(): await go.call(base, (up * 0.8 + f * 0.6).normalized(), 3.0)])
	await go.call(base + Vector3(0, 0.12, 0), (up * 0.97 + f * 0.2).normalized(), 0.6)
	await par([func(): await tween_state(ch, p, "lift", 0.0, 1.0, 1.0), func(): await go.call(base + Vector3(0, 0.12, 0), (up * 0.97).normalized(), 1.0)])
	await phase(ch, "effect_end")
	# swing the fish over the bucket and lower it in
	var bucket := p.s("fish_bucket")
	var lat2 := f.cross(Vector3.UP).normalized()
	await go.call(base + Vector3(0, 0.12, 0), (up * 0.92 + lat2 * 0.38).normalized(), 1.0)          # tilt the rod over the bucket
	await tween_state(ch, p, "drop", 0.0, 1.0, 0.8)
	p.state.set_v("caught", true)
	ch.log_event("fish_caught")
	await go.call(g0 + (-d0) * 0.0 + Vector3(0, 0.15, 0), d0, 1.4)
	await go.call(g0, d0, 0.6)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	await finish(ch, p)

# ------------------------------------------------------------------ site: carpenter hammering nails (the real hammer; each nail goes in over two blows)
func hammer_nails(ch: Character, p: Prop) -> void:
	w.current = "hammer"
	await phase(ch, "idle")
	await claim(p, ch, ["approach_h", "hammer"])
	var hammer: Node3D = p.parts["Hammer"]
	var grip := p.s("carp_hammer_R")
	var head := p.s("carp_hammer_head")
	var ap := p.s("carp_approach_h")
	var f := fwd_of(ap)
	var up := Vector3.UP
	var lh: float = (hammer.global_transform.affine_inverse() * head.global_position).y
	var g0 := hammer.global_position
	var d0 := hammer.global_basis.y.normalized()
	var e0 := hammer.global_basis.z.normalized()
	var d_s := (f * 0.8 - up * 0.6).normalized()
	var e_s := (-up - d_s * (-up).dot(d_s)).normalized()
	var d_w := (f * 0.35 + up * 0.93).normalized()
	var e_w := (-up - d_w * (-up).dot(d_w)).normalized()
	var pairs := [[g0, "hand_R"]]
	for i in 3:
		var tp: Vector3 = p.s("carp_nail_%d" % i).global_position
		pairs.append([tp - d_s * lh, "hand_R"])
		pairs.append([tp - d_s * lh + up * 0.2 - f * 0.05, "hand_R"])
	var stand := ch.reach_stand_multi("reach_table", pairs, f, 0.95)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip})
	ch.gaze(p.s("carp_gaze_h"))
	ch.log_event("grip")
	var ts := {"g": g0, "d": d0, "e": e0}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		var hp := held_pose(c, ts, 0.0, 0.0)
		var y: Vector3 = hp[1]
		var e: Vector3 = ts["e"]
		var z: Vector3 = (e - y * e.dot(y)).normalized()
		hammer.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return ts["g"], 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, e_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		var e_a: Vector3 = ts["e"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized()
			ts["e"] = e_a.lerp(e_to, t).normalized())
	await go.call(g0 + up * 0.12, d0, e0, 0.6)
	await phase(ch, "effect_mid")
	for i in 3:
		var tp: Vector3 = p.s("carp_nail_%d" % i).global_position
		var g_s := tp - d_s * lh
		var g_w := g_s + up * 0.2 - f * 0.05
		await go.call(g_w, d_w, e_w, 0.7)
		for b in 2:
			await go.call(g_s, d_s, e_s, 0.22)
			await tween_state(ch, p, "nail%d" % i, 0.5 * b, 0.5 * (b + 1), 0.12)
			ch.log_event("blow")
			if b == 0:
				await go.call(g_w, d_w, e_w, 0.4)
		await go.call(g_s + up * 0.12, d_s, e_s, 0.3)
	ch.log_event("nails_driven")
	await phase(ch, "effect_end")
	await go.call(g0 + up * 0.20, d0, e0, 0.9)
	await go.call(g0 + up * 0.03, d0, e0, 0.6)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	hammer.global_transform = Transform3D(Basis(d0.cross(e0), d0, e0), g0)
	await finish(ch, p)

# ------------------------------------------------------------------ site: carpenter sawing a board (the real handsaw; the offcut drops)
func saw_plank(ch: Character, p: Prop) -> void:
	w.current = "saw"
	await phase(ch, "idle")
	await claim(p, ch, ["approach_s", "saw"])
	var saw: Node3D = p.parts["Saw"]
	var grip := p.s("carp_saw_R")
	var cut := p.s("carp_cut")
	var hold := p.s("carp_hold")
	var ap := p.s("carp_approach_s")
	var f := fwd_of(ap)
	var up := Vector3.UP
	var g0 := saw.global_position
	var d0 := saw.global_basis.y.normalized()
	var e0 := saw.global_basis.z.normalized()
	var d_c := (f * 0.7 - up * 0.7).normalized()          # hand -> blade tip while cutting
	var e_c := (-up - f * 0.0 - d_c * (-up).dot(d_c)).normalized()          # the teeth side
	var blade := 0.20          # hand to the cut along the blade
	var g_c := cut.global_position - d_c * blade
	var pairs := [[g0, "hand_R"], [g_c - d_c * 0.08, "hand_R"], [g_c + d_c * 0.08, "hand_R"], [hold.global_position, "hand_L"]]
	var stand := ch.reach_stand_multi("reach_table", pairs, f, 1.0)
	await approach(ch, stand, yaw_of(ap))
	await engage(ch, "reach_table", {"hand_R": grip, "hand_L": hold})
	ch.gaze(p.s("carp_gaze_s"))
	ch.log_event("grip")
	var ts := {"g": g0, "d": d0, "e": e0}
	p.holder = ch
	ch.holding = p
	p.follow_fn = func(c: Character) -> void:
		var hp := held_pose(c, ts, 0.0, 0.0)
		var y: Vector3 = hp[1]
		var e: Vector3 = ts["e"]
		var z: Vector3 = (e - y * e.dot(y)).normalized()
		saw.global_transform = Transform3D(Basis(y.cross(z), y, z), hp[0])
	await ch.slide_to("hand_R", func() -> Vector3: return ts["g"], 0.06)
	ch.aim_hand("hand_R", func() -> Vector3: return ts["d"])
	ts["held"] = true
	var go := func(g_to: Vector3, d_to: Vector3, e_to: Vector3, dur: float) -> void:
		var g_a: Vector3 = ts["g"]
		var d_a: Vector3 = ts["d"]
		var e_a: Vector3 = ts["e"]
		await ch.ease_loop(dur, func(t):
			ts["g"] = g_a.lerp(g_to, t)
			ts["d"] = d_a.lerp(d_to, t).normalized()
			ts["e"] = e_a.lerp(e_to, t).normalized())
	await go.call(g0 + up * 0.12, d0, e0, 0.6)
	await phase(ch, "effect_mid")
	await go.call(g_c - d_c * 0.08 + up * 0.05, d_c, e_c, 1.0)
	await go.call(g_c - d_c * 0.08, d_c, e_c, 0.3)
	var strokes := 6
	for i in strokes:
		await par([func(): await go.call(g_c + d_c * 0.08, d_c, e_c, 0.5), func(): await tween_state(ch, p, "cut", float(i) / strokes, (i + 0.5) / strokes, 0.5)])
		await par([func(): await go.call(g_c - d_c * 0.08, d_c, e_c, 0.45), func(): await tween_state(ch, p, "cut", (i + 0.5) / strokes, float(i + 1) / strokes, 0.45)])
	ch.log_event("board_cut")
	await phase(ch, "effect_end")
	await go.call(g_c + d_c * 0.14 + up * 0.14, d_c, e_c, 0.6)          # draw it out forward and up, away from the body
	await go.call(g0 + up * 0.12, d0, e0, 1.0)
	await go.call(g0, d0, e0, 0.5)
	p.follow_fn = Callable()
	p.holder = null
	ch.holding = null
	saw.global_transform = Transform3D(Basis(d0.cross(e0), d0, e0), g0)
	await finish(ch, p)

## The tool pose a held tool is drawn at: it follows where the hands actually are (two hands fix the shaft direction), so a lagging or
## out-of-reach arm can never leave the tool floating away from the grip.
func held_pose(ch: Character, ts: Dictionary, r_off: float, l_off: float) -> Array:
	var y: Vector3 = (ts["d"] as Vector3).normalized()
	var g: Vector3 = ts["g"]
	if not ts.get("held", false) or ch.ik_slot["hand_R"] == null:
		return [g, y]
	var pr := ch.tip("hand_R")
	if ts.get("two", true) and ch.ik_slot["hand_L"] != null and ch.mover_follow.has("hand_L") and absf(l_off - r_off) > 0.1:
		var v := (ch.tip("hand_L") - pr) / (l_off - r_off)
		if v.length() > 0.5:
			y = v.normalized()
	return [pr - y * r_off, y]

# ------------------------------------------------------------------ construction site: the whole crew at work at once
const CREW := [
	# name, model, scale, hard hat, vest, start x (z is the lane)
	["Max", "Alex", 0.98, Color(0.95, 0.95, 0.92), Color(1.0, 0.45, 0.05), 212.8],
	["Lee", "Alex", 1.047, Color(0.95, 0.8, 0.05), Color(0.95, 0.85, 0.1), 196.0],
	["Ian", "Alex", 1.047, Color(0.95, 0.5, 0.05), Color(1.0, 0.45, 0.05), 200.5],
	["Joe", "Alex", 1.0, Color(0.9, 0.15, 0.1), Color(0.95, 0.85, 0.1), 219.5],
	["Rae", "Sam", 1.0, Color(0.95, 0.95, 0.92), Color(1.0, 0.45, 0.05), 216.0],
	["Ben", "Alex", 1.04, Color(0.1, 0.35, 0.8), Color(0.95, 0.85, 0.1), 224.0]]

## Put the crew on site (spawned once): Alex and Sam in site gear at the carpentry bench, the rest beside their own props.
func site_crew_setup() -> Dictionary:
	var c := {}
	for r in CREW:
		c[r[0]] = await w.spawn_worker(r[0], r[1], r[2], Vector3(r[5], 0, w.LANE_Z + (1.0 if r[1] == "Sam" else 0.0)), r[3], r[4])
		(c[r[0]] as Character).set_yaw(PI)
	if not w.alex.dressed:
		w.alex.dress(Color(0.95, 0.8, 0.05), Color(1.0, 0.45, 0.05))
		w.sam.dress(Color(0.95, 0.95, 0.92), Color(0.95, 0.85, 0.1))
	w.alex.global_position = Vector3(207.3, 0, w.LANE_Z)
	w.sam.global_position = Vector3(209.4, 0, w.LANE_Z + 1.0)
	for ch in [w.alex, w.sam]:
		ch.set_yaw(PI)
		ch.set_state("idle")
	return c

## The foreman walks the site, stops to look at the work, then clears his rubbish into the bin.
func patrol(ch: Character, spots: Array) -> void:
	for sp in spots:
		await ch.walk_to(sp)
		ch.set_state("idle")
		await ch.wait(1.4)
	ch.gaze(null)

func site_crew() -> void:
	var c := await site_crew_setup()          # idempotent: spawns once, then just stands everybody back on their marks
	var pr: Dictionary = w.props
	await par([
		func(): await hammer_nails(w.alex, pr["carpentry"]),
		func(): await saw_plank(c["Max"], pr["carpentry"]),
		func(): await crate(c["Lee"], pr["site_crate"]),
		func(): await bucket(c["Ian"], pr["site_bucket"]),
		func(): await lever(c["Joe"], pr["site_lever"]),
		func(): await handover(w.sam, c["Rae"], pr["site_cup"]),
		func():
			await patrol(c["Ben"], [Vector3(221.0, 0, 3.0), Vector3(215.0, 0, 2.6), Vector3(209.0, 0, 3.0)])
			await bin_trash(c["Ben"], pr["site_bin"])])
