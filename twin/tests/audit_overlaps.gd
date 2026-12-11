extends SceneTree
## What the lab sites' parts intersect: every piece built for a work site (fence, workshop, lot, props) against the city's buildings, trees, street furniture,
## devices and job props, and against the other pieces of other sites. Prints the offenders.
##     godot --headless --path src --script ../tests/audit_overlaps.gd
const CitySpatialSafety := preload("res://scripts/city_spatial_safety.gd")
func _initialize() -> void:
	call_deferred("_run")
func _boxes_of(root_node: Node) -> Array:
	var out: Array = []
	for n in root_node.find_children("*", "MeshInstance3D", true, false):
		var m := n as MeshInstance3D
		if m.visible and m.mesh != null:
			var b := m.global_transform * m.get_aabb()
			if b.size.x > 0.03 and b.size.z > 0.03 and b.size.y > 0.03:
				out.append([b, str(m.name)])
	return out
func _hit(a: AABB, b: AABB) -> float:
	var ox := minf(a.end.x, b.end.x) - maxf(a.position.x, b.position.x)
	var oz := minf(a.end.z, b.end.z) - maxf(a.position.z, b.position.z)
	var oy := minf(a.end.y, b.end.y) - maxf(a.position.y, b.position.y)
	return minf(minf(ox, oz), oy)
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 10:
		await process_frame
	var npc: Node = city.get_node("NpcAi")
	var lab: Node = npc._lab
	var others: Array = []
	for group_name in ["city_trees", "urban_props", "power_poles", "traffic_signals", "smart_city_devices", "npc_activity_props", "npc_interaction_props", "water_valves", "power_switches"]:
		for node in get_nodes_in_group(group_name):
			if node is Node3D and (node as Node3D).visible:
				var b := CitySpatialSafety.world_bounds(node as Node3D)
				if b.size != Vector3.ZERO:
					others.append([b, "%s/%s" % [group_name, str(node.name).left(24)]])
	for b in CitySpatialSafety.building_bounds(self):
		others.append([b, "building"])
	var report := {}
	var checked := 0
	for site_node in lab.world.get_parent().get_children() if lab.world != null else []:
		pass
	for site_id in lab.sites:
		var paving := lab.get_node_or_null("../LabWorld/../LabSite_%s" % str(site_id))
		var site_root: Node = null
		for n in city.find_children("LabSite_%s" % str(site_id), "Node3D", true, false):
			site_root = n
		if site_root == null:
			continue
		for piece in _boxes_of(site_root):
			checked += 1
			for other in others:
				var depth := _hit(piece[0], (other as Array)[0])
				if depth > 0.06:
					var key := "%s: %s x %s" % [str(site_id), str(piece[1]).left(16), str((other as Array)[1]).left(36)]
					report[key] = maxf(float(report.get(key, 0.0)), depth)
	var props_report := {}
	for key in lab.world.props:
		var prop := lab.world.props[key] as Node3D
		for piece in _boxes_of(prop):
			for other in others:
				var depth := _hit(piece[0], (other as Array)[0])
				if depth > 0.06:
					var k := "prop %s x %s" % [str(key), str((other as Array)[1]).left(40)]
					props_report[k] = maxf(float(props_report.get(k, 0.0)), depth)
	print("CHECKED ", checked, " site pieces against ", others.size(), " world objects")
	var all := report.duplicate()
	all.merge(props_report)
	var keys := all.keys()
	keys.sort()
	for k in keys.slice(0, 40):
		print("OVERLAP ", k, " depth ", snappedf(float(all[k]), 0.01))
	print("OVERLAP_COUNT ", all.size())
	quit()
