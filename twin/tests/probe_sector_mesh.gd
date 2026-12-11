extends SceneTree
const S := preload("res://scripts/city_sectors.gd")
func _area(r: PackedVector2Array) -> float:
	var a := 0.0
	for k in r.size():
		a += r[k].x * r[(k + 1) % r.size()].y - r[(k + 1) % r.size()].x * r[k].y
	return absf(a) * 0.5
func _init() -> void:
	for id in S.IDS:
		var ring := S.outline(id)[0] as PackedVector2Array
		var fill := S.outline_mesh(id, 0.3, Color.WHITE)
		var tris := fill.surface_get_array_len(0) / 3 if fill else 0
		print("%s pts=%d area=%.0f inset2=%.0f tris=%d ribbon=%s walls=%s" % [id, ring.size(), _area(ring), _area(S._offset_ring(ring, -2.0)), tris, S.outline_ribbon(id, 0.3, 1.5, Color.WHITE, 0.4) != null, S.outline_walls(id, 0.3, 20.0, Color.RED, Color(1,0,0,0)) != null])
	quit()
