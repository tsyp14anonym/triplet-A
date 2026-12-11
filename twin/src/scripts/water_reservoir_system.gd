extends Node3D

## Reserve six existing green utility parcels in the live city. Clearing only
## decorative park trees preserves road, building, pedestrian, and vehicle
## layouts while making each reservoir compound visibly and physically clear.

func _ready() -> void:
	var city := get_parent()
	if city == null:
		return
	var layout := CityLayout.get_layout()
	for site_value in get_tree().get_nodes_in_group("water_reservoir_sites"):
		var site := site_value as Node3D
		# The parcel the layout reserved for this site; the compound (made for an 80 m parcel) is scaled to fit it.
		if layout.reservoirs.has(site.name):
			site.position = layout.reservoirs[site.name] as Vector3
			site.scale = Vector3.ONE * (CityLayout.RESERVOIR_PARCEL / 80.0)
			site.set_meta("parcel_half_extent", CityLayout.RESERVOIR_PARCEL * 0.5)
		else:
			site.visible = false
		var block_name := str(site.get_meta("park_block", ""))
		var park := city.get_node_or_null("CityBackdrop/OuterDistricts/%s" % block_name) as Node3D
		if park == null:
			continue
		park.set_meta("zone", "water_utility")
