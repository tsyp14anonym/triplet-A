extends RefCounted
## Puts the Microsoft Rocketbox motion-capture recordings (assets/rocketbox/clips_m.res and clips_f.res: walks, runs, idles, gestures)
## onto the lab skeleton. The two skeletons are the same body with different bone names and a different rest pose (the lab's arms hang
## at 12 degrees, the capture's at 45), so each bone's rotation is carried over as the change from its own rest pose, measured in the
## model's space: target_global = (source_global * source_rest_global^-1) * target_rest_global. The pelvis keeps its height and sway;
## the travel of a looping clip is removed (the character is moved by the walking code, not by the clip).

const CLIP_LIBRARY := {"male": "res://assets/rocketbox/clips_m.res", "female": "res://assets/rocketbox/clips_f.res"}
const SOURCE_MODEL := {"male": "res://assets/rocketbox/Male_Adult_01/Export/Male_Adult_01.fbx", "female": "res://assets/rocketbox/Female_Adult_01/Export/Female_Adult_01.fbx"}
const SAMPLE_RATE := 30.0
const FINGER_NAMES := ["Thumb", "Index", "Middle", "Ring", "Pinky"]
const FINGER_PARTS := ["Proximal", "Intermediate", "Distal"]

static var _cache := {}                 # "build:clip" -> Animation with the path prefix "@"
static var _frames := {}                # build -> {bones, source rest data}
static var _stats := {}


## The lab bone a capture bone drives ("" when the lab skeleton has none).
static func lab_bone(source: String) -> String:
	var name := source.replace("Bip01 ", "")
	var fixed := {"Pelvis": "Hips", "Spine": "Spine", "Spine1": "Chest", "Spine2": "UpperChest", "Neck": "Neck", "Head": "Head"}
	if fixed.has(name):
		return fixed[name]
	for prefix in [["L ", "Left"], ["R ", "Right"]]:
		if name.begins_with(prefix[0]):
			var part := name.substr(2)
			var base := {"Clavicle": "Shoulder", "UpperArm": "UpperArm", "Forearm": "LowerArm", "Hand": "Hand", "Thigh": "UpperLeg", "Calf": "LowerLeg", "Foot": "Foot", "Toe0": "Toes"}
			if base.has(part):
				return str(prefix[1]) + str(base[part])
			if part.begins_with("Finger") and part.length() >= 7:
				var digits := part.substr(6)
				var finger := int(digits.substr(0, 1))
				var joint := 0 if digits.length() == 1 else int(digits.substr(1, 1))
				if finger < FINGER_NAMES.size() and joint < FINGER_PARTS.size():
					return str(prefix[1]) + FINGER_NAMES[finger] + FINGER_PARTS[joint]
	return ""


## The retargeted clips for one build ("male" / "female") on the skeleton of a lab avatar. `prefix` is the avatar's node name in
## the AnimationPlayer's root. Returns name -> Animation (named as in the library: "walk_neutral", "idle_look_around_01" ...).
static func clips_for(build: String, lab_skeleton: Skeleton3D, prefix: String, wanted: Array) -> Dictionary:
	var result := {}
	for clip in wanted:
		var key := "%s:%s" % [build, clip]
		if not _cache.has(key):
			var made := _retarget(build, lab_skeleton, str(clip))
			if made == null:
				continue
			_cache[key] = made
		var animation := (_cache[key] as Animation).duplicate() as Animation
		for track in animation.get_track_count():
			var path := str(animation.track_get_path(track))
			animation.track_set_path(track, NodePath(path.replace("@/", prefix + "/")))
		result[str(clip)] = animation
	return result


## How fast the capture's body travelled over the ground in a clip (m/s), from the clip statistics measured when the library was
## built (the library's own clips have their travel removed), for matching playback speed to ground speed.
static func natural_speed(build: String, clip: String) -> float:
	if _stats.is_empty():
		_stats = JSON.parse_string(FileAccess.get_file_as_string("res://assets/rocketbox/clip_stats.json")) as Dictionary
	var entry := ((_stats.get(clip, {}) as Dictionary).get("m" if build == "male" else "f", {})) as Dictionary
	if entry.is_empty() or float(entry.get("length", 0.0)) <= 0.0:
		return 0.0
	var travel := entry.get("root_end", [0.0, 0.0, 0.0]) as Array
	return Vector2(float(travel[0]), float(travel[2])).length() / float(entry.length)


static func _source(build: String) -> Dictionary:
	if _frames.has(build):
		return _frames[build]
	var model := (load(SOURCE_MODEL[build]) as PackedScene).instantiate() as Node3D
	var skeleton := model.find_children("*", "Skeleton3D", true, false)[0] as Skeleton3D
	var data := {"names": [], "parent": [], "rest_global": [], "rest_local": [], "rest_origin": []}
	var globals: Array = []
	for i in skeleton.get_bone_count():
		(data.names as Array).append(skeleton.get_bone_name(i))
		(data.parent as Array).append(skeleton.get_bone_parent(i))
		(data.rest_local as Array).append(skeleton.get_bone_rest(i).basis.get_rotation_quaternion())
		var rest_global := skeleton.get_bone_global_rest(i)
		(data.rest_global as Array).append(rest_global.basis.get_rotation_quaternion())
		(data.rest_origin as Array).append(rest_global.origin)
	model.free()
	_frames[build] = data
	return data


static func _retarget(build: String, lab_skeleton: Skeleton3D, clip: String) -> Animation:
	var library := load(CLIP_LIBRARY[build]) as AnimationLibrary
	if library == null or not library.has_animation(clip):
		push_warning("MocapRetarget: no clip %s" % clip)
		return null
	var source := library.get_animation(clip)
	var src := _source(build)
	var src_names: Array = src.names
	# Which lab bone each capture bone drives, and the lab bones' rest data.
	var pairs: Array = []              # [source index, lab index]
	for i in src_names.size():
		var target_name := lab_bone(str(src_names[i]))
		if target_name == "":
			continue
		var j := lab_skeleton.find_bone(target_name)
		if j >= 0:
			pairs.append([i, j])
	var lab_rest_global: Array = []
	for j in lab_skeleton.get_bone_count():
		lab_rest_global.append(lab_skeleton.get_bone_global_rest(j).basis.get_rotation_quaternion())
	var src_track := {}
	for i in src_names.size():
		var t := source.find_track("Skeleton3D:%s" % str(src_names[i]), Animation.TYPE_ROTATION_3D)
		if t >= 0:
			src_track[i] = t
	var root_track := source.find_track("Skeleton3D:Bip01", Animation.TYPE_POSITION_3D)
	var looping := source.loop_mode != Animation.LOOP_NONE
	var result := Animation.new()
	result.length = source.length
	result.loop_mode = source.loop_mode
	result.step = 1.0 / SAMPLE_RATE
	var rotation_tracks := {}
	for pair in pairs:
		var track := result.add_track(Animation.TYPE_ROTATION_3D)
		result.track_set_path(track, NodePath("@/Skeleton3D:%s" % lab_skeleton.get_bone_name(int(pair[1]))))
		rotation_tracks[int(pair[1])] = track
	var hips_index := lab_skeleton.find_bone("Hips")
	var hips_track := result.add_track(Animation.TYPE_POSITION_3D)
	result.track_set_path(hips_track, NodePath("@/Skeleton3D:Hips"))
	var hips_rest := lab_skeleton.get_bone_global_rest(hips_index).origin
	var root_rest: Vector3 = (src.rest_origin as Array)[src_names.find("Bip01 Pelvis")]
	var frames := maxi(2, int(ceil(source.length * SAMPLE_RATE)) + 1)
	# The pelvis path of the clip, with the travel of a looping clip taken out.
	var pelvis: Array = []
	for f in frames:
		var time := minf(float(f) / SAMPLE_RATE, source.length)
		pelvis.append(source.position_track_interpolate(root_track, time) if root_track >= 0 else root_rest)
	var drift := Vector3.ZERO
	if looping and pelvis.size() > 1:
		drift = (pelvis[pelvis.size() - 1] as Vector3) - (pelvis[0] as Vector3)
		drift.y = 0.0
	for f in frames:
		var time := minf(float(f) / SAMPLE_RATE, source.length)
		# Source global rotations by forward kinematics over the capture skeleton.
		var global_rotation: Array = []
		global_rotation.resize(src_names.size())
		for i in src_names.size():
			var local: Quaternion = (src.rest_local as Array)[i]
			if src_track.has(i):
				local = source.rotation_track_interpolate(int(src_track[i]), time)
			var parent := int((src.parent as Array)[i])
			global_rotation[i] = local if parent < 0 else (global_rotation[parent] as Quaternion) * local
		var lab_global: Dictionary = {}
		for pair in pairs:
			var i := int(pair[0])
			var j := int(pair[1])
			var delta := (global_rotation[i] as Quaternion) * ((src.rest_global as Array)[i] as Quaternion).inverse()
			lab_global[j] = delta * (lab_rest_global[j] as Quaternion)
		for pair in pairs:
			var j := int(pair[1])
			var parent := lab_skeleton.get_bone_parent(j)
			var local_rotation: Quaternion = lab_global[j] if parent < 0 or not lab_global.has(parent) else (lab_global[parent] as Quaternion).inverse() * (lab_global[j] as Quaternion)
			result.rotation_track_insert_key(int(rotation_tracks[j]), time, local_rotation.normalized())
		var offset := (pelvis[f] as Vector3) - root_rest
		if looping:
			offset -= drift * (time / maxf(source.length, 0.001))
			offset.z -= ((pelvis[0] as Vector3) - root_rest).z
			offset.x -= ((pelvis[0] as Vector3) - root_rest).x
		result.position_track_insert_key(hips_track, time, hips_rest + offset)
	return result
