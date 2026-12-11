extends SkeletonModifier3D
## Keeps the arms out of the body while the clip drives them (the walk most of all: the mocap walk was recorded on a slimmer body,
## and retargeted onto a worker in a jacket its elbows swing into the ribs and belly). After the animation, an elbow closer to the
## torso's axis (hips to neck) than the torso's surface is turned out at the shoulder until it lies on it, and a hand likewise at
## the elbow. Only what is inside moves, and only as far as the surface, so a free arm keeps its swing.

const ELBOW_RADIUS := 0.21     # metres from the torso axis at scale_k = 1 (ribs plus a jacket)
const HAND_RADIUS := 0.19

var _hips := -1
var _neck := -1
var _arms: Array = []          # [upper, lower, hand, side sign]
var _scale_k := 1.0


func setup(sk: Skeleton3D, scale_k: float) -> void:
	_scale_k = scale_k
	_hips = sk.find_bone("Hips")
	_neck = sk.find_bone("Neck")
	for side in [["Left", 1.0], ["Right", -1.0]]:
		_arms.append([sk.find_bone(side[0] + "UpperArm"), sk.find_bone(side[0] + "LowerArm"), sk.find_bone(side[0] + "Hand"), side[1]])


func _process_modification() -> void:
	var sk := get_skeleton()
	if sk == null or influence <= 0.0 or _hips < 0 or _neck < 0:
		return
	# the radii are in metres; the skeleton's own space may be scaled
	var to_skeleton := 1.0 / maxf(sk.global_basis.get_scale().x, 0.0001)
	var hips := sk.get_bone_global_pose(_hips).origin
	var neck := sk.get_bone_global_pose(_neck).origin
	for arm in _arms:
		var upper: int = arm[0]
		var lower: int = arm[1]
		var hand: int = arm[2]
		if upper < 0 or lower < 0 or hand < 0:
			continue
		var shoulder := sk.get_bone_global_pose(upper).origin
		_turn_out(sk, upper, shoulder, sk.get_bone_global_pose(lower).origin, hips, neck, ELBOW_RADIUS * _scale_k * to_skeleton)
		_turn_out(sk, lower, sk.get_bone_global_pose(lower).origin, sk.get_bone_global_pose(hand).origin, hips, neck, HAND_RADIUS * _scale_k * to_skeleton)


func _turn_out(sk: Skeleton3D, bone: int, pivot: Vector3, point: Vector3, hips: Vector3, neck: Vector3, radius: float) -> void:
	## Turns `bone` about `pivot` so that `point` (a joint further down the arm) is no closer than `radius` to the torso axis.
	var axis := neck - hips
	var t := (point - hips).dot(axis) / maxf(axis.length_squared(), 0.000001)
	if t < 0.0 or t > 1.0:
		return
	var on_axis := hips + axis * t
	var out := point - on_axis
	var distance := out.length()
	if distance >= radius:
		return
	if distance < 0.0001:
		out = pivot - on_axis
	var wanted := on_axis + out.normalized() * radius
	var from := (point - pivot).normalized()
	var to := (wanted - pivot).normalized()
	if from.is_zero_approx() or to.is_zero_approx() or from.dot(to) > 0.99999:
		return
	var turn := Quaternion(from, to)
	if influence < 1.0:
		turn = Quaternion.IDENTITY.slerp(turn, influence)
	var pose := sk.get_bone_global_pose(bone)
	sk.set_bone_global_pose(bone, Transform3D(Basis(turn) * pose.basis, pose.origin))
