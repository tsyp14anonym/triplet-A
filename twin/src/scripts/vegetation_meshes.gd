class_name VegetationMeshes
extends RefCounted

## Trees made in code: a tapering trunk and a crown of leaf-cluster cards (broadleaf), or a ringed curved trunk and a head of
## arching fronds (palm). The leaf textures are drawn by scripts/make_vegetation_textures.py. Each kind comes in a few
## variants; the meshes and their two materials are shared by every tree, so the static batcher merges the trees of a chunk
## into two draw calls.

const LEAF_TEXTURE := "res://assets/vegetation/leaf_cluster.png"
const FROND_TEXTURE := "res://assets/vegetation/palm_frond.png"
const VARIANTS := 4

static var _meshes: Dictionary = {}
static var _leaf_material: StandardMaterial3D
static var _frond_material: StandardMaterial3D
static var _bark_material: StandardMaterial3D


static func mesh_for(kind: String, variant: int) -> ArrayMesh:
	var key := "%s%d" % [kind, posmod(variant, VARIANTS)]
	if not _meshes.has(key):
		_meshes[key] = _palm(posmod(variant, VARIANTS)) if kind == "palm" else _broadleaf(posmod(variant, VARIANTS))
	return _meshes[key]


static func _materials() -> void:
	if _leaf_material != null:
		return
	_leaf_material = StandardMaterial3D.new()
	_leaf_material.albedo_texture = load(LEAF_TEXTURE) as Texture2D
	_leaf_material.vertex_color_use_as_albedo = true
	_leaf_material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA_SCISSOR
	_leaf_material.alpha_scissor_threshold = 0.45
	_leaf_material.cull_mode = BaseMaterial3D.CULL_DISABLED
	_leaf_material.roughness = 0.82
	_leaf_material.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	_leaf_material.backlight_enabled = true
	_leaf_material.backlight = Color(0.22, 0.3, 0.1)
	_frond_material = _leaf_material.duplicate() as StandardMaterial3D
	_frond_material.albedo_texture = load(FROND_TEXTURE) as Texture2D
	_bark_material = StandardMaterial3D.new()
	_bark_material.vertex_color_use_as_albedo = true
	_bark_material.roughness = 0.95


static func _trunk(tool: SurfaceTool, rings: Array, sides: int, colours: Array) -> void:
	## A tube through ``rings`` (each [centre Vector3, radius float]) with a colour per ring.
	for ring in rings.size() - 1:
		for side in sides:
			var a0 := TAU * float(side) / float(sides)
			var a1 := TAU * float(side + 1) / float(sides)
			var corners := []
			for pair in [[ring, a0], [ring, a1], [ring + 1, a1], [ring + 1, a0]]:
				var centre: Vector3 = rings[pair[0]][0]
				var radius: float = rings[pair[0]][1]
				var angle: float = pair[1]
				corners.append([centre + Vector3(cos(angle), 0.0, sin(angle)) * radius, Vector3(cos(angle), 0.0, sin(angle)), colours[pair[0]]])
			for index in [0, 2, 1, 0, 3, 2]:
				tool.set_color(corners[index][2])
				tool.set_normal(corners[index][1])
				tool.add_vertex(corners[index][0])


static func _card(tool: SurfaceTool, centre: Vector3, right: Vector3, up: Vector3, normal: Vector3, colour: Color) -> void:
	var corners := [centre - right - up, centre + right - up, centre + right + up, centre - right + up]
	var uvs := [Vector2(0, 1), Vector2(1, 1), Vector2(1, 0), Vector2(0, 0)]
	for index in [0, 2, 1, 0, 3, 2]:
		tool.set_color(colour)
		tool.set_normal(normal)
		tool.set_uv(uvs[index])
		tool.add_vertex(corners[index])


static func _broadleaf(variant: int) -> ArrayMesh:
	_materials()
	var rng := RandomNumberGenerator.new()
	rng.seed = 4100 + variant * 31
	var trunk_height := rng.randf_range(2.6, 3.4)
	var lean := Vector3(rng.randf_range(-0.25, 0.25), 0.0, rng.randf_range(-0.25, 0.25))
	var rings: Array = []
	var colours: Array = []
	for i in 6:
		var t := float(i) / 5.0
		rings.append([Vector3(0, t * trunk_height, 0) + lean * t * t, lerpf(0.26, 0.11, t) * (1.4 if i == 0 else 1.0)])
		colours.append(Color(0.16, 0.12, 0.09).lerp(Color(0.24, 0.19, 0.14), t) * (0.8 if i % 2 == 0 else 1.0))
	var bark := SurfaceTool.new()
	bark.begin(Mesh.PRIMITIVE_TRIANGLES)
	_trunk(bark, rings, 7, colours)
	# Two limbs into the crown.
	for limb in 2:
		var direction := Vector3(rng.randf_range(-1, 1), 0.0, rng.randf_range(-1, 1)).normalized()
		var base := Vector3(0, trunk_height * 0.72, 0) + lean * 0.5
		var limb_rings := [[base, 0.09], [base + direction * 0.7 + Vector3(0, 0.8, 0), 0.06], [base + direction * 1.3 + Vector3(0, 1.7, 0), 0.03]]
		_trunk(bark, limb_rings, 5, [Color(0.2, 0.15, 0.11), Color(0.22, 0.17, 0.12), Color(0.24, 0.19, 0.14)])
	var crown_centre := Vector3(0, trunk_height + 1.5, 0) + lean
	var radius := Vector3(3.2, 2.5, 3.2) * rng.randf_range(0.9, 1.15)
	var foliage := SurfaceTool.new()
	foliage.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i in 46:
		var offset := Vector3(rng.randfn(0.0, 0.5), rng.randfn(0.1, 0.5), rng.randfn(0.0, 0.5))
		offset = offset.limit_length(1.0) * radius
		var outward := (offset + Vector3(0, 0.6, 0)).normalized()
		var spin := rng.randf() * TAU
		var tangent := outward.cross(Vector3.UP)
		if tangent.length() < 0.2:
			tangent = Vector3.RIGHT
		tangent = tangent.normalized().rotated(outward, spin)
		var bitangent := outward.cross(tangent).normalized()
		var size := rng.randf_range(1.5, 2.0)
		var light := clampf(0.55 + (offset.y / radius.y) * 0.3 + rng.randf_range(-0.1, 0.12), 0.35, 1.1)
		var colour := Color(light * 0.95, light, light * 0.8)
		_card(foliage, crown_centre + offset, tangent * size, bitangent * size, outward, colour)
	var mesh := ArrayMesh.new()
	bark.commit(mesh)
	foliage.commit(mesh)
	mesh.surface_set_material(0, _bark_material)
	mesh.surface_set_material(1, _leaf_material)
	return mesh


static func _palm(variant: int) -> ArrayMesh:
	_materials()
	var rng := RandomNumberGenerator.new()
	rng.seed = 7700 + variant * 53
	var height := rng.randf_range(6.0, 8.5)
	var bend := Vector3(rng.randf_range(-1.0, 1.0), 0.0, rng.randf_range(-1.0, 1.0)).normalized() * rng.randf_range(0.5, 1.2)
	var rings: Array = []
	var colours: Array = []
	for i in 14:
		var t := float(i) / 13.0
		rings.append([Vector3(0, t * height, 0) + bend * t * t, lerpf(0.21, 0.13, t) * (1.3 if i == 0 else 1.0)])
		colours.append(Color(0.34, 0.27, 0.2) if i % 2 == 0 else Color(0.22, 0.17, 0.13))
	var bark := SurfaceTool.new()
	bark.begin(Mesh.PRIMITIVE_TRIANGLES)
	_trunk(bark, rings, 6, colours)
	var top := Vector3(0, height, 0) + bend
	var fronds := SurfaceTool.new()
	fronds.begin(Mesh.PRIMITIVE_TRIANGLES)
	var count := 15
	for i in count:
		var yaw := TAU * float(i) / float(count) + rng.randf_range(-0.15, 0.15)
		var direction := Vector3(cos(yaw), 0.0, sin(yaw))
		var side := direction.cross(Vector3.UP).normalized()
		var length := rng.randf_range(3.0, 3.8)
		var lift := rng.randf_range(0.3, 1.1)
		var width := 1.05
		var segments := 5
		var previous_centre := Vector3.ZERO
		var previous_half := 0.0
		for s in segments + 1:
			var t := float(s) / float(segments)
			var centre := top + direction * length * t + Vector3(0, lift * sin(t * PI * 0.6) * 1.5 - 1.7 * t * t, 0)
			var half := width * 0.5 * (1.0 - 0.35 * t) * sin(PI * (0.12 + 0.88 * (1.0 - t * 0.5)))
			if s > 0:
				var a := previous_centre - side * previous_half
				var b := previous_centre + side * previous_half
				var c := centre + side * half
				var d := centre - side * half
				var u0 := float(s - 1) / float(segments)
				var u1 := t
				var normal := Vector3.UP.lerp(direction, 0.35).normalized()
				var shade := 0.82 + 0.25 * (1.0 - t) + rng.randf_range(-0.05, 0.05)
				var colour := Color(shade, shade, shade * 0.85)
				for corner in [[a, Vector2(u0, 0)], [c, Vector2(u1, 1)], [b, Vector2(u0, 1)], [a, Vector2(u0, 0)], [d, Vector2(u1, 0)], [c, Vector2(u1, 1)]]:
					fronds.set_color(colour)
					fronds.set_normal(normal)
					fronds.set_uv(corner[1])
					fronds.add_vertex(corner[0])
			previous_centre = centre
			previous_half = half
	var mesh := ArrayMesh.new()
	bark.commit(mesh)
	fronds.commit(mesh)
	mesh.surface_set_material(0, _bark_material)
	mesh.surface_set_material(1, _frond_material)
	return mesh
