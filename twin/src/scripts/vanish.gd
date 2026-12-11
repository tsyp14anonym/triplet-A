extends RefCounted
## Fading a person or a vehicle out of the city (or into it) instead of popping it: every drawn mesh under the node is faded
## with GeometryInstance3D.transparency, then `done` runs (the caller hides, parks or sends home). While a node fades out it
## carries the meta "vanishing", which the camera reads to let go of it.

const SECONDS := 1.1


static func fade_out(node: Node3D, done: Callable = Callable(), seconds := SECONDS) -> void:
	if node == null or not is_instance_valid(node):
		if done.is_valid():
			done.call()
		return
	if bool(node.get_meta("vanishing", false)):
		return
	node.set_meta("vanishing", true)
	var tween := _tween(node, 1.0, seconds)
	if tween == null:
		node.remove_meta("vanishing")
		if done.is_valid():
			done.call()
		return
	tween.finished.connect(func() -> void:
		if not is_instance_valid(node):
			return
		node.remove_meta("vanishing")
		if done.is_valid():
			done.call()
		_set_all(node, 0.0)                  # a pooled or re-shown node comes back opaque
	)


static func fade_in(node: Node3D, seconds := SECONDS) -> void:
	if node == null or not is_instance_valid(node):
		return
	node.remove_meta("vanishing")
	_set_all(node, 1.0)
	_tween(node, 0.0, seconds)


static func is_vanishing(node: Node) -> bool:
	return node != null and is_instance_valid(node) and bool(node.get_meta("vanishing", false))


static func _meshes(node: Node3D) -> Array:
	var found: Array = node.find_children("*", "GeometryInstance3D", true, false)
	if node is GeometryInstance3D:
		found.append(node)
	return found


static func _set_all(node: Node3D, value: float) -> void:
	for mesh in _meshes(node):
		(mesh as GeometryInstance3D).transparency = value


static func _tween(node: Node3D, to: float, seconds: float) -> Tween:
	var meshes := _meshes(node)
	if meshes.is_empty() or not node.is_inside_tree():
		return null
	var tween := node.create_tween().set_parallel(true)
	for mesh in meshes:
		tween.tween_property(mesh, "transparency", to, seconds)
	return tween
