extends SceneTree

## Crash debris comes from the crashed car: shards in its own paint, lens colours of the struck end (red only at the rear),
## the struck side read from the contact point, nothing whole, and nothing left inside a wreck.

const ProceduralVehicle := preload("res://scripts/vehicles/procedural_vehicle.gd")
const CrashDebris := preload("res://scripts/incidents/crash_debris.gd")

var failures: Array[String] = []


func _init() -> void:
	call_deferred("_test")


func _colours(pieces: Array[Node3D]) -> Array[Color]:
	var colours: Array[Color] = []
	for piece in pieces:
		for value in [piece] + piece.find_children("*", "GeometryInstance3D", true, false):
			if value is GeometryInstance3D and (value as GeometryInstance3D).material_override is StandardMaterial3D:
				colours.append(((value as GeometryInstance3D).material_override as StandardMaterial3D).albedo_color)
	return colours


func _has_red(colours: Array[Color]) -> bool:
	return colours.any(func(c: Color) -> bool: return c.r > 0.6 and c.g < 0.1 and c.b < 0.1)


func _test() -> void:
	var world := Node3D.new()
	root.add_child(world)
	var car := ProceduralVehicle.build("car", {"length": 4.7, "width": 2.1}, 11)
	car.set_meta("procedural_vehicle", true)
	world.add_child(car)
	car.global_position = Vector3(10.0, 0.0, 5.0)
	car.rotation.y = 0.6
	await process_frame
	var body := ProceduralVehicle.body_of(car)
	if body == null:
		printerr("CRASH DEBRIS TEST FAILED: no procedural body")
		quit(1)
		return
	var paint := body.get_instance_shader_parameter(&"paint_color") as Color
	var basis := car.global_transform.basis
	var contacts := {"front": car.global_position + basis.z * 2.3, "rear": car.global_position - basis.z * 2.3,
		"left": car.global_position + basis.x * 0.95, "right": car.global_position - basis.x * 0.95}
	for zone in contacts:
		var point := contacts[zone] as Vector3
		point.y = 0.0
		var detected := CrashDebris.struck_zone(car, point)
		if detected != zone:
			failures.append("contact on the %s read as %s" % [zone, detected])
		var rng := RandomNumberGenerator.new()
		rng.seed = 3
		var pieces := CrashDebris.scatter(world, car, point, 8.0, rng, [car])
		var colours := _colours(pieces)
		if not colours.any(func(c: Color) -> bool: return c.is_equal_approx(paint)):
			failures.append("%s impact: no fragment in the car's own paint %s" % [zone, paint.to_html(false)])
		if zone == "rear" and not _has_red(colours):
			failures.append("rear impact left no red tail-lamp shards")
		if zone == "front" and _has_red(colours):
			failures.append("front impact left red tail-lamp shards")
		for piece in pieces:
			if piece is MultiMeshInstance3D:
				continue
			# Nothing whole: every fragment is far smaller than a door (about 1.1 m) or a bumper (about 1.8 m).
			var size := Vector3.ZERO
			for value in [piece] + piece.find_children("*", "MeshInstance3D", true, false):
				if value is MeshInstance3D and (value as MeshInstance3D).mesh != null:
					size = size.max((value as MeshInstance3D).mesh.get_aabb().size)
			if maxf(size.x, size.z) > 0.65:
				failures.append("%s impact dropped a %.2f m piece: too big to be a fragment" % [zone, maxf(size.x, size.z)])
			var local := car.global_transform.affine_inverse() * piece.global_position - body.mesh.get_aabb().get_center()
			var half := body.mesh.get_aabb().size * 0.5
			if absf(local.x) < half.x and absf(local.z) < half.z:
				failures.append("%s impact left a piece inside the car" % zone)
			if absf(piece.global_position.y - CrashDebris.ROAD_Y) > 0.01:
				failures.append("%s impact: piece not on the road (y %.3f)" % [zone, piece.global_position.y])
		for piece in pieces:
			piece.queue_free()
	if failures.is_empty():
		print("CRASH DEBRIS TEST PASSED")
		quit(0)
	else:
		for failure in failures:
			printerr("CRASH DEBRIS TEST FAILED: " + failure)
		quit(1)
