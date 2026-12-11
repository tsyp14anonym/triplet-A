extends SceneTree
## What the physics world reports as ground under a few spots: kerb, road, grass, bank.
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 5:
		await process_frame
	var space := (city as Node3D).get_world_3d().direct_space_state
	var graph: Dictionary = city.get_node("NpcAi")._graph
	var keys: Array = graph.keys()
	var spots: Array = []
	for i in [0, 300, 900, 1500, 2300]:
		spots.append(graph[keys[i]])
	for spot in spots:
		var s: Vector3 = spot as Vector3
		var line := ""
		for d in [Vector2(0, 0), Vector2(1.5, 0), Vector2(3, 0), Vector2(6, 0), Vector2(0, 3), Vector2(0, 6)]:
			var p: Vector2 = Vector2(s.x, s.z) + d
			var hits := []
			var exclude: Array[RID] = []
			for n in 4:
				var q := PhysicsRayQueryParameters3D.create(Vector3(p.x, 20.0, p.y), Vector3(p.x, -20.0, p.y))
				q.exclude = exclude
				var hit := space.intersect_ray(q)
				if hit.is_empty():
					break
				hits.append("%.2f:%s/%d" % [hit.position.y, str(hit.collider.name).left(12), (hit.collider as CollisionObject3D).collision_layer])
				exclude.append(hit.rid)
			line += " (%+.1f,%+.1f h=%.2f %s)" % [d.x, d.y, LandMask.height_at(p), ",".join(hits)]
		print("SPOT ", s, line)
	quit()
