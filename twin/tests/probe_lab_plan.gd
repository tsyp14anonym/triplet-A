extends SceneTree
## Which spots pass each kind of site's placement rule, and where the sites of the real run end up (see lab/site_rules.gd).
const LabSites := preload("res://lab/lab_sites.gd")
func _init() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var graph: Dictionary = city.get_node("NpcAi")._graph
	var anchors: Array = graph.values()
	print("GRAPH nodes ", anchors.size(), " trees ", get_nodes_in_group("city_trees").size())
	var rules = preload("res://lab/site_rules.gd").new(self, anchors)
	for type in ["fishing_spot", "wood_yard", "carpentry_yard", "fence_yard", "sweep_yard", "building_lot"]:
		var found: Array = rules.candidates(type)
		print("RULE %-15s %d spots" % [type, found.size()])
		for i in mini(found.size(), 3):
			print("   ", found[i])
	var plan := LabSites.plan(self, ["fishing_spot", "wood_yard", "fence_yard", "sweep_yard", "carpentry_yard", "building_lot"], anchors)
	print("PLAN sites=", plan.size())
	for id in plan:
		var s: Dictionary = plan[id]
		print("PLAN  ", id, " origin=", s.origin, " yaw=", snappedf(float(s.yaw), 0.01), " curb=", s.curb, " path=", snappedf(Vector2(s.curb.x - s.lane.x, s.curb.z - s.lane.z).length(), 0.1))
	quit()
