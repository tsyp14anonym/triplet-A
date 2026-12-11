extends SceneTree
## Where open ground exists for the lab job zones: parcels by size, their distance to a kerb spot and to the water.
func _init() -> void:
	call_deferred("_run")

func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	await process_frame
	var WP := load("res://scripts/world_plan.gd")
	for size in [14.0, 20.0, 30.0, 44.0]:
		var found: Array = WP.parcels(self, size, 18.0)
		print("PARCELS size=%d count=%d" % [int(size), found.size()])
		if size == 20.0 or size == 30.0 or size == 44.0:
			for p in found:
				var v := p as Vector2
				var best := 1e9
				for k in WP.kerb_spots():
					best = minf(best, Vector2((k as Vector3).x, (k as Vector3).z).distance_to(v))
				var water := 1e9
				for a in 24:
					for r in [20.0, 40.0, 80.0, 160.0]:
						var q: Vector2 = v + Vector2(cos(a * TAU / 24.0), sin(a * TAU / 24.0)) * float(r)
						if not LandMask.is_land(q, 0.0):
							water = minf(water, r)
				if best > 90.0 or absf(LandMask.height_at(v)) > 2.0:
					continue
				print("PARC ", snappedf(v.x, 1.0), ",", snappedf(v.y, 1.0), " kerb=", snappedf(best, 1.0), " water<=", water, " y=", snappedf(LandMask.height_at(v), 0.01))
	quit()
