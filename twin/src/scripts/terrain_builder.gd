extends Node3D

## The land around and under the city, made with Terrain3D (the GDExtension by Tokisan Games, MIT) from real data
## (scripts/build_terrain.py): SRTM elevation, and the real shapes of the Lac de Tunis, the Sebkhet Sejoumi, the parks and
## the Belvedere hill from OpenStreetMap. The city stands on a flat platform at y = 0, so everything in it keeps its
## height; the land is blended into the platform outside the city. Six ground textures (dry scrub, earth, rock, sand,
## paving, park grass) are painted by the control map. Outside the city the built-up ground is filled with a distant
## skyline of simple blocks, and the scrub and parks are planted with trees.

const TERRAIN_DIR := "res://terrain/"
const GROUNDS := ["scrub", "earth", "rock", "sand", "paving", "park"]
const UV_SCALES := [0.11, 0.1, 0.08, 0.1, 0.13, 0.11]
const SCRUB := 0
const EARTH := 1
const ROCK := 2
const SAND := 3
const PAVING := 4
const PARK := 5
const TREE_SPACING := 22.0
const BLOCK_PITCH := 27.0
## The streets of the Ville Nouvelle run a little off the axes; the distant blocks follow them.
const BLOCK_YAW := -0.14

var terrain: Terrain3D
var water: MeshInstance3D
var meta: Dictionary = {}
var tree_count := 0
var block_count := 0
var _control: Image
var _rng := RandomNumberGenerator.new()


func land_height(x: float, z: float) -> float:
	## The ground height at a world position (NAN outside the terrain or before it exists).
	if terrain == null or meta.is_empty():
		return NAN
	var half := float(meta.extent) * 0.5
	if absf(x) > half - 4.0 or absf(z) > half - 4.0:
		return NAN
	return terrain.data.get_height(Vector3(x, 0.0, z))


func is_land(x: float, z: float, margin: float = 0.6) -> bool:
	## Whether a world position is dry ground (above the lake's surface by ``margin``).
	var height := land_height(x, z)
	return not is_nan(height) and height > float(meta.water_level) + margin


func _ready() -> void:
	name = "Terrain"
	add_to_group("terrain_world")
	if not ClassDB.class_exists("Terrain3D"):
		push_error("Terrain3D is not available (addons/terrain_3d): the land around the city is not built")
		return
	meta = JSON.parse_string(FileAccess.get_file_as_string(TERRAIN_DIR + "terrain.json")) as Dictionary
	_rng.seed = 90210
	var started := Time.get_ticks_msec()
	terrain = Terrain3D.new()
	terrain.name = "Terrain3D"
	terrain.set_collision_mode(Terrain3DCollision.DISABLED)
	add_child(terrain)
	terrain.region_size = Terrain3D.SIZE_1024
	terrain.vertex_spacing = float(meta.spacing)
	_assign_textures()
	_import_maps()
	_build_water()
	_plant_trees()
	print("TERRAIN built in ", Time.get_ticks_msec() - started, " ms: ", terrain.data.get_region_count(), " regions, ", tree_count, " trees, ", block_count, " distant blocks, water at y=", meta.water_level)


func _texture(path: String) -> ImageTexture:
	var image := Image.load_from_file(path)
	image.generate_mipmaps()
	return ImageTexture.create_from_image(image)


func _assign_textures() -> void:
	for index in GROUNDS.size():
		var ground := str(GROUNDS[index])
		var asset := Terrain3DTextureAsset.new()
		asset.name = ground.capitalize()
		asset.albedo_texture = _texture(ProjectSettings.globalize_path(TERRAIN_DIR + "%s_alb.png" % ground))
		asset.normal_texture = _texture(ProjectSettings.globalize_path(TERRAIN_DIR + "%s_nrm.png" % ground))
		asset.uv_scale = float(UV_SCALES[index])
		asset.normal_depth = 0.55
		asset.detiling_rotation = 0.15
		asset.detiling_shift = 0.1
		terrain.assets.set_texture_asset(index, asset)
	terrain.material.world_background = Terrain3DMaterial.NONE
	terrain.material.auto_shader_enabled = false
	# Two texture scales and a slow colour variation break up the repeating of a 1 k texture over kilometres.
	terrain.material.dual_scaling_enabled = true
	terrain.material.macro_variation_enabled = true
	# Slow warm and cool drifts of the ground colour over hundreds of metres: land is never one flat tone.
	terrain.material.set_shader_param("macro_variation1", Color(1.06, 1.03, 0.95))
	terrain.material.set_shader_param("macro_variation2", Color(0.93, 0.98, 1.04))
	terrain.material.set_shader_param("noise1_scale", 0.04)
	terrain.material.set_shader_param("noise2_scale", 0.011)
	terrain.material.set_shader_param("height_blending", false)
	terrain.material.set_shader_param("blend_sharpness", 0.25)


func _raw_image(file_name: String, samples: int) -> Image:
	var compressed := FileAccess.get_file_as_bytes(TERRAIN_DIR + file_name)
	var bytes := compressed.decompress_dynamic(-1, FileAccess.COMPRESSION_GZIP)
	return Image.create_from_data(samples, samples, false, Image.FORMAT_RF, bytes)


func _import_maps() -> void:
	var samples := int(meta.samples)
	var heights := _raw_image("height.f32.gz", samples)
	_control = _raw_image("control.u32.gz", samples)
	var extent := float(meta.extent)
	terrain.data.import_images([heights, _control, null], Vector3(-extent * 0.5, 0.0, -extent * 0.5), 0.0, 1.0)


func ground_at(x: float, z: float) -> int:
	## The ground texture id painted at a world position.
	var extent := float(meta.extent)
	var samples := int(meta.samples)
	var px := clampi(int((x + extent * 0.5) / extent * float(samples)), 0, samples - 1)
	var py := clampi(int((z + extent * 0.5) / extent * float(samples)), 0, samples - 1)
	return Terrain3DUtil.get_base(Terrain3DUtil.as_uint(_control.get_pixel(px, py).r))


func _build_water() -> void:
	water = MeshInstance3D.new()
	water.name = "LakeWater"
	var plane := PlaneMesh.new()
	plane.size = Vector2(float(meta.extent) * 12.0, float(meta.extent) * 12.0)
	var ripple_noise := FastNoiseLite.new()
	ripple_noise.noise_type = FastNoiseLite.TYPE_SIMPLEX_SMOOTH
	ripple_noise.frequency = 0.012
	ripple_noise.fractal_octaves = 3
	var ripples := NoiseTexture2D.new()
	ripples.noise = ripple_noise
	ripples.width = 512
	ripples.height = 512
	ripples.seamless = true
	ripples.as_normal_map = true
	ripples.bump_strength = 3.0
	var material := ShaderMaterial.new()
	material.shader = load("res://shaders/lake_water.gdshader") as Shader
	material.set_shader_parameter("ripples", ripples)
	plane.material = material
	water.mesh = plane
	water.position = Vector3(0.0, float(meta.water_level), 0.0)
	water.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(water)


func _outside_platform(x: float, z: float, margin: float) -> bool:
	var platform: Array = meta.platform_half
	return absf(x) > float(platform[0]) + margin or absf(z) > float(platform[1]) + margin


func _plant_trees() -> void:
	## Sparse shrubs on the scrub and earth, denser trees in the parks and on the hill. The Terrain3D instancer draws them.
	# Four procedural broadleaf variants (see VegetationMeshes), drawn by the instancer in one batch each.
	for variant in VegetationMeshes.VARIANTS:
		var holder := MeshInstance3D.new()
		holder.mesh = VegetationMeshes.mesh_for("broadleaf", variant)
		var packed := PackedScene.new()
		packed.pack(holder)
		holder.free()
		var mesh_asset := Terrain3DMeshAsset.new()
		mesh_asset.name = "Tree%d" % variant
		mesh_asset.scene_file = packed
		mesh_asset.height_offset = 0.0
		mesh_asset.cast_shadows = RenderingServer.SHADOW_CASTING_SETTING_OFF
		terrain.assets.set_mesh_asset(variant, mesh_asset)
	var transforms: Array = [[], [], [], []]
	var half := float(meta.extent) * 0.5 - 60.0
	var x := -half
	while x < half:
		var z := -half
		while z < half:
			var px := x + _rng.randf_range(-8.0, 8.0)
			var pz := z + _rng.randf_range(-8.0, 8.0)
			z += TREE_SPACING
			if not _outside_platform(px, pz, 40.0):
				continue
			var ground := ground_at(px, pz)
			var chance := 0.0
			match ground:
				SCRUB:
					chance = 0.012
				EARTH:
					chance = 0.01
				PARK:
					chance = 0.2
			if chance <= 0.0 or _rng.randf() > chance:
				continue
			var height := terrain.data.get_height(Vector3(px, 0.0, pz))
			if is_nan(height) or height < float(meta.water_level) + 0.6:
				continue
			var scale := _rng.randf_range(0.8, 1.5)
			var basis := Basis(Vector3.UP, _rng.randf() * TAU).scaled(Vector3.ONE * scale)
			(transforms[_rng.randi() % 4] as Array).append(Transform3D(basis, Vector3(px, height, pz)))
			tree_count += 1
		x += TREE_SPACING
	for variant in 4:
		var group: Array[Transform3D] = []
		group.assign(transforms[variant])
		if not group.is_empty():
			terrain.instancer.add_transforms(variant, group)


func _build_skyline() -> void:
	## The city goes on beyond the part that is simulated: blocks of buildings on the built-up ground outside the map, in
	## irregular rows (some plots empty, the streets not on a strict lattice).
	var multimesh := MultiMesh.new()
	multimesh.transform_format = MultiMesh.TRANSFORM_3D
	multimesh.use_colors = true
	var box := BoxMesh.new()
	box.size = Vector3.ONE
	multimesh.mesh = box
	var palette := [Color(0.72, 0.68, 0.6), Color(0.8, 0.76, 0.7), Color(0.64, 0.58, 0.52), Color(0.76, 0.6, 0.47), Color(0.68, 0.68, 0.68), Color(0.82, 0.8, 0.76), Color(0.6, 0.55, 0.5)]
	var placed: Array = []
	var half := float(meta.extent) * 0.5 - 80.0
	var steps := int(half * 2.0 / BLOCK_PITCH)
	for ix in steps:
		for iz in steps:
			# Streets: every fourth or fifth row and column, shifted by a hash so they do not form one lattice.
			if (ix + int(iz / 9)) % 4 == 3 or (iz + int(ix / 11)) % 5 == 4:
				continue
			var yaw := BLOCK_YAW + sin(float(ix) * 0.05 + float(iz) * 0.03) * 0.08
			var rotation := Basis(Vector3.UP, yaw)
			var local := Vector3(-half + float(ix) * BLOCK_PITCH + _rng.randf_range(-4.0, 4.0), 0.0, -half + float(iz) * BLOCK_PITCH + _rng.randf_range(-4.0, 4.0))
			var position := Basis(Vector3.UP, BLOCK_YAW) * local
			if not _outside_platform(position.x, position.z, 30.0) or absf(position.x) > half or absf(position.z) > half:
				continue
			if ground_at(position.x, position.z) != PAVING or _rng.randf() < 0.08:
				continue
			var height := terrain.data.get_height(position)
			if is_nan(height) or height < float(meta.water_level) + 0.8:
				continue
			var distance := Vector2(position.x, position.z).length()
			var tall := clampf(1.0 - distance / 2600.0, 0.0, 1.0)
			var building_height := _rng.randf_range(6.0, 12.0) + tall * _rng.randf_range(0.0, 24.0) * _rng.randf()
			var footprint := Vector3(_rng.randf_range(20.0, 28.0), building_height, _rng.randf_range(20.0, 27.0))
			placed.append([Transform3D(rotation.scaled(footprint), position + Vector3(0.0, height + building_height * 0.5 - 0.3, 0.0)), palette[_rng.randi() % palette.size()]])
	multimesh.instance_count = placed.size()
	for index in placed.size():
		multimesh.set_instance_transform(index, placed[index][0])
		multimesh.set_instance_color(index, placed[index][1])
	block_count = placed.size()
	var instance := MultiMeshInstance3D.new()
	instance.name = "DistantCity"
	instance.multimesh = multimesh
	var material := StandardMaterial3D.new()
	material.vertex_color_use_as_albedo = true
	material.roughness = 1.0
	instance.material_override = material
	instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	add_child(instance)
