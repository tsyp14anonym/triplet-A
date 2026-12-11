extends RefCounted
## A building site: a fenced lot the size of a real building plot, with a two-storey house going up in the back (slab, concrete
## frame, blockwork walls with the door and windows left open, the upper floor half walled, roof trusses on top), a tower crane, scaffolding on the face towards the yard, a site cabin, stacked materials and a
## gate in the fence on the street side. The lot is drawn in the site's own frame (+Z towards the street, the gate in the middle of
## the front fence) and turned to the site's yaw, standing on the real ground height at its middle.
##
## Everything solid returns as an oriented box ({centre, half, yaw, top}) so the physics guard keeps people out of it: the fence,
## the columns, the scaffold poles, the cabin and the stacks. The slab and the yard stay open: that is where people work.

const HALF_WIDTH := 13.0               # x: the fence reaches this far to each side of the middle
const BACK := -12.0                    # z of the back fence
const FRONT := 9.0                     # z of the front fence (the gate side)
const GATE_HALF := 3.0
const FRAME_BACK := -11.0
const FRAME_FRONT := -3.0
const COLUMN_X := [-8.0, -4.0, 0.0, 4.0, 8.0]
const COLUMN_Z := [-11.0, -7.0, -3.0]
const STOREY := 3.4

const Ground := preload("res://lab/ground.gd")

static var _concrete: StandardMaterial3D
static var _steel: StandardMaterial3D
static var _timber: StandardMaterial3D
static var _wire: StandardMaterial3D
static var _cabin: StandardMaterial3D
static var _bags: StandardMaterial3D
static var _earth: StandardMaterial3D
static var _blocks: StandardMaterial3D
static var _rebar: StandardMaterial3D
static var _netting: StandardMaterial3D
static var _crane_paint: StandardMaterial3D
static var _counterweight: StandardMaterial3D
static var _mixer: StandardMaterial3D
static var _sand: StandardMaterial3D
static var _sign: StandardMaterial3D
static var _hoarding: StandardMaterial3D
static var _hoarding_band: StandardMaterial3D


## Builds the lot under `parent`; returns the solids ({centre: Vector2, half: Vector2, yaw: float, top: float}).
static func build(parent: Node3D, origin: Vector3, yaw: float) -> Array:
	_materials()
	var solids: Array = []
	var lot := Node3D.new()
	lot.name = "ConstructionLot"
	parent.add_child(lot)
	# fence: back and the two sides whole, the front with the gate left open
	_fence(lot, origin, yaw, Vector2(-HALF_WIDTH, BACK), Vector2(HALF_WIDTH, BACK), solids)
	_fence(lot, origin, yaw, Vector2(-HALF_WIDTH, BACK), Vector2(-HALF_WIDTH, FRONT), solids)
	_fence(lot, origin, yaw, Vector2(HALF_WIDTH, BACK), Vector2(HALF_WIDTH, FRONT), solids)
	_fence(lot, origin, yaw, Vector2(-HALF_WIDTH, FRONT), Vector2(-GATE_HALF, FRONT), solids)
	_fence(lot, origin, yaw, Vector2(GATE_HALF, FRONT), Vector2(HALF_WIDTH, FRONT), solids)
	# the bare earth of the yard
	_box(lot, origin, yaw, Vector3(0.0, -0.02, (BACK + FRONT) * 0.5), Vector3(HALF_WIDTH * 2.0 - 0.2, 0.05, FRONT - BACK - 0.2), _earth)
	# the house going up: a slab, two storeys of concrete frame, the ground floor walled in blockwork with its door and windows
	# left open, the upper floor walled at the back and sides only, and the roof trusses set on top
	_box(lot, origin, yaw, Vector3(0.0, 0.0, (FRAME_BACK + FRAME_FRONT) * 0.5), Vector3(17.0, 0.25, 9.0), _concrete)
	for storey in 2:
		var base := 0.25 + float(storey) * (STOREY + 0.28)
		for x in COLUMN_X:
			for z in COLUMN_Z:
				if z == COLUMN_Z[1] and absf(x) < 8.0:
					continue   # no columns in the middle of the rooms
				_box(lot, origin, yaw, Vector3(x, base, z), Vector3(0.45, STOREY, 0.45), _concrete)
				if storey == 0:
					_solid(origin, yaw, Vector2(x, z), Vector2(0.25, 0.25), 0.25 + STOREY, solids)
		_box(lot, origin, yaw, Vector3(0.0, base + STOREY, (FRAME_BACK + FRAME_FRONT) * 0.5), Vector3(17.0, 0.28, 9.0), _concrete)
		# the walls, bay by bay between the columns: front and back along x, the two ends along z
		for i in COLUMN_X.size() - 1:
			var middle_x := (float(COLUMN_X[i]) + float(COLUMN_X[i + 1])) * 0.5
			_wall(lot, origin, yaw, Vector2(middle_x, FRAME_BACK), true, base, "window", solids, storey == 0)
			if storey == 0:
				_wall(lot, origin, yaw, Vector2(middle_x, FRAME_FRONT), true, base, "door" if i == 1 else "window", solids, true)
		for i in COLUMN_Z.size() - 1:
			var middle_z := (float(COLUMN_Z[i]) + float(COLUMN_Z[i + 1])) * 0.5
			for x in [COLUMN_X[0], COLUMN_X[COLUMN_X.size() - 1]]:
				_wall(lot, origin, yaw, Vector2(float(x), middle_z), false, base, "window" if storey == 1 else "solid", solids, storey == 0)
	# roof trusses on the top slab: a rafter pair and a tie every 2 m, a ridge beam along the top
	var roof := 0.25 + 2.0 * (STOREY + 0.28)
	var span := FRAME_FRONT - FRAME_BACK
	var rise := 2.6
	var rafter := sqrt(pow(span * 0.5, 2.0) + rise * rise)
	var pitch := atan2(rise, span * 0.5)
	var x_truss := -8.0
	while x_truss <= 8.01:
		_beam(lot, origin, yaw, Vector3(x_truss, roof + rise * 0.5, FRAME_BACK + span * 0.25), Vector3(0.12, 0.18, rafter), Vector3(-pitch, 0.0, 0.0))
		_beam(lot, origin, yaw, Vector3(x_truss, roof + rise * 0.5, FRAME_FRONT - span * 0.25), Vector3(0.12, 0.18, rafter), Vector3(pitch, 0.0, 0.0))
		_box(lot, origin, yaw, Vector3(x_truss, roof + 0.1, (FRAME_BACK + FRAME_FRONT) * 0.5), Vector3(0.12, 0.15, span), _timber)
		x_truss += 2.0
	_box(lot, origin, yaw, Vector3(0.0, roof + rise - 0.1, (FRAME_BACK + FRAME_FRONT) * 0.5), Vector3(16.4, 0.2, 0.14), _timber)
	# scaffolding on the face towards the yard, three lifts high, wrapped in orange safety netting
	var face_z := FRAME_FRONT + 0.9
	var top := 2.0 * (STOREY + 0.28) + 1.2
	var x_pole := -8.5
	while x_pole <= 8.51:
		_box(lot, origin, yaw, Vector3(x_pole, 0.25, face_z), Vector3(0.07, top, 0.07), _steel)
		_solid(origin, yaw, Vector2(x_pole, face_z), Vector2(0.06, 0.06), top, solids)
		x_pole += 2.0
	var lift := 2.0
	while lift < top:
		_box(lot, origin, yaw, Vector3(0.0, 0.25 + lift, face_z), Vector3(17.2, 0.06, 0.07), _steel)
		_box(lot, origin, yaw, Vector3(0.0, 0.25 + lift - 0.5, face_z), Vector3(17.2, 0.06, 0.07), _steel)
		_box(lot, origin, yaw, Vector3(0.0, 0.25 + lift - 0.08, face_z - 0.4), Vector3(17.0, 0.05, 0.9), _timber)
		lift += 2.0
	_box(lot, origin, yaw, Vector3(0.0, 0.25 + STOREY + 0.28, face_z + 0.06), Vector3(17.2, top - STOREY - 0.28, 0.02), _netting)
	_crane(lot, origin, yaw, solids)
	# a concrete mixer and a heap of sand by the frame
	_cylinder(lot, origin, yaw, Vector3(6.5, 0.9, 1.0), 0.75, 0.55, 1.5, _mixer, Vector3(0.0, 0.0, 1.1))
	_box(lot, origin, yaw, Vector3(6.5, 0.0, 1.0), Vector3(1.2, 0.6, 1.6), _steel)
	_solid(origin, yaw, Vector2(6.5, 1.0), Vector2(0.8, 1.0), 1.8, solids)
	_cylinder(lot, origin, yaw, Vector3(2.5, 0.0, 3.5), 0.0, 1.8, 1.2, _sand, Vector3.ZERO)
	_solid(origin, yaw, Vector2(2.5, 3.5), Vector2(1.3, 1.3), 1.2, solids)
	# the site sign beside the gate, on the street side
	_box(lot, origin, yaw, Vector3(-GATE_HALF - 2.2, 0.0, FRONT + 0.25), Vector3(0.1, 1.2, 0.1), _steel)
	_box(lot, origin, yaw, Vector3(-GATE_HALF - 0.8, 0.0, FRONT + 0.25), Vector3(0.1, 1.2, 0.1), _steel)
	_box(lot, origin, yaw, Vector3(-GATE_HALF - 1.5, 1.2, FRONT + 0.25), Vector3(1.8, 1.2, 0.06), _sign)
	# the site cabin beside the gate, inside the fence
	_box(lot, origin, yaw, Vector3(9.5, 0.0, 6.0), Vector3(3.2, 2.5, 2.4), _cabin)
	_solid(origin, yaw, Vector2(9.5, 6.0), Vector2(1.6, 1.2), 2.5, solids)
	# stacked materials: cement bags and a timber pile
	for i in 3:
		_box(lot, origin, yaw, Vector3(-9.0, 0.0 + float(i) * 0.18, 4.0), Vector3(1.1, 0.18, 0.7), _bags)
	_solid(origin, yaw, Vector2(-9.0, 4.0), Vector2(0.55, 0.35), 0.6, solids)
	for i in 4:
		_box(lot, origin, yaw, Vector3(-9.0, 0.0 + float(i) * 0.1, 1.8), Vector3(3.0, 0.1, 0.25), _timber)
	_solid(origin, yaw, Vector2(-9.0, 1.8), Vector2(1.5, 0.15), 0.45, solids)
	return solids


static func _materials() -> void:
	if _concrete != null:
		return
	_concrete = StandardMaterial3D.new()
	_concrete.albedo_texture = load("res://assets/polyhaven/concrete_floor_01/concrete_floor_01_diff_1k.jpg")
	_concrete.albedo_color = Color(0.78, 0.77, 0.74)
	_concrete.uv1_triplanar = true
	_concrete.uv1_scale = Vector3(0.3, 0.3, 0.3)
	_concrete.roughness = 0.95
	_steel = StandardMaterial3D.new()
	_steel.albedo_color = Color(0.36, 0.38, 0.4)
	_steel.metallic = 0.6
	_steel.roughness = 0.5
	_timber = StandardMaterial3D.new()
	_timber.albedo_color = Color(0.55, 0.4, 0.24)
	_timber.roughness = 0.9
	_wire = StandardMaterial3D.new()
	_wire.albedo_color = Color(0.55, 0.58, 0.6, 0.28)
	_wire.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_wire.cull_mode = BaseMaterial3D.CULL_DISABLED
	_cabin = StandardMaterial3D.new()
	_cabin.albedo_color = Color(0.25, 0.4, 0.55)
	_cabin.roughness = 0.7
	_bags = StandardMaterial3D.new()
	_bags.albedo_color = Color(0.5, 0.47, 0.41)
	_bags.roughness = 1.0
	_earth = _flat(Color(0.42, 0.33, 0.24), 1.0)
	_blocks = _flat(Color(0.7, 0.66, 0.6), 0.95)
	_blocks.albedo_texture = _concrete.albedo_texture
	_blocks.uv1_triplanar = true
	_blocks.uv1_scale = Vector3(0.6, 0.6, 0.6)
	_rebar = _flat(Color(0.33, 0.2, 0.13), 0.7)
	_netting = _flat(Color(0.95, 0.42, 0.08, 0.55), 0.9)
	_netting.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	_netting.cull_mode = BaseMaterial3D.CULL_DISABLED
	_crane_paint = _flat(Color(0.96, 0.74, 0.08), 0.55)
	_counterweight = _flat(Color(0.55, 0.55, 0.52), 0.9)
	_mixer = _flat(Color(0.92, 0.45, 0.1), 0.5)
	_sand = _flat(Color(0.78, 0.66, 0.45), 1.0)
	_sign = _flat(Color(0.98, 0.82, 0.1), 0.6)
	_hoarding = _flat(Color(0.12, 0.36, 0.55), 0.8)
	_hoarding_band = _flat(Color(0.96, 0.96, 0.94), 0.8)


static func _flat(colour: Color, roughness: float) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = colour
	material.roughness = roughness
	return material


static func _wall(parent: Node3D, origin: Vector3, yaw: float, middle: Vector2, along_x: bool, base: float, kind: String, solids: Array, solid: bool) -> void:
	## One bay of blockwork between two columns (3.55 m wide): whole, with a window (sill and lintel) or with a door (lintel only).
	var width := 3.55
	var thick := 0.25
	var size := func(height: float) -> Vector3: return Vector3(width, height, thick) if along_x else Vector3(thick, height, width)
	match kind:
		"solid":
			_box(parent, origin, yaw, Vector3(middle.x, base + 0.25, middle.y), size.call(STOREY), _blocks)
		"window":
			_box(parent, origin, yaw, Vector3(middle.x, base + 0.25, middle.y), size.call(0.95), _blocks)
			_box(parent, origin, yaw, Vector3(middle.x, base + 0.25 + 2.25, middle.y), size.call(STOREY - 2.25), _blocks)
			var pier := Vector3(0.9, 1.3, thick) if along_x else Vector3(thick, 1.3, 0.9)
			for side in [-1.0, 1.0]:
				var offset := Vector2(side * (width * 0.5 - 0.45), 0.0) if along_x else Vector2(0.0, side * (width * 0.5 - 0.45))
				_box(parent, origin, yaw, Vector3(middle.x + offset.x, base + 0.25 + 0.95, middle.y + offset.y), pier, _blocks)
		"door":
			_box(parent, origin, yaw, Vector3(middle.x, base + 0.25 + 2.3, middle.y), size.call(STOREY - 2.3), _blocks)
			var jamb := Vector3(1.1, 2.3, thick) if along_x else Vector3(thick, 2.3, 1.1)
			for side in [-1.0, 1.0]:
				var offset := Vector2(side * (width * 0.5 - 0.55), 0.0) if along_x else Vector2(0.0, side * (width * 0.5 - 0.55))
				_box(parent, origin, yaw, Vector3(middle.x + offset.x, base + 0.25, middle.y + offset.y), jamb, _blocks)
	if solid and kind != "door":
		_solid(origin, yaw, middle, Vector2(width * 0.5, thick * 0.5) if along_x else Vector2(thick * 0.5, width * 0.5), base + STOREY, solids)


static func _beam(parent: Node3D, origin: Vector3, yaw: float, centre: Vector3, size: Vector3, tilt: Vector3) -> void:
	## A timber at the site-frame position `centre` (its middle, not its base), tilted in the site's frame.
	var instance := MeshInstance3D.new()
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.material_override = _timber
	var turned := Vector3(centre.x, 0.0, centre.z).rotated(Vector3.UP, yaw)
	instance.position = Vector3(origin.x + turned.x, _ground_at(origin.x + turned.x, origin.z + turned.z) + centre.y, origin.z + turned.z)
	instance.basis = Basis(Vector3.UP, yaw) * Basis.from_euler(tilt)
	parent.add_child(instance)


static func _crane(parent: Node3D, origin: Vector3, yaw: float, solids: Array) -> void:
	## A tower crane in the back corner of the lot: a yellow mast, the jib reaching over the frame, the counter-jib with its
	## concrete weights, the cab, and a hook hanging over the yard.
	var mast := Vector2(-HALF_WIDTH + 2.0, BACK + 2.0)
	var height := 24.0
	_box(parent, origin, yaw, Vector3(mast.x, 0.0, mast.y), Vector3(2.4, 0.6, 2.4), _concrete)
	for corner in [Vector2(-0.7, -0.7), Vector2(0.7, -0.7), Vector2(-0.7, 0.7), Vector2(0.7, 0.7)]:
		_box(parent, origin, yaw, Vector3(mast.x + corner.x, 0.6, mast.y + corner.y), Vector3(0.16, height, 0.16), _crane_paint)
	var rung := 0.6
	while rung < height:
		_box(parent, origin, yaw, Vector3(mast.x, rung, mast.y - 0.7), Vector3(1.5, 0.1, 0.1), _crane_paint)
		_box(parent, origin, yaw, Vector3(mast.x, rung, mast.y + 0.7), Vector3(1.5, 0.1, 0.1), _crane_paint)
		_box(parent, origin, yaw, Vector3(mast.x - 0.7, rung + 0.75, mast.y), Vector3(0.1, 0.1, 1.5), _crane_paint)
		_box(parent, origin, yaw, Vector3(mast.x + 0.7, rung + 0.75, mast.y), Vector3(0.1, 0.1, 1.5), _crane_paint)
		rung += 1.5
	_solid(origin, yaw, mast, Vector2(1.2, 1.2), height, solids)
	var jib_y := 0.6 + height
	_box(parent, origin, yaw, Vector3(mast.x + 11.0, jib_y, mast.y), Vector3(30.0, 1.0, 1.0), _crane_paint)
	_box(parent, origin, yaw, Vector3(mast.x - 6.0, jib_y, mast.y), Vector3(10.0, 0.8, 1.2), _crane_paint)
	_box(parent, origin, yaw, Vector3(mast.x - 9.5, jib_y - 1.4, mast.y), Vector3(2.4, 1.4, 1.6), _counterweight)
	_box(parent, origin, yaw, Vector3(mast.x, jib_y + 1.0, mast.y), Vector3(0.9, 4.0, 0.9), _crane_paint)
	_box(parent, origin, yaw, Vector3(mast.x + 1.6, jib_y - 1.8, mast.y), Vector3(1.6, 1.8, 1.6), _cabin)
	_box(parent, origin, yaw, Vector3(mast.x + 16.0, jib_y - 0.6, mast.y), Vector3(1.0, 0.5, 1.0), _steel)
	_box(parent, origin, yaw, Vector3(mast.x + 16.0, 13.0, mast.y), Vector3(0.04, jib_y - 13.6, 0.04), _steel)
	_box(parent, origin, yaw, Vector3(mast.x + 16.0, 12.4, mast.y), Vector3(0.5, 0.6, 0.3), _sign)
	# a bundle of steel bars on the hook, on its way up
	_box(parent, origin, yaw, Vector3(mast.x + 16.0, 12.1, mast.y), Vector3(0.6, 0.3, 4.0), _rebar)


static func _cylinder(parent: Node3D, origin: Vector3, yaw: float, local: Vector3, top_radius: float, bottom_radius: float, height: float, material: Material, tilt: Vector3) -> void:
	## A cylinder (or cone, with a top radius of 0) at the site-frame position `local`, its base on local.y above the ground.
	var instance := MeshInstance3D.new()
	var mesh := CylinderMesh.new()
	mesh.top_radius = top_radius
	mesh.bottom_radius = bottom_radius
	mesh.height = height
	instance.mesh = mesh
	instance.material_override = material
	var turned := Vector3(local.x, 0.0, local.z).rotated(Vector3.UP, yaw)
	instance.position = Vector3(origin.x + turned.x, _ground_at(origin.x + turned.x, origin.z + turned.z) + local.y + height * 0.5, origin.z + turned.z)
	instance.rotation = Vector3(tilt.x, yaw + tilt.y, tilt.z)
	parent.add_child(instance)


## A box at the site-frame position `local` (its base on local.y above the ground at the site's middle), turned to the site's yaw.
static func _box(parent: Node3D, origin: Vector3, yaw: float, local: Vector3, size: Vector3, material: Material) -> void:
	var instance := MeshInstance3D.new()
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.material_override = material
	var turned := Vector3(local.x, 0.0, local.z).rotated(Vector3.UP, yaw)
	var ground := _ground_at(origin.x + turned.x, origin.z + turned.z)
	instance.position = Vector3(origin.x + turned.x, ground + local.y + size.y * 0.5, origin.z + turned.z)
	instance.rotation.y = yaw
	instance.add_to_group("lab_paving")
	parent.add_child(instance)


static func _ground_at(x: float, z: float) -> float:
	return Ground.surface(x, z)


static func _fence(parent: Node3D, origin: Vector3, yaw: float, from: Vector2, to: Vector2, solids: Array) -> void:
	## Posts every 3 m with chain-link between them, 2 m high.
	var length := from.distance_to(to)
	var count := maxi(1, ceili(length / 3.0))
	var direction := (to - from).normalized()
	for i in count + 1:
		var at := from + direction * (length * float(i) / float(count))
		_box(parent, origin, yaw, Vector3(at.x, 0.0, at.y), Vector3(0.1, 2.3, 0.1), _steel)
	for i in count:
		var middle := from + direction * (length * (float(i) + 0.5) / float(count))
		var turned := Vector3(middle.x, 0.0, middle.y).rotated(Vector3.UP, yaw)
		var wire := MeshInstance3D.new()
		var mesh := BoxMesh.new()
		var panel := length / float(count)
		mesh.size = Vector3(panel, 2.2, 0.05)
		wire.mesh = mesh
		wire.material_override = _hoarding
		wire.position = Vector3(origin.x + turned.x, _ground_at(origin.x + turned.x, origin.z + turned.z) + 1.12, origin.z + turned.z)
		var world_direction := Vector3(direction.x, 0.0, direction.y).rotated(Vector3.UP, yaw)
		wire.rotation.y = atan2(-world_direction.z, world_direction.x)
		parent.add_child(wire)
		var band := MeshInstance3D.new()
		var band_mesh := BoxMesh.new()
		band_mesh.size = Vector3(panel, 0.35, 0.06)
		band.mesh = band_mesh
		band.material_override = _hoarding_band
		band.position = wire.position + Vector3(0.0, 0.75, 0.0)
		band.rotation.y = wire.rotation.y
		parent.add_child(band)
		# the solid of this panel: a thin oriented box along it
		var half_length := length / float(count) * 0.5
		var across := Vector2(0.06, half_length)
		_solid_oriented(origin, yaw, middle, across, atan2(direction.x, direction.y), 2.0, solids)


static func _solid(origin: Vector3, yaw: float, local: Vector2, half: Vector2, top: float, solids: Array) -> void:
	_solid_oriented(origin, yaw, local, half, 0.0, top, solids)


static func _solid_oriented(origin: Vector3, yaw: float, local: Vector2, half: Vector2, local_yaw: float, top: float, solids: Array) -> void:
	var turned := Vector3(local.x, 0.0, local.y).rotated(Vector3.UP, yaw)
	solids.append({"centre": Vector2(origin.x + turned.x, origin.z + turned.z), "half": half, "yaw": yaw + local_yaw, "top": top})
