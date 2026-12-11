extends Node

## Sets the application's window icon (the TSYP14 square logo). The engine applies its own icon during startup, so the logo is
## set once the first frames are up and again a little later to be sure it sticks. On desktops that take a window's own icon
## (X11 / XWayland) this is what the dock and task switcher show.
##
## It also keeps the loading screen up after the engine's boot splash goes: the splash only covers the frames before the
## city's first one, and the startup work that follows (the world sanitizer replay, then the static batcher, which stalls
## one frame for seconds) would otherwise freeze the running city just after it appears. A curtain drawn exactly like the
## boot splash stays on top from the first frame until the batch is built and frames have run smoothly for a moment, so
## the loading screen reads as one and the city is never seen frozen. Test scripts (--script) do not get it unless they
## pass loading_curtain=1.

signal curtain_lifted

const ICON_PATH := "res://assets/branding/lg-out.png"
const SPLASH_PATH := "res://assets/branding/splash.png"
## Smooth frames (each under SMOOTH_FRAME_SECONDS, i.e. no hitch even on a slow machine) needed after the batch before the curtain lifts.
const SETTLED_SECONDS := 0.75
const SMOOTH_FRAME_SECONDS := 0.1
const FADE_SECONDS := 0.3
## The curtain never stays longer than this, whatever happens to the startup work.
const CURTAIN_TIMEOUT_MSEC := 90000
## Frames after the main scene appears to look for the batcher before deciding the scene has none.
const BATCHER_SEARCH_FRAMES := 30

var curtain_up := false
var _curtain: CanvasLayer
var _curtain_started := 0
var _scene_frames := 0
var _smooth_seconds := 0.0
var _fading := false

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	if DisplayServer.get_name().to_lower() == "headless":
		set_process(false)
		return
	var forced := OS.get_cmdline_user_args().has("loading_curtain=1")
	if forced or Engine.get_main_loop().get_script() == null:
		_raise_curtain()
	else:
		set_process(false)
	for delay in [0.4, 1.5, 4.0]:
		await get_tree().create_timer(float(delay), true, false, true).timeout
		_apply()

func _apply() -> void:
	var image := Image.load_from_file(ProjectSettings.globalize_path(ICON_PATH))
	if image != null and not image.is_empty():
		image.convert(Image.FORMAT_RGBA8)
		image.resize(256, 256, Image.INTERPOLATE_LANCZOS)
		DisplayServer.set_icon(image)


func _raise_curtain() -> void:
	## Drawn like the boot splash (application/boot_splash: background colour, image kept at its aspect ratio and centred,
	## filtered), so the hand-over from the engine's splash is invisible.
	_curtain = CanvasLayer.new()
	_curtain.layer = 128
	_curtain.name = "LoadingCurtain"
	var background := ColorRect.new()
	background.color = ProjectSettings.get_setting("application/boot_splash/bg_color", Color(0.067, 0.075, 0.098))
	background.set_anchors_preset(Control.PRESET_FULL_RECT)
	background.mouse_filter = Control.MOUSE_FILTER_STOP
	_curtain.add_child(background)
	var texture := load(SPLASH_PATH) as Texture2D
	if texture != null and bool(ProjectSettings.get_setting("application/boot_splash/show_image", true)):
		var image := TextureRect.new()
		image.texture = texture
		image.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
		image.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
		image.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR if bool(ProjectSettings.get_setting("application/boot_splash/use_filter", true)) else CanvasItem.TEXTURE_FILTER_NEAREST
		image.set_anchors_preset(Control.PRESET_FULL_RECT)
		image.mouse_filter = Control.MOUSE_FILTER_IGNORE
		background.add_child(image)
	add_child(_curtain)
	curtain_up = true
	_curtain_started = Time.get_ticks_msec()

func _process(delta: float) -> void:
	if not curtain_up or _fading:
		return
	if Time.get_ticks_msec() - _curtain_started > CURTAIN_TIMEOUT_MSEC:
		_lift_curtain("timeout")
		return
	if get_tree().current_scene == null:
		return
	_scene_frames += 1
	var batcher := get_tree().get_first_node_in_group(&"static_mesh_batcher")
	if batcher == null:
		if _scene_frames > BATCHER_SEARCH_FRAMES:
			_lift_curtain("no batcher")
		return
	if not bool(batcher.get("done")):
		_smooth_seconds = 0.0
		return
	_smooth_seconds = _smooth_seconds + delta if delta < SMOOTH_FRAME_SECONDS else 0.0
	if _smooth_seconds >= SETTLED_SECONDS:
		_lift_curtain("settled")

func _lift_curtain(reason: String) -> void:
	_fading = true
	print("LOADING_CURTAIN lifted after %d ms (%s)" % [Time.get_ticks_msec() - _curtain_started, reason])
	var background := _curtain.get_child(0) as CanvasItem
	var fade := create_tween()
	fade.tween_property(background, "modulate:a", 0.0, FADE_SECONDS)
	await fade.finished
	_curtain.queue_free()
	_curtain = null
	curtain_up = false
	curtain_lifted.emit()
