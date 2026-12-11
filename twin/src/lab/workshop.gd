extends RefCounted
## A carpenter's workshop built against the wall of a real building: an open timber lean-to roofed with corrugated sheets, the bench with its
## sawhorses under it, racks of planks against the wall, a pile of offcuts, a tool cart, a toolbox, crates, barrels and a ladder leaning on
## the wall, and a drift of sawdust on the ground. It stands whether or not anyone works in it.
##
## The site frame: +Z out into the yard, the building's wall at z = WALL_Z behind the bench (the bench is at the origin).

const Parts := preload("res://lab/site_parts.gd")

const WALL_Z := -2.2
const HALF_WIDTH := 3.0
const ROOF_BACK := 3.1                 # roof height at the wall
const ROOF_FRONT := 2.4                # roof height at the front posts
const FRONT_Z := 1.3                   # where the front posts stand


## Builds the workshop; returns the solids for the physics guard.
static func build(parent: Node3D, origin: Vector3, yaw: float) -> Array:
	var solids: Array = []
	var timber := Parts.material("shop_timber", Color(0.45, 0.32, 0.2), 0.9)
	var roof := Parts.material("shop_roof", Color(0.33, 0.35, 0.36), 0.6, 0.4)
	var planks := Parts.material("shop_planks", Color(0.66, 0.52, 0.34), 0.9)
	var sawdust := Parts.material("shop_sawdust", Color(0.72, 0.6, 0.42), 1.0)
	# the posts at the front and the beam across them
	for x in [-HALF_WIDTH, 0.0, HALF_WIDTH]:
		Parts.box(parent, origin, yaw, Vector3(x, 0.0, FRONT_Z), Vector3(0.14, ROOF_FRONT, 0.14), timber)
		Parts.solid(solids, origin, yaw, Vector2(x, FRONT_Z), Vector2(0.09, 0.09))
	Parts.box(parent, origin, yaw, Vector3(0.0, ROOF_FRONT - 0.12, FRONT_Z), Vector3(HALF_WIDTH * 2.0 + 0.3, 0.14, 0.12), timber)
	# a plate on the wall and the rafters running from it to the beam
	Parts.box(parent, origin, yaw, Vector3(0.0, ROOF_BACK - 0.12, WALL_Z + 0.22), Vector3(HALF_WIDTH * 2.0 + 0.3, 0.14, 0.12), timber)
	var depth := FRONT_Z - WALL_Z
	var slope := atan2(ROOF_BACK - ROOF_FRONT, depth)
	for x in [-HALF_WIDTH, -HALF_WIDTH * 0.5, 0.0, HALF_WIDTH * 0.5, HALF_WIDTH]:
		_sloped(parent, origin, yaw, Vector3(x, 0.0, 0.0), Vector3(0.08, 0.1, depth + 0.4), timber, slope)
	# the corrugated roof: one sloped sheet over the rafters, a little proud at the front
	_sloped(parent, origin, yaw, Vector3(0.0, 0.1, 0.0), Vector3(HALF_WIDTH * 2.0 + 0.6, 0.05, depth + 0.5), roof, slope)
	# racks of planks against the wall: stacks of boards, laid in layers
	for rack_x in [-1.9, 1.9]:
		for layer in 6:
			Parts.box(parent, origin, yaw, Vector3(rack_x, 0.12 + float(layer) * 0.07, WALL_Z + 0.55), Vector3(1.6, 0.05, 0.28), planks)
		for leg_x in [-0.7, 0.7]:
			Parts.box(parent, origin, yaw, Vector3(rack_x + leg_x, 0.0, WALL_Z + 0.55), Vector3(0.08, 0.12, 0.3), timber)
		Parts.solid(solids, origin, yaw, Vector2(rack_x, WALL_Z + 0.55), Vector2(0.8, 0.16))
	# upright boards leaning on the wall beside the racks
	for i in 5:
		Parts.box(parent, origin, yaw, Vector3(-0.6 + float(i) * 0.3, 0.0, WALL_Z + 0.4), Vector3(0.24, 1.7, 0.03), planks, 0.0, -0.06)
	# pieces from the lab's site scene: a tool cart and toolbox by the bench, crates, barrels, a ladder on the wall
	var pieces := [["Tool_Cart", Vector3(-2.2, 0.0, 0.5), 0.0], ["Toolbox", Vector3(1.6, 0.0, -0.4), 0.3], ["Crate_1", Vector3(2.4, 0.0, -0.6), 0.0],
		["Crate_2", Vector3(2.2, 0.0, 0.5), 0.5], ["Barrel_1", Vector3(-2.5, 0.0, -1.4), 0.0], ["Barrel_2", Vector3(-1.9, 0.0, -1.6), 0.0],
		["Ladder", Vector3(0.9, 0.0, WALL_Z + 0.55), PI]]
	for entry in pieces:
		var piece := Parts.scene_part(parent, origin, yaw, str(entry[0]), entry[1] as Vector3, float(entry[2]))
		if piece != null and str(entry[0]) == "Ladder":
			# leaning on the wall: its top tipped towards it
			piece.global_basis = Basis(Vector3.UP, yaw + PI) * Basis(Vector3.RIGHT, 0.2)
		if piece != null and str(entry[0]) in ["Tool_Cart", "Crate_1", "Barrel_1", "Barrel_2"]:
			var spot := entry[1] as Vector3
			Parts.solid(solids, origin, yaw, Vector2(spot.x, spot.z), Vector2(0.4, 0.4))
	# the sawdust and offcuts on the ground around the bench
	Parts.box(parent, origin, yaw, Vector3(0.0, 0.0, 0.3), Vector3(3.2, 0.012, 2.0), sawdust)
	for i in 6:
		Parts.box(parent, origin, yaw, Vector3(-1.3 + float(i) * 0.55, 0.013, 1.0 + float(i % 3) * 0.2), Vector3(0.3, 0.03, 0.07), planks, float(i) * 0.9)
	return solids


## A box whose base is at the site-frame point and which is tilted down towards the front by `slope` (the lean-to's roof and rafters).
static func _sloped(parent: Node3D, origin: Vector3, yaw: float, local: Vector3, size: Vector3, mat: Material, slope: float) -> void:
	var mid_z := (WALL_Z + FRONT_Z) * 0.5
	var height := (ROOF_BACK + ROOF_FRONT) * 0.5 - 0.12 + local.y
	var instance := MeshInstance3D.new()
	var mesh := BoxMesh.new()
	mesh.size = size
	instance.mesh = mesh
	instance.material_override = mat
	parent.add_child(instance)
	var base := Parts.world_of(origin, yaw, Vector3(local.x, 0.0, mid_z))
	instance.global_position = base + Vector3(0.0, height, 0.0)
	# the basis: turned to the site's yaw, then tipped about the site's side axis so the back edge is high
	instance.global_basis = Basis(Vector3.UP, yaw) * Basis(Vector3.RIGHT, slope)
