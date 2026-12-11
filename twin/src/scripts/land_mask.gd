class_name LandMask
extends RefCounted

## Dry ground or water at any world position, read from the terrain's own height map (terrain/height.f32.gz), so anything that
## needs to know can ask before the terrain node exists (the city layout) as well as after.

static var _image: Image
static var _meta: Dictionary = {}


static func _load() -> void:
	if _image != null:
		return
	_meta = JSON.parse_string(FileAccess.get_file_as_string("res://terrain/terrain.json")) as Dictionary
	var bytes := FileAccess.get_file_as_bytes("res://terrain/height.f32.gz").decompress_dynamic(-1, FileAccess.COMPRESSION_GZIP)
	var samples := int(_meta.samples)
	_image = Image.create_from_data(samples, samples, false, Image.FORMAT_RF, bytes)


static func height_at(p: Vector2) -> float:
	_load()
	var extent := float(_meta.extent)
	var samples := int(_meta.samples)
	var px := int((p.x + extent * 0.5) / extent * float(samples))
	var py := int((p.y + extent * 0.5) / extent * float(samples))
	if px < 0 or py < 0 or px >= samples or py >= samples:
		return NAN
	return _image.get_pixel(px, py).r


static func is_land(p: Vector2, margin: float = 0.6) -> bool:
	var height := height_at(p)
	return not is_nan(height) and height > float(_meta.water_level) + margin
