extends SceneTree
## What ground each parking lot stands on: ray hits straight down through the lot (its own meshes have no collision),
## and the terrain's height there.
var _room: Node
func _init() -> void:
	call_deferred("_run")
func _run() -> void:
	_room = (load("res://scenes/ControlRoom.tscn") as PackedScene).instantiate()
	root.add_child(_room)
	for i in 200:
		await process_frame
	await create_timer(6.0, true, false, true).timeout
	var space := (_room.get("_city") as Node3D).get_world_3d().direct_space_state
	var terrain: Node = null
	for node in root.find_children("*", "Terrain3D", true, false):
		terrain = node
	for lot_value in get_nodes_in_group("parking_lots"):
		var lot := lot_value as Node3D
		var line := "%s sector=%s y=%.3f" % [lot.name, lot.get_meta("sector", ""), lot.global_position.y]
		for local in [Vector3(0, 0, 20), Vector3(-10, 0, 13), Vector3(10, 0, 27), Vector3(0, 0, 9)]:
			var at: Vector3 = lot.global_transform * (local as Vector3)
			var query := PhysicsRayQueryParameters3D.create(Vector3(at.x, 6.0, at.z), Vector3(at.x, -3.0, at.z))
			var hit := space.intersect_ray(query)
			var height := "-"
			if terrain != null and terrain.get("data") != null:
				height = "%.3f" % float(terrain.get("data").call("get_height", Vector3(at.x, 0, at.z)))
			line += " | v=%d hit=%s %s terr=%s" % [int(local.z), "%.3f" % (hit.position as Vector3).y if hit else "none", str((hit.collider as Node).name) if hit else "", height]
		print("LOT ", line)
	quit()
