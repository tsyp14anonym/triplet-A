extends SceneTree

## Laptop navigation: while Ctrl is held the left button stands in for the middle (scroll-wheel) button.
## Ctrl + left drag orbits, Ctrl + Shift + left drag pans, Ctrl + Alt + left drag dollies; pressing or releasing Ctrl
## mid-drag switches between that and the ordinary left-drag ground pan without a jump, and a Ctrl click never selects.

var camera: Camera3D
var failures: Array[String] = []


func _init() -> void:
	call_deferred("_test")


func _key(keycode: Key, pressed: bool) -> void:
	var event := InputEventKey.new()
	event.keycode = keycode
	event.physical_keycode = keycode
	event.pressed = pressed
	Input.parse_input_event(event)
	Input.flush_buffered_events()


func _button(pressed: bool, position := Vector2(400, 300)) -> void:
	var event := InputEventMouseButton.new()
	event.button_index = MOUSE_BUTTON_LEFT
	event.pressed = pressed
	event.position = position
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
	root.push_input(event)


func _move(relative: Vector2, held := true) -> void:
	var event := InputEventMouseMotion.new()
	event.relative = relative
	event.position = Vector2(400, 300) + relative
	event.button_mask = MOUSE_BUTTON_MASK_LEFT if held else 0
	root.push_input(event)


func _drag(steps: int, relative: Vector2) -> void:
	for index in steps:
		_move(relative)


func _check(condition: bool, message: String) -> void:
	if not condition:
		failures.append(message)


func _place() -> void:
	camera.global_position = Vector3(0.0, 60.0, 80.0)
	camera.look_at(Vector3.ZERO, Vector3.UP)
	camera.call("_reset_orbit_from_view")


func _test() -> void:
	# The headless window is tiny and the project stretches content to its base size, which would scale every mouse
	# move many times over; pixels must be pixels here.
	root.content_scale_mode = Window.CONTENT_SCALE_MODE_DISABLED
	root.size = Vector2i(1280, 720)
	var viewport_root := Node3D.new()
	root.add_child(viewport_root)
	camera = Camera3D.new()
	camera.set_script(load("res://scripts/free_look_camera.gd"))
	viewport_root.add_child(camera)
	camera.current = true
	await process_frame
	camera.set_process(false)

	# 1. Ctrl + left drag orbits: the camera swings round the pivot, keeping its distance, and does not pan the ground.
	_place()
	var pivot: Vector3 = camera.get("_orbit_pivot")
	var start := camera.global_position
	var start_distance := start.distance_to(pivot)
	_key(KEY_CTRL, true)
	_button(true)
	_check(str(camera.get("_middle_drag_mode")) == "orbit", "Ctrl + left press did not start a middle-style orbit (mode '%s')" % str(camera.get("_middle_drag_mode")))
	_drag(20, Vector2(6, 0))
	var orbit_distance := camera.global_position.distance_to(camera.get("_orbit_pivot") as Vector3)
	_check(camera.global_position.distance_to(start) > 5.0, "Ctrl + left drag did not move the camera")
	_check(absf(orbit_distance - start_distance) < 0.5, "Ctrl + left drag changed the orbit distance (%.2f -> %.2f): it panned or dollied instead of orbiting" % [start_distance, orbit_distance])
	_button(false)
	_check(not bool(camera.get("_ctrl_navigating")) and str(camera.get("_middle_drag_mode")).is_empty(), "releasing the left button did not end Ctrl navigation")

	# 2. Ctrl + Shift + left drag pans: the view direction stays the same.
	_place()
	var basis_before := camera.global_transform.basis
	_key(KEY_SHIFT, true)
	_button(true)
	_check(str(camera.get("_middle_drag_mode")) == "pan", "Ctrl + Shift + left press did not pan (mode '%s')" % str(camera.get("_middle_drag_mode")))
	start = camera.global_position
	_drag(10, Vector2(5, 3))
	_check(camera.global_position.distance_to(start) > 0.5, "Ctrl + Shift + left drag did not move the camera")
	_check((camera.global_transform.basis.z - basis_before.z).length() < 0.001, "Ctrl + Shift + left drag rotated the view instead of panning")
	# Releasing Shift mid-drag switches to orbit at once.
	_key(KEY_SHIFT, false)
	_move(Vector2(4, 0))
	_check(str(camera.get("_middle_drag_mode")) == "orbit", "releasing Shift mid-drag did not switch to orbit")
	_button(false)

	# 3. Ctrl + Alt + left drag dollies toward the pivot.
	_place()
	pivot = camera.get("_orbit_pivot")
	start_distance = camera.global_position.distance_to(pivot)
	_key(KEY_ALT, true)
	_button(true)
	_check(str(camera.get("_middle_drag_mode")) == "dolly", "Ctrl + Alt + left press did not dolly (mode '%s')" % str(camera.get("_middle_drag_mode")))
	_drag(10, Vector2(0, -8))
	_check(absf(camera.global_position.distance_to(pivot) - start_distance) > 0.5, "Ctrl + Alt + left drag did not change the distance to the pivot")
	_button(false)
	_key(KEY_ALT, false)

	# 4. A Ctrl click with no drag never selects (nothing to select here; it must simply end cleanly and not move).
	_place()
	start = camera.global_position
	_button(true)
	_button(false)
	_check(camera.global_position.distance_to(start) < 0.001, "a Ctrl click without dragging moved the camera")
	_check(not bool(camera.get("_ctrl_navigating")), "a Ctrl click left Ctrl navigation on")

	# 5. Releasing Ctrl mid-drag hands over to the ordinary ground pan smoothly; pressing it again resumes the orbit.
	_place()
	_button(true)
	_drag(5, Vector2(6, 0))
	_key(KEY_CTRL, false)
	var before_handover := camera.global_position
	_move(Vector2(6, 0))
	_check(not bool(camera.get("_ctrl_navigating")), "releasing Ctrl mid-drag did not leave Ctrl navigation")
	_check(camera.global_position.distance_to(before_handover) < 6.0, "releasing Ctrl mid-drag made the camera jump %.2f m" % camera.global_position.distance_to(before_handover))
	_key(KEY_CTRL, true)
	_move(Vector2(6, 0))
	_check(str(camera.get("_middle_drag_mode")) == "orbit", "pressing Ctrl again mid-drag did not resume the orbit")
	_button(false)
	_key(KEY_CTRL, false)
	_check(int(camera.get("_drag_distance")) >= 6, "a drag that started as Ctrl navigation could end as a selection click")

	# 6. Without Ctrl the left button is untouched: a left drag is the ground pan, never the middle-button emulation.
	_place()
	_button(true)
	_drag(5, Vector2(6, 0))
	_check(not bool(camera.get("_ctrl_navigating")) and str(camera.get("_middle_drag_mode")).is_empty(), "a plain left drag turned on middle-button navigation")
	_button(false)

	# 7. A release missed outside the window does not leave the emulation stuck.
	_key(KEY_CTRL, true)
	_place()
	_button(true)
	_drag(2, Vector2(4, 0))
	_move(Vector2(4, 0), false)
	_check(not bool(camera.get("_ctrl_navigating")), "a move with no button held did not end a stuck Ctrl navigation")
	_key(KEY_CTRL, false)

	if failures.is_empty():
		print("CTRL MIDDLE NAVIGATION TEST PASSED")
		quit(0)
	else:
		for failure in failures:
			printerr("CTRL MIDDLE NAVIGATION TEST FAILED: " + failure)
		quit(1)
