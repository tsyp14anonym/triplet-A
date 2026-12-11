extends Node3D

## The central blocks of the city: every building whose lot lies in the middle 4 x 4 of the 8 x 8 block grid that
## used to name the city's sectors (now cut by sumo/city_sectors.json). Models, sizes and turns come from BuildingPlacer; ``Block_rXcY`` containers
## keep the buildings of each block together, as the utility and sector systems expect.

var blocks: Dictionary = {}
var building_count := 0


func _ready() -> void:
	name = "Buildings"
	var layout := CityLayout.get_layout()
	var map := layout.map
	for row in range(2, 6):
		for column in range(2, 6):
			var cell := Vector2i(column, row)
			var block := Node3D.new()
			block.name = "Block_r%dc%d" % [row + 1, column + 1]
			block.position = BuildingPlacer.cell_centre(cell, map)
			block.set_meta("grid_row", row + 1)
			block.set_meta("grid_column", column + 1)
			add_child(block)
			blocks[cell] = block
	var index_in_block: Dictionary = {}
	for assign in BuildingPlacer.assignments():
		var cell: Vector2i = assign.cell
		if not blocks.has(cell):
			continue
		var next_index: int = int(index_in_block.get(cell, 0)) + 1
		index_in_block[cell] = next_index
		var block := blocks[cell] as Node3D
		var node := BuildingPlacer.spawn(assign, block, "buildings", next_index, "%s_Building" % block.name)
		if node != null:
			building_count += 1
	BuildingPlacer.spawn_trees(layout, func(cell: Vector2i) -> Node3D: return blocks.get(cell, null))
