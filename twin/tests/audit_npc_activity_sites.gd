extends SceneTree


func _init() -> void: call_deferred("_run")
func _run() -> void:
	var city:=(load("res://scenes/City.tscn") as PackedScene).instantiate(); root.add_child(city)
	await process_frame
	var props:=get_nodes_in_group("npc_activity_props")
	props.append_array(get_nodes_in_group("npc_interaction_props"))
	if props.size()<60: return _fail("expected the job assets plus the shared interaction assets, got %d"%props.size())
	for value in props:
		var prop:=value as Node3D; var bounds:=_world_bounds(prop)
		if bounds.size==Vector3.ZERO: return _fail("%s has no renderable model"%prop.name)
		# Small equipment is intentionally human scale (a flower pot, parcel or
		# cone is not a one-metre object); exact semantic sizes are covered by the
		# dedicated prop-scale test. This spatial audit rejects only unusable or
		# implausibly huge station geometry.
		var largest:=maxf(bounds.size.x,maxf(bounds.size.y,bounds.size.z))
		if largest<0.20: return _fail("%s is too small for its human interaction"%prop.name)
		if largest>4.5: return _fail("%s is too large for its human interaction"%prop.name)
		if _overlaps_road(bounds): return _fail("%s overlaps a traffic corridor"%prop.name)
	print("NPC ACTIVITY-SITE AUDIT PASSED: the scaled job and interaction assets stay outside every road band")
	quit(0)

func _world_bounds(owner:Node3D)->AABB:
	var found:=false; var result:=AABB()
	for value in owner.find_children("*","MeshInstance3D",true,false):
		var mesh_node:=value as MeshInstance3D
		if mesh_node.mesh==null: continue
		var bounds:=mesh_node.global_transform*mesh_node.mesh.get_aabb()
		result=bounds if not found else result.merge(bounds); found=true
	return result if found else AABB()

func _overlaps_road(bounds:AABB)->bool:
	# The street network of the city (not a fixed lattice): the road band of the layout.
	return CityLayout.get_layout().box_overlaps_road(Vector2(bounds.position.x,bounds.position.z),Vector2(bounds.end.x,bounds.end.z),0.10)

func _fail(message:String)->void:
	printerr("NPC ACTIVITY-SITE AUDIT FAILED: "+message); quit(1)
