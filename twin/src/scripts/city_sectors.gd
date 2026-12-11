extends RefCounted

## The city's sectors. They are not squares: sumo/city_sectors.json (written by tools/build_sectors.py) groups the city blocks (the
## closed faces of the street network) into 11 sectors of nearly the same built-up area, so a border is always a street and a block
## is never cut. The file is a grid of the city rectangle in which every cell names its sector, so "which sector is this point
## in" is one array lookup. Letters run along the city's long axis from its south-west end, then across it from north-west to
## south-east (see sector_overlay.gd for the picture, or list_sectors for each sector's centre, bounds and neighbours).
## A point outside the file's rectangle belongs to the sector of the nearest edge cell.

const DATA_PATH := "res://sumo/city_sectors.json"
## One letter per sector, as many as tools/build_sectors.py was asked for (its --count, 11 by default).
const IDS := ["A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K"]

static var _loaded := false
static var _origin := Vector2.ZERO
static var _cell := 6.0
static var _columns := 0
static var _rows := 0
static var _grid := PackedByteArray()
static var _built_up := PackedByteArray()
static var _info: Dictionary = {}
static var _distance_fields: Dictionary = {}
static var _outlines: Dictionary = {}

static func _ensure() -> void:
	if _loaded:
		return
	_loaded = true
	var parsed: Variant = JSON.parse_string(FileAccess.get_file_as_string(DATA_PATH))
	if not parsed is Dictionary:
		push_error("CitySectors: %s is missing or unreadable (run tools/build_sectors.py)" % DATA_PATH)
		return
	var data: Dictionary = parsed
	_origin = Vector2(float(data.origin[0]), float(data.origin[1]))
	_cell = float(data.cell)
	_columns = int(data.columns)
	var lines: Array = data.rows
	_rows = lines.size()
	if (data.sectors as Array).size() != IDS.size():
		push_error("CitySectors: %s holds %d sectors but IDS lists %d" % [DATA_PATH, (data.sectors as Array).size(), IDS.size()])
	for entry in data.sectors:
		var sector: Dictionary = entry
		var bounds: Array = sector.bounds
		_info[str(sector.id)] = {
			"centre": Vector3(float(sector.centre[0]), 0.0, float(sector.centre[1])),
			"centroid": Vector3(float(sector.centroid[0]), 0.0, float(sector.centroid[1])),
			"rect": Rect2(float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3])),
			"area": float(sector.land_m2), "neighbours": sector.neighbours,
		}
	# Clean vector outlines (tools/sector_outlines.py): two neighbours share exactly the same border line.
	var outlines: Dictionary = data.get("outlines", {})
	for sector_id in outlines:
		var rings: Array = []
		for ring_value in outlines[sector_id]:
			var ring := PackedVector2Array()
			for point in ring_value:
				ring.append(Vector2(float(point[0]), float(point[1])))
			rings.append(ring)
		_outlines[str(sector_id)] = rings
	_grid.resize(_columns * _rows)
	_built_up.resize(_columns * _rows)
	for row in _rows:
		var line: String = lines[row]
		for column in _columns:
			var code := line.unicode_at(column)
			var built := code < 97
			_built_up[row * _columns + column] = 1 if built else 0
			_grid[row * _columns + column] = IDS.find(char(code - 32 if not built else code))

static func sector_of(x: float, z: float) -> String:
	_ensure()
	if _grid.is_empty():
		return ""
	var column := clampi(floori((x - _origin.x) / _cell), 0, _columns - 1)
	var row := clampi(floori((z - _origin.y) / _cell), 0, _rows - 1)
	return str(IDS[_grid[row * _columns + column]])

static func sector_of_position(position: Vector3) -> String:
	return sector_of(position.x, position.z)

static func is_sector(sector: String) -> bool:
	_ensure()
	return sector.to_upper() in IDS

static func centre(sector: String) -> Vector3:
	## A point of the sector on built-up ground away from the streets (a good place for a sensor or a camera target).
	_ensure()
	var info: Variant = _info.get(sector.to_upper())
	return Vector3.ZERO if info == null else (info as Dictionary).centre

static func rect(sector: String) -> Rect2:
	## The smallest rectangle holding the sector. The sector is not a rectangle: use contains() or distance_to() for areas.
	_ensure()
	var info: Variant = _info.get(sector.to_upper())
	return Rect2() if info == null else (info as Dictionary).rect

static func area(sector: String) -> float:
	_ensure()
	var info: Variant = _info.get(sector.to_upper())
	return 0.0 if info == null else (info as Dictionary).area

static func contains(sector: String, x: float, z: float) -> bool:
	return sector_of(x, z) == sector.to_upper()

static func neighbours(sector: String) -> Array:
	_ensure()
	var info: Variant = _info.get(sector.to_upper())
	return [] if info == null else ((info as Dictionary).neighbours as Array).duplicate()

static func label(sector: String) -> String:
	return "Sector %s" % sector.to_upper()

static func block_label(position: Vector3) -> String:
	## A quarter of a sector, when one must be named: quarters 1 2 / 3 4 around the sector's middle, so "A.1" or "D.3".
	var sector := sector_of_position(position)
	var middle := (_info.get(sector, {}) as Dictionary).get("centroid", Vector3.ZERO) as Vector3
	return "%s.%d" % [sector, (1 if position.z < middle.z else 3) + (0 if position.x < middle.x else 1)]

static func is_built_up(x: float, z: float) -> bool:
	_ensure()
	if _built_up.is_empty():
		return false
	var column := floori((x - _origin.x) / _cell)
	var row := floori((z - _origin.y) / _cell)
	if column < 0 or row < 0 or column >= _columns or row >= _rows:
		return false
	return _built_up[row * _columns + column] == 1

static func distance_to(sector: String, x: float, z: float) -> float:
	## Metres from a point to the sector: 0 inside it, else the distance to its nearest cell (cached chamfer distance field).
	_ensure()
	var key := sector.to_upper()
	var index := IDS.find(key)
	if index < 0:
		return INF
	if not _distance_fields.has(key):
		_distance_fields[key] = _build_distance_field(index)
	var field: PackedFloat32Array = _distance_fields[key]
	var column := clampi(floori((x - _origin.x) / _cell), 0, _columns - 1)
	var row := clampi(floori((z - _origin.y) / _cell), 0, _rows - 1)
	var outside := Vector2(maxf(maxf(_origin.x - x, x - (_origin.x + _columns * _cell)), 0.0), maxf(maxf(_origin.y - z, z - (_origin.y + _rows * _cell)), 0.0)).length()
	return field[row * _columns + column] + outside

static func _build_distance_field(index: int) -> PackedFloat32Array:
	var field := PackedFloat32Array()
	field.resize(_columns * _rows)
	var diagonal := _cell * 1.4142
	for i in field.size():
		field[i] = 0.0 if _grid[i] == index else 1.0e9
	for row in _rows:
		for column in _columns:
			var at := row * _columns + column
			var best := field[at]
			if column > 0:
				best = minf(best, field[at - 1] + _cell)
			if row > 0:
				best = minf(best, field[at - _columns] + _cell)
				if column > 0:
					best = minf(best, field[at - _columns - 1] + diagonal)
				if column < _columns - 1:
					best = minf(best, field[at - _columns + 1] + diagonal)
			field[at] = best
	for row in range(_rows - 1, -1, -1):
		for column in range(_columns - 1, -1, -1):
			var at := row * _columns + column
			var best := field[at]
			if column < _columns - 1:
				best = minf(best, field[at + 1] + _cell)
			if row < _rows - 1:
				best = minf(best, field[at + _columns] + _cell)
				if column < _columns - 1:
					best = minf(best, field[at + _columns + 1] + diagonal)
				if column > 0:
					best = minf(best, field[at + _columns - 1] + diagonal)
			field[at] = best
	return field


static func outline(sector: String) -> Array:
	## The sector's built-up ground as polygon rings in world x/z (outer rings counter-clockwise on the map, holes the other way).
	## Neighbouring sectors share their border points exactly, so shapes drawn from these touch with no gap or overlap.
	_ensure()
	return (_outlines.get(sector.to_upper(), []) as Array).duplicate()


static func outline_mesh(sector: String, height: float, colour: Color) -> ArrayMesh:
	## A flat fill of the sector's outline at a height above the ground.
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	tool.set_color(colour)
	var any := false
	for ring_value in outline(sector):
		var ring := ring_value as PackedVector2Array
		if ring.size() < 3:
			continue
		var triangles := Geometry2D.triangulate_polygon(ring)
		for index in triangles:
			tool.set_color(colour)
			tool.set_normal(Vector3.UP)
			tool.add_vertex(Vector3(ring[index].x, height, ring[index].y))
			any = true
	return tool.commit() if any else null


static func outline_ribbon(sector: String, height: float, width: float, colour: Color, inset := 0.0) -> ArrayMesh:
	## A flat band along the sector's border, just inside it (inset metres in from the line), so the borders of two
	## neighbours lie side by side along the shared line instead of on top of each other.
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var any := false
	for ring_value in outline(sector):
		var ring := ring_value as PackedVector2Array
		if ring.size() < 3:
			continue
		var outer := _offset_ring(ring, -inset)
		var inner := _offset_ring(ring, -(inset + width))
		for k in ring.size():
			var n := (k + 1) % ring.size()
			for point in [outer[k], outer[n], inner[n], outer[k], inner[n], inner[k]]:
				tool.set_color(colour)
				tool.set_normal(Vector3.UP)
				tool.add_vertex(Vector3((point as Vector2).x, height, (point as Vector2).y))
			any = true
	return tool.commit() if any else null


static func outline_walls(sector: String, base: float, height: float, bottom: Color, top: Color, inset := 0.0) -> ArrayMesh:
	## Open vertical walls standing on the border, coloured at the ground and fading to clear at the top.
	var tool := SurfaceTool.new()
	tool.begin(Mesh.PRIMITIVE_TRIANGLES)
	var any := false
	for ring_value in outline(sector):
		var ring := _offset_ring(ring_value as PackedVector2Array, -inset)
		for k in ring.size():
			var a := ring[k]
			var b := ring[(k + 1) % ring.size()]
			var quad := [[a, base, bottom], [b, base, bottom], [b, base + height, top], [a, base, bottom], [b, base + height, top], [a, base + height, top]]
			for corner in quad:
				tool.set_color(corner[2] as Color)
				tool.add_vertex(Vector3((corner[0] as Vector2).x, float(corner[1]), (corner[0] as Vector2).y))
			any = true
	return tool.commit() if any else null


static func _offset_ring(ring: PackedVector2Array, distance: float) -> PackedVector2Array:
	## Moves every point of a ring along its corner bisector: positive outward, negative inward (mitre capped at 3x).
	if is_zero_approx(distance) or ring.size() < 3:
		return ring
	var clockwise := Geometry2D.is_polygon_clockwise(ring)
	var out := PackedVector2Array()
	for k in ring.size():
		var previous := ring[(k - 1 + ring.size()) % ring.size()]
		var current := ring[k]
		var following := ring[(k + 1) % ring.size()]
		var d1 := (current - previous).normalized()
		var d2 := (following - current).normalized()
		# Outward normal of each edge (the ring's winding says which side is outside).
		var n1 := Vector2(d1.y, -d1.x) if not clockwise else Vector2(-d1.y, d1.x)
		var n2 := Vector2(d2.y, -d2.x) if not clockwise else Vector2(-d2.y, d2.x)
		var bisector := (n1 + n2)
		if bisector.length_squared() < 1e-6:
			bisector = n1
		bisector = bisector.normalized()
		var scale := 1.0 / maxf(bisector.dot(n1), 0.34)
		out.append(current + bisector * distance * scale)
	return out
