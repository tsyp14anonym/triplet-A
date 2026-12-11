extends RefCounted

## What really breaks off a car in a collision, made from that car: shards of its bumper cover or body panel in its own
## paint, black plastic trim and grille pieces, lens shards from the lamps on the struck end (clear and amber at the
## front, red at the rear) and a spray of safety-glass crumbs. Nothing whole (a door, a full bumper) is ever dropped: the
## wreck keeps its dented bumper and its doors, so the street never shows a part the car is still wearing.

const ProceduralVehicle := preload("res://scripts/vehicles/procedural_vehicle.gd")

const ROAD_Y := 0.175
const FALLBACK_PAINT := Color(0.55, 0.56, 0.58)

static var _materials: Dictionary = {}


## Debris for one vehicle struck at `point` (world, ground level). `others` are the other crashed models: no piece is
## left inside one of them. Returns the pieces, already added under `parent`.
static func scatter(parent: Node3D, vehicle: Node3D, point: Vector3, energy: float, rng: RandomNumberGenerator, others: Array = []) -> Array[Node3D]:
	var pieces: Array[Node3D] = []
	var paint := FALLBACK_PAINT
	var metallic := 0.3
	var zone := "front"
	var outward := Vector3.FORWARD
	if vehicle != null and is_instance_valid(vehicle):
		var body := ProceduralVehicle.body_of(vehicle)
		if body != null:
			var paint_value: Variant = body.get_instance_shader_parameter(&"paint_color")
			if paint_value is Color:
				paint = paint_value as Color
			var metallic_value: Variant = body.get_instance_shader_parameter(&"paint_metallic")
			if metallic_value is float:
				metallic = float(metallic_value)
		zone = struck_zone(vehicle, point)
		var basis := vehicle.global_transform.basis.orthonormalized()
		# Nose is local +Z; the car's left (driver) side is local +X.
		outward = {"front": basis.z, "rear": -basis.z, "left": basis.x, "right": -basis.x}[zone] as Vector3
		outward.y = 0.0
		outward = outward.normalized() if outward.length_squared() > 0.0001 else Vector3.FORWARD
	var lateral := Vector3.UP.cross(outward).normalized()
	var strength := clampf(energy / 10.0, 0.25, 1.4)
	var end_impact := zone in ["front", "rear"]

	# Bumper cover (end impacts) or door-skin flakes (side impacts) in the car's own paint.
	var shard_count := clampi(int(3.0 + strength * 4.5), 3, 9)
	for index in shard_count:
		var length := rng.randf_range(0.22, 0.6) if end_impact else rng.randf_range(0.14, 0.34)
		var width := rng.randf_range(0.07, 0.2) if end_impact else rng.randf_range(0.08, 0.18)
		var bend := rng.randf_range(0.02, 0.07) if end_impact else rng.randf_range(0.0, 0.025)
		var shard := _panel(length, width, bend, 0.012, _paint_material(paint, metallic))
		pieces.append(_place(parent, shard, point, outward, lateral, rng, 0.2, 1.5 * strength + 0.3, 1.1, others))
	# Black plastic: grille slats and bumper trim (ends), or rubbing strip and mirror-cap fragments (sides).
	var trim_count := clampi(int(2.0 + strength * 3.5), 2, 6)
	for index in trim_count:
		var size := Vector3(rng.randf_range(0.1, 0.32), rng.randf_range(0.015, 0.03), rng.randf_range(0.03, 0.08))
		var trim := _box(size, _material("trim", Color(0.035, 0.036, 0.04), 0.0, 0.85))
		pieces.append(_place(parent, trim, point, outward, lateral, rng, 0.1, 1.3 * strength + 0.2, 1.0, others))
	# Lens shards from the lamps on the struck end; a side impact breaks the indicator repeater.
	var lens_colours: Array[Color] = []
	match zone:
		"front":
			lens_colours = [Color(0.9, 0.93, 0.95, 0.55), Color(0.9, 0.93, 0.95, 0.55), Color(1.0, 0.56, 0.1, 0.75)]
		"rear":
			lens_colours = [Color(0.72, 0.03, 0.03, 0.78), Color(0.72, 0.03, 0.03, 0.78), Color(0.9, 0.92, 0.94, 0.55)]
		_:
			lens_colours = [Color(1.0, 0.56, 0.1, 0.75)]
	var lens_count := clampi(int(3.0 + strength * 4.5), 3, 9) if end_impact else 3
	for index in lens_count:
		var colour := lens_colours[index % lens_colours.size()]
		var lens := _shard(rng.randf_range(0.04, 0.1), _material("lens_%s" % colour.to_html(), colour, 0.0, 0.05, true))
		pieces.append(_place(parent, lens, point, outward, lateral, rng, 0.05, 1.0 * strength + 0.3, 0.8, others))
	# Safety-glass crumbs: one cluster (headlamp and windscreen edge at the ends, the side window on a side impact).
	var crumbs := _glass_crumbs(rng, clampi(int(40.0 + strength * 50.0), 35, 100), 0.65 + 0.6 * strength, outward)
	parent.add_child(crumbs)
	crumbs.global_position = Vector3(point.x, ROAD_Y, point.z) + outward * 0.35
	pieces.append(crumbs)
	return pieces


## The struck part of `vehicle` for a contact at `point`: front, rear, left (+X, driver side) or right.
static func struck_zone(vehicle: Node3D, point: Vector3) -> String:
	var local := vehicle.global_transform.affine_inverse() * point
	var half := Vector3(0.95, 0.7, 2.35)
	var body := ProceduralVehicle.body_of(vehicle)
	if body != null and body.mesh != null:
		var bounds := body.mesh.get_aabb()
		half = bounds.size * 0.5
		local -= bounds.get_center()
	if absf(local.z) / maxf(half.z, 0.1) >= absf(local.x) / maxf(half.x, 0.1):
		return "front" if local.z >= 0.0 else "rear"
	return "left" if local.x >= 0.0 else "right"


## One piece of every kind, for compiling the materials during loading.
static func prewarm(parent: Node3D, spot: Vector3) -> void:
	var rng := RandomNumberGenerator.new()
	rng.seed = 7
	for piece in scatter(parent, null, spot, 6.0, rng):
		piece.global_position = spot


static func _place(parent: Node3D, piece: Node3D, point: Vector3, outward: Vector3, lateral: Vector3, rng: RandomNumberGenerator,
		near: float, far: float, spread: float, others: Array) -> Node3D:
	parent.add_child(piece)
	# Thrown mostly off the struck end in the direction of the blow, fanning out sideways.
	var spot := Vector3(point.x, 0.0, point.z) + outward * rng.randf_range(near, far) + lateral * rng.randf_range(-spread, spread)
	for value in others:
		var other := value as Node3D
		if other == null or not is_instance_valid(other):
			continue
		# Never inside a wreck, where it would be invisible or poke through the body.
		var local := other.global_transform.affine_inverse() * spot
		var half := Vector3(1.0, 1.0, 2.45)
		var body := ProceduralVehicle.body_of(other)
		if body != null and body.mesh != null:
			half = body.mesh.get_aabb().size * 0.5 + Vector3(0.12, 0.0, 0.12)
			local -= body.mesh.get_aabb().get_center()
		if absf(local.x) < half.x and absf(local.z) < half.z:
			spot += outward * (half.x + 0.3)
	piece.global_position = Vector3(spot.x, ROAD_Y, spot.z)
	# Lying flat on the asphalt, any heading, the odd one propped a little on an edge.
	piece.rotation = Vector3(rng.randf_range(-0.08, 0.08), rng.randf() * TAU, rng.randf_range(-0.08, 0.08))
	return piece


static func _panel(length: float, width: float, bend: float, thickness: float, material: Material) -> MeshInstance3D:
	## A curved strip of body panel lying on its back: the bumper cover's curve shows as raised ends.
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var segments := 6
	for top in [true, false]:
		var y_shift := thickness * 0.5 if top else -thickness * 0.5
		for index in segments:
			var u0 := float(index) / segments
			var u1 := float(index + 1) / segments
			var x0 := (u0 - 0.5) * length
			var x1 := (u1 - 0.5) * length
			var y0 := bend * pow(u0 * 2.0 - 1.0, 2.0) + y_shift + thickness * 0.5
			var y1 := bend * pow(u1 * 2.0 - 1.0, 2.0) + y_shift + thickness * 0.5
			var a := Vector3(x0, y0, -width * 0.5)
			var b := Vector3(x1, y1, -width * 0.5)
			var c := Vector3(x1, y1, width * 0.5)
			var d := Vector3(x0, y0, width * 0.5)
			if top:
				_quad(tool, a, d, c, b)
			else:
				_quad(tool, a, b, c, d)
	tool.generate_normals()
	var mesh_instance := MeshInstance3D.new()
	mesh_instance.mesh = tool.commit()
	mesh_instance.material_override = material
	mesh_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_ON
	return mesh_instance


static func _quad(tool: SurfaceTool, a: Vector3, b: Vector3, c: Vector3, d: Vector3) -> void:
	for vertex in [a, b, c, a, c, d]:
		tool.add_vertex(vertex)


static func _box(size: Vector3, material: Material) -> Node3D:
	var mesh := BoxMesh.new()
	mesh.size = size
	var mesh_instance := MeshInstance3D.new()
	mesh_instance.mesh = mesh
	mesh_instance.position.y = size.y * 0.5
	mesh_instance.material_override = material
	var holder := Node3D.new()
	holder.add_child(mesh_instance)
	return holder


static func _shard(size: float, material: Material) -> Node3D:
	## A flat triangular chip of lamp lens, its underside on the road.
	var mesh := PrismMesh.new()
	mesh.size = Vector3(size, size * 0.8, 0.006)
	mesh.left_to_right = 0.3
	var mesh_instance := MeshInstance3D.new()
	mesh_instance.mesh = mesh
	# The prism's triangle stands in X/Y; laid down it lies in X/Z.
	mesh_instance.rotation.x = -PI * 0.5
	mesh_instance.position.y = 0.003
	mesh_instance.material_override = material
	mesh_instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	var holder := Node3D.new()
	holder.add_child(mesh_instance)
	return holder


static func _glass_crumbs(rng: RandomNumberGenerator, count: int, radius: float, outward: Vector3) -> MultiMeshInstance3D:
	var cube := BoxMesh.new()
	cube.size = Vector3(0.022, 0.012, 0.022)
	var multimesh := MultiMesh.new()
	multimesh.transform_format = MultiMesh.TRANSFORM_3D
	multimesh.mesh = cube
	multimesh.instance_count = count
	for index in count:
		# Denser at the centre and drawn out along the blow.
		var distance := radius * pow(rng.randf(), 1.6)
		var angle := rng.randf() * TAU
		var offset := Vector3(cos(angle), 0.0, sin(angle)) * distance + outward * distance * 0.6
		var scale := rng.randf_range(0.6, 1.5)
		var transform := Transform3D(Basis(Vector3.UP, rng.randf() * TAU).scaled(Vector3(scale, 1.0, scale)), offset + Vector3(0.0, 0.006, 0.0))
		multimesh.set_instance_transform(index, transform)
	var crumbs := MultiMeshInstance3D.new()
	crumbs.multimesh = multimesh
	crumbs.material_override = _material("glass_crumbs", Color(0.78, 0.86, 0.86, 0.7), 0.0, 0.08, true)
	crumbs.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	return crumbs


static func _paint_material(paint: Color, metallic: float) -> Material:
	return _material("paint_%s_%.2f" % [paint.to_html(false), metallic], paint, metallic, 0.32)


static func _material(key: String, colour: Color, metallic: float, roughness: float, transparent := false) -> StandardMaterial3D:
	if _materials.has(key):
		return _materials[key] as StandardMaterial3D
	var material := StandardMaterial3D.new()
	material.albedo_color = colour
	material.metallic = metallic
	material.roughness = roughness
	material.cull_mode = BaseMaterial3D.CULL_DISABLED
	if transparent:
		material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		material.metallic_specular = 0.9
	_materials[key] = material
	return material
