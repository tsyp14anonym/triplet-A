extends SkeletonModifier3D
## Curls the finger chains of each hand into a named grip pose. Each joint rotates about
## (bone direction x palm normal), the axis that closes the finger toward the palm, expressed in the bone's own frame.
## Angles ease toward the target so finger speed stays below the angular-velocity limit.


const FINGERS := ["Index", "Middle", "Ring", "Pinky", "Thumb"]
const PARTS := ["Proximal", "Intermediate", "Distal"]
# degrees per [proximal, intermediate, distal]; thumb separate
const GRIPS := {
	"open":  {"f": [30, 38, 25],  "t": [12, 18, 10]},
	"wrap":  {"f": [65, 75, 50], "t": [25, 35, 30]},
	"hook":  {"f": [80, 85, 45], "t": [10, 15, 10]},
	"pinch": {"f": [30, 40, 25], "t": [30, 35, 25], "rest": [75, 85, 55]},
	"point": {"f": [5, 5, 5], "t": [30, 30, 20], "rest": [85, 90, 60], "only": "Index"},
	"flat":  {"f": [3, 4, 3],   "t": [-25, -15, -5]},
	"side":  {"f": [45, 55, 35], "t": [15, 20, 10]},
}
const RATE := deg_to_rad(240.0)

var bones := {}           # "L_Index_0" -> [idx, axis_local, rest_quat]
var target := {"L": "open", "R": "open"}
var angle := {}           # key -> current angle (rad)

func setup(sk: Skeleton3D) -> void:
	for side in ["L", "R"]:
		var pre := "Left" if side == "L" else "Right"
		var s := 1.0 if side == "L" else -1.0
		var n := Vector3(-s, 0, 0)         # rest palm faces the thigh (-x for the left hand): the curl closes toward it
		for f in FINGERS:
			for k in 3:
				var i := sk.find_bone(pre + f + PARTS[k])
				var gb := sk.get_bone_global_rest(i).basis
				var dir := gb.y.normalized()
				var a := dir.cross(n).normalized()
				var key := "%s_%s_%d" % [side, f, k]
				bones[key] = [i, gb.inverse() * a, Quaternion(sk.get_bone_rest(i).basis.orthonormalized())]
				angle[key] = deg_to_rad(GRIPS["open"]["f"][k])

func goal(side: String, f: String, k: int) -> float:
	var g: Dictionary = GRIPS[target[side]]
	var arr: Array
	if f == "Thumb":
		arr = g["t"]
	elif g.has("only") and f != g["only"]:
		arr = g["rest"]
	elif g.has("rest") and not g.has("only") and f in ["Middle", "Ring", "Pinky"]:
		arr = g["rest"]
	else:
		arr = g["f"]
	return deg_to_rad(arr[k])

func _process_modification() -> void:
	var sk := get_skeleton()
	if sk == null:
		return
	var step := RATE / 60.0
	for side in ["L", "R"]:
		for f in FINGERS:
			for k in 3:
				var key := "%s_%s_%d" % [side, f, k]
				angle[key] = move_toward(angle[key], goal(side, f, k), step)
				var b: Array = bones[key]
				var q: Quaternion = (b[2] as Quaternion) * Quaternion(b[1] as Vector3, angle[key])
				sk.set_bone_pose_rotation(b[0], q)
