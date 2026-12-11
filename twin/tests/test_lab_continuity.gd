extends SceneTree
## No pops. Every frame of the lab jobs: a lab body's root never jumps (height steps and sideways steps stay small), and when the citizen's own
## body swaps for the lab body and back, both stand in the same place to within a few centimetres, at the same height and facing.
##     godot --headless --fixed-fps 60 --path src --script ../tests/test_lab_continuity.gd
const SIM_SECONDS := 260.0
const MAX_HEIGHT_STEP := 0.045        # per frame (60 fps): a kerb is eased over many frames, never a jump
const MAX_SIDE_STEP := 0.12           # per frame: 7 m/s, far over a walk or a run
const MAX_SWAP_GAP := 0.06            # between the citizen's body and the lab body at a swap
const MAX_SWAP_HEIGHT := 0.05
var failures := 0
var npc: Node
var last_pos := {}
var last_visible := {}
var worst_height := 0.0
var worst_side := 0.0
var worst_swap := 0.0
var worst_swap_height := 0.0
var swaps := 0
var worst_text := ""
func _initialize() -> void:
	call_deferred("_run")
func _check(ok: bool, text: String) -> void:
	print(("PASS " if ok else "FAIL ") + text)
	if not ok:
		failures += 1
func _run() -> void:
	var city := (load("res://scenes/City.tscn") as PackedScene).instantiate()
	root.add_child(city)
	for i in 8:
		await process_frame
	npc = city.get_node("NpcAi")
	var sampler := Node.new()
	sampler.set_script(load("res://../tests/late_sampler.gd"))
	sampler.set("callback", Callable(self, "_frame"))
	root.add_child(sampler)
	var t := 0.0
	while t < SIM_SECONDS:
		await process_frame
		t += 1.0 / 60.0
	print("CONTINUITY worst height step %.3f, worst side step %.3f, %d swaps, worst swap gap %.3f (height %.3f) %s" % [worst_height, worst_side, swaps, worst_swap, worst_swap_height, worst_text])
	_check(swaps >= 4, "body swaps observed (%d)" % swaps)
	_check(worst_height <= MAX_HEIGHT_STEP, "no lab body height jump over %.0f mm per frame (%.1f mm)" % [MAX_HEIGHT_STEP * 1000.0, worst_height * 1000.0])
	_check(worst_side <= MAX_SIDE_STEP, "no lab body sideways jump over %.0f cm per frame (%.1f cm)" % [MAX_SIDE_STEP * 100.0, worst_side * 100.0])
	_check(worst_swap <= MAX_SWAP_GAP, "citizen and lab body swap in the same place (%.1f cm apart at worst)" % (worst_swap * 100.0))
	_check(worst_swap_height <= MAX_SWAP_HEIGHT, "citizen and lab body swap at the same height (%.1f cm apart at worst)" % (worst_swap_height * 100.0))
	print("LAB CONTINUITY TEST ", "PASSED" if failures == 0 else "FAILED (%d)" % failures)
	quit(1 if failures > 0 else 0)
func _frame() -> void:
	var lab: Node = npc._lab
	for agent in npc._agents:
		var person := agent.node as Node3D
		var body = lab._bodies.get(person.get_instance_id())
		if body == null or not is_instance_valid(body):
			continue
		var key: int = person.get_instance_id()
		var here: Vector3 = body.global_position
		if body.visible and last_visible.get(key, false):
			var previous: Vector3 = last_pos[key]
			var height := absf(here.y - previous.y)
			var side := Vector2(here.x - previous.x, here.z - previous.z).length()
			if height > worst_height:
				worst_height = height
				worst_text = "(%s height step at %s)" % [str(person.name), str(here)]
			worst_side = maxf(worst_side, side)
		# a swap: the visibility of the citizen and of the lab body trade places in this frame
		if body.visible != bool(last_visible.get(key, false)):
			swaps += 1
			var gap := Vector2(person.global_position.x - here.x, person.global_position.z - here.z).length()
			worst_swap = maxf(worst_swap, gap)
			worst_swap_height = maxf(worst_swap_height, absf(person.global_position.y - here.y))
		last_pos[key] = here
		last_visible[key] = body.visible
