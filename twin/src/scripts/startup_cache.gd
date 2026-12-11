extends RefCounted

## The stored map. Everything the city would otherwise work out at every launch from a map that does not change (where the sanitizer
## moved each prop, where each job station stands, the lab sites, which windows glow, the lab bodies' measurements...) is kept in
## src/cache/<name>.bin, committed with the project. The city only reads it: it is built once, by tools/bake_map.gd, which the
## launcher runs before the city starts whenever the map or a script that computes it has changed (cache/bake_manifest.json records
## what the stored map was built from). The scripts that compute it stay as they are, for the next time the map changes.
##
## A stored answer is keyed by the map (every file under sumo/ and scenes/) and by the world values it was computed from, never by
## the source of the scripts: an edit elsewhere in a script (a comment, a new feature, a test print) no longer throws the stored map
## away and makes the running city work it all out again. A launch whose world differs (no bake since the map changed) still
## computes and stores the answer itself, so it is never wrong, only slow once.
## A file keeps the last few keys, newest first (the control room and a bare test city build slightly different worlds).

const DIRECTORY := "res://cache"
const KEEP := 3
const MANIFEST := "res://cache/bake_manifest.json"
## Folders whose files are the map itself.
const MAP_FOLDERS := ["res://sumo", "res://scenes", "res://terrain"]
const MAP_EXTENSIONS := ["json", "xml", "tscn", "sumocfg", "gz"]

## Set by tools/bake_map.gd: every stored answer is computed afresh and stored again.
static var rebuild := false
## Every script some stored answer is computed by (filled as the city starts): the bake records their state in the manifest.
static var sources := {}
static var _map_key := ""


static func fingerprint(parts: Array, source_scripts: Array = []) -> String:
	## The key of a stored answer: the map and the input values. The scripts that compute it are noted for the bake manifest, not keyed.
	var text := PackedStringArray([map_key()])
	for part in parts:
		text.append(str(part))
	for script_path in source_scripts:
		sources[str(script_path)] = true
	return "\n".join(text).md5_text()


static func map_key() -> String:
	## One hash of every map file (the SUMO network and geography, the hand-built scenes).
	if _map_key.is_empty():
		var text := PackedStringArray()
		for path in map_files():
			text.append("%s=%s" % [path, FileAccess.get_md5(path)])
		_map_key = "\n".join(text).md5_text()
	return _map_key


static func map_files() -> Array:
	var files: Array = []
	for folder in MAP_FOLDERS:
		for file in DirAccess.get_files_at(str(folder)):
			if MAP_EXTENSIONS.has(file.get_extension()):
				files.append("%s/%s" % [folder, file])
	files.sort()
	return files


static func write_manifest() -> void:
	## What the stored map was built from: the map and the state of every script that computed part of it. The launcher bakes again
	## when any of them has changed.
	var scripts := {}
	var names := sources.keys()
	names.sort()
	for path in names:
		scripts[ProjectSettings.globalize_path(str(path)).trim_prefix(ProjectSettings.globalize_path("res://"))] = FileAccess.get_md5(str(path))
	var map := {}
	for path in map_files():
		map[ProjectSettings.globalize_path(str(path)).trim_prefix(ProjectSettings.globalize_path("res://"))] = FileAccess.get_md5(str(path))
	var file := FileAccess.open(MANIFEST, FileAccess.WRITE)
	if file != null:
		file.store_string(JSON.stringify({"map_key": map_key(), "map": map, "scripts": scripts}, "\t", true))
		file.close()


static func fetch(name: String, key: String) -> Variant:
	## The stored result, or null when there is none for this fingerprint.
	var path := "%s/%s.bin" % [DIRECTORY, name]
	if rebuild or OS.get_environment("CGZ_NO_STARTUP_CACHE") != "" or not FileAccess.file_exists(path):
		return null
	var file := FileAccess.open(path, FileAccess.READ)
	if file == null:
		return null
	var stored: Variant = file.get_var()
	file.close()
	for entry in _entries(stored):
		if str((entry as Dictionary).get("key", "")) == key:
			return (entry as Dictionary).get("data")
	return null


static func _entries(stored: Variant) -> Array:
	## [{key, data}] newest first; an older single-entry file ({key, data}) reads as one entry.
	if not stored is Dictionary:
		return []
	if (stored as Dictionary).has("entries"):
		return (stored as Dictionary).entries as Array
	return [stored] if (stored as Dictionary).has("key") else []


static func store(name: String, key: String, data: Variant) -> void:
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(DIRECTORY))
	var path := "%s/%s.bin" % [DIRECTORY, name]
	var kept: Array = [{"key": key, "data": data}]
	if FileAccess.file_exists(path):
		var old := FileAccess.open(path, FileAccess.READ)
		if old != null:
			for entry in _entries(old.get_var()):
				if kept.size() < KEEP and str((entry as Dictionary).get("key", "")) != key:
					kept.append(entry)
			old.close()
	var file := FileAccess.open(path, FileAccess.WRITE)
	if file == null:
		return   # a read-only install just keeps recomputing
	file.store_var({"entries": kept})
	file.close()
