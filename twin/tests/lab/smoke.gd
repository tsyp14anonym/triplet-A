extends SceneTree
const Character := preload("res://lab/character.gd")
func _initialize():
	var w = load("res://lab/showcase.tscn").instantiate()
	root.add_child(w)
	run(w)
func run(w):
	while not w.ready_done: await process_frame
	var a: Character = w.alex
	print("nav maps ", NavigationServer3D.get_maps().size(), " alex at ", a.global_position, " yaw ", a.yaw())
	await a.walk_to(Vector3(-24, 0, 4.5))
	print("after walk ", a.global_position, " state ", a.state)
	a.set_state("idle")
	await a.wait(0.5)
	print("hips ", a.att["Hips"].global_position, " head ", a.att["Head"].global_position)
	print("door slots ", w.props["door"].slots.keys())
	print("hips_g sit ", a.hips_g("sit"))
	quit()
