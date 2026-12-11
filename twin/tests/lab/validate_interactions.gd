extends SceneTree
const Character := preload("res://lab/character.gd")
const Prop := preload("res://lab/prop.gd")
const Interactions := preload("res://lab/interactions.gd")
const GripModifier := preload("res://lab/grip_modifier.gd")
## Runs every interaction frame by frame and measures pose quality. Exit code 1 on any failure.
## godot --headless --fixed-fps 60 --path godot_project -s res://tests/validate_interactions.gd -- <report_dir> [only_scenario ...]

const DT := 1.0 / 60.0
const TH := {"joint_viol": 0, "bone_len": 0.001, "reach_cm": 2.0, "slide_cm": 2.0, "pen_cm": 1.0, "ang_vel": 540.0}
const SEGMENTS := [
	["Hips", "Spine", 0.10], ["Spine", "Chest", 0.10], ["Chest", "Neck", 0.11], ["Neck", "Head", 0.045], ["Head", "", 0.10],
	["LeftShoulder", "LeftUpperArm", 0.035], ["LeftUpperArm", "LeftLowerArm", 0.042], ["LeftLowerArm", "LeftHand", 0.035], ["LeftHand", "", 0.035],
	["RightShoulder", "RightUpperArm", 0.035], ["RightUpperArm", "RightLowerArm", 0.042], ["RightLowerArm", "RightHand", 0.035], ["RightHand", "", 0.035],
	["LeftUpperLeg", "LeftLowerLeg", 0.06], ["LeftLowerLeg", "LeftFoot", 0.045], ["LeftFoot", "LeftToes", 0.032], ["LeftToes", "", 0.022],
	["RightUpperLeg", "RightLowerLeg", 0.06], ["RightLowerLeg", "RightFoot", 0.045], ["RightFoot", "RightToes", 0.032], ["RightToes", "", 0.022]]
var SEGS: Array = []
var LEAF_LEN := {"Head": 0.2, "LeftHand": 0.06, "RightHand": 0.06, "LeftToes": 0.09, "RightToes": 0.09}

var w
var I: Interactions
var limits := {}
var stats := {}                 # scenario -> metrics dict
var cur := ""
var prev := {}                  # char -> {bone -> Basis (local)}
var rest_len := {}              # char -> {bone -> length to parent}
var plant_ref := {}             # char -> {segment_id, foot_L, foot_R}
var seg_id := {}
var slot_seen := {}
var frames_since_slot := {}
var space: PhysicsDirectSpaceState3D
var shape := CapsuleShape3D.new()
var tree_dist := {}
var running := true
var out_dir := ""

func _initialize() -> void:
	w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	main()

func new_stats() -> Dictionary:
	return {"frames": 0, "joint_viol_frames": 0, "joint_worst": "", "joint_worst_excess": 0.0, "bone_len": 0.0, "nan": 0, "reach_cm": 0.0, "slide_cm": 0.0,
		"pen_cm": 0.0, "pen_where": "", "self_pen_cm": 0.0, "ang_vel": 0.0, "ang_vel_bone": "", "hips_min": 9.0, "hips_max": 0.0, "hips_jump": 0.0, "reach_where": "", "slide_where": "", "end_ok": null, "end_state": "", "notes": []}

func main() -> void:
	while not w.ready_done:
		await process_frame
	limits = JSON.parse_string(FileAccess.get_file_as_string("res://lab/data/BoneLimits.json"))
	space = root.get_world_3d().direct_space_state
	I = Interactions.new(w)
	for ch in [w.alex, w.sam]:
		_register(ch)
	SEGS = SEGMENTS.duplicate()
	_finger_segments()
	_tree_dist()
	process_frame.connect(_sample)
	var args := OS.get_cmdline_user_args()
	out_dir = args[0]
	var only := args.slice(1)
	await run_all(only)
	running = false
	process_frame.disconnect(_sample)
	write_report()

func _register(ch: Character) -> void:
	rest_len[ch.name] = {}
	for i in ch.skel.get_bone_count():
		var par: int = ch.skel.get_bone_parent(i)
		if par >= 0:
			rest_len[ch.name][ch.skel.get_bone_name(i)] = ch.skel.get_bone_global_rest(i).origin.distance_to(ch.skel.get_bone_global_rest(par).origin)
	plant_ref[ch.name] = {"id": -1}
	prev[ch.name] = {}
	seg_id[ch.name] = 0

func run_all(only: Array) -> void:
	var door: Prop = w.props["door"]
	var scen := {
		"door_locked": func():
			door.state.set_v("locked", true)
			await I.door_try(w.alex, door, false)
			stats["door_locked"]["end_ok"] = door.state.get_v("door_angle") == 0.0 and door.state.get_v("handle_angle") == 0.0
			stats["door_locked"]["end_state"] = str(door.state.values)
			door.state.set_v("locked", false),
		"door": func():
			await I.door_try(w.alex, door, true)
			stats["door"]["end_state"] = "opened: " + str(door.state.values)
			stats["door"]["end_ok"] = door.state.get_v("door_angle") == 90.0,
		"door_close": func():
			await I.door_close(w.sam, door)
			stats["door_close"]["end_ok"] = door.state.get_v("door_angle") == 0.0 and door.state.get_v("latch") == 0.0 and door.state.get_v("handle_angle") == 0.0
			stats["door_close"]["end_state"] = str(door.state.values),
		"chair": func():
			var p: Prop = w.props["chair"]
			await I.chair(w.sam, p)
			stats["chair"]["end_ok"] = p.state.get_v("pulled") == 0.0 and not p.state.get_v("occupied") and w.sam.event_log.any(func(e): return e.name == "seated")
			stats["chair"]["end_state"] = str(p.state.values),
		"bed": func():
			var p: Prop = w.props["bed"]
			await I.bed(w.alex, p)
			stats["bed"]["end_ok"] = p.state.get_v("cover") == 0.0 and not p.state.get_v("occupied") and w.alex.event_log.any(func(e): return e.name == "lying")
			stats["bed"]["end_state"] = str(p.state.values),
		"drawer": func():
			var p: Prop = w.props["drawer"]
			await I.drawer(w.sam, p)
			stats["drawer"]["end_ok"] = p.state.get_v("extension") == 0.0 and p.state.get_v("item_taken") == true
			stats["drawer"]["end_state"] = str(p.state.values),
		"cup": func():
			var p: Prop = w.props["cup"]
			await I.cup(w.alex, p)
			var d: float = (p.parts["Cup"] as Node3D).global_position.distance_to((p.s("table_rest_B") as Node3D).global_position)
			stats["cup"]["end_ok"] = d < 0.001 and p.state.get_v("on_table") == true
			stats["cup"]["end_state"] = "cup-to-spot %.4f m, %s" % [d, str(p.state.values)],
		"switch": func():
			var p: Prop = w.props["switch"]
			await I.light_switch(w.sam, p, true)
			stats["switch"]["end_ok"] = p.state.get_v("switch_on") == true and p.state.get_v("light_level") == 1.0
			stats["switch"]["end_state"] = str(p.state.values) + " light_energy=%.2f" % p.light.light_energy,
		"crate": func():
			var p: Prop = w.props["crate"]
			await I.crate(w.alex, p)
			var c: Vector3 = (p.parts["Crate"] as Node3D).global_position
			stats["crate"]["end_ok"] = c.distance_to((p.s("crate_pallet_B") as Node3D).global_position) < 0.001 and p.state.get_v("carried") == false
			stats["crate"]["end_state"] = "crate at %s, %s" % [str(c), str(p.state.values)],
		"handover": func():
			var p: Prop = w.props["handover"]
			await I.handover(w.alex, w.sam, p)
			stats["handover"]["end_ok"] = p.state.get_v("holder") == "Sam" and w.sam.holding == p and w.alex.holding == null
			stats["handover"]["end_state"] = str(p.state.values),
		"lever": func():
			var p: Prop = w.props["lever"]
			await I.lever(w.sam, p)
			stats["lever"]["end_ok"] = p.state.get_v("lever_angle") == 50.0 and p.state.get_v("indicator") == true
			stats["lever"]["end_state"] = str(p.state.values),
		"bucket": func():
			var p: Prop = w.props["bucket"]
			await I.bucket(w.alex, p)
			var d: float = (p.parts["Bucket"] as Node3D).global_position.distance_to((p.s("bucket_pallet_B") as Node3D).global_position)
			stats["bucket"]["end_ok"] = d < 0.001 and p.state.get_v("carried") == false
			stats["bucket"]["end_state"] = "bucket-to-pallet %.4f m" % d,
		"pitcher": func():
			var p: Prop = w.props["pitcher"]
			await I.pitcher(w.sam, p)
			stats["pitcher"]["end_ok"] = p.state.get_v("glass_level") == 1.0 and p.state.get_v("holder") == ""
			stats["pitcher"]["end_state"] = str(p.state.values),
		"book": func():
			var p: Prop = w.props["shelf"]
			await I.book(w.alex, p)
			stats["book"]["end_ok"] = p.state.get_v("pulled") == 0.0
			stats["book"]["end_state"] = str(p.state.values),
		"slot_contention": func():
			var p: Prop = w.props["switch"]
			await I.par([
				func(): await I.light_switch(w.alex, p, false, "slot_contention"),
				func():
					await w.sam.wait(1.2)
					await I.light_switch(w.sam, p, true, "slot_contention")])
			var waited: bool = w.sam.event_log.any(func(e): return e.name == "waiting_for_slot")
			var order_ok: bool = _release_before_grip("Alex", "Sam")
			stats["slot_contention"]["end_ok"] = waited and order_ok and p.state.get_v("switch_on") == true
			stats["slot_contention"]["end_state"] = "sam waited=%s, alex released before sam gripped=%s, %s" % [waited, order_ok, str(p.state.values)],
		"bench": func():
			_near("bench")
			var p: Prop = w.props["bench"]
			await I.par([
				func(): await I.bench_sit(w.alex, p, "L", "bench"),
				func():
					await w.sam.wait(1.5)
					await I.bench_sit(w.sam, p, "R", "bench")])
			stats["bench"]["end_ok"] = p.state.get_v("occupant_L") == "" and p.state.get_v("occupant_R") == "" and w.alex.event_log.any(func(e): return e.name == "seated") and w.sam.event_log.any(func(e): return e.name == "seated")
			stats["bench"]["end_state"] = str(p.state.values),
		"picnic": func():
			_near("picnic")
			var p: Prop = w.props["picnic"]
			await I.cup(w.alex, p, "picnic")
			var d: float = (p.parts["Cup"] as Node3D).global_position.distance_to((p.s("table_rest_B") as Node3D).global_position)
			stats["picnic"]["end_ok"] = d < 0.001 and p.state.get_v("on_table") == true
			stats["picnic"]["end_state"] = "cup-to-spot %.4f m, %s" % [d, str(p.state.values)],
		"bin": func():
			_near("bin")
			var p: Prop = w.props["bin"]
			await I.bin_trash(w.sam, p)
			stats["bin"]["end_ok"] = p.state.get_v("lid_t") == 1.0 and p.state.get_v("item_in") == true
			stats["bin"]["end_state"] = str(p.state.values),
		"lamp": func():
			_near("lamp")
			var p: Prop = w.props["lamp"]
			await I.light_switch(w.alex, p, true, "lamp")
			stats["lamp"]["end_ok"] = p.state.get_v("switch_on") == true and p.state.get_v("light_level") == 1.0
			stats["lamp"]["end_state"] = str(p.state.values) + " light_energy=%.2f" % p.light.light_energy,
		"fire": func():
			_near("fire")
			var p: Prop = w.props["fire"]
			await I.fire_light(w.alex, p)
			stats["fire"]["end_ok"] = p.state.get_v("fire") == 1.0 and p.state.get_v("logs") == 2
			stats["fire"]["end_state"] = str(p.state.values),
		"water": func():
			_near("water")
			var p: Prop = w.props["water"]
			await I.water_plants(w.sam, p)
			stats["water"]["end_ok"] = p.state.get_v("wet") == 1.0 and p.state.get_v("plant") == 1.0 and p.state.get_v("holder") == ""
			stats["water"]["end_state"] = str(p.state.values),
		"tap": func():
			_near("tap")
			var p: Prop = w.props["tap"]
			await I.tap_run(w.alex, p)
			stats["tap"]["end_ok"] = p.state.get_v("tap_angle") == 0.0 and p.state.get_v("flow") == 0.0
			stats["tap"]["end_state"] = str(p.state.values),
		"ball": func():
			_near("ball")
			var p: Prop = w.props["ball"]
			await I.ball_shoot(w.alex, p)
			var bd: float = (p.parts["Ball"] as Node3D).global_position.distance_to(p.global_position + Vector3(0, 0, -3.5))
			stats["ball"]["end_ok"] = p.state.get_v("scored") == true and p.state.get_v("holder") == ""
			stats["ball"]["end_state"] = "ball %.2f m under the hoop, %s" % [bd, str(p.state.values)],
		"flag": func():
			_near("flag")
			var p: Prop = w.props["flag"]
			await I.flagpole(w.alex, p)
			stats["flag"]["end_ok"] = p.state.get_v("flag") == 1.0 and w.alex.event_log.any(func(e): return e.name == "flag_raised")
			stats["flag"]["end_state"] = str(p.state.values),
		"orchard": func():
			_near("orchard")
			var p: Prop = w.props["orchard"]
			await I.orchard(w.sam, p)
			var ad: float = ((p.parts["Apple"] as Node3D).global_position).distance_to((p.s("orch_basket_drop") as Node3D).global_position + Vector3(0, -0.15, 0))
			stats["orchard"]["end_ok"] = p.state.get_v("in_basket") == true and p.state.get_v("picked") == true and ad < 0.02 and p.holder == null
			stats["orchard"]["end_state"] = "apple %.3f m from the basket spot, %s" % [ad, str(p.state.values)],
		"meadow": func():
			_near("meadow")
			var p: Prop = w.props["meadow"]
			await I.meadow_flower(w.alex, p)
			var fd: float = ((p.parts["Flower"] as Node3D).global_position).distance_to((p.s("meadow_jar_drop") as Node3D).global_position - Vector3(0, 0.56, 0))
			stats["meadow"]["end_ok"] = p.state.get_v("in_jar") == true and p.state.get_v("picked") == true and fd < 0.02 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "smell")
			stats["meadow"]["end_state"] = "flower %.3f m from its jar spot, %s" % [fd, str(p.state.values)],
		"pond": func():
			_near("pond")
			var p: Prop = w.props["pond"]
			await I.pond_pebble(w.alex, p)
			var pd: float = ((p.parts["Pebble"] as Node3D).global_position).distance_to((p.s("pond_target") as Node3D).global_position)
			stats["pond"]["end_ok"] = p.state.get_v("thrown") == true and absf(p.state.get_v("ripple") - 1.0) < 0.001 and pd < 0.35 and p.holder == null
			stats["pond"]["end_state"] = "pebble %.2f m from the target, %s" % [pd, str(p.state.values)],
		"birds": func():
			_near("birds")
			var p: Prop = w.props["birds"]
			await I.feed_birds(w.sam, p)
			stats["birds"]["end_ok"] = absf(p.state.get_v("scattered") - 1.0) < 0.001 and absf(p.state.get_v("hop") - 1.0) < 0.001 and w.sam.event_log.any(func(e): return e.name == "birds_fed")
			stats["birds"]["end_state"] = str(p.state.values),
		"wood": func():
			_near("lumber")
			var p: Prop = w.props["lumber"]
			await I.chop_wood(w.alex, p)
			stats["wood"]["end_ok"] = absf(p.state.get_v("split") - 1.0) < 0.001 and p.state.get_v("strikes") == 3 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "log_split")
			stats["wood"]["end_state"] = str(p.state.values),
		"fence": func():
			_near("fence")
			var p: Prop = w.props["fence"]
			await I.paint_fence(w.alex, p)
			stats["fence"]["end_ok"] = absf(p.state.get_v("paint2") - 1.0) < 0.001 and absf(p.state.get_v("paint4") - 1.0) < 0.001 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "fence_painted")
			stats["fence"]["end_state"] = str(p.state.values),
		"sweep": func():
			_near("sweep")
			var p: Prop = w.props["sweep"]
			await I.sweep_street(w.alex, p)
			stats["sweep"]["end_ok"] = absf(p.state.get_v("swept") - 1.0) < 0.001 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "swept")
			stats["sweep"]["end_state"] = str(p.state.values),
		"crew": func():
			_near("site")
			await I.site_crew()
			var cp: Prop = w.props["carpentry"]
			var cup: Prop = w.props["site_cup"]
			stats["crew"]["end_ok"] = cp.state.get_v("nail0") == 1.0 and cp.state.get_v("nail2") == 1.0 and cp.state.get_v("cut") == 1.0 and w.crew["Rae"].holding == cup and w.sam.holding == null
			stats["crew"]["end_state"] = "carpentry %s cup %s crate %s bucket %s lever %s" % [str(cp.state.values), str(cup.state.values), str((w.props["site_crate"] as Prop).state.values), str((w.props["site_bucket"] as Prop).state.values), str((w.props["site_lever"] as Prop).state.values)],
		"fishing": func():
			_near("fishing")
			var p: Prop = w.props["fishing"]
			await I.fish_pond(w.sam, p)
			stats["fishing"]["end_ok"] = p.state.get_v("caught") == true and absf(p.state.get_v("drop") - 1.0) < 0.001 and p.holder == null and w.sam.event_log.any(func(e): return e.name == "fish_caught")
			stats["fishing"]["end_state"] = str(p.state.values),
		"hammer": func():
			_near("carpentry")
			var p: Prop = w.props["carpentry"]
			await I.hammer_nails(w.alex, p)
			stats["hammer"]["end_ok"] = absf(p.state.get_v("nail0") - 1.0) < 0.001 and absf(p.state.get_v("nail2") - 1.0) < 0.001 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "nails_driven")
			stats["hammer"]["end_state"] = str(p.state.values),
		"saw": func():
			_near("carpentry")
			var p: Prop = w.props["carpentry"]
			await I.saw_plank(w.alex, p)
			stats["saw"]["end_ok"] = absf(p.state.get_v("cut") - 1.0) < 0.001 and p.holder == null and w.alex.event_log.any(func(e): return e.name == "board_cut")
			stats["saw"]["end_state"] = str(p.state.values),
		"bell": func():
			_near("bell")
			var p: Prop = w.props["bell"]
			await I.bell_ring(w.sam, p)
			stats["bell"]["end_ok"] = p.state.get_v("rings") == 3 and absf(p.state.get_v("pull")) < 0.001 and w.sam.event_log.any(func(e): return e.name == "bell_rung")
			stats["bell"]["end_state"] = str(p.state.values),
	}
	var order := ["door_locked", "door", "door_close", "chair", "bed", "drawer", "cup", "switch", "crate", "handover", "slot_contention", "lever", "bucket", "pitcher", "book", "bench", "picnic", "bin", "lamp", "fire", "water", "tap", "ball", "flag", "orchard", "bell", "meadow", "pond", "birds", "wood", "fence", "sweep", "fishing", "hammer", "saw", "crew"]
	for name in order:
		if only.size() > 0 and not only.has(name):
			continue
		cur = name
		stats[name] = new_stats()
		w.current = name
		print("== running ", name)
		await (scen[name] as Callable).call()
		await w.alex.wait(0.3)

## start both people a few metres from a park prop, so those scenarios do not begin with a walk across the whole world
func _near(key: String) -> void:
	var x: float = w.STATIONS[key]
	for i in 2:
		var ch: Character = [w.alex, w.sam][i]
		ch.global_position = Vector3(x - 3.0 + i * 1.2, 0, w.LANE_Z + i)
		ch.set_yaw(PI)
		ch.set_state("idle")

func _release_before_grip(a: String, b: String) -> bool:
	var rel := -1.0
	var grip := -1.0
	for e in w.alex.event_log:
		if e.name.ends_with(":release") and rel < 0.0:
			rel = e.t
	for e in w.sam.event_log:
		if e.name == "grip" or e.name == "press_start":
			grip = e.t
	return grip > rel and rel > 0.0

func _finger_segments() -> void:
	for side in ["Left", "Right"]:
		for f in ["Index", "Middle", "Ring", "Pinky", "Thumb"]:
			for k in 3:
				var nm: String = side + f + GripModifier.PARTS[k]
				var nxt: String = side + f + GripModifier.PARTS[k + 1] if k < 2 else ""
				SEGS.append([nm, nxt, 0.009 if k < 2 else 0.007])
				if k == 2:
					LEAF_LEN[nm] = 0.02

func _tree_dist() -> void:
	var sk: Skeleton3D = w.alex.skel
	for i in sk.get_bone_count():
		for j in sk.get_bone_count():
			tree_dist["%s|%s" % [sk.get_bone_name(i), sk.get_bone_name(j)]] = _hops(sk, i, j)

func _hops(sk: Skeleton3D, a: int, b: int) -> int:
	var anc := {}
	var d := 0
	var x := a
	while x >= 0:
		anc[x] = d
		d += 1
		x = sk.get_bone_parent(x)
	d = 0
	x = b
	while x >= 0:
		if anc.has(x):
			return anc[x] + d
		d += 1
		x = sk.get_bone_parent(x)
	return 99

# ------------------------------------------------------------------ per-frame sampling
func _sample() -> void:
	if not running or cur == "" or not stats.has(cur):
		return
	var S: Dictionary = stats[cur]
	S["frames"] += 1
	for ch in w.all_chars():
		if not ch.calibrated:
			continue
		if not rest_len.has(ch.name):
			_register(ch)
		_sample_char(ch, S)

func _sample_char(ch: Character, S: Dictionary) -> void:
	var sk := ch.skel
	var G := {}
	var bad := false
	for n in Character._all_bones():
		var t: Transform3D = (ch.att[n] as Node3D).global_transform
		if not (is_finite(t.origin.x) and is_finite(t.origin.y) and is_finite(t.origin.z) and is_finite(t.basis.x.x) and is_finite(t.basis.y.y) and is_finite(t.basis.z.z)):
			bad = true
		G[n] = t
	if bad:
		S["nan"] += 1
		return
	# bone length drift (global distance between a bone and its parent)
	var inv_s := 1.0
	for n in rest_len[ch.name]:
		if not G.has(n):
			continue
		var par: String = sk.get_bone_name(sk.get_bone_parent(sk.find_bone(n)))
		var l: float = (G[n] as Transform3D).origin.distance_to((G[par] as Transform3D).origin)
		var rel := absf(l / rest_len[ch.name][n] - 1.0)
		if rel > S["bone_len"]:
			S["bone_len"] = rel
	# joints
	var loc := {}
	var excess_total := 0.0
	for n in Character._all_bones():
		var i := sk.find_bone(n)
		var par: int = sk.get_bone_parent(i)
		if par < 0:
			continue
		var pn := sk.get_bone_name(par)
		var lb: Basis = (G[pn] as Transform3D).basis.orthonormalized().inverse() * (G[n] as Transform3D).basis.orthonormalized()
		loc[n] = lb
		var viol := _joint_check(sk, i, n, lb)
		if viol[0] > 0.0:
			excess_total += viol[0]
			if viol[0] > S["joint_worst_excess"]:
				S["joint_worst_excess"] = viol[0]
				S["joint_worst"] = "%s %s (%s) t=%.1fs" % [ch.name, n, viol[1], ch.sim_time]
	if excess_total > 0.0:
		S["joint_viol_frames"] += 1
	# angular velocity
	var pv: Dictionary = prev[ch.name]
	for n in loc:
		if pv.has(n):
			var dq: Quaternion = (Quaternion((pv[n] as Basis).orthonormalized()).inverse() * Quaternion((loc[n] as Basis).orthonormalized()))
			var a := dq.get_angle()
			if a > PI:
				a = TAU - a
			var v := rad_to_deg(a) / DT
			if v > S["ang_vel"]:
				S["ang_vel"] = v
				S["ang_vel_bone"] = "%s %s t=%.1fs" % [ch.name, n, ch.sim_time]
	prev[ch.name] = loc
	# pelvis height
	var hy: float = (G["Hips"] as Transform3D).origin.y
	var k := ch.scale_k
	if hy < S["hips_min"]:
		S["hips_min"] = hy
	if hy > S["hips_max"]:
		S["hips_max"] = hy
	if ch.tags.has("hy_prev"):
		S["hips_jump"] = maxf(S["hips_jump"], absf(hy - ch.tags["hy_prev"]))
	ch.tags["hy_prev"] = hy
	# reach error and foot slide
	if ch.tags.get("engage", false):
		for e in ch.ik_slot:
			var sl = ch.ik_slot[e]
			var key := "%s_%s" % [ch.name, e]
			if sl == null or not is_instance_valid(sl):
				frames_since_slot[key] = 0
				continue
			if slot_seen.get(key) != sl:
				slot_seen[key] = sl
				frames_since_slot[key] = 0
			frames_since_slot[key] += 1
			if e.begins_with("hand") and ch.ik[e].influence > 0.99 and frames_since_slot[key] > 55 and not (sl as Node3D).get_parent() == ch:
				var err_cm := ch.tip_error(e) * 100.0
				if sl == ch.movers[e]:
					continue   # target in transit, measured at the end of each slide
				if err_cm > S["reach_cm"]:
					S["reach_cm"] = err_cm
					S["reach_where"] = "%s %s t=%.1fs after '%s'" % [ch.name, e, ch.sim_time, ch.event_log.back().name if ch.event_log.size() > 0 else ""]
	var pr: Dictionary = plant_ref[ch.name]
	if ch.tags.get("planted", false) and ch.tags.get("engage", false):
		var fl: Vector3 = ch.tip("foot_L")
		var fr: Vector3 = ch.tip("foot_R")
		var cur_id: int = ch.tags.get("plant_id", 0)
		if pr["id"] != hash([cur_id, cur]) or not pr.has("frames"):
			pr["id"] = hash([cur_id, cur])
			pr["frames"] = 0
			pr.erase("fl")
		pr["frames"] += 1
		if pr["frames"] == 40:    # reference taken once the IK blend-in and clip crossfade have settled
			pr["fl"] = fl
			pr["fr"] = fr
		if pr["frames"] > 40:
			var d: float = maxf(Vector2(fl.x - pr["fl"].x, fl.z - pr["fl"].z).length(), Vector2(fr.x - pr["fr"].x, fr.z - pr["fr"].z).length()) * 100.0
			if d > S["slide_cm"]:
				S["slide_cm"] = d
				S["slide_where"] = "%s t=%.1fs state=%s frames=%d pid=%s fl=%s ref=%s fr=%s refr=%s last=%s" % [ch.name, ch.sim_time, ch.state, pr["frames"], str(cur_id), str(fl), str(pr["fl"]), str(fr), str(pr["fr"]), ch.event_log.back().name if ch.event_log.size() > 0 else ""]
	else:
		pr.erase("fl")
		pr.erase("frames")
		pr["id"] = -1
	# penetration
	if S["frames"] % 3 == 0:
		_penetration(ch, G, S)

func _seg_points(ch: Character, G: Dictionary, a: String, b: String) -> Array:
	var pa: Vector3 = (G[a] as Transform3D).origin
	var pb: Vector3
	if b != "":
		pb = (G[b] as Transform3D).origin
	else:
		pb = pa + (G[a] as Transform3D).basis.orthonormalized().y * LEAF_LEN[a] * ch.scale_k
	return [pa, pb]

func _penetration(ch: Character, G: Dictionary, S: Dictionary) -> void:
	var segs := []
	for sg in SEGS:
		var pts := _seg_points(ch, G, sg[0], sg[1])
		var r: float = sg[2] * ch.scale_k
		segs.append([sg[0], pts[0], pts[1], r])
		var len: float = (pts[1] as Vector3).distance_to(pts[0])
		if len < 0.01:
			continue
		shape.radius = r
		shape.height = len + 2.0 * r
		var lift := Vector3.ZERO
		if ch.toe_h < 0.02 and (sg[0] as String).contains("Toes"):
			pts[0] = (pts[0] as Vector3) + Vector3(0, r, 0)
			pts[1] = (pts[1] as Vector3) + Vector3(0, r, 0)
		elif ch.toe_h < 0.02 and (sg[0] as String).ends_with("Foot"):
			pts[1] = (pts[1] as Vector3) + Vector3(0, r, 0)
		var up: Vector3 = ((pts[1] as Vector3) - (pts[0] as Vector3)).normalized()
		var ref := Vector3.RIGHT if absf(up.dot(Vector3.RIGHT)) < 0.9 else Vector3.FORWARD
		var xa := up.cross(ref).normalized()
		var za := xa.cross(up).normalized()
		var tr := Transform3D(Basis(xa, up, za), ((pts[0] as Vector3) + (pts[1] as Vector3)) * 0.5)
		var q := PhysicsShapeQueryParameters3D.new()
		q.shape = shape
		q.transform = tr
		q.collision_mask = 1
		var hit := space.collide_shape(q, 8)
		var depth := 0.0
		for i in range(0, hit.size() - 1, 2):
			depth = maxf(depth, (hit[i] as Vector3).distance_to(hit[i + 1]))
		if depth * 100.0 > S["pen_cm"]:
			S["pen_cm"] = depth * 100.0
			var who := ""
			var inter := space.intersect_shape(q, 4)
			if inter.size() > 0:
				who = str((inter[0]["collider"] as Node).get_parent().name) + "/" + str((inter[0]["collider"] as Node).name)
			var last: String = ch.event_log.back().name if ch.event_log.size() > 0 else ""
			S["pen_where"] = "%s %s vs %s t=%.1fs after '%s' at %s state=%s root=%s yaw=%.0f" % [ch.name, sg[0], who, ch.sim_time, last, str(((pts[0] as Vector3) + (pts[1] as Vector3)) * 0.5).left(30), ch.state, str(ch.global_position).left(24), rad_to_deg(ch.yaw())]
	# self penetration: segment-segment distance minus radii, skipping bones within 2 hops
	for i in segs.size():
		for j in range(i + 1, segs.size()):
			if tree_dist["%s|%s" % [segs[i][0], segs[j][0]]] <= 3:
				continue
			var a_n: String = segs[i][0]
			var b_n: String = segs[j][0]
			var fa := _is_finger(a_n)
			var fb := _is_finger(b_n)
			if (fa and fb and a_n.left(4) == b_n.left(4)) or (fa and b_n.ends_with("Hand") and a_n.left(4) == b_n.left(4)) or (fb and a_n.ends_with("Hand") and a_n.left(4) == b_n.left(4)):
				continue
			var d: float = _seg_dist(segs[i][1], segs[i][2], segs[j][1], segs[j][2]) - segs[i][3] - segs[j][3]
			if -d * 100.0 > S["self_pen_cm"]:
				S["self_pen_cm"] = -d * 100.0
				S["self_where"] = "%s %s vs %s t=%.1fs state=%s A=%s>%s B=%s>%s last=%s" % [ch.name, segs[i][0], segs[j][0], ch.sim_time, ch.state, str(segs[i][1]).left(26), str(segs[i][2]).left(26), str(segs[j][1]).left(26), str(segs[j][2]).left(26), ch.event_log.back().name if ch.event_log.size() > 0 else ""]

func _is_finger(n: String) -> bool:
	return n.contains("Proximal") or n.contains("Intermediate") or n.contains("Distal")

func _seg_dist(p1: Vector3, q1: Vector3, p2: Vector3, q2: Vector3) -> float:
	var d1 := q1 - p1
	var d2 := q2 - p2
	var r := p1 - p2
	var a := d1.dot(d1)
	var e := d2.dot(d2)
	var f := d2.dot(r)
	var s := 0.0
	var t := 0.0
	var c := d1.dot(r)
	var b := d1.dot(d2)
	var den := a * e - b * b
	if den > 1e-9:
		s = clampf((b * f - c * e) / den, 0.0, 1.0)
	t = (b * s + f) / e
	if t < 0.0:
		t = 0.0
		s = clampf(-c / a, 0.0, 1.0)
	elif t > 1.0:
		t = 1.0
		s = clampf((b - c) / a, 0.0, 1.0)
	return (p1 + d1 * s).distance_to(p2 + d2 * t)

# ------------------------------------------------------------------ joint limit evaluation
func _joint_check(sk: Skeleton3D, i: int, n: String, lb: Basis) -> Array:
	var lim: Dictionary = limits.get(n, {})
	if lim.is_empty() or lim["type"] == "root":
		return [0.0, ""]
	var rest := sk.get_bone_rest(i).basis
	var q := Quaternion((rest.inverse() * lb).orthonormalized())
	if q.w < 0.0:
		q = -q
	# axis along the bone in its own frame
	var axis := Vector3.UP
	var kids := sk.get_bone_children(i)
	if kids.size() > 0:
		var pick: int = kids[0]
		if n == "Chest":
			pick = sk.find_bone("UpperChest")
		elif n == "UpperChest":
			pick = sk.find_bone("Neck")
		axis = sk.get_bone_rest(pick).origin.normalized()
	var r := Vector3(q.x, q.y, q.z)
	var proj := axis * r.dot(axis)
	var tw := Quaternion(proj.x, proj.y, proj.z, q.w)
	tw = tw.normalized() if tw.length_squared() > 1e-12 else Quaternion.IDENTITY
	var sw := q * tw.inverse()
	var sw_ang := sw.get_angle()
	if sw_ang > PI:
		sw_ang = TAU - sw_ang
	var tw_ang := 2.0 * atan2(r.dot(axis), q.w)
	if absf(tw_ang) > PI:
		tw_ang -= signf(tw_ang) * TAU
	var swing := rad_to_deg(sw_ang)
	var twist := rad_to_deg(tw_ang)
	var excess := 0.0
	var what := ""
	if lim["type"] == "ball":
		if swing > lim["swing"]:
			excess = maxf(excess, swing - lim["swing"])
			what = "swing %.0f>%.0f" % [swing, lim["swing"]]
		if absf(twist) > lim["twist"]:
			if absf(twist) - lim["twist"] > excess:
				what = "twist %.0f>%.0f" % [twist, lim["twist"]]
			excess = maxf(excess, absf(twist) - lim["twist"])
	else:
		# hinge: use the full rotation vector in model-space rest axes. A pure hinge rotation about the lateral axis
		# keeps it parallel to X; bone axes that are not perpendicular to X (A-pose forearm) would otherwise leak into "twist".
		var full := q.get_axis() * q.get_angle()
		if q.get_angle() > PI:
			full = q.get_axis() * (q.get_angle() - TAU)
		var gb := sk.get_bone_global_rest(i).basis
		var vm := gb * full
		var a_m := (gb * axis).normalized()
		var sign_k := -1.0 if n.contains("Arm") else 1.0
		var flex := rad_to_deg(sign_k * vm.x)
		var resid := vm - Vector3.RIGHT * vm.x        # everything that is not hinge flexion
		var pron := resid.dot(a_m)                    # forearm / shin twist about its own axis (allowed up to the twist limit)
		var off := rad_to_deg((resid - a_m * pron).length())
		var pron_deg := rad_to_deg(absf(pron))
		if flex > lim["flex_max"]:
			excess = maxf(excess, flex - lim["flex_max"])
			what = "flex %.0f>%.0f" % [flex, lim["flex_max"]]
		if flex < lim["flex_min"]:
			if lim["flex_min"] - flex > excess:
				what = "hyperextension %.0f<%.0f" % [flex, lim["flex_min"]]
			excess = maxf(excess, lim["flex_min"] - flex)
		if off > lim["offaxis"]:
			if off - lim["offaxis"] > excess:
				what = "off-axis %.0f>%.0f (flex %.0f)" % [off, lim["offaxis"], flex]
			excess = maxf(excess, off - lim["offaxis"])
		if pron_deg > lim["twist"]:
			if pron_deg - lim["twist"] > excess:
				what = "twist %.0f>%.0f" % [pron_deg, lim["twist"]]
			excess = maxf(excess, pron_deg - lim["twist"])
	return [excess, what]

# ------------------------------------------------------------------ report
func write_report() -> void:
	var rows := []
	var fails := 0
	var md := "# Validation report\n\nThresholds: joint violations 0, bone length drift < 0.1 %, reach error < 2 cm, planted foot slide < 2 cm, penetration < 1 cm, angular velocity < 540 deg/s.\n\n"
	md += "| Interaction | Frames | Joint limit viol. frames (worst) | Bone len drift % | NaN | Reach err cm | Foot slide cm | Penetration cm | Self-pen cm | Peak deg/s | Hips y min..max | End state |\n|---|---|---|---|---|---|---|---|---|---|---|---|\n"
	for name in stats:
		var S: Dictionary = stats[name]
		var checks := {
			"joint_limits": S["joint_viol_frames"] == 0,
			"bone_length": S["bone_len"] < TH["bone_len"],
			"nan": S["nan"] == 0,
			"reach": S["reach_cm"] < TH["reach_cm"],
			"foot_slide": S["slide_cm"] < TH["slide_cm"],
			"penetration": S["pen_cm"] < TH["pen_cm"],
			"self_penetration": S["self_pen_cm"] < TH["pen_cm"],
			"angular_velocity": S["ang_vel"] < TH["ang_vel"],
			"pelvis_height": S["hips_min"] > 0.28 and S["hips_max"] < 1.1 and S["hips_jump"] < 0.06,
			"end_state": S["end_ok"] == true}
		S["checks"] = checks
		for c in checks:
			if not checks[c]:
				fails += 1
		var mark := func(c: String) -> String: return "" if checks[c] else " **FAIL**"
		md += "| %s | %d | %d%s %s | %.4f%s | %d%s | %.2f%s | %.2f%s | %.2f%s %s | %.2f%s | %.0f%s | %.2f..%.2f (jump %.3f)%s | %s%s |\n" % [name, S["frames"], S["joint_viol_frames"], mark.call("joint_limits"), S["joint_worst"] if S["joint_viol_frames"] > 0 else "",
			S["bone_len"] * 100.0, mark.call("bone_length"), S["nan"], mark.call("nan"), S["reach_cm"], mark.call("reach") + (" " + S["reach_where"] if S["reach_cm"] >= 2.0 else ""), S["slide_cm"], mark.call("foot_slide") + (" " + S["slide_where"] if S["slide_cm"] >= 2.0 else ""), S["pen_cm"], mark.call("penetration"), S.get("pen_where", "") if S["pen_cm"] >= 1.0 else "",
			S["self_pen_cm"], mark.call("self_penetration") + (" " + S.get("self_where", "") if S["self_pen_cm"] >= 1.0 else ""), S["ang_vel"], mark.call("angular_velocity"), S["hips_min"], S["hips_max"], S["hips_jump"], mark.call("pelvis_height"), "ok" if S["end_ok"] == true else "WRONG", S["end_state"].left(90)]
		rows.append({"name": name, "metrics": S})
	md += "\nFailures: %d\n" % fails
	DirAccess.make_dir_recursive_absolute(out_dir)
	FileAccess.open(out_dir + "/validation_report.json", FileAccess.WRITE).store_string(JSON.stringify(rows, "  "))
	FileAccess.open(out_dir + "/validation_report.md", FileAccess.WRITE).store_string(md)
	print(md)
	quit(1 if fails > 0 else 0)
