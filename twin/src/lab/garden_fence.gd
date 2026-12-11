extends RefCounted
## The fence round the front garden of a house: a low plaster wall (0.55 m) topped with pickets, a front run along the street side, a
## return at each end back to the house wall, and a gate gap. It is part of the world: it stands whether anyone paints it or not.
## The fence painter works on a stretch of one of these: the five pickets of the lab's fence prop sit exactly in the line of the real
## pickets (same size, same spacing), and the lab's own plinth is hidden because this wall runs through.
##
## The site frame: +Z towards the street (where the painter stands), the house behind at -Z, the front run along X at z = 0.

const Parts := preload("res://lab/site_parts.gd")

const WALL_HEIGHT := 0.55
const WALL_DEPTH := 0.3                 # the lab fence's plinth is 0.3 deep (z from -0.1 to 0.2)
const PICKET_SPACING := 0.13
const PICKET_WIDTH := 0.106
const PICKET_HEIGHT := 0.4
const PICKET_GAP := 0.17                # between the top of the wall and the foot of a picket (the lab's pickets hang from y = 1.12)
const RUN := 18.0                       # length of the front run
const RETURN := 6.5                     # how far the side runs go back towards the house: all the way to its wall (the site stands 6.5 m out from it)
const GATE := 1.6


## Builds the garden fence at a site; `job_section` = the pickets in the middle (x between -0.34 and 0.34) belong to the lab prop (the painter's).
## Returns the solids for the physics guard.
static func build(parent: Node3D, origin: Vector3, yaw: float, job_section: bool, run := RUN, depth := RETURN, walk_reach := 6.0, closed := false) -> Array:
	var solids: Array = []
	var wall := Parts.material("fence_wall", Color(0.6, 0.57, 0.5), 0.95)
	var picket := Parts.material("fence_picket", Color(0.5, 0.45, 0.37), 0.9)
	var half := run * 0.5
	# the whole plot is fenced: the front run, a run down each side and, when the plot is enclosed, a back run (no gate anywhere)
	_run(parent, origin, yaw, Vector2(-half, 0.0), Vector2(half, 0.0), wall, picket, job_section, solids)
	_run(parent, origin, yaw, Vector2(-half, 0.0), Vector2(-half, -depth), wall, picket, false, solids)
	_run(parent, origin, yaw, Vector2(half, 0.0), Vector2(half, -depth), wall, picket, false, solids)
	if closed:
		_run(parent, origin, yaw, Vector2(-half, -depth), Vector2(half, -depth), wall, picket, false, solids)
	# the paint tin of the painter stands on a crate in front of his stretch
	if job_section:
		Parts.box(parent, origin, yaw, Vector3(0.4, 0.0, 0.14), Vector3(0.36, 0.55, 0.32), Parts.material("paint_crate", Color(0.45, 0.32, 0.2), 0.95))
	# a garden path inside, from the house's front towards the fence
	var paving := Parts.material("fence_walkway", Color(0.56, 0.54, 0.52), 0.95)
	var path_length := maxf(depth - 2.5, 2.0)
	Parts.box(parent, origin, yaw, Vector3(half * 0.45, 0.0, -depth * 0.5 + 0.4), Vector3(1.3, 0.035, path_length), paving)
	return solids


static func _run(parent: Node3D, origin: Vector3, yaw: float, from: Vector2, to: Vector2, wall: Material, picket: Material, job_section: bool, solids: Array) -> void:
	## A tall wooden board fence: posts every 2.4 m, two rails, and vertical boards 1.8 m high (the painter's stretch leaves the middle of the boards for the lab's pickets).
	var length := from.distance_to(to)
	if length < 0.2:
		return
	var direction := (to - from).normalized()
	var heading := atan2(direction.x, direction.y)
	var turn := heading - PI * 0.5
	var middle := (from + to) * 0.5
	Parts.solid(solids, origin, yaw, middle, Vector2(0.1, length * 0.5), heading)
	var post := Parts.material("fence_post", Color(0.3, 0.2, 0.12), 0.9)
	var rail := Parts.material("fence_rail", Color(0.36, 0.25, 0.15), 0.9)
	var tones := [Parts.material("board_a", Color(0.52, 0.37, 0.22), 0.9), Parts.material("board_b", Color(0.47, 0.33, 0.2), 0.9), Parts.material("board_c", Color(0.56, 0.41, 0.26), 0.9)]
	# the rails behind the boards, the posts in front of them
	for rail_height in [0.35, 1.35]:
		Parts.box(parent, origin, yaw, Vector3(middle.x, rail_height, middle.y - direction.x * 0.0), Vector3(length, 0.07, 0.05), rail, turn)
	var post_count := maxi(2, int(length / 2.4) + 1)
	for i in post_count:
		var at := from + direction * (length * float(i) / float(post_count - 1))
		Parts.box(parent, origin, yaw, Vector3(at.x, 0.0, at.y), Vector3(0.13, 1.95, 0.13), post, turn)
	var steps := int(length / 0.15)
	for i in steps + 1:
		var along := from + direction * (float(i) * 0.15)
		var tone := tones[i % tones.size()] as Material
		var board := Parts.box(parent, origin, yaw, Vector3(along.x, 0.0, along.y), Vector3(0.14, 1.8, 0.03), tone, turn)
		if job_section and absf(along.x) < 0.6 and absf(along.y) < 0.01:
			# the painter's boards: each has its own material so his brush can change its colour
			board.material_override = (tone as StandardMaterial3D).duplicate()
			board.add_to_group("paint_board")
			board.set_meta("site_origin", origin)
