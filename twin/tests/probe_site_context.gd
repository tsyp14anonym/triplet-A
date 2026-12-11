extends SceneTree
## What stands around each lab site: nearest building footprint (and the visible building nodes near it), per site.
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var boxes: Array = CitySpatialSafety.building_bounds(self)
	print("BUILDING_BOXES ", boxes.size(), " first ", boxes[0], " groups: ", get_nodes_in_group("buildings").size())
	for id in npc._lab.sites:
		var s: Dictionary = npc._lab.sites[id]
		var o: Vector3 = s.origin as Vector3
		var best := 1e9
		var bb := AABB()
		for b in boxes:
			var box := b as AABB
			var dx := maxf(maxf(box.position.x - o.x, 0.0), o.x - (box.position.x + box.size.x))
			var dz := maxf(maxf(box.position.z - o.z, 0.0), o.z - (box.position.z + box.size.z))
			var d := sqrt(dx * dx + dz * dz)
			if d < best:
				best = d
				bb = box
		var near_nodes := []
		for n in get_nodes_in_group("buildings"):
			var node := n as Node3D
			if node != null and node.global_position.distance_to(o) < 40.0:
				near_nodes.append("%s@%.0f" % [str(node.name).left(18), node.global_position.distance_to(o)])
		print("SITE %-18s yaw=%.2f origin=(%.1f,%.1f) nearest_box=%.1f m box=%s nodes<40m=%s" % [id, float(s.yaw), o.x, o.z, best, bb, str(near_nodes)])
	quit()
