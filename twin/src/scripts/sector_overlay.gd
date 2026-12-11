extends Node3D

## Marks the city sectors on the ground: a clear colour wash over each sector's built-up ground, a crisp border band and a
## large letter above its centre, so the overview camera reads the city as sectors A to K. Wash and border follow the sector's
## clean outline (sumo/city_sectors.json, tools/sector_outlines.py): neighbours share each border line exactly. Both are presentation only (no collisions, no shadows).
## Everything starts hidden: the operator shows all sectors or only chosen ones (Assets tab, or the device interface).

const Sectors := preload("res://scripts/city_sectors.gd")
const WASH_Y := 0.215
const LETTER_Y := 110.0
const WASH_ALPHA := 0.26
const BORDER_ALPHA := 0.95
const BORDER_WIDTH := 3.2
## The border band starts this far inside the shared line, so two neighbours' bands sit side by side with a hairline between.
const BORDER_INSET := 0.25

static var _material: StandardMaterial3D


static func colour_of(sector: String) -> Color:
	var index := Sectors.IDS.find(sector.to_upper())
	return Color.from_hsv(fmod(float(index) * 0.083 + 0.02, 1.0), 0.78 if index % 2 == 0 else 0.62, 0.98)


static func _vertex_colour_material() -> StandardMaterial3D:
	if _material == null:
		_material = StandardMaterial3D.new()
		_material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
		_material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		_material.vertex_color_use_as_albedo = true
		_material.cull_mode = BaseMaterial3D.CULL_DISABLED
		_material.disable_receive_shadows = true
		_material.render_priority = 1
	return _material

func _ready() -> void:
	name = "SectorOverlay"
	for index in Sectors.IDS.size():
		var sector := str(Sectors.IDS[index])
		var colour := colour_of(sector)
		var centre := Sectors.centre(sector)
		# The fill and the border both come from the sector's clean outline: two neighbours share the same border line, so
		# their fills meet edge to edge, and each border band lies just inside its own side of the line.
		var wash := MeshInstance3D.new()
		wash.name = "SectorWash_%s" % sector
		wash.mesh = Sectors.outline_mesh(sector, WASH_Y, Color(colour.r, colour.g, colour.b, WASH_ALPHA))
		wash.material_override = _vertex_colour_material()
		wash.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		wash.set_meta("sector", sector)
		wash.visible = false
		add_child(wash)
		var border := MeshInstance3D.new()
		border.name = "SectorBorder_%s" % sector
		border.mesh = Sectors.outline_ribbon(sector, WASH_Y + 0.01, BORDER_WIDTH, Color(colour.r, colour.g, colour.b, BORDER_ALPHA), BORDER_INSET)
		border.material_override = _vertex_colour_material()
		border.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
		border.set_meta("sector", sector)
		border.visible = false
		add_child(border)
		var letter := Label3D.new()
		letter.name = "SectorLetter_%s" % sector
		letter.text = sector
		letter.font_size = 480
		letter.pixel_size = 0.17
		letter.outline_size = 110
		letter.billboard = BaseMaterial3D.BILLBOARD_ENABLED
		# A light tint of the sector's colour on a near-black outline: every letter reads on any wash.
		var light := colour.lerp(Color.WHITE, 0.55)
		letter.modulate = Color(light.r, light.g, light.b, 1.0)
		letter.outline_modulate = Color(0.02, 0.03, 0.05, 1.0)
		# Drawn over everything (the wash, roofs, trees) so it stays readable from any angle.
		letter.no_depth_test = true
		letter.render_priority = 4
		letter.outline_render_priority = 3
		letter.shaded = false
		letter.fixed_size = false
		letter.position = Vector3(centre.x, LETTER_Y, centre.z)
		letter.set_meta("sector", sector)
		letter.visible = false
		add_child(letter)

func set_sector_visible(sector: String, shown: bool) -> void:
	for child in get_children():
		if str(child.get_meta("sector", "")) == sector.to_upper():
			(child as Node3D).visible = shown

func set_all_visible(shown: bool) -> void:
	for sector in Sectors.IDS:
		set_sector_visible(str(sector), shown)

func shown_sectors() -> Array:
	var out: Array = []
	for child in get_children():
		if child is MeshInstance3D and str(child.name).begins_with("SectorWash_") and (child as Node3D).visible:
			out.append(str(child.get_meta("sector", "")))
	out.sort()
	return out
