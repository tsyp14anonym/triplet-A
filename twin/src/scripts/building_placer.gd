class_name BuildingPlacer
extends RefCounted

## Chooses a building model, scale and turn for every lot of the CityLayout, and the sites of the emergency
## facilities. The result is the same on every run, and is shared by the central blocks and the outer districts.
##
## Each model keeps the size it had in the original city (``scale``); a lot only stretches it between ``MIN_FACTOR``
## and ``MAX_FACTOR`` of that, so every building still looks like its model.

const GROUND := 0.12
const MIN_FACTOR := 0.55
const MAX_FACTOR := 1.9
const FILL := 0.94
const MODELS := [
	{"key": "house", "path": "res://assets/poly_pizza/city_pack/House with driveway.glb", "scale": 0.988, "kind": "low"},
	{"key": "townhouse", "path": "res://assets/poly_pizza/city_pack/Town House.glb", "scale": 3.0, "kind": "low"},
	{"key": "office", "path": "res://assets/poly_pizza/city_pack/Building.glb", "scale": 4.6, "kind": "low"},
	{"key": "brown", "path": "res://assets/poly_pizza/city_props/Brown Building.glb", "scale": 9.0, "kind": "low"},
	{"key": "pizza", "path": "res://assets/poly_pizza/city_props/Pizza Corner.glb", "scale": 10.0, "kind": "low"},
	{"key": "green", "path": "res://assets/poly_pizza/city_props/Building Green.glb", "scale": 6.5, "kind": "mid"},
	{"key": "red", "path": "res://assets/poly_pizza/city_props/Building Red.glb", "scale": 6.5, "kind": "mid"},
	{"key": "corner", "path": "res://assets/poly_pizza/city_props/Building Red Corner.glb", "scale": 11.0, "kind": "mid"},
	{"key": "big", "path": "res://assets/poly_pizza/city_props/Big Building.glb", "scale": 6.5, "kind": "mid"},
	{"key": "large_a", "path": "res://assets/poly_pizza/city_pack/Large Building.glb", "scale": 8.5, "kind": "mid"},
	{"key": "large_b", "path": "res://assets/poly_pizza/city_pack/Large Building-ppwtREejXg.glb", "scale": 8.8, "kind": "mid"},
	{"key": "apartment", "path": "res://assets/poly_pizza/city_pack/Apartment building.glb", "scale": 1.55, "kind": "mid"},
	{"key": "hotel", "path": "res://assets/poly_pizza/city_pack/Hotel Building.glb", "scale": 4.35, "kind": "mid"},
	{"key": "skyscraper", "path": "res://assets/poly_pizza/city_pack/Skyscraper.glb", "scale": 1.55, "kind": "high"},
	{"key": "hospital", "path": "res://assets/poly_pizza/city_pack/Hospital.glb", "scale": 0.042, "kind": "special"},
]
const ZONE_KINDS := {
	"medina": ["low"],
	"outer": ["low", "low", "mid"],
	"mid": ["low", "mid", "mid"],
	"centre": ["mid", "high"],
}
## Models that read as New York brick or tourist landmarks, not as the white and cream rendered blocks of a Tunis district.
const NOT_TUNISIAN := []
static var _cached: Array = []
static var _models: Dictionary = {}
static var _ready_flag := false


static func assignments() -> Array:
	if not _ready_flag:
		_ready_flag = true
		_measure_models()
		_cached = _assign(CityLayout.get_layout())
	return _cached


static func reset() -> void:
	_ready_flag = false
	_cached = []
	_models = {}


static func model_scene(key: String) -> PackedScene:
	return (_models.get(key, {}) as Dictionary).get("scene", null) as PackedScene


# -- measuring --------------------------------------------------------------------------------------------------------
static func _aabb_of(node: Node, to_root: Transform3D) -> AABB:
	var result := AABB()
	var found := false
	if node is MeshInstance3D and (node as MeshInstance3D).mesh != null:
		result = to_root * (node as MeshInstance3D).mesh.get_aabb()
		found = true
	for child in node.get_children():
		var child_transform := to_root
		if child is Node3D:
			child_transform = to_root * (child as Node3D).transform
		var child_box := _aabb_of(child, child_transform)
		if child_box.size != Vector3.ZERO:
			result = child_box if not found else result.merge(child_box)
			found = true
	return result if found else AABB()


static func _measure_models() -> void:
	for entry in MODELS:
		var scene := load(entry.path) as PackedScene
		if scene == null:
			push_error("Building model missing: %s" % entry.path)
			continue
		var instance := scene.instantiate()
		var box := _aabb_of(instance, Transform3D.IDENTITY)
		_natural_materials(instance)
		instance.free()
		_models[entry.key] = {"scene": scene, "path": entry.path, "scale": float(entry.scale), "kind": str(entry.kind), "aabb": box}


## The weathering pass doubles the building draw work for a subtle gain; off unless the machine has room to spare.
const WEATHERING_PASS := false
const FOOT_RAMP := true
static var _weathering: ShaderMaterial


static func _darken_foot(mesh: Mesh) -> void:
	## Walls are darker at the foot (dirt, damp, the street's bounce light missing) and lighter toward the roof: a vertex colour
	## ramp from the lowest to the highest point of the model, costing nothing at run time.
	var array_mesh := mesh as ArrayMesh
	if array_mesh == null or array_mesh.has_meta("foot_darkened"):
		return
	array_mesh.set_meta("foot_darkened", true)
	var surfaces: Array = []
	var low := INF
	var high := -INF
	for surface in array_mesh.get_surface_count():
		var arrays := array_mesh.surface_get_arrays(surface)
		var vertices := arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array
		for vertex in vertices:
			low = minf(low, vertex.y)
			high = maxf(high, vertex.y)
		surfaces.append([arrays, array_mesh.surface_get_material(surface), array_mesh.surface_get_format(surface)])
	if high - low < 0.01:
		return
	array_mesh.clear_surfaces()
	for entry in surfaces:
		var arrays: Array = entry[0]
		var vertices := arrays[Mesh.ARRAY_VERTEX] as PackedVector3Array
		var colours := PackedColorArray()
		colours.resize(vertices.size())
		for index in vertices.size():
			var t := clampf((vertices[index].y - low) / (high - low), 0.0, 1.0)
			var f := lerpf(0.7, 1.0, sqrt(t))
			colours[index] = Color(f, f * 0.985, f * 0.95, 1.0)
		arrays[Mesh.ARRAY_COLOR] = colours
		array_mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
		array_mesh.surface_set_material(array_mesh.get_surface_count() - 1, entry[1])


static func _natural_materials(node: Node) -> void:
	## The models are flat toy paint. Each material of a model is made a little more like a built surface, once (the
	## materials are shared by all its instances): saturation eased down toward masonry and render, a matte finish, and a
	## weathering pass on top (shaders/building_weathering.gdshader) so walls carry dirt at the foot and streaks.
	if _weathering == null:
		_weathering = ShaderMaterial.new()
		_weathering.shader = load("res://shaders/building_weathering.gdshader")
	if node is MeshInstance3D and (node as MeshInstance3D).mesh != null:
		var mesh := (node as MeshInstance3D).mesh
		for surface in mesh.get_surface_count():
			var material := mesh.surface_get_material(surface) as StandardMaterial3D
			if material == null or material.has_meta("natural"):
				continue
			material.set_meta("natural", true)
			var c := material.albedo_color
			var grey := c.r * 0.3 + c.g * 0.59 + c.b * 0.11
			material.albedo_color = c.lerp(Color(grey, grey, grey), 0.22) * Color(0.94, 0.94, 0.93)
			if grey < 0.1:
				# Pure black roofs (the villa's) are lifted to dark slate: nothing in daylight is ink.
				material.albedo_color = Color(0.27, 0.26, 0.26)
			material.roughness = maxf(material.roughness, 0.82)
			material.metallic_specular = minf(material.metallic_specular, 0.3)
			if WEATHERING_PASS and material.next_pass == null:
				material.next_pass = _weathering
			if FOOT_RAMP:
				material.vertex_color_use_as_albedo = true
		if FOOT_RAMP:
			_darken_foot(mesh)
	for child in node.get_children():
		_natural_materials(child)


# -- choosing ---------------------------------------------------------------------------------------------------------
static func cell_of(p: Vector2, map: NetMap) -> Vector2i:
	var cell := Vector2(map.size.x / 8.0, map.size.y / 8.0)
	return Vector2i(clampi(floori((p.x + map.half.x) / cell.x), 0, 7), clampi(floori((p.y + map.half.y) / cell.y), 0, 7))


static func is_core_cell(cell: Vector2i) -> bool:
	return cell.x >= 2 and cell.x <= 5 and cell.y >= 2 and cell.y <= 5


static func _fit(key: String, width: float, depth: float, target_height: float, quarter_turn: bool) -> Dictionary:
	var model: Dictionary = _models[key]
	var box: AABB = model.aabb
	var natural: float = model.scale
	var size_x := box.size.x * natural
	var size_z := box.size.z * natural
	if quarter_turn:
		var swap := size_x
		size_x = size_z
		size_z = swap
	if size_x <= 0.01 or size_z <= 0.01:
		return {}
	var factor := minf(width * FILL / size_x, depth * FILL / size_z)
	factor = minf(factor, MAX_FACTOR)
	if factor < MIN_FACTOR:
		return {}
	var height := box.size.y * natural * factor
	var fill := (size_x * factor * size_z * factor) / (width * depth)
	var score := absf(log(maxf(height, 1.0) / maxf(target_height, 1.0))) + (1.0 - minf(fill, 1.0)) * 1.1 + absf(log(factor)) * 0.35
	return {"factor": factor, "height": height, "score": score}


static func _place(lot: Dictionary, key: String, rng: RandomNumberGenerator) -> Dictionary:
	var width: float = lot.width
	var depth: float = lot.depth
	var best := {}
	var options: Array = []
	for quarter_turn in [false, true]:
		var fit := _fit(key, width, depth, float(lot.height), quarter_turn)
		if not fit.is_empty():
			fit["quarter_turn"] = quarter_turn
			options.append(fit)
	for option in options:
		if best.is_empty() or float(option.score) < float(best.score):
			best = option
	if best.is_empty():
		return {}
	var model: Dictionary = _models[key]
	var box: AABB = model.aabb
	var scale: float = float(model.scale) * float(best.factor)
	# A quarter turn plus a half turn of choice: the model's door can face either way along its long axis.
	var turns := (1 if bool(best.quarter_turn) else 0) + (2 if rng.randf() < 0.5 else 0)
	var yaw := float(lot.yaw) + float(turns) * PI * 0.5
	var centre_local := box.position + box.size * 0.5
	var offset := Basis(Vector3.UP, yaw) * Vector3(centre_local.x * scale, 0.0, centre_local.z * scale)
	var lot_pos: Vector2 = lot.pos
	var position := Vector3(lot_pos.x - offset.x, GROUND - box.position.y * scale, lot_pos.y - offset.z)
	return {"key": key, "scale": scale, "yaw": yaw, "position": position, "height": box.size.y * scale, "score": float(best.score)}


static func _choose_key(lot: Dictionary, rng: RandomNumberGenerator) -> String:
	var kinds: Array = ZONE_KINDS.get(str(lot.zone), ["low"])
	var scored: Array = []
	for entry in MODELS:
		var key := str(entry.key)
		if not _models.has(key) or str(entry.kind) == "special":
			continue
		if not kinds.has(str(entry.kind)) or key in NOT_TUNISIAN:
			continue
		var placed := _place(lot, key, rng)
		if not placed.is_empty():
			scored.append([float(placed.score), key])
	if scored.is_empty():
		return ""
	scored.sort_custom(func(a, b): return a[0] < b[0])
	var top := mini(3, scored.size())
	var pick := 0
	var roll := rng.randf()
	if top > 1 and roll > 0.55:
		pick = 1
	if top > 2 and roll > 0.88:
		pick = 2
	return str(scored[pick][1])


static func _assign(layout: CityLayout) -> Array:
	var rng := RandomNumberGenerator.new()
	rng.seed = CityLayout.SEED + 7
	var map := layout.map
	var result: Array = []
	for index in layout.lots.size():
		var lot: Dictionary = layout.lots[index]
		if bool(lot.get("reserved", false)):
			continue
		var facility_id := str(lot.get("facility", ""))
		var key_chance: float = {"centre": 0.16, "mid": 0.1, "outer": 0.07, "medina": 0.0}.get(str(lot.zone), 0.08)
		var infill: bool = false
		var placed := {}
		if infill:
			# Plain blocks are built from the lot itself (see _spawn_block): no model to fit.
			placed = {"key": "block", "scale": 1.0, "yaw": float(lot.yaw), "height": float(lot.height), "position": Vector3((lot.pos as Vector2).x, GROUND, (lot.pos as Vector2).y)}
		else:
			var key := str(lot.model) if facility_id != "" else _choose_key(lot, rng)
			if key.is_empty() or not _models.has(key):
				infill = true
				placed = {"key": "block", "scale": 1.0, "yaw": float(lot.yaw), "height": float(lot.height), "position": Vector3((lot.pos as Vector2).x, GROUND, (lot.pos as Vector2).y)}
			else:
				placed = _place(lot, key, rng)
				if placed.is_empty():
					infill = true
					placed = {"key": "block", "scale": 1.0, "yaw": float(lot.yaw), "height": float(lot.height), "position": Vector3((lot.pos as Vector2).x, GROUND, (lot.pos as Vector2).y)}
		placed["lot"] = index
		placed["zone"] = lot.zone
		placed["cell"] = cell_of(lot.pos, map)
		placed["facility"] = facility_id
		placed["infill"] = infill
		placed["path"] = "" if infill else (_models[str(placed.key)] as Dictionary).path
		result.append(placed)
	return result


# -- instancing -------------------------------------------------------------------------------------------------------
static func spawn(assign: Dictionary, parent: Node3D, group: String, index: int, prefix: String) -> Node3D:
	## Instance the chosen model under ``parent`` (a block positioned at its cell centre, not rotated).
	if bool(assign.infill):
		return _spawn_block(assign, parent, group, index, prefix)
	var scene := model_scene(str(assign.key))
	if scene == null:
		return null
	var node := scene.instantiate() as Node3D
	node.name = "%s_%03d" % [prefix, index]
	node.add_to_group(group)
	parent.add_child(node)
	node.position = (assign.position as Vector3) - parent.position
	node.rotation = Vector3(0.0, float(assign.yaw), 0.0)
	node.scale = Vector3.ONE * float(assign.scale)
	_add_contact_shade(assign, parent, index)
	node.set_meta("model_family", "external_poly_pizza")
	node.set_meta("building_index", index)
	node.set_meta("zone", str(assign.zone))
	node.set_meta("lot", int(assign.lot))
	if str(assign.facility) != "":
		node.set_meta("facility", str(assign.facility))
	if bool(assign.infill):
		node.set_meta("infill", true)
	return node


static var _shade_mesh: PlaneMesh
static var _shade_material: StandardMaterial3D


static func _add_contact_shade(assign: Dictionary, parent: Node3D, index: int) -> void:
	## A soft dark pool on the ground around every building: the shade a real building throws on the ground even where the
	## sun is not (ambient occlusion at its foot).
	if _shade_material == null:
		var gradient := Gradient.new()
		gradient.offsets = PackedFloat32Array([0.0, 0.5, 1.0])
		gradient.colors = PackedColorArray([Color(0, 0, 0, 0.5), Color(0, 0, 0, 0.32), Color(0, 0, 0, 0.0)])
		var texture := GradientTexture2D.new()
		texture.gradient = gradient
		texture.fill = GradientTexture2D.FILL_RADIAL
		texture.fill_from = Vector2(0.5, 0.5)
		texture.fill_to = Vector2(1.0, 0.5)
		texture.width = 128
		texture.height = 128
		_shade_material = StandardMaterial3D.new()
		_shade_material.albedo_texture = texture
		_shade_material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		_shade_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		_shade_material.cull_mode = BaseMaterial3D.CULL_DISABLED
		_shade_mesh = PlaneMesh.new()
		_shade_mesh.size = Vector2.ONE
	var lot: Dictionary = CityLayout.get_layout().lots[int(assign.lot)]
	var shade := MeshInstance3D.new()
	shade.name = "ContactShade_%03d" % index
	shade.mesh = _shade_mesh
	shade.material_override = _shade_material
	shade.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	shade.add_to_group("ground_shade")
	parent.add_child(shade)
	var lot_pos: Vector2 = lot.pos
	shade.position = Vector3(lot_pos.x, GROUND + 0.03, lot_pos.y) - parent.position
	shade.rotation = Vector3(0.0, float(lot.yaw), 0.0)
	shade.scale = Vector3(float(lot.width) + 9.0, 1.0, float(lot.depth) + 9.0)


static func cell_centre(cell: Vector2i, map: NetMap) -> Vector3:
	var size := Vector2(map.size.x / 8.0, map.size.y / 8.0)
	return Vector3(-map.half.x + (float(cell.x) + 0.5) * size.x, 0.0, -map.half.y + (float(cell.y) + 0.5) * size.y)


static func spawn_trees(layout: CityLayout, parent_for_cell: Callable) -> int:
	## One procedural tree per layout tree (see VegetationMeshes), under the block its cell belongs to
	## (``parent_for_cell(cell) -> Node3D``).
	var count := 0
	for tree in layout.trees:
		var p: Vector2 = tree.pos
		var cell := cell_of(p, layout.map)
		var parent: Node3D = parent_for_cell.call(cell)
		if parent == null:
			continue
		var node := MeshInstance3D.new()
		count += 1
		node.name = "Tree_%03d" % count
		node.mesh = VegetationMeshes.mesh_for(str(tree.get("kind", "broadleaf")), int(hash(p)))
		node.add_to_group("city_trees")
		parent.add_child(node)
		node.position = Vector3(p.x, GROUND, p.y) - parent.position
		node.rotation = Vector3(0.0, float(tree.yaw), 0.0)
		node.scale = Vector3.ONE * float(tree.scale)
	return count


static var _facade_material: ShaderMaterial
static var _block_mesh: BoxMesh
const FACADE_COLOURS := {
	"medina": [Color(0.95, 0.94, 0.91), Color(0.93, 0.9, 0.84), Color(0.9, 0.84, 0.72)],
	"outer": [Color(0.96, 0.95, 0.92), Color(0.93, 0.89, 0.8), Color(0.9, 0.83, 0.7), Color(0.88, 0.9, 0.9), Color(0.94, 0.86, 0.76)],
	"mid": [Color(0.96, 0.95, 0.93), Color(0.94, 0.9, 0.82), Color(0.9, 0.85, 0.74), Color(0.86, 0.89, 0.91), Color(0.93, 0.84, 0.74)],
	"centre": [Color(0.95, 0.95, 0.94), Color(0.9, 0.9, 0.9), Color(0.84, 0.88, 0.92), Color(0.93, 0.9, 0.82)],
}


static func _facade_mesh(width: float, height: float, depth: float, tint: Color, flags: float) -> ArrayMesh:
	## A box with the four walls and the roof, its vertices in metres around the building's centre; the facade shader reads the
	## wall colour, flags and wall coordinates from the vertex attributes (see shaders/facade.gdshader).
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var colour := Color(tint.r, tint.g, tint.b, flags)
	var hw := width * 0.5
	var hh := height * 0.5
	var hd := depth * 0.5
	# Walls: bottom-left corner, along-wall direction, outward normal, wall length. Seen from outside, left to right.
	var walls := [
		[Vector3(-hw, -hh, hd), Vector3(1, 0, 0), Vector3(0, 0, 1), width],
		[Vector3(hw, -hh, hd), Vector3(0, 0, -1), Vector3(1, 0, 0), depth],
		[Vector3(hw, -hh, -hd), Vector3(-1, 0, 0), Vector3(0, 0, -1), width],
		[Vector3(-hw, -hh, -hd), Vector3(0, 0, 1), Vector3(-1, 0, 0), depth],
	]
	for wall in walls:
		var origin: Vector3 = wall[0]
		var along: Vector3 = wall[1]
		var length: float = wall[3]
		var corners := [origin, origin + along * length, origin + along * length + Vector3(0, height, 0), origin + Vector3(0, height, 0)]
		var coords := [Vector2(0, 0), Vector2(length, 0), Vector2(length, height), Vector2(0, height)]
		for index in [0, 3, 2, 0, 2, 1]:
			tool.set_color(colour)
			tool.set_normal(wall[2])
			tool.set_uv(coords[index])
			tool.set_uv2(Vector2(length, height))
			tool.add_vertex(corners[index])
	var roof := [Vector3(-hw, hh, hd), Vector3(hw, hh, hd), Vector3(hw, hh, -hd), Vector3(-hw, hh, -hd)]
	var roof_uv := [Vector2(0, depth), Vector2(width, depth), Vector2(width, 0), Vector2(0, 0)]
	for index in [0, 3, 2, 0, 2, 1]:
		tool.set_color(colour)
		tool.set_normal(Vector3.UP)
		tool.set_uv(roof_uv[index])
		tool.set_uv2(Vector2(width, depth))
		tool.add_vertex(roof[index])
	return tool.commit()


static func _spawn_block(assign: Dictionary, parent: Node3D, group: String, index: int, prefix: String) -> Node3D:
	## A plain rendered block with a window grid (shaders/facade.gdshader) standing exactly on its lot.
	if _facade_material == null:
		_facade_material = ShaderMaterial.new()
		_facade_material.shader = load("res://shaders/facade.gdshader")
		_block_mesh = BoxMesh.new()
		_block_mesh.size = Vector3.ONE
	var layout := CityLayout.get_layout()
	var lot: Dictionary = layout.lots[int(assign.lot)]
	var zone := str(lot.zone)
	var palette: Array = FACADE_COLOURS.get(zone, FACADE_COLOURS.outer)
	var seed_value := int(hash("%d:%s" % [int(assign.lot), zone]))
	var width: float = float(lot.width) * 0.98
	var depth: float = float(lot.depth) * 0.98
	var storeys := clampi(int(round(float(lot.height) / 3.2)), 3, 10)
	var height := 4.1 + 3.15 * float(storeys - 1) + 0.5
	var colour: Color = palette[posmod(seed_value, palette.size())]
	var tint := colour.darkened(float(posmod(seed_value / 7, 6)) * 0.012)
	var tall := storeys >= 6 and zone in ["centre", "mid"] and posmod(seed_value / 3, 20) < 3
	var node := MeshInstance3D.new()
	node.name = "%s_%03d" % [prefix, index]
	node.mesh = _facade_mesh(width, height, depth, tint, (0.5 if tall else 0.0) + float(posmod(seed_value, 199)) / 200.0 * 0.49)
	node.material_override = _facade_material
	node.add_to_group(group)
	parent.add_child(node)
	var lot_pos: Vector2 = lot.pos
	node.position = Vector3(lot_pos.x, GROUND + height * 0.5, lot_pos.y) - parent.position
	node.rotation = Vector3(0.0, float(lot.yaw), 0.0)
	node.set_meta("model_family", "procedural_block")
	node.set_meta("building_index", index)
	node.set_meta("zone", zone)
	node.set_meta("lot", int(assign.lot))
	node.set_meta("infill", true)
	return node
