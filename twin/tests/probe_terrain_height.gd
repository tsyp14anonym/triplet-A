extends SceneTree
## The rendered terrain's height against the height map the placement code reads, at the lab sites and on a few other spots.
const Ground := preload("res://lab/ground.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var terrain: Node = get_first_node_in_group("terrain_world")
	print("TERRAIN node ", terrain, " pos ", (terrain as Node3D).global_position if terrain is Node3D else "n/a")
	var spots: Array = []
	for id in city.get_node("NpcAi")._lab.sites:
		spots.append([id, (city.get_node("NpcAi")._lab.sites[id].origin as Vector3)])
	spots.append(["origin", Vector3.ZERO])
	spots.append(["far", Vector3(300, 0, -300)])
	for entry in spots:
		var p: Vector3 = entry[1]
		var rendered: float = terrain.data.get_height(Vector3(p.x, 0.0, p.z)) if terrain != null and terrain.get("data") != null else NAN
		print("HEIGHT %-18s map=%.3f smooth=%.3f rendered=%.3f surface=%.3f paved=%s" % [entry[0], LandMask.height_at(Vector2(p.x, p.z)), Ground.terrain(Vector2(p.x, p.z)), rendered, Ground.surface(p.x, p.z), str(Ground.is_paved(p.x, p.z))])
	quit()
