extends SkeletonModifier3D
## Runs after the two-bone IK. The IK bends the elbow/knee in the plane given by its pole, which can differ
## from the joint's hinge axis. This twists the upper bone about its own axis (the child keeps its global pose)
## until the child's local rotation is a pure hinge rotation about the rest hinge axis.


const MAX_TWIST := deg_to_rad(100.0)
var pairs: Array = []      # [upper_idx, lower_idx, hinge_axis_in_upper_rest_frame, upper_axis_local, flex_sign]

func setup(sk: Skeleton3D, names: Array) -> void:
	for p in names:
		var iu := sk.find_bone(p[0])
		var il := sk.find_bone(p[1])
		var h := (sk.get_bone_global_rest(iu).basis.inverse() * Vector3.RIGHT).normalized()
		var a := sk.get_bone_rest(il).origin.normalized()
		pairs.append([iu, il, h, a, -1.0 if String(p[0]).contains("Arm") else 1.0])

func _process_modification() -> void:
	var sk := get_skeleton()
	if sk == null or influence <= 0.0:
		return
	for p in pairs:
		var iu: int = p[0]
		var il: int = p[1]
		var h: Vector3 = p[2]
		var a: Vector3 = p[3]
		var pg := sk.get_bone_global_pose(iu)
		var cg := sk.get_bone_global_pose(il)
		var rest_c := sk.get_bone_rest(il).basis
		var qc := pg.basis.orthonormalized().inverse() * cg.basis.orthonormalized()
		var delta := Quaternion((qc * rest_c.inverse()).orthonormalized())
		if delta.w < 0.0:
			delta = -delta
		var ang := delta.get_angle()
		if ang < deg_to_rad(4.0) or ang > PI:
			continue
		var n := delta.get_axis()
		var n_pr := n - a * n.dot(a)
		var h_pr := h - a * h.dot(a)
		if n_pr.length() < 0.2 or h_pr.length() < 0.2:
			continue
		n_pr = n_pr.normalized()
		h_pr = h_pr.normalized()
		var s1 := n_pr.signed_angle_to(h_pr, a)
		var s2 := n_pr.signed_angle_to(-h_pr, a)
		var s := s1 if absf(s1) <= absf(s2) else s2
		var phi := clampf(-s, -MAX_TWIST, MAX_TWIST) * influence
		var np := Transform3D(pg.basis * Basis(a, phi), pg.origin)
		sk.set_bone_global_pose(iu, np)
		sk.set_bone_global_pose(il, cg)
