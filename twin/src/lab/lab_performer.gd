extends Node
## Lets a citizen do one of the lab's jobs. The citizen walks the pavement to the job's site as always; here its body is
## swapped for the lab body of the same avatar (same textures, same clothes), which walks the paved path to the site, does the
## job with the lab's interaction library (IK hands on real tool slots, planted feet, prop states) and walks back, where the
## citizen's own body takes over again. Calibration is shared per build (male / female skeleton), so only two are measured.

const Character := preload("res://lab/character.gd")
const Interactions := preload("res://lab/interactions.gd")
const LabWorld := preload("res://lab/lab_world.gd")
const LabSites := preload("res://lab/lab_sites.gd")
const Ground := preload("res://lab/ground.gd")
const StartupCache := preload("res://scripts/startup_cache.gd")

## The clips whose shoulder positions the lab's stand-point search reads.
const CALIBRATION_CLIPS := ["idle", "reach_mid", "reach_cup", "reach_table", "crouch_grip", "crouch_deep", "crouch_hinge", "give_cup", "pull_door", "reach_high", "reach_low"]
## Where the two calibration bodies stand: far outside the city, on the lab ground plane (y = 0).
const TEMPLATE_SPOT := Vector3(4200.0, 0.0, 4200.0)
const TEMPLATE_AVATARS := {"male": "Male_Adult_01", "female": "Female_Adult_01"}
## How many times over a worker does its job at the site before leaving it.
const WORK_ROUNDS := 4

var world: Node3D
var library: RefCounted
var sites := {}                         # id -> {type, origin, lane, curb, ground}
var ready_to_perform := false
var _bodies := {}                       # person instance id -> Character
var _templates := {}                    # "male" / "female" -> {arm_reach, shoulder_local} measured on that build's template body
var _busy := {}                         # person instance id -> job being performed
var _started := {}                      # person instance id -> true once it has done a job this run
var _aborted := {}                      # person instance id -> true: the job was cut short, the citizen is back in its own body


func setup(city: Node, wanted_sites: Array, anchors: Array = [], segments: Array = []) -> void:
	setup_with(city, LabSites.plan(get_tree(), wanted_sites, anchors, segments))


## The same with the sites already chosen (id -> {type, origin, lane, curb, ground}).
func setup_with(city: Node, planned: Dictionary) -> void:
	name = "LabPerformer"
	world = LabWorld.new()
	city.add_child(world)
	library = Interactions.new(world)
	library.quiet = true
	for id in planned:
		sites[id] = planned[id]
		LabSites.build(world, str(id), planned[id], world)
	_calibrate_templates()


func site_ids_of(type: String) -> Array:
	var found: Array = []
	for id in sites:
		if str((sites[id] as Dictionary).type) == type:
			found.append(id)
	found.sort()
	return found


## Cuts a job short (an evacuation): the citizen is back in its own body at once, at the spot the lab body had reached. The lab
## body goes on with the job unseen until it ends, so the tools and the prop are left in a proper state.
func abort(person: Node3D) -> void:
	var key := person.get_instance_id()
	if not _busy.has(key) or _aborted.has(key):
		return
	_aborted[key] = true
	var body: Character = _bodies[key]
	var ground_y := person.global_position.y
	person.global_position = Vector3(body.global_position.x, ground_y, body.global_position.z)
	person.global_rotation.y = body.yaw()
	person.visible = true
	body.visible = false


func is_performing(person: Node3D) -> bool:
	return _busy.has(person.get_instance_id())


func _build_of(avatar: String) -> String:
	return "female" if "Female" in avatar else "male"


func _avatar_of(person: Node3D) -> String:
	return person.scene_file_path.get_file().get_basename()


func _calibrate_templates() -> void:
	## The measurements only depend on the two template avatars and their clips, so they are kept in the startup cache: measured
	## live, two bodies holding eleven clips a second each took about a minute of running city (far longer at a low frame
	## rate), and until then no lab job could start, so the citizens due at a lab site stood still at its curb.
	var started := Time.get_ticks_msec()
	var key := _calibration_key()
	var cached: Variant = StartupCache.fetch("lab_calibration", key)
	if cached is Dictionary and (cached as Dictionary).size() == TEMPLATE_AVATARS.size():
		_templates = (cached as Dictionary).duplicate(true)
		ready_to_perform = true
		print("LAB calibration read from the cache in %d ms" % (Time.get_ticks_msec() - started))
		return
	var bodies := {}
	for build in TEMPLATE_AVATARS:
		var body := _new_body(str(TEMPLATE_AVATARS[build]))
		body.position = TEMPLATE_SPOT + Vector3(6.0 * bodies.size(), 0.0, 0.0)
		world.add_child(body)
		bodies[build] = body
	for unused in 4:
		await get_tree().process_frame
	# Both builds at once (each holds its clips for its own seconds; one after the other doubled the wait).
	var pending := [bodies.size()]
	for build in bodies:
		_calibrate_one(bodies[build] as Character, pending)
	while int(pending[0]) > 0:
		await get_tree().process_frame
	for build in bodies:
		var body := bodies[build] as Character
		_templates[build] = {"arm_reach": body.arm_reach, "shoulder_local": body.shoulder_local.duplicate(true)}
		body.queue_free()
	StartupCache.store("lab_calibration", key, _templates)
	ready_to_perform = true
	print("LAB calibration measured in %d ms" % (Time.get_ticks_msec() - started))


func _calibrate_one(body: Character, pending: Array) -> void:
	await body.calibrate(CALIBRATION_CLIPS)
	pending[0] = int(pending[0]) - 1


static func _calibration_key() -> String:
	## Everything the measured reach and shoulder positions come from: the clips, the avatars and the code that poses them.
	var sources: Array = ["res://lab/character.gd", "res://lab/mocap_retarget.gd", "res://lab/foot_level.gd",
		"res://scripts/startup_cache.gd"]
	for build in TEMPLATE_AVATARS:
		var avatar := str(TEMPLATE_AVATARS[build])
		sources.append("res://assets/people/%s.glb" % avatar)
		sources.append("res://lab/data/clipinfo_%s.json" % avatar)
	sources.append_array(["res://assets/rocketbox/clips_m.res", "res://assets/rocketbox/clips_f.res", "res://assets/rocketbox/clip_stats.json"])
	return StartupCache.fingerprint([TEMPLATE_AVATARS, CALIBRATION_CLIPS], sources)


func _new_body(avatar: String) -> Character:
	var body := Character.new()
	body.cname = avatar
	body.ground_probe = Callable(Ground, "surface")
	body.name = "Lab_%s" % avatar
	body.position = TEMPLATE_SPOT
	return body


func _park(body: Character) -> void:
	body.visible = false
	body.process_mode = Node.PROCESS_MODE_DISABLED


func _body_for(person: Node3D) -> Character:
	var key := person.get_instance_id()
	if _bodies.has(key):
		return _bodies[key]
	var avatar := _avatar_of(person)
	var body := _new_body(avatar)
	world.add_child(body)
	for unused in 3:
		await get_tree().process_frame
	var template: Dictionary = _templates[_build_of(avatar)]
	body.arm_reach = float(template.arm_reach)
	body.shoulder_local = (template.shoulder_local as Dictionary).duplicate(true)
	body.calibrated = true
	_park(body)
	_bodies[key] = body
	return body


## Does `job` (a key of LabSites.JOBS) at `site_id` with this citizen's body. `from` is the pavement spot the citizen stands on.
func perform(person: Node3D, job: String, site_id: String) -> void:
	while not ready_to_perform:
		await get_tree().process_frame
	var key := person.get_instance_id()
	_busy[key] = job
	var site: Dictionary = sites[site_id]
	var definition: Dictionary = LabSites.JOBS[job]
	var prop_key := "%s:%s" % [site_id, str(definition.prop)]
	var body: Character = await _body_for(person)
	var curb: Vector3 = site.curb
	# The day opens with the trades at work: a worker's first job of the run starts at the site itself, not with the walk there (a wood
	# yard or a fishing spot lies a hundred metres or more past the pavement).
	var already_there := not _started.has(key)
	_started[key] = true
	# Swap in: the lab body takes the citizen's place and facing (or, starting the day at work, its place at the site).
	var way_in := _way_in(curb, site.lane as Vector3, site)
	var start_spot: Vector3 = (way_in.back() if not way_in.is_empty() else site.lane) as Vector3
	body.global_position = person.global_position if not already_there else Vector3(start_spot.x, 0.0, start_spot.z)
	body.global_position.y = Ground.surface(body.global_position.x, body.global_position.z)
	body.set_yaw(person.global_rotation.y)
	body.visible = true
	body.process_mode = Node.PROCESS_MODE_INHERIT
	person.visible = false
	# Linked both ways, so a camera following either one moves to the other when they swap (free_look_camera.gd).
	body.set_meta("stands_in_for", person)
	person.set_meta("stood_in_by", body)
	body.set_state("idle")
	await body.wait(0.1)
	if not already_there:
		await body.walk_to(Vector3(curb.x, 0.0, curb.z))
		for waypoint in way_in:
			await body.walk_to(Vector3(waypoint.x, 0.0, waypoint.z))
	# A trade stays at its work for a while: the job is done several times over (a fresh log on the block, the next stretch of fence,
	# another heap of leaves), each round showing its own progress, before the worker walks back.
	for round_index in WORK_ROUNDS:
		if round_index > 0:
			if _aborted.has(key) or not is_instance_valid(person):
				break
			world.renew_prop(prop_key)
			await get_tree().process_frame
		await Callable(library, str(definition.get("fn", job))).call(body, world.props[prop_key])
	for waypoint in _way_back(body.global_position, curb, site):
		await body.walk_to(Vector3(waypoint.x, 0.0, waypoint.z))
	if not _aborted.has(key) and is_instance_valid(person):
		# Swap out: the citizen's own body is back where the lab body stands.
		var ground_y := person.global_position.y
		person.global_position = Vector3(body.global_position.x, ground_y, body.global_position.z)
		person.global_rotation.y = body.yaw()
		person.visible = true
	_aborted.erase(key)
	_park(body)
	world.renew_prop(prop_key)
	_busy.erase(key)


## The way from the work spot back to the pavement: out to the lane in front of the props, along it, then to the curb, by whichever
## lane point lets the last stretch pass clear of every prop and structure of the site (a straight line from the bench to the curb
## would cross the row of props, and a body can not walk through them). Returns the waypoints, the curb last.
func _way_back(from: Vector3, curb: Vector3, site: Dictionary) -> Array:
	var yaw := float(site.get("yaw", 0.0))
	var origin: Vector3 = site.origin
	var front := Vector3(sin(yaw), 0.0, cos(yaw))
	var side := Vector3(cos(yaw), 0.0, -sin(yaw))
	var lane_depth := 5.0
	var boxes := _site_boxes()
	if _segment_clear(from, curb, boxes, 0.45):
		return [curb]
	var u_now := side.dot(from - origin)
	var u_curb := side.dot(curb - origin)
	var out := origin + side * u_now + front * lane_depth
	for shift in [0.0, 1.5, -1.5, 3.0, -3.0, 5.0, -5.0]:
		var along := origin + side * (u_curb + float(shift)) + front * lane_depth
		if _segment_clear(along, curb, boxes, 0.45):
			return [out, along, curb]
	return [out, origin + side * u_curb + front * lane_depth, curb]


## Oriented boxes of everything solid at the sites: [{centre: Vector2, yaw, half: Vector2 (side, forward)}].
func _site_boxes() -> Array:
	var boxes: Array = []
	for key in world.props:
		var prop := world.props[key] as Node3D
		if not is_instance_valid(prop):
			continue
		for shape_node in prop.find_children("*", "CollisionShape3D", true, false):
			var shape := shape_node as CollisionShape3D
			if shape.shape is BoxShape3D:
				var size := (shape.shape as BoxShape3D).size
				var basis := shape.global_transform.basis
				boxes.append({"centre": Vector2(shape.global_position.x, shape.global_position.z), "yaw": atan2(basis.z.x, basis.z.z),
					"half": Vector2(basis.x.length() * size.x * 0.5, basis.z.length() * size.z * 0.5)})
	for solid in world.solids:
		boxes.append({"centre": solid.centre, "yaw": float(solid.yaw), "half": solid.half})
	return boxes


func _segment_clear(a: Vector3, b: Vector3, boxes: Array, margin: float) -> bool:
	var length := Vector2(a.x - b.x, a.z - b.z).length()
	var steps := maxi(2, ceili(length / 0.25))
	for i in steps + 1:
		var p := Vector2(lerpf(a.x, b.x, float(i) / float(steps)), lerpf(a.z, b.z, float(i) / float(steps)))
		for box in boxes:
			var local: Vector2 = p - (box.centre as Vector2)
			var forward := Vector2(sin(float(box.yaw)), cos(float(box.yaw)))
			var across := Vector2(cos(float(box.yaw)), -sin(float(box.yaw)))
			if absf(local.dot(across)) < (box.half as Vector2).x + margin and absf(local.dot(forward)) < (box.half as Vector2).y + margin:
				return false
	return true


## The way from the pavement to the lane in front of the props: straight when nothing solid is in the way, otherwise round the end of the
## fence, wall or lot (the side that gets there first).
func _way_in(curb: Vector3, lane: Vector3, site: Dictionary) -> Array:
	var boxes := _site_boxes()
	if _segment_clear(curb, lane, boxes, 0.45):
		return [lane]
	var yaw := float(site.get("yaw", 0.0))
	var origin: Vector3 = site.origin
	var front := Vector3(sin(yaw), 0.0, cos(yaw))
	var side := Vector3(cos(yaw), 0.0, -sin(yaw))
	var half := float(site.get("run", 18.0)) * 0.5
	var v_curb := front.dot(curb - origin)
	var best: Array = []
	var best_length := INF
	for sign_value in [1.0, -1.0]:
		for extra in [2.5, 5.0, 9.0]:
			var e: float = (half + float(extra)) * float(sign_value)
			var a: Vector3 = origin + side * e + front * v_curb
			var b: Vector3 = origin + side * e + front * 5.0
			if _segment_clear(curb, a, boxes, 0.45) and _segment_clear(a, b, boxes, 0.45) and _segment_clear(b, lane, boxes, 0.45):
				var length := curb.distance_to(a) + a.distance_to(b) + b.distance_to(lane)
				if length < best_length:
					best_length = length
					best = [a, b, lane]
	return best if not best.is_empty() else [lane]
