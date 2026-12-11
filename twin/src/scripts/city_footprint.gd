extends RefCounted

## The usable city: the tilted rectangle between the long avenue behind it, the lines parallel to its outermost side streets and
## the lake (terrain/city_footprint.png, written by add_mountains.py). Everything that is part of the city stands inside it; the
## wild ground beyond (the foothills and mountains) carries nothing built.

const AVENUE_SLOPE := -0.4021
const AVENUE_OFFSET := -426.2
const AVENUE_CLEAR := 30.0

static var _image: Image
static var _extent := 6144.0


static func _load() -> void:
	if _image != null:
		return
	var meta := JSON.parse_string(FileAccess.get_file_as_string("res://terrain/terrain.json")) as Dictionary
	_extent = float(meta.extent)
	_image = Image.load_from_file(ProjectSettings.globalize_path("res://terrain/city_footprint.png"))
	if _image == null:
		_image = Image.create(8, 8, false, Image.FORMAT_L8)
		_image.fill(Color.WHITE)


## True when the world position (x, z) is inside the usable city, or within `margin` metres of it.
static func contains(p: Vector2, margin: float = 0.0) -> bool:
	_load()
	# Nothing stands on the long avenue behind the city or beyond it (its centre line: z = AVENUE_SLOPE * x + AVENUE_OFFSET).
	if (p.y - (AVENUE_SLOPE * p.x + AVENUE_OFFSET)) / sqrt(AVENUE_SLOPE * AVENUE_SLOPE + 1.0) <= AVENUE_CLEAR:
		return false
	var size := _image.get_width()
	var cell := _extent / float(size)
	var reach := int(ceil(margin / cell))
	var px := int((p.x + _extent * 0.5) / cell)
	var py := int((p.y + _extent * 0.5) / cell)
	for dy in range(-reach, reach + 1):
		for dx in range(-reach, reach + 1):
			var x := px + dx
			var y := py + dy
			if x >= 0 and y >= 0 and x < size and y < size and _image.get_pixel(x, y).r > 0.5:
				return true
	return false
