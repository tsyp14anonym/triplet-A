#!/usr/bin/env bash
# Test Book scenario J2, on a city already started by brain/scripts/with_twin.sh: four incidents, 25 s apart; the Twin writes its run logs in logs/.
set -euo pipefail
for kind in rear_end vehicle_fire red_light_tbone building_fire; do
  "$(dirname "$0")/../../brain/scripts/with_twin.sh" trigger "$kind"
  sleep 25
done
