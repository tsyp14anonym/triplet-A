extends Node
## Static batching for simple scenery that never moves or changes material.
##
## Thousands of individual building, tree and road meshes cost one draw call
## each (and one more per shadow cascade). After the city has finished
## placing its scenery, every static surface under the target containers is
## merged per (map chunk, material) into a single mesh, and each original
## MeshInstance3D is hidden on the rendering server only: it is drawn by no
## camera and no light, yet the node keeps its groups, transform, bounds and
## visible flag for every system that queries the scene (cameras, spatial
## safety, obstacle indexes, selection). When a batched original is later
## hidden or shown (stations clearing ambient props, spatial safety), only the
## batch that holds it is rebuilt from the originals that are still visible.

## Scenery containers (paths relative to the City root) that are batched.
@export var targets: Array[NodePath] = [
	NodePath("CityBackdrop/OuterDistricts"),
	NodePath("CityBackdrop/OuterRoadNetwork"),
	NodePath("Roads"),
	NodePath("Buildings"),
	NodePath("UrbanProps"),
	NodePath("PowerGrid"),
	NodePath("Sensors"),
	NodePath("ServiceMeters"),
	NodePath("SmartCityAssets"),
	NodePath("TrafficCameraSystem"),
]
## Chunk edge in metres (one city block): small enough for frustum culling,
## large enough to collapse thousands of instances.
@export var chunk_size := 190.0

# Power lines take a highlight overlay from the control room, so they keep
# their own instances.
const EXCLUDED_GROUPS := ["vehicles", "backdrop_vehicles", "pedestrians", "backdrop_pedestrians", "traffic_signals", "power_lines"]

const PROP_DRAW_DISTANCE_PER_METRE := 400.0
const PROP_DRAW_DISTANCE_MINIMUM := 40.0
# Shown and hidden with the time of day: rebuilding a batch for each would stall the frame at dusk.
const KEEP_LIVE_NAMES := ["LuminaireGlow"]

## Emitted once the startup batch is built (the loading curtain waits for it: the build stalls one frame for seconds).
signal batched

var batched_instances := 0
## Whether the startup batch has been built.
var done := false
var batch_count := 0
var _groups := {}  # key -> {instances, surfaces, material, shadow, batch}
var _dirty := {}
var _lod_cache := {}  # mesh id -> whether it has imported LODs
var _root: Node3D


func _ready() -> void:
	add_to_group(&"static_mesh_batcher")
	# Other systems still place and replace scenery during their own _ready
	# (reservoir parcels replace park trees): batch once that has settled.
	# After every system has placed its scenery and the world sanitizer has settled the overlaps.
	for unused in WorldSanitizer.SETTLE_FRAME + 4:
		await get_tree().process_frame
	_batch()


func _batch() -> void:
	var city := get_parent() as Node3D
	var started := Time.get_ticks_msec()
	for path in targets:
		var container := city.get_node_or_null(path)
		if container == null:
			continue
		for value in container.find_children("*", "MeshInstance3D", true, false):
			var instance := value as MeshInstance3D
			if not _batchable(instance):
				continue
			var origin := city.global_transform.affine_inverse() * instance.global_position
			var chunk := Vector2i(floori(origin.x / chunk_size), floori(origin.z / chunk_size))
			var keys: Array[String] = []
			for surface in instance.mesh.get_surface_count():
				var material := instance.get_active_material(surface)
				var key := "%d,%d|%d|%d" % [chunk.x, chunk.y, material.get_instance_id() if material else 0, instance.cast_shadow]
				if not _groups.has(key):
					_groups[key] = {"instances": [], "surfaces": [], "material": material, "shadow": instance.cast_shadow, "batch": null}
				var group := _groups[key] as Dictionary
				(group.instances as Array).append(instance)
				(group.surfaces as Array).append(surface)
				if not keys.has(key):
					keys.append(key)
			instance.set_meta(&"static_batched", true)
			instance.visibility_changed.connect(_on_original_visibility_changed.bind(keys))
			batched_instances += 1
	var gathered := Time.get_ticks_msec()
	_root = Node3D.new()
	_root.name = "StaticBatches"
	city.add_child(_root)
	_build_all_threaded()
	_limit_prop_draw_distance()
	print("STATIC_BATCHER instances=%d batches=%d ms=%d (gather %d)" % [batched_instances, batch_count, Time.get_ticks_msec() - started, gathered - started])
	done = true
	batched.emit()


func _build_all_threaded() -> void:
	## The first build merges every group on worker threads. The mesh arrays are read from the rendering server here, once per
	## distinct mesh surface (thousands of instances share a few meshes); the workers only transform and concatenate them, and
	## the main thread uploads the results and hides the originals.
	var city := get_parent() as Node3D
	var to_city := city.global_transform.affine_inverse()
	var cache := {}  # mesh id * 64 + surface -> arrays
	var jobs: Array = []  # [key, [[arrays, transform], ...]]
	for key in _groups:
		var group := _groups[key] as Dictionary
		var parts: Array = []
		var instances := group.instances as Array
		for index in instances.size():
			var instance := instances[index] as MeshInstance3D
			if not is_instance_valid(instance) or not instance.is_visible_in_tree():
				continue
			var surface := int(group.surfaces[index])
			var cache_key := instance.mesh.get_instance_id() * 64 + surface
			if not cache.has(cache_key):
				cache[cache_key] = instance.mesh.surface_get_arrays(surface)
			parts.append([cache[cache_key], to_city * instance.global_transform])
			RenderingServer.instance_set_visible(instance.get_instance(), false)
		jobs.append([key, parts])
	var merged: Array = []
	merged.resize(jobs.size())
	var task := WorkerThreadPool.add_group_task(func(index: int) -> void:
		merged[index] = _merge_arrays((jobs[index] as Array)[1] as Array), jobs.size(), -1, true)
	WorkerThreadPool.wait_for_group_task_completion(task)
	for index in jobs.size():
		var arrays: Variant = merged[index]
		if arrays == null:
			continue
		var group := _groups[(jobs[index] as Array)[0]] as Dictionary
		var batch := MeshInstance3D.new()
		batch.material_override = group.material
		batch.cast_shadow = group.shadow
		_root.add_child(batch)
		var mesh := ArrayMesh.new()
		mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		batch.mesh = mesh
		group.batch = batch
		batch_count += 1


static func _merge_arrays(parts: Array) -> Variant:
	## Concatenates surfaces (triangle lists) into one set of arrays, each transformed by its own transform.
	if parts.is_empty():
		return null
	var has_normal := false
	var has_tangent := false
	var has_color := false
	var has_uv := false
	var has_uv2 := false
	for part in parts:
		var source := (part as Array)[0] as Array
		has_normal = has_normal or not (source[Mesh.ARRAY_NORMAL] == null)
		has_tangent = has_tangent or not (source[Mesh.ARRAY_TANGENT] == null)
		has_color = has_color or not (source[Mesh.ARRAY_COLOR] == null)
		has_uv = has_uv or not (source[Mesh.ARRAY_TEX_UV] == null)
		has_uv2 = has_uv2 or not (source[Mesh.ARRAY_TEX_UV2] == null)
	var vertices := PackedVector3Array()
	var normals := PackedVector3Array()
	var tangents := PackedFloat32Array()
	var colors := PackedColorArray()
	var uvs := PackedVector2Array()
	var uv2s := PackedVector2Array()
	var indices := PackedInt32Array()
	for part in parts:
		var source := (part as Array)[0] as Array
		var transform := (part as Array)[1] as Transform3D
		var positions := source[Mesh.ARRAY_VERTEX] as PackedVector3Array
		var count := positions.size()
		var offset := vertices.size()
		vertices.append_array(transform * positions)
		var normal_basis := transform.basis.inverse().transposed()
		if has_normal:
			var own: Variant = source[Mesh.ARRAY_NORMAL]
			if own == null:
				var blank := PackedVector3Array()
				blank.resize(count)
				normals.append_array(blank)
			else:
				var turned := PackedVector3Array()
				turned.resize(count)
				var from := own as PackedVector3Array
				for i in count:
					turned[i] = (normal_basis * from[i]).normalized()
				normals.append_array(turned)
		if has_tangent:
			var own: Variant = source[Mesh.ARRAY_TANGENT]
			if own == null:
				var blank := PackedFloat32Array()
				blank.resize(count * 4)
				tangents.append_array(blank)
			else:
				var from := own as PackedFloat32Array
				var turned := PackedFloat32Array()
				turned.resize(count * 4)
				for i in count:
					var direction := (transform.basis * Vector3(from[i * 4], from[i * 4 + 1], from[i * 4 + 2])).normalized()
					turned[i * 4] = direction.x
					turned[i * 4 + 1] = direction.y
					turned[i * 4 + 2] = direction.z
					turned[i * 4 + 3] = from[i * 4 + 3]
				tangents.append_array(turned)
		if has_color:
			var own: Variant = source[Mesh.ARRAY_COLOR]
			if own == null:
				var white := PackedColorArray()
				white.resize(count)
				white.fill(Color.WHITE)
				colors.append_array(white)
			else:
				colors.append_array(own as PackedColorArray)
		if has_uv:
			var own: Variant = source[Mesh.ARRAY_TEX_UV]
			if own == null:
				var blank := PackedVector2Array()
				blank.resize(count)
				uvs.append_array(blank)
			else:
				uvs.append_array(own as PackedVector2Array)
		if has_uv2:
			var own: Variant = source[Mesh.ARRAY_TEX_UV2]
			if own == null:
				var blank := PackedVector2Array()
				blank.resize(count)
				uv2s.append_array(blank)
			else:
				uv2s.append_array(own as PackedVector2Array)
		var own_indices: Variant = source[Mesh.ARRAY_INDEX]
		var corners := PackedInt32Array()
		if own_indices == null:
			corners.resize(count)
			for i in count:
				corners[i] = i
		else:
			corners = own_indices as PackedInt32Array
		# A mirrored instance (a model imported with a negative scale, as Pizza Corner is) is drawn by the engine with its
		# triangles turned around; baked into a batch it has to be turned here, or its walls face inwards and are culled.
		var mirrored := transform.basis.determinant() < 0.0
		for corner in range(0, corners.size() - 2, 3):
			indices.append(offset + corners[corner])
			indices.append(offset + corners[corner + 2 if mirrored else corner + 1])
			indices.append(offset + corners[corner + 1 if mirrored else corner + 2])
	var arrays := []
	arrays.resize(Mesh.ARRAY_MAX)
	arrays[Mesh.ARRAY_VERTEX] = vertices
	if has_normal:
		arrays[Mesh.ARRAY_NORMAL] = normals
	if has_tangent:
		arrays[Mesh.ARRAY_TANGENT] = tangents
	if has_color:
		arrays[Mesh.ARRAY_COLOR] = colors
	if has_uv:
		arrays[Mesh.ARRAY_TEX_UV] = uvs
	if has_uv2:
		arrays[Mesh.ARRAY_TEX_UV2] = uv2s
	arrays[Mesh.ARRAY_INDEX] = indices
	return arrays


func _limit_prop_draw_distance() -> void:
	## Citizens' work props are detailed and small: beyond the distance where a whole prop is under two pixels they are not
	## drawn. Measured on the whole prop, so its parts never vanish one by one.
	for group_name in ["npc_activity_props", "npc_interaction_props"]:
		for value in get_tree().get_nodes_in_group(group_name):
			var prop := value as Node3D
			if prop == null:
				continue
			var meshes := prop.find_children("*", "MeshInstance3D", true, false)
			var bounds := AABB()
			for index in meshes.size():
				var part := meshes[index] as MeshInstance3D
				if part.mesh != null:
					var world := part.global_transform * part.mesh.get_aabb()
					bounds = world if index == 0 else bounds.merge(world)
			var distance := maxf(PROP_DRAW_DISTANCE_MINIMUM, bounds.get_longest_axis_size() * PROP_DRAW_DISTANCE_PER_METRE)
			for part in meshes:
				(part as MeshInstance3D).visibility_range_end = distance


func _rebuild(key: String) -> void:
	var city := get_parent() as Node3D
	var group := _groups[key] as Dictionary
	var to_city := city.global_transform.affine_inverse()
	var parts: Array = []
	var instances := group.instances as Array
	for index in instances.size():
		var instance := instances[index] as MeshInstance3D
		if not is_instance_valid(instance) or not instance.is_visible_in_tree():
			continue
		parts.append([instance.mesh.surface_get_arrays(int(group.surfaces[index])), to_city * instance.global_transform])
		# The node itself re-enables its server instance whenever it is shown.
		RenderingServer.instance_set_visible(instance.get_instance(), false)
	var empty := parts.is_empty()
	var batch := group.batch as MeshInstance3D
	if empty:
		if batch != null:
			batch.queue_free()
			group.batch = null
			batch_count -= 1
		return
	if batch == null:
		batch = MeshInstance3D.new()
		batch.material_override = group.material
		batch.cast_shadow = group.shadow
		_root.add_child(batch)
		group.batch = batch
		batch_count += 1
	var mesh := ArrayMesh.new()
	mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, _merge_arrays(parts))
	batch.mesh = mesh


func _on_original_visibility_changed(keys: Array[String]) -> void:
	if _dirty.is_empty():
		_flush_dirty.call_deferred()
	for key in keys:
		_dirty[key] = true


func _flush_dirty() -> void:
	for key in _dirty:
		_rebuild(key)
	_dirty.clear()


func _has_lods(mesh: Mesh) -> bool:
	## Reading a surface back copies all its data, so each mesh is asked once.
	var id := mesh.get_instance_id()
	if not _lod_cache.has(id):
		var found := false
		for surface in mesh.get_surface_count():
			if not (RenderingServer.mesh_get_surface(mesh.get_rid(), surface).get("lods", []) as Array).is_empty():
				found = true
				break
		_lod_cache[id] = found
	return _lod_cache[id]


func _batchable(instance: MeshInstance3D) -> bool:
	if instance.mesh == null or not instance.is_visible_in_tree() or instance.layers == 0 or instance.skin != null or instance.has_meta(&"static_batched"):
		return false
	if instance.visibility_range_end > 0.0 or str(instance.name) in KEEP_LIVE_NAMES:
		return false
	# Detailed models carry imported distance LODs that a merged mesh would
	# lose (drawing full detail at any range): they keep their own instances.
	if _has_lods(instance.mesh):
		return false
	var node: Node = instance
	while node != null and node != get_parent():
		for group in EXCLUDED_GROUPS:
			if node.is_in_group(group):
				return false
		node = node.get_parent()
	return true
