extends Node3D

## Root of everything incident-related in the city scene. Owns the shared
## services (static obstacle index, bridge command link, responder factory and
## the walkability rules every responder obeys) and the presenters that react
## to the bridge state CityLife applies each packet.

signal incident_event(event: Dictionary)

const WorldObstacleIndex := preload("res://scripts/incidents/world_obstacle_index.gd")
const BridgeLink := preload("res://scripts/incidents/bridge_link.gd")
const ResponderAgent := preload("res://scripts/incidents/responder_agent.gd")
const ResponderOutfits := preload("res://scripts/incidents/responder_outfits.gd")
const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")
const EmergencyFleetPresenter := preload("res://scripts/incidents/emergency_fleet_presenter.gd")
const IncidentScenePresenter := preload("res://scripts/incidents/incident_scene_presenter.gd")
const IncidentReplay := preload("res://scripts/incidents/incident_replay.gd")
const GarbageBins := preload("res://scripts/incidents/garbage_bins.gd")
const PEOPLE_LAYER := 4
const GridPlanner := preload("res://scripts/incidents/grid_planner.gd")
const HEARTBEAT_SECONDS := 2.0
const RESPONDER_RADIUS := 0.34

var obstacles := WorldObstacleIndex.new()
var link := BridgeLink.new()
var life: Node
var npc_ai: Node
var fleet_presenter: Node
var scene_presenter: Node
var replay: Node3D
var garbage_bins: Node3D
var crew_container: Node3D
var last_state: Dictionary = {}
## Road areas responders may enter (closed lanes at incident scenes).
var open_road_areas: Array[Rect2] = []
## Oriented safe zones (around wrecks inside a junction).
var open_road_boxes: Array = []
var _responders: Array = []
var _spawn_counter := 0
var _ready_done := false
var _last_event_seq := 0
var _vehicle_box_cache: Array = []
var _vehicle_box_frame := -1
var _walker_frame := -1
var _walker_nodes: Array = []                  # responders then visible citizens, read once per physics frame
var _walker_points := PackedVector2Array()
var _walker_responder_count := 0
var _heartbeat_elapsed := 0.0
var _warm_models: Array[Resource] = []
## Every responder and civilian model has been loaded once (the first incident costs no loading stall).
var prewarmed := false


func _ready() -> void:
	name = "Incidents"
	life = get_parent().get_node_or_null("CityLife")
	npc_ai = get_parent().get_node_or_null("NpcAi")
	crew_container = Node3D.new()
	crew_container.name = "ResponderCrews"
	add_child(crew_container)
	link.open()
	fleet_presenter = EmergencyFleetPresenter.new()
	fleet_presenter.name = "EmergencyFleet"
	add_child(fleet_presenter)
	scene_presenter = IncidentScenePresenter.new()
	scene_presenter.name = "IncidentScenes"
	add_child(scene_presenter)
	garbage_bins = GarbageBins.new()
	add_child(garbage_bins)
	replay = IncidentReplay.new()
	add_child(replay)
	replay.call("setup", life)
	# NpcAi places citizen job props during its ready pass and SmartCityAssets
	# finishes device siting deferred; index the world after both.
	call_deferred("_late_ready")


func _process(delta: float) -> void:
	# The bridge only falls back to its own timeouts for Godot-owned phases
	# (crew boarding, depot driveways) when this heartbeat stops.
	_heartbeat_elapsed += delta
	if _heartbeat_elapsed >= HEARTBEAT_SECONDS:
		_heartbeat_elapsed = 0.0
		link.send_unreliable({"action": "heartbeat"})


func _late_ready() -> void:
	var central_trees: Array = []
	var central_buildings := get_parent().get_node_or_null("Buildings")
	if central_buildings != null:
		central_trees = central_buildings.find_children("Tree_*", "Node3D", true, false)
	obstacles.build(get_tree(), central_trees)
	if life != null and life.has_signal("sumo_state_applied"):
		life.connect("sumo_state_applied", _on_sumo_state)
	fleet_presenter.call("initialize", self)
	scene_presenter.call("initialize", self)
	_assign_people_layers()
	IncidentReplay.exclude_replay_layer(get_tree())
	_ready_done = true
	_prewarm_people()


func _prewarm_people() -> void:
	## Each crew avatar's first spawn loads its Rocketbox model and builds
	## its animation library (~0.1 s). Done once here, a frame at a time, it
	## no longer stalls the frame in which a crash dispatches its units.
	# Every role in every model it uses (uniform gear is built per role),
	# plus the civilian drivers.
	var jobs: Array = []
	for role in ResponderOutfits.MODELS_BY_ROLE:
		for index in (ResponderOutfits.MODELS_BY_ROLE[role] as Array).size():
			jobs.append([ResponderOutfits.model_path(str(role), index), str(role)])
	for model in IncidentScenePresenter.CIVILIAN_MODELS:
		jobs.append(["res://assets/rocketbox/%s/Export/%s.fbx" % [model, model], "civilian"])
	var holder := Node3D.new()
	holder.name = "PeoplePrewarm"
	holder.visible = false
	add_child(holder)
	for job in jobs:
		await get_tree().process_frame
		# Held for the session: a model nobody references is unloaded again
		# and the next spawn would pay the full load once more.
		_warm_models.append(load(str(job[0])))
		var agent := ResponderAgent.new()
		holder.add_child(agent)
		if agent.setup(holder, str(job[0]), str(job[1]), "prewarm", Vector3(0.0, -50.0, 0.0), 0.0):
			agent.dispose()
		else:
			agent.queue_free()
	holder.queue_free()
	prewarmed = true


func _assign_people_layers() -> void:
	## Citizens (and what they hold) render on the live-people layer so the
	## replay camera, which shows recorded traffic only, never draws them.
	for group_name in ["pedestrians", "backdrop_pedestrians"]:
		for value in get_tree().get_nodes_in_group(group_name):
			for visual in (value as Node).find_children("*", "VisualInstance3D", true, false):
				(visual as VisualInstance3D).layers = PEOPLE_LAYER


func _apply_utility_event(event: Dictionary) -> void:
	## A supply crisis starts and ends in the city's utilities (the incident itself runs in the bridge).
	var kind := str(event.get("kind", ""))
	if kind != "utility_crisis" and kind != "utility_restored":
		return
	var utilities := get_parent().get_node_or_null("UtilityResources")
	if utilities == null:
		return
	utilities.call("start_crisis" if kind == "utility_crisis" else "end_crisis", str(event.get("crisis", "")), str(event.get("target", "")))


func crisis_params(kind: String) -> Dictionary:
	## The failed source, its site and the sectors that depend on it, for a power or water crisis trigger.
	var utilities := get_parent().get_node_or_null("UtilityResources")
	return utilities.call("crisis_params", kind) as Dictionary if utilities != null else {}


func _on_sumo_state(state: Dictionary) -> void:
	last_state = state
	for completed in link.process(state):
		fleet_presenter.call("on_request_completed", completed)
	for event_value in state.get("events", []):
		var event := event_value as Dictionary
		var sequence := int(event.get("seq", 0))
		if sequence > _last_event_seq:
			_last_event_seq = sequence
			scene_presenter.call("on_event", event)
			replay.call("on_event", event)
			_apply_utility_event(event)
			incident_event.emit(event)
	fleet_presenter.call("on_state", state)
	scene_presenter.call("on_state", state)


# --- Responders -----------------------------------------------------------------

func spawn_responder(role: String, position_value: Vector3, yaw: float) -> Node:
	_spawn_counter += 1
	var agent := ResponderAgent.new()
	crew_container.add_child(agent)
	if not agent.setup(crew_container, ResponderOutfits.model_path(role, _spawn_counter), role, "%s-%d" % [role, _spawn_counter], position_value, yaw):
		agent.queue_free()
		return null
	agent.dynamic_blocker = _responder_blocked
	agent.planner = plan_walk
	_responders.append(agent)
	if life != null:
		# Responders render on the live-people layer like citizens.
		for value in agent.body.find_children("*", "VisualInstance3D", true, false):
			(value as VisualInstance3D).layers = 4
	return agent


func spawn_civilian(model_path: String, position_value: Vector3, yaw: float) -> Node:
	## An ordinary person at an incident (a driver who stepped out): same
	## avatar contract and walk rules as responders, no uniform.
	_spawn_counter += 1
	var agent := ResponderAgent.new()
	crew_container.add_child(agent)
	if not agent.setup(crew_container, model_path, "civilian", "civilian-%d" % _spawn_counter, position_value, yaw):
		agent.queue_free()
		return null
	agent.dynamic_blocker = _responder_blocked
	agent.planner = plan_walk
	agent.speed = 1.3
	_responders.append(agent)
	for value in agent.body.find_children("*", "VisualInstance3D", true, false):
		(value as VisualInstance3D).layers = 4
	return agent


func dispose_responder(agent: Node) -> void:
	_responders.erase(agent)
	if is_instance_valid(agent):
		agent.call("dispose")


func responder_count() -> int:
	return _responders.size()


# --- Walkability: the rules every responder obeys --------------------------------

func in_carriageway(point: Vector3) -> bool:
	if not NetMap.get_map().contains(point, -6.0):
		return false
	return CityLayout.get_layout().in_carriageway(Vector2(point.x, point.z))


func road_allowed(point: Vector3) -> bool:
	for area in open_road_areas:
		if area.has_point(Vector2(point.x, point.z)):
			return true
	for box in open_road_boxes:
		if point_in_box(point, box, 0.0):
			return true
	return false


func vehicle_boxes() -> Array:
	## Oriented footprints of every rendered road vehicle (cached per frame).
	var frame := Engine.get_physics_frames()
	if frame == _vehicle_box_frame:
		return _vehicle_box_cache
	_vehicle_box_frame = frame
	_vehicle_box_cache = []
	if life == null:
		return _vehicle_box_cache
	for render_value in (life.get("_sumo_nodes_by_id") as Dictionary).values():
		var render_state := render_value as Dictionary
		var node := render_state.node as Node3D
		if not is_instance_valid(node) or not node.visible:
			continue
		var spec := life.call("class_spec", str(render_state.cls)) as Dictionary
		var yaw := node.rotation.y
		var centre := node.global_position + Basis(Vector3.UP, yaw) * (render_state.centre_offset as Vector3)
		_vehicle_box_cache.append({"centre": centre, "yaw": yaw, "length": float(spec.get("length", 4.7)), "width": float(spec.get("width", 2.1)), "node": node})
	return _vehicle_box_cache


static func point_in_box(point: Vector3, box: Dictionary, margin: float) -> bool:
	var yaw := float(box.yaw)
	var local := point - (box.centre as Vector3)
	var forward := Vector3(sin(yaw), 0.0, cos(yaw))
	var side := Vector3(cos(yaw), 0.0, -sin(yaw))
	return absf(local.dot(forward)) <= float(box.length) * 0.5 + margin and absf(local.dot(side)) <= float(box.width) * 0.5 + margin


func plan_walk(from: Vector3, goal: Vector3, avoid: Array = [], extra_open: Array = []) -> PackedVector3Array:
	## avoid: points held by something that moves (a citizen standing in the
	## way): planned around with a 1 m clearance. extra_open: carriageway areas
	## to treat as walkable (asking "would an crew hold open a path?").
	# Only the vehicles that can touch the planning area are tested, not every car in the city: a search that finds no way
	# tests some ten thousand cells, and with each one checked against the whole fleet a single failed plan near a building
	# fire stalled the city for half a second.
	# A search that finds no way costs a few hundred milliseconds (it walks its whole budget), and the same hopeless walk
	# is often asked again at once by the next crew member or bystander headed the same way: it is known to fail for a
	# few seconds, from roughly the same spot to roughly the same goal.
	var now := Time.get_ticks_msec()
	var failure_key := [Vector2i(floori(from.x / 3.0), floori(from.z / 3.0)), Vector2i(floori(goal.x / 2.0), floori(goal.z / 2.0)), avoid.size(), extra_open.hash()]
	if int(_failed_plans.get(failure_key, 0)) > now:
		return PackedVector3Array()
	if _failed_plans.size() > 256:
		for key in _failed_plans.keys():
			if int(_failed_plans[key]) <= now:
				_failed_plans.erase(key)
	var boxes := _vehicle_boxes_near(from, goal, PLAN_MARGIN + 8.0)
	_refresh_static_ground()
	var path := GridPlanner.plan(from, goal, func(point: Vector3) -> bool:
		for spot in avoid:
			if Vector2(point.x - (spot as Vector3).x, point.z - (spot as Vector3).z).length() < 1.0:
				return true
		var ground := _static_ground(point)
		for area in extra_open:
			if (area as Rect2).has_point(Vector2(point.x, point.z)) and (ground & GROUND_OBSTACLE) == 0:
				var in_vehicle := false
				for box in boxes:
					if (box.centre as Vector3).distance_to(point) < 8.0 and point_in_box(point, box, RESPONDER_RADIUS + 0.12):
						in_vehicle = true
						break
				if not in_vehicle:
					return false
		if ground != 0:
			return true
		for box in boxes:
			if (box.centre as Vector3).distance_to(point) < 8.0 and point_in_box(point, box, RESPONDER_RADIUS + 0.12):
				return true
		return false, PLAN_CELL, PLAN_MARGIN)
	if path.is_empty():
		_failed_plans[failure_key] = now + FAILED_PLAN_MS
	return path


const FAILED_PLAN_MS := 4000
var _failed_plans := {}


const PLAN_CELL := 0.5
const GROUND_OBSTACLE := 1
const GROUND_CLOSED_ROAD := 2
## What does not move under a plan, per planning cell: a building, prop or post there (GROUND_OBSTACLE) and a traffic
## lane that is not open to people (GROUND_CLOSED_ROAD). Kept from plan to plan until the obstacles or the open road
## change: a responder whose goal stays out of reach searched the same ten thousand cells again at every retry.
var _static_ground_cache := {}
var _static_ground_key := []


func _refresh_static_ground() -> void:
	var key := [obstacles.version, open_road_areas.hash(), open_road_boxes.hash()]
	if key != _static_ground_key:
		_static_ground_key = key
		_static_ground_cache.clear()


func _static_ground(point: Vector3) -> int:
	var cell := Vector2i(floori(point.x / PLAN_CELL), floori(point.z / PLAN_CELL))
	var known: Variant = _static_ground_cache.get(cell)
	if known != null:
		return int(known)
	var ground := 0
	if obstacles.point_blocked(point, RESPONDER_RADIUS):
		ground |= GROUND_OBSTACLE
	if in_carriageway(point) and not road_allowed(point):
		ground |= GROUND_CLOSED_ROAD
	_static_ground_cache[cell] = ground
	return ground


const PLAN_MARGIN := 14.0


func _vehicle_boxes_near(from: Vector3, goal: Vector3, reach: float) -> Array:
	var area := Rect2(Vector2(minf(from.x, goal.x), minf(from.z, goal.z)), Vector2(absf(from.x - goal.x), absf(from.z - goal.z))).grow(reach)
	var near: Array = []
	for box in vehicle_boxes():
		if area.has_point(Vector2((box.centre as Vector3).x, (box.centre as Vector3).z)):
			near.append(box)
	return near


func walk_blocked(point: Vector3, ignore_vehicle: Node3D = null) -> bool:
	## Static planning predicate: buildings/props/posts, open traffic lanes and
	## parked/stopped vehicle bodies (inflated by a body radius).
	return _walk_blocked_among(point, vehicle_boxes(), ignore_vehicle)


func _walk_blocked_among(point: Vector3, boxes: Array, ignore_vehicle: Node3D) -> bool:
	if obstacles.point_blocked(point, RESPONDER_RADIUS):
		return true
	if in_carriageway(point) and not road_allowed(point):
		return true
	for box in boxes:
		if (box.node as Node3D) != ignore_vehicle and (box.centre as Vector3).distance_to(point) < 8.0 and point_in_box(point, box, RESPONDER_RADIUS + 0.12):
			return true
	return false


func _responder_blocked(agent: Node, candidate: Vector3) -> bool:
	## Dynamic step check: never step into a vehicle, a colleague or a citizen.
	var current: Vector3 = agent.call("position")
	for box in vehicle_boxes():
		if (box.centre as Vector3).distance_to(candidate) < 8.0 and point_in_box(candidate, box, RESPONDER_RADIUS):
			if not point_in_box(current, box, RESPONDER_RADIUS):
				return true
	_refresh_walkers()
	var here := Vector2(candidate.x, candidate.z)
	var now := Vector2(current.x, current.z)
	for index in _walker_points.size():
		if _walker_nodes[index] == agent:
			continue
		var other := _walker_points[index]
		var limit := 0.72 if index < _walker_responder_count else 0.9
		var distance := here.distance_to(other)
		if distance < limit and distance < now.distance_to(other):
			return true
	return false


func _refresh_walkers() -> void:
	## Where every responder and visible citizen stands, read once per physics frame for all the step checks of that frame.
	var frame := Engine.get_physics_frames()
	if frame == _walker_frame:
		return
	_walker_frame = frame
	_walker_nodes.clear()
	_walker_points.clear()
	for other in _responders:
		if is_instance_valid(other):
			var at: Vector3 = other.call("position")
			_walker_nodes.append(other)
			_walker_points.append(Vector2(at.x, at.z))
	_walker_responder_count = _walker_nodes.size()
	for value in get_tree().get_nodes_in_group("pedestrians"):
		var person := value as Node3D
		if person != null and person.visible:
			_walker_nodes.append(person)
			_walker_points.append(Vector2(person.global_position.x, person.global_position.z))
