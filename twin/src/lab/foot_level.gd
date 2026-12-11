extends SkeletonModifier3D
## Keeps planted feet flat after the leg IK has run: foot global basis = rest basis (standing flat).
## influence blends the correction in and out.


var feet: Array[int] = []
var flat_basis: Array[Basis] = []

func setup(sk: Skeleton3D, names: Array) -> void:
	for n in names:
		var i := sk.find_bone(n)
		feet.append(i)
		flat_basis.append(sk.get_bone_global_rest(i).basis.orthonormalized())

func _process_modification() -> void:
	var sk := get_skeleton()
	if sk == null or influence <= 0.0:
		return
	for k in feet.size():
		var i := feet[k]
		var g := sk.get_bone_global_pose(i)
		var target_basis := flat_basis[k]
		g.basis = g.basis.orthonormalized().slerp(target_basis, influence)
		sk.set_bone_global_pose(i, g)
