extends Resource
## Real state values for one prop (door angle, drawer extension, lamp on, ...). Visuals read from this.


@export var values: Dictionary = {}

func get_v(k: String, d = null):
	return values.get(k, d)

func set_v(k: String, v) -> void:
	values[k] = v
