extends Node
## Calls `callback` once per frame after every other node has processed (so it sees the poses that are drawn).
var callback := Callable()
func _init() -> void:
	process_priority = 1000000
func _process(_delta: float) -> void:
	if callback.is_valid():
		callback.call()
