extends Node3D

## Everything outside the central blocks: the outer districts of the 8 x 8 block grid (``OuterBlock_rXcY``, group
## ``backdrop_buildings``) and the landscape around the city.

var blocks: Dictionary = {}


func _ready() -> void:
	name = "CityBackdrop"
	var layout := CityLayout.get_layout()
	var map := layout.map
	var districts := Node3D.new()
	districts.name = "OuterDistricts"
	add_child(districts)
	for row in 8:
		for column in 8:
			var cell := Vector2i(column, row)
			if BuildingPlacer.is_core_cell(cell):
				continue
			var block := Node3D.new()
			block.name = "OuterBlock_r%dc%d" % [row + 1, column + 1]
			block.position = BuildingPlacer.cell_centre(cell, map)
			block.add_to_group("city_districts")
			block.set_meta("grid_row", row + 1)
			block.set_meta("grid_column", column + 1)
			districts.add_child(block)
			blocks[cell] = block
	var index_in_block: Dictionary = {}
	for assign in BuildingPlacer.assignments():
		var cell: Vector2i = assign.cell
		if not blocks.has(cell):
			continue
		var next_index: int = int(index_in_block.get(cell, 0)) + 1
		index_in_block[cell] = next_index
		var block := blocks[cell] as Node3D
		var before := block.get_child_count()
		BuildingPlacer.spawn(assign, block, "backdrop_buildings", next_index, "BackdropBlock_%s_Building" % block.name.trim_prefix("OuterBlock_"))
		# Nothing is built on the lake, or on the hills that rise around the city.
		for child_index in range(block.get_child_count() - 1, before - 1, -1):
			var built := block.get_child(child_index) as Node3D
			if built != null and (not LandMask.is_land(Vector2(built.global_position.x, built.global_position.z), 1.0) or LandMask.height_at(Vector2(built.global_position.x, built.global_position.z)) > 2.0):
				block.remove_child(built)
				built.queue_free()
	BuildingPlacer.spawn_trees(layout, func(cell: Vector2i) -> Node3D: return blocks.get(cell, null))
