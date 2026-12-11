extends SceneTree
const Ground := preload("res://lab/ground.gd")
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 6:
		await process_frame
	var rules = preload("res://lab/site_rules.gd").new(self, city.get_node("NpcAi")._graph.values())
	var why := {}
	for box in rules._houses:
		var b := box as AABB
		var centre := Vector2(b.get_center().x, b.get_center().z)
		var sides := [[Vector2(0, 1), Vector2(centre.x, b.end.z), b.size.x], [Vector2(0, -1), Vector2(centre.x, b.position.z), b.size.x], [Vector2(1, 0), Vector2(b.end.x, centre.y), b.size.z], [Vector2(-1, 0), Vector2(b.position.x, centre.y), b.size.z]]
		for side in sides:
			var outward: Vector2 = side[0]
			var p: Vector2 = side[1] + outward * 6.5
			var g := Ground.terrain(p)
			var key := "ok"
			if not LandMask.is_land(p, 0.6): key = "water"
			elif g > 0.1 or g < -0.5: key = "ground height %.2f" % g
			elif not Ground.ground_is(p.x, p.y, rules.YARD_GROUND, 3.0): key = "texture " + Ground.texture_at(p.x, p.y)
			else:
				var yaw: float = rules.yaw_with_back_to(-outward)
				var run := clampf(float(side[2]) + 3.0, 9.0, 18.0)
				var origin := Vector3(p.x, 0, p.y)
				var reach := int(run * 0.5)
				var pp := Vector2(origin.x, origin.z)
				var failed := "none"
				for x in range(-reach, reach + 1, 3):
					if not LandMask.is_land(rules.site_point(pp, yaw, Vector2(float(x), 0.0)), 0.6): failed = "land at run"
				for local in [Vector2(-reach, -6), Vector2(reach, -6), Vector2(-reach, -3), Vector2(reach, -3)]:
					if not LandMask.is_land(rules.site_point(pp, yaw, local), 0.6): failed = "land at return"
					elif float(rules.nearest_building(rules.site_point(pp, yaw, local))[0]) < 0.4 and local.y > -5.0: failed = "building at return corner"
				for x in range(-reach, reach + 1, 3):
					if float(rules.nearest_building(rules.site_point(pp, yaw, Vector2(float(x), 0.0)))[0]) < 0.6: failed = "building at the run"
				if failed == "none" and not rules.area_clear(origin, yaw, Vector2(-reach - 0.5, reach + 0.5), Vector2(-5.0, 2.0), 0.1, 0.8, 1.0):
					failed = "area_clear"
					var w2 := 0
					var r2 := 0
					var o2 := 0
					var x2 := -reach - 0.5
					while x2 <= reach + 0.51:
						var z2 := -5.0
						while z2 <= 2.01:
							var w := rules.site_point(pp, yaw, Vector2(x2, z2))
							if rules.walk_distance(w) < 0.8: w2 += 1
							if not rules._road_clear(w, 1.0): r2 += 1
							z2 += 2.0
						x2 += 2.0
					failed = "area_clear walk=%d road=%d" % [w2, r2]
				key = "footprint " + failed.left(3) + (":" + failed if failed.begins_with("area") else ":" + failed)
			why[key] = int(why.get(key, 0)) + 1
	print("WHY ", why, " houses ", rules._houses.size())
	quit()
