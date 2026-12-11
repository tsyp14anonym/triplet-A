extends SceneTree
## Where the water, shore and open land are, in city coordinates (one character per 40 m: ~ water, # building, . open land, + other).
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 3:
		await process_frame
	var r: Rect2 = NetMap.get_map().city_rect
	print("CITY_RECT ", r)
	var buildings: Array = preload("res://scripts/city_spatial_safety.gd").building_bounds(self)
	var step := 40.0
	var z := r.position.y - 200.0
	while z < r.end.y + 200.0:
		var row := ""
		var x := r.position.x - 200.0
		while x < r.end.x + 200.0:
			var p := Vector2(x, z)
			var ch := "."
			if not LandMask.is_land(p, 0.0):
				ch = "~"
			else:
				for b in buildings:
					var bb := b as AABB
					if p.x >= bb.position.x and p.x <= bb.position.x + bb.size.x and p.y >= bb.position.z and p.y <= bb.position.z + bb.size.z:
						ch = "#"
						break
			row += ch
			x += step
		print("MAP %6.0f %s" % [z, row])
		z += step
	quit()
