#!/usr/bin/env python3
"""Smooths sector borders in sumo/city_sectors.json: a cell takes the sector most of its 5 x 5 neighbourhood belongs to (a few
passes), which removes strips one or two cells wide that one sector ran along a street into its neighbour. Built-up / open
country (letter case) is kept; each sector's land area and neighbours are recomputed. Run tools/sector_outlines.py after it.

    python3 tools/smooth_sectors.py
"""
import collections, json, os

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sumo/city_sectors.json")
RADIUS, PASSES = 2, 3


def main():
    data = json.load(open(PATH))
    rows = data["rows"]
    w, h = data["columns"], len(rows)
    label = [[c.upper() for c in row] for row in rows]
    built = [[c.isupper() for c in row] for row in rows]
    for _ in range(PASSES):
        changed = 0
        out = [row[:] for row in label]
        for j in range(h):
            for i in range(w):
                votes = collections.Counter(label[y][x] for y in range(max(0, j - RADIUS), min(h, j + RADIUS + 1))
                                            for x in range(max(0, i - RADIUS), min(w, i + RADIUS + 1)))
                best, count = votes.most_common(1)[0]
                if best != label[j][i] and count > votes[label[j][i]]:
                    out[j][i] = best
                    changed += 1
        label = out
        print("pass: %d cells changed" % changed)
    data["rows"] = ["".join(label[j][i] if built[j][i] else label[j][i].lower() for i in range(w)) for j in range(h)]
    near = collections.defaultdict(set)
    land = collections.Counter()
    for j in range(h):
        for i in range(w):
            if not built[j][i]:
                continue
            land[label[j][i]] += 1
            for x, y in ((i + 1, j), (i, j + 1)):
                if x < w and y < h and built[y][x] and label[y][x] != label[j][i]:
                    near[label[j][i]].add(label[y][x]); near[label[y][x]].add(label[j][i])
    cell = data["cell"]
    for sector in data["sectors"]:
        sector["land_m2"] = round(land[sector["id"]] * cell * cell)
        sector["neighbours"] = sorted(near[sector["id"]])
    data.pop("outlines", None)
    with open(PATH, "w") as handle:
        json.dump(data, handle, separators=(",", ":"))
    print({s["id"]: s["land_m2"] for s in data["sectors"]})


if __name__ == "__main__":
    main()
