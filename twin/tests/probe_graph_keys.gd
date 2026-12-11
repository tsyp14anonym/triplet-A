extends SceneTree
func _initialize() -> void:
	call_deferred("_run")
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 4:
		await process_frame
	var graph: Dictionary = city.get_node("NpcAi")._graph
	var pats := {}
	var keys: Array = graph.keys()
	for k in keys:
		var parts := str(k).split(":")
		var pat := "%s:%s" % [("rXcY" if str(parts[0]).begins_with("r") and "c" in str(parts[0]) else str(parts[0]).left(6)), (str(parts[1]) if parts.size() > 1 and str(parts[1]).length() < 2 else "n")]
		pats[pat] = int(pats.get(pat, 0)) + 1
	print("KEYPATTERNS ", pats)
	print("SAMPLE ", keys.slice(0, 6), keys.slice(1200, 1206))
	quit()
