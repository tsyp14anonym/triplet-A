#!/usr/bin/env python3
"""Adds clean vector outlines to sumo/city_sectors.json (the grid itself is not changed).

Each sector's built-up ground (capital letters in the grid) is traced into polygon rings. Where two sectors meet, the border
between them is cut out as one chain between the points where three areas meet, simplified once, and used by both sectors: two
neighbours share exactly the same line, so their outlines touch with no gap and no overlap. The staircase of the 4 m grid is
straightened with Douglas-Peucker. Written as "outlines": {sector: [ring, ...]}, each ring a list of [x, z] points (world metres),
outer rings counter-clockwise in x/z, holes clockwise, holes smaller than MIN_HOLE_M2 dropped.

    python3 tools/sector_outlines.py
"""
import json, math, os

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.path.join(SRC, "sumo/city_sectors.json")
TOLERANCE = 5.0
CREASE_M2 = 120.0  # a corner whose triangle with its neighbours is smaller than this is straightened  # metres a simplified border may stray from the grid's staircase
MIN_HOLE_M2 = 2500.0
MIN_PIECE_M2 = 400.0
CLOSE = 2  # cells (4 m each)


def area(ring):
    return 0.5 * sum(ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1] for i in range(len(ring)))


def simplify(points, tolerance):
    """Douglas-Peucker on an open chain (both ends kept)."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        ax, az = points[a]
        bx, bz = points[b]
        dx, dz = bx - ax, bz - az
        length = math.hypot(dx, dz)
        best, best_index = -1.0, -1
        for i in range(a + 1, b):
            px, pz = points[i]
            d = abs(dx * (az - pz) - dz * (ax - px)) / length if length > 1e-9 else math.hypot(px - ax, pz - az)
            if d > best:
                best, best_index = d, i
        if best > tolerance:
            keep[best_index] = True
            stack += [(a, best_index), (best_index, b)]
    return [p for p, k in zip(points, keep) if k]


def drop_creases(points, min_area):
    """Visvalingam: removes the interior points whose triangle with their neighbours is smaller than min_area (kinks, little
    creases and spikes a grid leaves); both ends stay, so a border shared by two sectors stays shared."""
    points = list(points)
    while len(points) > 2:
        best, best_index = None, -1
        for k in range(1, len(points) - 1):
            (ax, az), (bx, bz), (cx, cz) = points[k - 1], points[k], points[k + 1]
            triangle = abs((bx - ax) * (cz - az) - (cx - ax) * (bz - az)) * 0.5
            if best is None or triangle < best:
                best, best_index = triangle, k
        if best >= min_area:
            break
        points.pop(best_index)
    return points


def main():
    data = json.load(open(PATH))
    rows = data["rows"]
    cols, nrows = data["columns"], len(rows)
    ox, oz = data["origin"]
    cell = data["cell"]
    ids = [s["id"] for s in data["sectors"]]

    # A small closing of the built-up ground (grow by CLOSE cells, then shrink back) fills slits and pinholes of open ground
    # inside a sector, so the outline does not run thin channels into it. Every cell already names its sector.
    urban = [[c.isupper() for c in row] for row in rows]
    def morph(mask, grow):
        out = [[False] * cols for _ in range(nrows)]
        for j in range(nrows):
            for i in range(cols):
                window = [mask[y][x] for y in range(max(0, j - CLOSE), min(nrows, j + CLOSE + 1)) for x in range(max(0, i - CLOSE), min(cols, i + CLOSE + 1))]
                out[j][i] = any(window) if grow else all(window) and len(window) == (2 * CLOSE + 1) ** 2 or (not grow and all(window) and mask[j][i])
        return out
    closed = morph(morph(urban, True), False)
    closed = [[closed[j][i] or urban[j][i] for i in range(cols)] for j in range(nrows)]

    def region(i, j):
        if i < 0 or j < 0 or i >= cols or j >= nrows:
            return "."
        return rows[j][i].upper() if closed[j][i] else "."

    def corner_regions(vx, vz):
        return [region(vx - 1, vz - 1), region(vx, vz - 1), region(vx - 1, vz), region(vx, vz)]

    def is_junction(vx, vz):
        r = corner_regions(vx, vz)
        if len(set(r)) >= 3:
            return True
        # two areas touching only at a corner (checkerboard)
        return r[0] == r[3] and r[1] == r[2] and r[0] != r[1]

    def world(v):
        return (round(ox + v[0] * cell, 2), round(oz + v[1] * cell, 2))

    chain_cache = {}

    def shared(chain):
        key = tuple(chain)
        back = tuple(reversed(chain))
        canonical = min(key, back)
        if canonical not in chain_cache:
            chain_cache[canonical] = drop_creases(simplify([world(v) for v in canonical], TOLERANCE), CREASE_M2)
        out = chain_cache[canonical]
        return out if canonical == key else list(reversed(out))

    outlines = {}
    for sid in ids:
        # Directed boundary edges with the region on the left (x right, z down in the grid = z forward in the world).
        edges = {}
        for j in range(nrows):
            for i in range(cols):
                if region(i, j) != sid:
                    continue
                if region(i, j - 1) != sid:
                    edges[(i + 1, j)] = edges.get((i + 1, j), []) + [(i, j)]
                if region(i, j + 1) != sid:
                    edges[(i, j + 1)] = edges.get((i, j + 1), []) + [(i + 1, j + 1)]
                if region(i - 1, j) != sid:
                    edges[(i, j)] = edges.get((i, j), []) + [(i, j + 1)]
                if region(i + 1, j) != sid:
                    edges[(i + 1, j + 1)] = edges.get((i + 1, j + 1), []) + [(i + 1, j)]
        rings = []
        while edges:
            start = min(edges)
            loop = [start]
            current = start
            previous = None
            while True:
                options = edges[current]
                if len(options) > 1 and previous is not None:
                    # at a corner touch keep turning the same way (the region stays connected on the left)
                    heading = (current[0] - previous[0], current[1] - previous[1])
                    def turn(n):
                        d = (n[0] - current[0], n[1] - current[1])
                        return heading[0] * d[1] - heading[1] * d[0]
                    options.sort(key=turn)
                nxt = options.pop(0)
                if not options:
                    del edges[current]
                previous, current = current, nxt
                if current == start:
                    break
                loop.append(current)
            # split at junctions and at changes of the neighbouring area
            def other(a, b):
                # the area on the right of edge a->b
                dx, dz = b[0] - a[0], b[1] - a[1]
                cx, cz = min(a[0], b[0]), min(a[1], b[1])
                if dx > 0:
                    return region(cx, cz)
                if dx < 0:
                    return region(cx, cz - 1)
                if dz > 0:
                    return region(cx - 1, cz)
                return region(cx, cz)
            n = len(loop)
            cuts = [k for k in range(n) if is_junction(*loop[k]) or other(loop[k - 1], loop[k]) != other(loop[k], loop[(k + 1) % n])]
            if not cuts:
                ring = drop_creases(simplify([world(v) for v in loop + [loop[0]]], TOLERANCE), CREASE_M2)[:-1]
            else:
                ring = []
                for a, b in zip(cuts, cuts[1:] + [cuts[0] + n]):
                    piece = [loop[k % n] for k in range(a, b + 1)]
                    ring += shared(piece)[:-1]
            if len(ring) >= 3:
                rings.append(ring)
        kept = []
        for ring in rings:
            a = area(ring)
            # region on the left while walking with z pointing down the grid: outer rings come out with one sign, holes the other
            kept.append((a, ring))
        outer_sign = 1 if max(kept, key=lambda t: abs(t[0]))[0] > 0 else -1
        result = []
        for a, ring in kept:
            if a * outer_sign > 0 and abs(a) >= MIN_PIECE_M2:
                result.append(ring if a > 0 else list(reversed(ring)))
            elif a * outer_sign < 0 and abs(a) >= MIN_HOLE_M2:
                result.append(ring if a < 0 else list(reversed(ring)))
        outlines[sid] = [[[p[0], p[1]] for p in ring] for ring in result]
        holes = sum(1 for ring in outlines[sid] if area(ring) < 0)
        print(f"{sid}: {len(outlines[sid]) - holes} piece(s), {holes} hole(s), {sum(len(r) for r in outlines[sid])} points")
    data["outlines"] = outlines
    with open(PATH, "w") as handle:
        json.dump(data, handle, separators=(",", ":"))


if __name__ == "__main__":
    main()
