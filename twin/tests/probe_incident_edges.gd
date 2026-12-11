extends "res://../tests/test_incident_cleanup.gd"
## The cleanup test, watched for loose edges: crew working on a wreck that has
## left (ghost), containers out of place once the crew is aboard, a container
## tipping away from its truck.

var _ghost_seconds := {}
var _faults: Array = []
var _handled := {}


func _init() -> void:
	super._init()
	call_deferred("_watch")


func _watch() -> void:
	while true:
		await create_timer(0.5, true, false, true).timeout
		if _manager == null:
			continue
		var presenter := _manager.get("scene_presenter") as Node
		var bins := _manager.get("garbage_bins") as Node
		var life := _city.get_node_or_null("CityLife") if _city != null else null
		for scene_value in (presenter.get("scenes") as Dictionary).values():
			var scene := scene_value as Dictionary
			var present := {}
			for vehicle in scene.layout_vehicles as Array:
				if str((vehicle as Dictionary).get("kind", "")) == "wreck":
					present[str((vehicle as Dictionary).get("id", ""))] = true
			for participant in (scene.record as Dictionary).get("participants", []):
				if str((participant as Dictionary).get("status", "")) == "loading":
					present.erase(str((participant as Dictionary).get("id", "")))
			for crew in (scene.crews as Dictionary).values():
				for agent_state in (crew as Dictionary).agents:
					var focus := str((agent_state as Dictionary).get("focus", ""))
					var key := "%s/%s/%s" % [scene.id, (agent_state as Dictionary).unit, (agent_state as Dictionary).index]
					if not focus.is_empty() and not present.has(focus) and not bool((agent_state as Dictionary).get("boarded", false)):
						_ghost_seconds[key] = float(_ghost_seconds.get(key, 0.0)) + 0.5
						if float(_ghost_seconds[key]) == 3.0:
							_fault("ghost work: %s on %s" % [key, focus])
					if (agent_state as Dictionary).has("tipping"):
						var job := (agent_state as Dictionary).tipping as Dictionary
						var bin_node := job.bin as Node3D
						var unit_id := str((agent_state as Dictionary).unit)
						var truck := life.call("get_keyed_vehicle", unit_id) as Node3D if life != null else null
						if truck != null and is_instance_valid(bin_node) and _elapsed_tip(job) > 1.0:
							var toward := (job.base as Transform3D).basis.z
							var to_truck := truck.global_position - bin_node.global_position
							to_truck.y = 0.0
							var flat := Vector2(to_truck.x, to_truck.z)
							if toward.dot(to_truck.normalized()) < 0.9 or flat.length() > 6.0:
								_fault("bin tips away/far: dot=%.2f dist=%.1f" % [toward.dot(to_truck.normalized()), flat.length()])
		if bins != null:
			for bin_id in (bins.get("bins") as Dictionary).keys():
				var node := bins.call("bin_node", bin_id) as Node3D
				var home := bins.call("home_of", bin_id) as Transform3D
				var held := false
				for scene_value in (presenter.get("scenes") as Dictionary).values():
					for crew in ((scene_value as Dictionary).crews as Dictionary).values():
						for agent_state in (crew as Dictionary).agents:
							held = held or str((agent_state as Dictionary).get("bin", "")) == str(bin_id)
							if str((agent_state as Dictionary).get("bin", "")) == str(bin_id):
								_handled[bin_id] = true
				if node != null and not held and _handled.has(bin_id) and node.global_position.distance_to(home.origin) > 0.3:
					_fault("bin %s left %.1f m from home" % [bin_id, node.global_position.distance_to(home.origin)])


func _elapsed_tip(job: Dictionary) -> float:
	var presenter := _manager.get("scene_presenter") as Node
	return float(presenter.get("_elapsed")) - float(job.t0)


func _notification(what: int) -> void:
	if what == NOTIFICATION_PREDELETE:
		var unique := {}
		for fault in _faults:
			unique[fault] = true
		print("EDGE FAULTS: %d %s" % [unique.size(), str(unique.keys().slice(0, 12))])


func _fault(text: String) -> void:
	var key := text.get_slice(":", 0) + text.get_slice(" ", 1)
	if not key in _faults:
		_faults.append(key)
		print("EDGE FAULT: ", text)
