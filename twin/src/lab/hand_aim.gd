extends SkeletonModifier3D
## Turns a hand about the wrist so the finger-curl axis lies along a handle axis (shaft, grip bar), so the fingers close around it.
## Runs after the arm IK; weight eases in and out so the hand never snaps.


const FINGER := "MiddleProximal"
const RATE := 6.0
const LIM_TWIST := 28.0
const LIM_SWING := 60.0
var hand_idx := {}
var curl_local := {}      # side -> curl axis in the hand's own frame
var axis_fn := {"L": Callable(), "R": Callable()}   # () -> world-space handle axis
var weight := {"L": 0.0, "R": 0.0}

func setup(sk: Skeleton3D) -> void:
	for side in ["L", "R"]:
		var pre := "Left" if side == "L" else "Right"
		var s := 1.0 if side == "L" else -1.0
		var hi := sk.find_bone(pre + "Hand")
		var fi := sk.find_bone(pre + FINGER)
		hand_idx[side] = hi
		var dir := sk.get_bone_global_rest(fi).basis.y.normalized()
		var a := dir.cross(Vector3(-s, 0, 0)).normalized()
		curl_local[side] = sk.get_bone_global_rest(hi).basis.inverse() * a

func _process_modification() -> void:
	var sk := get_skeleton()
	if sk == null:
		return
	for side in ["L", "R"]:
		var on: bool = (axis_fn[side] as Callable).is_valid()
		weight[side] = move_toward(weight[side], 1.0 if on else 0.0, get_process_delta_time() * RATE)
		if weight[side] <= 0.001 or not on:
			continue
		var a: Vector3 = (axis_fn[side] as Callable).call()
		if a.length() < 0.001:
			continue
		var skb := sk.global_transform.basis
		var a_sk := (skb.inverse() * a).normalized()
		var gp := sk.get_bone_global_pose(hand_idx[side])
		var c: Vector3 = (gp.basis * (curl_local[side] as Vector3)).normalized()
		if c.dot(a_sk) < 0.0:
			a_sk = -a_sk
		var ax := c.cross(a_sk)
		if ax.length() < 0.0001:
			continue
		# turn as far toward the handle as the wrist allows (swing/twist inside the joint limits), rolling about the handle for the best fit
		var hi: int = hand_idx[side]
		var par := sk.get_bone_global_pose(sk.get_bone_parent(hi)).basis
		var ang := c.angle_to(a_sk)
		var best := gp.basis
		var found := false
		for frac in [1.0, 0.85, 0.7, 0.55, 0.4, 0.25, 0.1]:
			var aimed := Basis(ax.normalized(), ang * frac) * gp.basis
			var best_cost := INF
			for k in range(-18, 19):
				var cand := Basis(a_sk, deg_to_rad(5.0 * k)) * aimed
				var st := _wrist(sk, hi, par, cand)
				if st.x > LIM_TWIST or st.y > LIM_SWING:
					continue
				var cost: float = st.x + 0.5 * st.y + 0.05 * absf(k)
				if cost < best_cost:
					best_cost = cost
					best = cand
					found = true
			if found:
				break
		gp.basis = gp.basis.orthonormalized().slerp(best.orthonormalized(), weight[side])
		sk.set_bone_global_pose(hi, gp)

## (twist, swing) in degrees of the hand relative to its rest, measured as the validator does
func _wrist(sk: Skeleton3D, hi: int, par: Basis, cand: Basis) -> Vector2:
	var q := Quaternion((sk.get_bone_rest(hi).basis.inverse() * (par.inverse() * cand)).orthonormalized())
	if q.w < 0.0:
		q = -q
	var kids := sk.get_bone_children(hi)
	var axis: Vector3 = sk.get_bone_rest(kids[0]).origin.normalized() if kids.size() > 0 else Vector3.UP
	var tw := absf(2.0 * atan2(Vector3(q.x, q.y, q.z).dot(axis), q.w))
	tw = minf(tw, TAU - tw)
	var proj := axis * Vector3(q.x, q.y, q.z).dot(axis)
	var twq := Quaternion(proj.x, proj.y, proj.z, q.w)
	twq = twq.normalized() if twq.length_squared() > 1e-12 else Quaternion.IDENTITY
	var sw := (q * twq.inverse()).get_angle()
	if sw > PI:
		sw = TAU - sw
	return Vector2(rad_to_deg(tw), rad_to_deg(sw))
