"""The compose stack runs a larger emergency fleet than the Twin ships with: `more_units.py sumo/emergency_depots.json`.

Applied to the image's copy of the depot file, never the Twin team's own. The extra units start on patrol, as two of its police cars do:
that needs no parking bay (their bay tool finds the longer aprons blocked) and leaves the city's layout as it is.
"""

import json
import sys
from pathlib import Path

EXTRA = {"POLICE-HQ": ["POL-5", "POL-6"], "HOSPITAL-A": ["AMB-4"], "HOSPITAL-B": ["AMB-5"], "FIRE-STATION": ["FIRE-3", "FIRE-4"], "TOW-YARD": ["TOW-3", "TOW-4"]}


def add(depots: list[dict]) -> int:
    added = 0
    for depot in depots:
        for unit in EXTRA.get(depot["id"], []):
            like = (depot.get("bays") or depot.get("patrol_units"))[0]  # the same kind and size as the station's own
            depot.setdefault("patrol_units", []).append({"unit": unit, "class": like["class"], "length": like["length"], "width": like["width"], "start": "patrol"})
            added += 1
    if added != sum(map(len, EXTRA.values())):
        sys.exit("the Twin's depot file no longer has every station named here: update deploy/city/more_units.py")
    return added


if __name__ == "__main__":
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"{add(data['depots'])} units added")
    path.write_text(json.dumps(data, indent="\t"), encoding="utf-8")
