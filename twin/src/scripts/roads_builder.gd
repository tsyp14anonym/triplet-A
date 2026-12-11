extends Node3D

## The city's street surface: asphalt, kerbs, pavements, junctions, lane marks, crossings, footways and green
## areas, all generated from the street network (NetMap) and the OpenStreetMap features (CityLayout). Meshes are
## built per 160 m chunk and material, so the scene stays a few dozen draw calls.

const RoadGeometry := preload("res://scripts/incidents/road_geometry.gd")

const ROAD_TOP := 0.155
const KERB_TOP := 0.20
const PAVEMENT_TOP := 0.12
const GREEN_TOP := 0.10
const MARK_TOP := 0.168
const SLAB := 0.12
const CHUNK := 160.0
const UV_SCALE := 1.0 / 80.0

const ASPHALT := "asphalt"
const CONCRETE := "concrete"
const PAVING := "paving"
const GRASS := "grass"
const KERB := "kerb"
const MARK := "mark"
const ZEBRA := "zebra"

## How far off a street's pavement a pedestrian area's edge may lie and still be paved out to it (see _close_area_gaps).
const AREA_GAP_MAX := 10.0
const AREA_GAP_STEP := 1.5
const PAVE_CELL := 20.0

var _surfaces: Dictionary = {}
var _pave_a := PackedVector2Array()
var _pave_b := PackedVector2Array()
var _pave_edge := PackedFloat32Array()
var _pave_grid: Dictionary = {}
var _materials: Dictionary = {}
var junction_count := 0
var road_count := 0


func _ready() -> void:
	name = "Roads"
	var started := Time.get_ticks_msec()
	_build_materials()
	var map := NetMap.get_map()
	var layout := CityLayout.get_layout()
	_build_streets(map)
	_build_junctions(map)
	_build_footways(layout)
	_build_green(layout)
	_emit()
	print("ROADS built in ", Time.get_ticks_msec() - started, " ms: ", road_count, " streets, ", junction_count, " junctions")


# -- materials --------------------------------------------------------------------------------------------------------
func _surface_material(albedo: String, normal: String, rough: String, tint: Color, uv_scale: float, normal_strength: float, roughness_strength: float) -> ShaderMaterial:
	var material := ShaderMaterial.new()
	material.shader = load("res://shaders/city_surface_pbr.gdshader")
	material.set_shader_parameter("albedo_texture", load(albedo))
	material.set_shader_parameter("normal_texture", load(normal))
	material.set_shader_parameter("roughness_texture", load(rough))
	material.set_shader_parameter("tint", tint)
	material.set_shader_parameter("uv_scale", Vector2(uv_scale, uv_scale))
	material.set_shader_parameter("normal_strength", normal_strength)
	material.set_shader_parameter("roughness_strength", roughness_strength)
	material.set_shader_parameter("macro_variation", 0.045)
	return material


func _marking_material(paint: Color, line_width: float) -> ShaderMaterial:
	var material := ShaderMaterial.new()
	material.shader = load("res://shaders/road_marking.gdshader")
	material.set_shader_parameter("paint", paint)
	material.set_shader_parameter("line_width", line_width)
	return material


func _build_materials() -> void:
	_materials[ASPHALT] = _surface_material(
		"res://assets/polyhaven/asphalt_01/asphalt_01_diff_1k.jpg", "res://assets/polyhaven/asphalt_01/asphalt_01_nor_gl_1k.jpg",
		"res://assets/polyhaven/asphalt_01/asphalt_01_rough_1k.jpg", Color(0.80, 0.80, 0.81), 12.0, 0.72, 1.05)
	_materials[CONCRETE] = _surface_material(
		"res://assets/urban/concrete_alb.png", "res://assets/urban/concrete_nrm.png",
		"res://assets/urban/concrete_rough.png", Color(0.76, 0.75, 0.73), 27.0, 0.4, 1.0)
	# Pavements: slabs of 0.6 m (the texture holds four by four, so one tile is 2.4 m: 80 / 2.4 repeats per UV unit).
	_materials[PAVING] = _surface_material(
		"res://assets/urban/pavement_alb.png", "res://assets/urban/pavement_nrm.png",
		"res://assets/urban/pavement_rough.png", Color(0.88, 0.87, 0.85), 33.3, 0.8, 1.0)
	_materials[GRASS] = _surface_material(
		"res://terrain/park_alb.png", "res://terrain/park_nrm.png",
		"res://assets/polyhaven/leafy_grass/leafy_grass_rough_1k.jpg", Color(1.0, 1.0, 1.0), 8.8, 0.7, 1.0)
	var kerb := StandardMaterial3D.new()
	kerb.albedo_color = Color(0.58, 0.58, 0.6)
	kerb.roughness = 0.9
	_materials[KERB] = kerb
	_materials[MARK] = _marking_material(Color(0.95, 0.95, 0.92), 0.16)
	_materials[ZEBRA] = _marking_material(Color(0.96, 0.96, 0.94), 0.7)


# -- geometry batching ------------------------------------------------------------------------------------------------
func _surface(material_key: String, at: Vector2) -> SurfaceTool:
	var key := "%s|%d|%d" % [material_key, floori(at.x / CHUNK), floori(at.y / CHUNK)]
	if not _surfaces.has(key):
		var tool := SurfaceTool.new()
		tool.begin(Mesh.PRIMITIVE_TRIANGLES)
		tool.set_material(_materials[material_key])
		_surfaces[key] = tool
	return _surfaces[key]


func _vertex(tool: SurfaceTool, p: Vector2, y: float) -> void:
	tool.set_normal(Vector3.UP)
	tool.set_uv(p * UV_SCALE)
	tool.add_vertex(Vector3(p.x, y, p.y))


func _triangle(material_key: String, a: Vector2, b: Vector2, c: Vector2, y: float) -> void:
	var cross := (b - a).cross(c - a)
	if absf(cross) < 0.0001:
		return
	var tool := _surface(material_key, (a + b + c) / 3.0)
	# Godot draws clockwise triangles (seen from above, x right and z down) as front faces.
	if cross > 0.0:
		_vertex(tool, a, y)
		_vertex(tool, b, y)
		_vertex(tool, c, y)
	else:
		_vertex(tool, a, y)
		_vertex(tool, c, y)
		_vertex(tool, b, y)


func _quad(material_key: String, a: Vector2, b: Vector2, c: Vector2, d: Vector2, y: float) -> void:
	_triangle(material_key, a, b, c, y)
	_triangle(material_key, a, c, d, y)


func _ribbon(material_key: String, points: PackedVector2Array, low: float, high: float, y: float, start_trim: float = 0.0, end_trim: float = 0.0) -> void:
	## A strip along a polyline from ``low`` to ``high`` metres toward the kerb side (the polyline's right in this
	## world, the normal (-d.z, d.x)). Strips are trimmed by ``start_trim`` / ``end_trim`` metres at the ends.
	var path := _trimmed(points, start_trim, end_trim)
	if path.size() < 2:
		return
	var left := PackedVector2Array()
	var right := PackedVector2Array()
	for i in path.size():
		var before := path[maxi(i - 1, 0)]
		var after := path[mini(i + 1, path.size() - 1)]
		var heading_in := (path[i] - before).normalized() if i > 0 else (after - path[i]).normalized()
		var heading_out := (after - path[i]).normalized() if i < path.size() - 1 else heading_in
		var normal_in := Vector2(-heading_in.y, heading_in.x)
		var normal_out := Vector2(-heading_out.y, heading_out.x)
		var normal := (normal_in + normal_out)
		var miter := 1.0
		if normal.length() > 0.001:
			normal = normal.normalized()
			miter = clampf(1.0 / maxf(normal.dot(normal_in), 0.5), 1.0, 2.0)
		else:
			normal = normal_in
		left.append(path[i] + normal * low * miter)
		right.append(path[i] + normal * high * miter)
	for i in path.size() - 1:
		_quad(material_key, left[i], right[i], right[i + 1], left[i + 1], y)


func _trimmed(points: PackedVector2Array, start_trim: float, end_trim: float) -> PackedVector2Array:
	if start_trim <= 0.0 and end_trim <= 0.0:
		return points
	var total := 0.0
	for i in points.size() - 1:
		total += points[i].distance_to(points[i + 1])
	if total <= start_trim + end_trim + 0.5:
		return PackedVector2Array()
	var result := PackedVector2Array()
	var travelled := 0.0
	result.append(_along(points, start_trim))
	for i in points.size() - 1:
		var span := points[i].distance_to(points[i + 1])
		var next_travelled := travelled + span
		if next_travelled > start_trim and next_travelled < total - end_trim:
			result.append(points[i + 1])
		travelled = next_travelled
	result.append(_along(points, total - end_trim))
	return result


func _along(points: PackedVector2Array, distance: float) -> Vector2:
	var left := distance
	for i in points.size() - 1:
		var span := points[i].distance_to(points[i + 1])
		if left <= span:
			return points[i].lerp(points[i + 1], left / maxf(span, 0.0001))
		left -= span
	return points[points.size() - 1]


func _polygon(material_key: String, polygon: PackedVector2Array, y: float) -> void:
	if polygon.size() < 3:
		return
	var indices := Geometry2D.triangulate_polygon(polygon)
	for i in range(0, indices.size(), 3):
		_triangle(material_key, polygon[indices[i]], polygon[indices[i + 1]], polygon[indices[i + 2]], y)


# -- streets ----------------------------------------------------------------------------------------------------------
func _build_streets(map: NetMap) -> void:
	var signalised := {}
	for signal_data in map.signals:
		signalised[str(signal_data.id)] = true
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		var points: PackedVector2Array = street.pts
		if points.size() < 2:
			continue
		var width := float(street.width)
		var two_way := str(street.rev) != ""
		var inner := -width * 0.5 if two_way else -width * 0.5 - RoadGeometry.SHOULDER
		var outer := width * 0.5 + RoadGeometry.SHOULDER
		_ribbon(ASPHALT, points, inner, outer, ROAD_TOP)
		road_count += 1
		# Kerb stone and pavement on the kerb side; a one-way street also has them on the other side.
		_ribbon(KERB, points, outer, outer + 0.35, KERB_TOP)
		_ribbon(PAVING, points, outer + 0.35, outer + CityLayout.SIDEWALK, PAVEMENT_TOP)
		if not two_way:
			_ribbon(KERB, points, inner - 0.35, inner, KERB_TOP)
			_ribbon(PAVING, points, inner - CityLayout.SIDEWALK, inner - 0.35, PAVEMENT_TOP)
		var length := _polyline_length(points)
		# Centre line of a two-way street (drawn once, by the carriageway with the smaller id), dashed.
		if two_way and str(edge_id) < str(street.rev) and length > 24.0:
			_dashes(points, inner, 9.0, length - 9.0)
		if length > 14.0:
			# Stop line, and a zebra crossing where the street ends at signals.
			_ribbon_cross(MARK, points, length - 1.4, 0.35, -width * 0.5 + 0.1, width * 0.5 - 0.1)
			if signalised.has(str(street["to"])) and length > 18.0:
				_zebra(points, length - 4.6, inner + 0.2, outer - 0.2)


func _frame_at(points: PackedVector2Array, distance: float) -> Dictionary:
	var at := _along(points, distance)
	var ahead := _along(points, distance + 0.5)
	var behind := _along(points, maxf(distance - 0.5, 0.0))
	var heading := (ahead - behind).normalized()
	return {"at": at, "heading": heading, "normal": Vector2(-heading.y, heading.x)}


func _polyline_length(points: PackedVector2Array) -> float:
	var total := 0.0
	for i in points.size() - 1:
		total += points[i].distance_to(points[i + 1])
	return total


func _dashes(points: PackedVector2Array, lateral: float, from_distance: float, to_distance: float) -> void:
	var t := from_distance
	var end := to_distance
	while t + 3.0 < end:
		var a := _frame_at(points, t)
		var b := _frame_at(points, t + 3.0)
		var half := 0.07
		_quad(MARK, (a.at as Vector2) + (a.normal as Vector2) * (lateral - half), (a.at as Vector2) + (a.normal as Vector2) * (lateral + half),
			(b.at as Vector2) + (b.normal as Vector2) * (lateral + half), (b.at as Vector2) + (b.normal as Vector2) * (lateral - half), MARK_TOP)
		t += 9.0


func _ribbon_cross(material_key: String, points: PackedVector2Array, distance: float, thickness: float, low: float, high: float) -> void:
	var a := _frame_at(points, distance)
	var b := _frame_at(points, distance + thickness)
	var na: Vector2 = a.normal
	var nb: Vector2 = b.normal
	_quad(material_key, (a.at as Vector2) + na * low, (a.at as Vector2) + na * high, (b.at as Vector2) + nb * high, (b.at as Vector2) + nb * low, MARK_TOP)


func _zebra(points: PackedVector2Array, distance: float, low: float, high: float) -> void:
	var lateral := low + 0.35
	while lateral + 0.5 < high:
		var a := _frame_at(points, distance)
		var b := _frame_at(points, distance + 3.0)
		_quad(ZEBRA, (a.at as Vector2) + (a.normal as Vector2) * lateral, (a.at as Vector2) + (a.normal as Vector2) * (lateral + 0.5),
			(b.at as Vector2) + (b.normal as Vector2) * (lateral + 0.5), (b.at as Vector2) + (b.normal as Vector2) * lateral, MARK_TOP + 0.008)
		lateral += 1.0


# -- junctions --------------------------------------------------------------------------------------------------------
func _build_junctions(map: NetMap) -> void:
	for node_id in map.nodes:
		var node: Dictionary = map.nodes[node_id]
		var shape: PackedVector2Array = node.shape
		if shape.size() < 3 or map.incoming(node_id).size() + map.outgoing(node_id).size() < 2:
			continue
		var asphalt := _grown(shape, RoadGeometry.SHOULDER)
		var pavement := _grown(shape, RoadGeometry.SHOULDER + CityLayout.SIDEWALK)
		if not asphalt.is_empty():
			_polygon(PAVING, pavement, PAVEMENT_TOP)
			_polygon(ASPHALT, asphalt, ROAD_TOP)
			junction_count += 1


func _grown(shape: PackedVector2Array, delta: float) -> PackedVector2Array:
	var grown := Geometry2D.offset_polygon(shape, delta, Geometry2D.JOIN_ROUND)
	var best := PackedVector2Array()
	var best_area := 0.0
	for polygon in grown:
		var area := 0.0
		for i in polygon.size():
			area += (polygon[i] as Vector2).cross(polygon[(i + 1) % polygon.size()])
		if absf(area) > best_area:
			best_area = absf(area)
			best = polygon
	return best


# -- footways and green areas -----------------------------------------------------------------------------------------
func _build_footways(layout: CityLayout) -> void:
	_index_pavements(NetMap.get_map())
	for walk in layout.walks:
		var points: PackedVector2Array = walk.pts
		if bool(walk.area):
			_polygon(PAVING, points, PAVEMENT_TOP + 0.015)
			_close_area_gaps(points, PAVEMENT_TOP + 0.015)
			continue
		var width := float(walk.width)
		var material := PAVING if str(walk.kind) in ["pedestrian", "living_street"] else CONCRETE
		_ribbon(material, points, -width * 0.5, width * 0.5, PAVEMENT_TOP + 0.03)


func _index_pavements(map: NetMap) -> void:
	## Every street segment with the distance from its centre line to the outer edge of its pavement, by grid cell.
	for edge_id in map.streets:
		var street: Dictionary = map.streets[edge_id]
		var points: PackedVector2Array = street.pts
		var edge := float(street.width) * 0.5 + RoadGeometry.SHOULDER + CityLayout.SIDEWALK
		for i in points.size() - 1:
			var a := points[i]
			var b := points[i + 1]
			var index := _pave_a.size()
			_pave_a.append(a)
			_pave_b.append(b)
			_pave_edge.append(edge)
			for cx in range(floori(minf(a.x, b.x) / PAVE_CELL), floori(maxf(a.x, b.x) / PAVE_CELL) + 1):
				for cy in range(floori(minf(a.y, b.y) / PAVE_CELL), floori(maxf(a.y, b.y) / PAVE_CELL) + 1):
					var key := Vector2i(cx, cy)
					if not _pave_grid.has(key):
						_pave_grid[key] = []
					(_pave_grid[key] as Array).append(index)


func _close_area_gaps(area: PackedVector2Array, y: float) -> void:
	## A pedestrian area from OpenStreetMap (the promenade between the two carriageways of a boulevard, a square) is traced a
	## few metres off the streets around it, so a strip of lawn showed between its edge and the kerb pavement. Pave that strip:
	## every point of the area's edge within AREA_GAP_MAX of a street's pavement is carried out to the pavement.
	var samples := PackedVector2Array()
	for i in area.size():
		var a := area[i]
		var b := area[(i + 1) % area.size()]
		var count := maxi(1, ceili(a.distance_to(b) / AREA_GAP_STEP))
		for k in count:
			samples.append(a.lerp(b, float(k) / float(count)))
	var pushed := PackedVector2Array()
	for p in samples:
		var best_gap := INF
		var best_point := p
		var base := Vector2i(floori(p.x / PAVE_CELL), floori(p.y / PAVE_CELL))
		for cx in range(base.x - 1, base.x + 2):
			for cy in range(base.y - 1, base.y + 2):
				for index in _pave_grid.get(Vector2i(cx, cy), []):
					var closest := Geometry2D.get_closest_point_to_segment(p, _pave_a[index], _pave_b[index])
					var gap := p.distance_to(closest) - _pave_edge[index]
					if gap < best_gap:
						best_gap = gap
						best_point = closest
		var target := p
		if best_gap > 0.0 and best_gap <= AREA_GAP_MAX:
			# A little past the pavement's edge, so the two surfaces overlap instead of meeting in a hairline.
			target = p + (best_point - p).normalized() * (best_gap + 0.3)
			if Geometry2D.is_point_in_polygon((p + target) * 0.5, area):
				target = p   # the street lies across the area, not beside it
		pushed.append(target)
	for i in samples.size():
		var j := (i + 1) % samples.size()
		if pushed[i] != samples[i] or pushed[j] != samples[j]:
			_quad(PAVING, samples[i], samples[j], pushed[j], pushed[i], y)


func _build_ground(map: NetMap) -> void:
	## The built-up ground of the whole city (courtyards, plots and pavements between the streets): paving, just
	## under the pavements. Parks lie on top of it.
	var margin := 60.0
	var low := Vector2(-map.half.x - margin, -map.half.y - margin)
	var high := Vector2(map.half.x + margin, map.half.y + margin)
	var step := CHUNK
	var x := low.x
	while x < high.x:
		var z := low.y
		while z < high.y:
			var a := Vector2(x, z)
			var b := Vector2(minf(x + step, high.x), minf(z + step, high.y))
			_quad(PAVING, a, Vector2(b.x, a.y), b, Vector2(a.x, b.y), 0.09)
			z += step
		x += step


func _build_green(layout: CityLayout) -> void:
	# The parks and gardens are painted on the terrain (Terrain3D, same lawn texture), so there is no second lawn mesh over
	# them to meet the terrain in a visible seam; only the green inside the roundabouts, which the terrain does not know, is drawn.
	# The green inside every roundabout, inside its pavement ring.
	for ring in layout.islands:
		for lawn in Geometry2D.offset_polygon(ring, -8.5, Geometry2D.JOIN_ROUND):
			if lawn.size() >= 3:
				_polygon(GRASS, lawn, GREEN_TOP)


func _emit() -> void:
	var by_chunk: Dictionary = {}
	for key in _surfaces:
		var parts := (key as String).split("|")
		var chunk_key := "%s|%s" % [parts[1], parts[2]]
		if not by_chunk.has(chunk_key):
			by_chunk[chunk_key] = []
		(by_chunk[chunk_key] as Array).append(_surfaces[key])
	var keys := by_chunk.keys()
	keys.sort()
	for chunk_key in keys:
		var mesh := ArrayMesh.new()
		for tool in by_chunk[chunk_key]:
			(tool as SurfaceTool).commit(mesh)
		var instance := MeshInstance3D.new()
		instance.name = "RoadChunk_%s" % (chunk_key as String).replace("|", "_").replace("-", "m")
		instance.mesh = mesh
		instance.add_to_group("roads")
		instance.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		add_child(instance)
