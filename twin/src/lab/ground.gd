extends RefCounted
## The height of the surface a person stands on at any point of the city, worked out from the world itself so that nothing assumes
## a flat floor: the terrain (the height map, interpolated so a slope is a slope and not a staircase), the pavement band along
## every street (the paved top is higher than the verge), and the road. Ask it again wherever the person moves; it holds no state.

const WALK_PLANE := 0.16                # the city's walking plane: where the citizens' sidewalk graph lies (4 cm over the paving mesh, by the city's own convention)
const NETWORK_NEAR := 1.6
const NETWORK_FAR := 3.2
const PAVEMENT_TOP := 0.12              # the roads builder's own tops (roads_builder.gd): pavement 0.12, asphalt 0.155
const ROAD_TOP := 0.155
const SAMPLE_SPACING := 3.0
const SAMPLE_EXTENT := 6144.0
## Where the pavement band lies in the layout's traffic clearance (negative on the road): from the kerb outwards.
const KERB_CLEARANCE := -1.75
const PAVEMENT_END_CLEARANCE := 2.75
const EDGE_BLEND := 0.35


## Distance in metres from a point to the nearest part of the citizens' walking network (Callable(Vector3) -> float), set by the city. Where
## the network is, the surface is the walking plane whatever the street band says: paving, plazas and station spots all lie on it.
static var network_probe := Callable()


static func terrain(p: Vector2) -> float:
	## Bilinear over the height map's sample centres.
	var u := (p.x + SAMPLE_EXTENT * 0.5) / SAMPLE_SPACING - 0.5
	var v := (p.y + SAMPLE_EXTENT * 0.5) / SAMPLE_SPACING - 0.5
	var i := floorf(u)
	var j := floorf(v)
	var fx := u - i
	var fz := v - j
	var h00 := _sample(i, j)
	var h10 := _sample(i + 1.0, j)
	var h01 := _sample(i, j + 1.0)
	var h11 := _sample(i + 1.0, j + 1.0)
	return lerpf(lerpf(h00, h10, fx), lerpf(h01, h11, fx), fz)


static func _sample(i: float, j: float) -> float:
	var h := LandMask.height_at(Vector2((i + 0.5) * SAMPLE_SPACING - SAMPLE_EXTENT * 0.5, (j + 0.5) * SAMPLE_SPACING - SAMPLE_EXTENT * 0.5))
	return 0.0 if is_nan(h) else h


## The surface height under (x, z): the terrain, raised to the paved top inside a street's pavement band (with a short ramp at
## the band's outer edge, so a step is eased and never a cliff) and to the road top on the carriageway.
static func surface(x: float, z: float) -> float:
	var open_ground := maxf(_open_surface(x, z), _raised_top(x, z))
	if not network_probe.is_valid():
		return open_ground
	var distance := float(network_probe.call(Vector3(x, 0.0, z)))
	if distance <= NETWORK_NEAR:
		return maxf(open_ground, WALK_PLANE)
	if distance >= NETWORK_FAR:
		return open_ground
	return lerpf(maxf(open_ground, WALK_PLANE), open_ground, (distance - NETWORK_NEAR) / (NETWORK_FAR - NETWORK_NEAR))


## The surface away from the walking network: the terrain, the pavement band along streets and the road.
static func _open_surface(x: float, z: float) -> float:
	var p := Vector2(x, z)
	var ground := terrain(p)
	var clearance := CityLayout.get_layout().traffic_clearance(p)
	if clearance < KERB_CLEARANCE:
		return maxf(ground, ROAD_TOP)
	if clearance > PAVEMENT_END_CLEARANCE + EDGE_BLEND:
		return ground
	var paved := maxf(ground, PAVEMENT_TOP)
	if clearance <= PAVEMENT_END_CLEARANCE:
		return paved
	return lerpf(paved, ground, (clearance - PAVEMENT_END_CLEARANCE) / EDGE_BLEND)


## Whether a point is on a street's asphalt or its pavement (where the city's walking plane applies) and not on open ground.
static func is_paved(x: float, z: float) -> bool:
	if network_probe.is_valid() and float(network_probe.call(Vector3(x, 0.0, z))) <= NETWORK_FAR:
		return true
	return CityLayout.get_layout().traffic_clearance(Vector2(x, z)) <= PAVEMENT_END_CLEARANCE + EDGE_BLEND * 0.5


# -- what the ground is painted as -------------------------------------------------------------------------------------------
## The ground texture painted at a point of the terrain ("scrub", "earth", "rock", "sand", "paving" for the quays and plazas, "park" for lawns).
const TERRAIN_GROUNDS := ["scrub", "earth", "rock", "sand", "paving", "park"]
static var _control: Image
static var _control_samples := 0
static var _control_extent := 0.0


static func texture_at(x: float, z: float) -> String:
	if _control == null:
		var meta := JSON.parse_string(FileAccess.get_file_as_string("res://terrain/terrain.json")) as Dictionary
		_control_samples = int(meta.samples)
		_control_extent = float(meta.extent)
		var bytes := FileAccess.get_file_as_bytes("res://terrain/control.u32.gz").decompress_dynamic(-1, FileAccess.COMPRESSION_GZIP)
		_control = Image.create_from_data(_control_samples, _control_samples, false, Image.FORMAT_RF, bytes)
	var px := clampi(int((x + _control_extent * 0.5) / _control_extent * float(_control_samples)), 0, _control_samples - 1)
	var py := clampi(int((z + _control_extent * 0.5) / _control_extent * float(_control_samples)), 0, _control_samples - 1)
	var id := Terrain3DUtil.get_base(Terrain3DUtil.as_uint(_control.get_pixel(px, py).r))
	return str(TERRAIN_GROUNDS[id]) if id >= 0 and id < TERRAIN_GROUNDS.size() else "scrub"


## Whether the ground around a point (the point and four points `reach` metres away) is painted as one of `allowed`.
static func ground_is(x: float, z: float, allowed: Array, reach := 5.0) -> bool:
	for offset in [Vector2.ZERO, Vector2(reach, 0.0), Vector2(-reach, 0.0), Vector2(0.0, reach), Vector2(0.0, -reach)]:
		if not allowed.has(texture_at(x + offset.x, z + offset.y)):
			return false
	return true


# ---------------------------------------------------------------- raised road-mesh surfaces (plazas, quays, footpaths)
const RAISED_CELL := 8.0
static var _raised_cells := {}
static var _raised_built := false


## The road meshes' own raised triangles, indexed by cell: the ground map does not know the plazas and footpaths they carry.
static func _build_raised() -> void:
	_raised_built = true
	var tree := Engine.get_main_loop() as SceneTree
	if tree == null:
		return
	var roads := tree.root.find_child("Roads", true, false)
	if roads == null:
		_raised_built = false
		return
	for child in roads.get_children():
		var instance := child as MeshInstance3D
		if instance == null or instance.mesh == null:
			continue
		var faces := instance.mesh.get_faces()
		var xf := instance.global_transform
		for i in range(0, faces.size(), 3):
			var a := xf * faces[i]
			var b := xf * faces[i + 1]
			var c := xf * faces[i + 2]
			if minf(a.y, minf(b.y, c.y)) < 0.05:
				continue          # only flat raised tops, never a skirt or a slope down to the ground
			var low := Vector2i(floori(minf(a.x, minf(b.x, c.x)) / RAISED_CELL), floori(minf(a.z, minf(b.z, c.z)) / RAISED_CELL))
			var high := Vector2i(floori(maxf(a.x, maxf(b.x, c.x)) / RAISED_CELL), floori(maxf(a.z, maxf(b.z, c.z)) / RAISED_CELL))
			if (high.x - low.x + 1) * (high.y - low.y + 1) > 64:
				continue
			for cx in range(low.x, high.x + 1):
				for cz in range(low.y, high.y + 1):
					var key := Vector2i(cx, cz)
					if not _raised_cells.has(key):
						_raised_cells[key] = []
					(_raised_cells[key] as Array).append([a, b, c])


## The height of a raised road-mesh top under (x, z), or -INF where there is none.
static func _raised_top(x: float, z: float) -> float:
	if not _raised_built:
		_build_raised()
	var best := -INF
	for tri in _raised_cells.get(Vector2i(floori(x / RAISED_CELL), floori(z / RAISED_CELL)), []):
		var a: Vector3 = (tri as Array)[0]
		var b: Vector3 = (tri as Array)[1]
		var c: Vector3 = (tri as Array)[2]
		var det := (b.z - c.z) * (a.x - c.x) + (c.x - b.x) * (a.z - c.z)
		if absf(det) < 0.0001:
			continue
		var l1 := ((b.z - c.z) * (x - c.x) + (c.x - b.x) * (z - c.z)) / det
		var l2 := ((c.z - a.z) * (x - c.x) + (a.x - c.x) * (z - c.z)) / det
		var l3 := 1.0 - l1 - l2
		if l1 >= 0.0 and l2 >= 0.0 and l3 >= 0.0:
			best = maxf(best, l1 * a.y + l2 * b.y + l3 * c.y)
	return best
