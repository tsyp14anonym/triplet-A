#!/usr/bin/env bash
# Converts every city avatar (assets/rocketbox/<name>) to the people rig with its clips: assets/people/<name>.glb + lab/data/clipinfo_<name>.json.
# Needs Blender 4.5 (BLENDER=/path/to/blender). Usage: tools/people/build_all.sh [name ...]
set -euo pipefail
SRC="$(cd "$(dirname "$0")/../.." && pwd)"
BLENDER="${BLENDER:-blender}"
WORK="$(mktemp -d)"
NAMES=("$@")
if [ ${#NAMES[@]} -eq 0 ]; then
  for d in "$SRC"/assets/rocketbox/*/; do [ -f "$d/Export/$(basename "$d").fbx" ] && NAMES+=("$(basename "$d")"); done
fi
for n in "${NAMES[@]}"; do
  echo "== $n"
  "$BLENDER" -b -P "$SRC/tools/people/build_avatar.py" -- "$SRC/assets/rocketbox/$n/Export/$n.fbx" "$SRC/assets/rocketbox/$n/Textures" "$WORK/$n.blend" "$n" | grep -E "RB_|Error|Traceback" || true
  (cd "$WORK" && "$BLENDER" -b "$n.blend" -P "$SRC/tools/people/author_clips.py" -- "$SRC/assets/people/$n.glb" "$SRC/lab/data/clipinfo_$n.json" | grep -E "EXPORTED|Error|Traceback" || true)
done
rm -rf "$WORK"
