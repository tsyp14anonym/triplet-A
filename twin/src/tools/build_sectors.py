#!/usr/bin/env python3
"""Cuts the city into sectors of (nearly) equal built-up area whose borders are streets.

Reads terrain/terrain.json + height.f32.gz (where the lake is) and sumo/city_map.json (the streets) and writes
sumo/city_sectors.json: a grid of the city rectangle in which every cell names its sector, plus each sector's centre,
bounds, area and neighbours. The city's own sector code (scripts/city_sectors.gd) only reads that file.

Method: the built-up ground (dry ground within BUILT_UP_REACH of a street) is split into city blocks by the street network
(a flood fill that streets stop). A block is never cut: it belongs to one sector as a whole. Blocks are the units of a balanced
(power) Voronoi diagram: sector centres move to the centroid of their blocks and each sector gets a weight that grows while it
holds less than its share of the area; a last pass hands small border blocks from a sector above its share to a touching one
below it. A street cell takes the sector of the nearest block cell, so a border between two sectors runs down the middle of the
street between their blocks. A sector that ended up in two pieces gives the small piece to the neighbour it touches most.

    python3 tools/build_sectors.py [--count 11]
"""
import argparse, array, collections, gzip, json, math, os, random, string

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CELL = 4.0
BUILT_UP_REACH = 100.0  # dry ground farther than this from every street is open country, not city

def load():
    meta = json.load(open(os.path.join(SRC, "terrain/terrain.json")))
    heights = array.array("f")
    heights.frombytes(gzip.open(os.path.join(SRC, "terrain/height.f32.gz")).read())
    net = json.load(open(os.path.join(SRC, "sumo/city_map.json")))
    return meta, heights, net

def street_faces(net, half):
    """The city blocks: the closed faces of the street graph (centrelines), as polygons in world metres. Dead ends are pruned first,
    since a street that stops does not enclose anything. Returns (polygons, undirected edges as (id, points))."""
    undirected = {}
    for edge_id, edge in net["edges"].items():
        reverse = edge.get("rev") or ""
        key = (edge["from"], edge["to"], edge_id) if not reverse or edge_id < reverse else None
        if key is None and reverse not in net["edges"]:
            key = (edge["from"], edge["to"], edge_id)
        if key is not None:
            undirected[edge_id] = (edge["from"], edge["to"], [(p[0] - half[0], p[1] - half[1]) for p in edge["shape"]])
    # prune dead ends
    degree = collections.Counter()
    for a, b, _ in undirected.values():
        degree[a] += 1; degree[b] += 1
    changed = True
    while changed:
        changed = False
        for edge_id in list(undirected):
            a, b, _ = undirected[edge_id]
            if degree[a] == 1 or degree[b] == 1 or a == b:
                degree[a] -= 1; degree[b] -= 1
                del undirected[edge_id]; changed = True
    # half-edges: (edge id, forward?) ; sorted by angle around each node
    around_node = collections.defaultdict(list)
    for edge_id, (a, b, pts) in undirected.items():
        fx, fz = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
        bx, bz = pts[-2][0] - pts[-1][0], pts[-2][1] - pts[-1][1]
        around_node[a].append((math.atan2(fz, fx), (edge_id, True)))
        around_node[b].append((math.atan2(bz, bx), (edge_id, False)))
    order = {}
    for node, items in around_node.items():
        items.sort()
        order[node] = [h for _, h in items]
    def head(half_edge):
        edge_id, forward = half_edge
        a, b, _ = undirected[edge_id]
        return b if forward else a
    def points(half_edge):
        edge_id, forward = half_edge
        pts = undirected[edge_id][2]
        return pts if forward else pts[::-1]
    seen, polygons = set(), []
    for edge_id in undirected:
        for forward in (True, False):
            start = (edge_id, forward)
            if start in seen:
                continue
            loop, current = [], start
            while current not in seen:
                seen.add(current)
                loop.extend(points(current)[:-1])
                node = head(current)
                ring = order[node]
                back = (current[0], not current[1])
                index = ring.index(back)
                current = ring[(index - 1) % len(ring)]
            area = sum(loop[i][0] * loop[(i + 1) % len(loop)][1] - loop[(i + 1) % len(loop)][0] * loop[i][1] for i in range(len(loop))) / 2.0
            polygons.append((area, loop))
    return polygons

def inside(polygon, x, z):
    hit = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, zi = polygon[i]; xj, zj = polygon[j]
        if (zi > z) != (zj > z) and x < (xj - xi) * (z - zi) / (zj - zi) + xi:
            hit = not hit
        j = i
    return hit

def build(count, tries=60):
    meta, heights, net = load()
    half = net["half"]
    streets = []
    xs, zs = [], []
    for edge in net["edges"].values():
        pts = [(p[0] - half[0], p[1] - half[1]) for p in edge["shape"]]
        streets.append((pts, float(edge["width"])))
        for x, z in pts:
            xs.append(x); zs.append(z)
    x0, z0 = min(xs) - 30.0, min(zs) - 30.0
    width, depth = max(xs) + 30.0 - x0, max(zs) + 30.0 - z0
    cols, rows = int(math.ceil(width / CELL)), int(math.ceil(depth / CELL))
    samples, extent = int(meta["samples"]), float(meta["extent"])
    level = float(meta["water_level"]) + 0.6

    def centre_of(i, j):
        return x0 + (i + 0.5) * CELL, z0 + (j + 0.5) * CELL

    def around(i, j):
        for ni, nj in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if 0 <= ni < cols and 0 <= nj < rows:
                yield ni, nj

    dry = [[False] * cols for _ in range(rows)]
    for j in range(rows):
        for i in range(cols):
            x, z = centre_of(i, j)
            px = min(samples - 1, max(0, int((x + extent / 2) / extent * samples)))
            py = min(samples - 1, max(0, int((z + extent / 2) / extent * samples)))
            dry[j][i] = heights[py * samples + px] > level

    road = [[False] * cols for _ in range(rows)]
    for pts, w in streets:
        reach = w * 0.5 + 1.5
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            steps = max(1, int(math.hypot(bx - ax, bz - az) / (CELL * 0.5)))
            for s in range(steps + 1):
                t = s / steps
                px, pz = ax + (bx - ax) * t, az + (bz - az) * t
                ci, cj = int((px - x0) / CELL), int((pz - z0) / CELL)
                r = int(reach / CELL) + 1
                for dj in range(-r, r + 1):
                    for di in range(-r, r + 1):
                        i, j = ci + di, cj + dj
                        if 0 <= i < cols and 0 <= j < rows and math.hypot(centre_of(i, j)[0] - px, centre_of(i, j)[1] - pz) <= reach:
                            road[j][i] = True

    # built-up ground: dry cells within reach of a street
    away = [[-1] * cols for _ in range(rows)]
    front = collections.deque()
    for j in range(rows):
        for i in range(cols):
            if road[j][i]:
                away[j][i] = 0; front.append((i, j))
    while front:
        ci, cj = front.popleft()
        if away[cj][ci] >= int(BUILT_UP_REACH / CELL):
            continue
        for ni, nj in around(ci, cj):
            if away[nj][ni] == -1:
                away[nj][ni] = away[cj][ci] + 1; front.append((ni, nj))
    urban = [[dry[j][i] and away[j][i] != -1 for i in range(cols)] for j in range(rows)]

    # city blocks: the closed faces of the street graph. A block is one unit and is never cut; a cell takes the block it lies in,
    # so a street (whose centreline is the block's edge) is split down its middle between the blocks either side of it.
    polygons = street_faces(net, half)
    positive = [loop for area, loop in polygons if area > 0.0]
    negative = [loop for area, loop in polygons if area < 0.0]
    interior = positive if len(positive) >= len(negative) else negative  # the few opposite-signed loops are the outsides
    if not interior:
        raise SystemExit("could not tell the street blocks from the outside")
    boxes = [(min(p[0] for p in loop), min(p[1] for p in loop), max(p[0] for p in loop), max(p[1] for p in loop)) for loop in interior]
    unit_of = [[-1] * cols for _ in range(rows)]
    for n, loop in enumerate(interior):
        bx0, bz0, bx1, bz1 = boxes[n]
        for j in range(max(0, int((bz0 - z0) / CELL)), min(rows, int((bz1 - z0) / CELL) + 1)):
            for i in range(max(0, int((bx0 - x0) / CELL)), min(cols, int((bx1 - x0) / CELL) + 1)):
                if unit_of[j][i] == -1 and dry[j][i] and inside(loop, *centre_of(i, j)):
                    unit_of[j][i] = n
    units = list(range(len(interior)))
    # open ground outside every block, within reach of a street: a strip along the nearest street, cut at its junctions
    nearest = [[None] * cols for _ in range(rows)]
    edge_ids = {}
    front = collections.deque()
    for edge_id, edge in net["edges"].items():
        pts = [(p[0] - half[0], p[1] - half[1]) for p in edge["shape"]]
        for (ax, az), (bx, bz) in zip(pts, pts[1:]):
            steps = max(1, int(math.hypot(bx - ax, bz - az) / (CELL * 0.5)))
            for s in range(steps + 1):
                px, pz = ax + (bx - ax) * s / steps, az + (bz - az) * s / steps
                i, j = int((px - x0) / CELL), int((pz - z0) / CELL)
                if 0 <= i < cols and 0 <= j < rows and nearest[j][i] is None:
                    key = edge_ids.setdefault(edge.get("rev") if edge.get("rev") and edge.get("rev") < edge_id else edge_id, len(edge_ids))
                    nearest[j][i] = key; front.append((i, j))
    while front:
        ci, cj = front.popleft()
        for ni, nj in around(ci, cj):
            if nearest[nj][ni] is None and urban[nj][ni] and unit_of[nj][ni] == -1:
                nearest[nj][ni] = nearest[cj][ci]; front.append((ni, nj))
    strip_unit = {}
    for j in range(rows):
        for i in range(cols):
            if unit_of[j][i] == -1 and nearest[j][i] is not None and urban[j][i]:
                unit_of[j][i] = len(interior) + strip_unit.setdefault(nearest[j][i], len(strip_unit))
    count_units = len(interior) + len(strip_unit)
    grown = [[] for _ in range(count_units)]
    for j in range(rows):
        for i in range(cols):
            if unit_of[j][i] != -1:
                grown[unit_of[j][i]].append((i, j))
    grown = [u for u in grown]
    keep = [n for n, u in enumerate(grown) if any(urban[c[1]][c[0]] for c in u)]
    remap = {old: new for new, old in enumerate(keep)}
    for j in range(rows):
        for i in range(cols):
            if unit_of[j][i] != -1:
                unit_of[j][i] = remap.get(unit_of[j][i], -1)
    grown = [grown[n] for n in keep]
    def built(u):
        return [c for c in u if urban[c[1]][c[0]]] or u
    pos = [(sum(centre_of(*c)[0] for c in built(u)) / len(built(u)), sum(centre_of(*c)[1] for c in built(u)) / len(built(u))) for u in grown]
    area = [len([c for c in u if urban[c[1]][c[0]]]) * CELL * CELL for u in grown]
    target = sum(area) / count
    near = [set() for _ in grown]
    for j in range(rows):
        for i in range(cols):
            n = unit_of[j][i]
            if n == -1:
                continue
            for ni, nj in around(i, j):
                m = unit_of[nj][ni]
                if m not in (-1, n):
                    near[n].add(m)

    def sweep(rng):
        centres = [pos[rng.randrange(len(pos))]]
        while len(centres) < count:  # k-means++ spread
            far = [min((p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2 for c in centres) for p in pos]
            pick = rng.random() * sum(a * f for a, f in zip(area, far))
            run = 0.0
            for idx, (a, f) in enumerate(zip(area, far)):
                run += a * f
                if run >= pick:
                    centres.append(pos[idx]); break
        weights = [0.0] * count
        owner = [0] * len(pos)
        held = [0.0] * count
        for turn in range(300):
            for u, p in enumerate(pos):
                owner[u] = min(range(count), key=lambda k: (p[0] - centres[k][0]) ** 2 + (p[1] - centres[k][1]) ** 2 - weights[k])
            held = [0.0] * count
            sx, sz = [0.0] * count, [0.0] * count
            for u, k in enumerate(owner):
                held[k] += area[u]; sx[k] += pos[u][0] * area[u]; sz[k] += pos[u][1] * area[u]
            if min(held) <= 0:  # a sector nobody chose: seed it again on a block of the biggest sector
                empty = held.index(min(held))
                biggest = held.index(max(held))
                centres[empty] = pos[rng.choice([u for u in range(len(pos)) if owner[u] == biggest])]
                weights[empty] = 0.0
                continue
            centres = [(sx[k] / held[k], sz[k] / held[k]) for k in range(count)]
            for k in range(count):
                weights[k] += (target - held[k]) * 0.12
            if (max(held) - min(held)) / target < 0.12 and turn > 20:
                break
        if min(held) <= 0:
            return None
        return owner, centres

    best = None
    for attempt in range(tries):
        result = sweep(random.Random(attempt * 7919 + 13))
        if result is None:
            continue
        owner, centres = result
        held = [0.0] * count
        for u, k in enumerate(owner):
            held[k] += area[u]
        compact = sum(area[u] * ((pos[u][0] - centres[owner[u]][0]) ** 2 + (pos[u][1] - centres[owner[u]][1]) ** 2) for u in range(len(pos)))
        spread = (max(held) - min(held)) / target
        score = compact * (1.0 + spread * 3.0)
        if best is None or score < best[0]:
            best = (score, list(owner))
    owner = best[1]
    held = [0.0] * count
    for u, k in enumerate(owner):
        held[k] += area[u]

    def pieces_of(k, without=None):
        """The groups of blocks of sector ``k`` that touch each other (optionally pretending block ``without`` is not there)."""
        left = {u for u in range(len(owner)) if owner[u] == k and u != without}
        groups = []
        while left:
            first = left.pop()
            group, queue = {first}, [first]
            while queue:
                u = queue.pop()
                for m in near[u]:
                    if m in left:
                        left.discard(m); group.add(m); queue.append(m)
            groups.append(group)
        return groups

    def reconnect():
        """A sector in several pieces gives its smaller pieces to the sector they touch most."""
        for k in range(count):
            groups = sorted(pieces_of(k), key=lambda g: -sum(area[u] for u in g))
            for group in groups[1:]:
                votes = collections.Counter(owner[m] for u in group for m in near[u] if owner[m] != k)
                if votes:
                    target_sector = votes.most_common(1)[0][0]
                    for u in group:
                        owner[u] = target_sector
        for k in range(count):
            held[k] = sum(area[u] for u in range(len(owner)) if owner[u] == k)

    reconnect()
    # polish: hand a border block from a sector above its share to a touching sector below it, never splitting the giver
    for _ in range(400):
        moved = False
        for u in sorted(range(len(owner)), key=lambda n: area[n]):
            a = owner[u]
            for b in sorted({owner[m] for m in near[u]} - {a}):
                before = (held[a] - target) ** 2 + (held[b] - target) ** 2
                after = (held[a] - area[u] - target) ** 2 + (held[b] + area[u] - target) ** 2
                if after < before - 1.0 and len(pieces_of(a, without=u)) == 1:
                    owner[u] = b; held[a] -= area[u]; held[b] += area[u]; moved = True
                    break
        if moved:
            continue
        # swap: two touching blocks of different sectors trade places when that evens the two sectors out
        for u in range(len(owner)):
            a = owner[u]
            for w in sorted(near[u]):
                b = owner[w]
                if b == a:
                    continue
                before = (held[a] - target) ** 2 + (held[b] - target) ** 2
                shift = area[w] - area[u]
                after = (held[a] + shift - target) ** 2 + (held[b] - shift - target) ** 2
                if after < before - 1.0:
                    owner[u], owner[w] = b, a
                    if len(pieces_of(a)) == 1 and len(pieces_of(b)) == 1:
                        held[a] += shift; held[b] -= shift; moved = True
                        break
                    owner[u], owner[w] = a, b
            if moved:
                break
        if not moved:
            break
    sector = [[-1] * cols for _ in range(rows)]
    for u, cells in enumerate(grown):
        for ci, cj in cells:
            sector[cj][ci] = owner[u]
    # one piece per sector: a small detached piece goes to the neighbour it touches most
    for _ in range(3):
        seen = [[False] * cols for _ in range(rows)]
        pieces = []
        for j in range(rows):
            for i in range(cols):
                if seen[j][i] or sector[j][i] == -1:
                    continue
                k = sector[j][i]
                cells, queue = [], collections.deque([(i, j)])
                seen[j][i] = True
                while queue:
                    ci, cj = queue.popleft(); cells.append((ci, cj))
                    for ni, nj in around(ci, cj):
                        if not seen[nj][ni] and sector[nj][ni] == k:
                            seen[nj][ni] = True; queue.append((ni, nj))
                pieces.append((k, cells))
        main = {}
        for k, cells in pieces:
            if k not in main or len(cells) > len(main[k]):
                main[k] = cells
        for k, cells in pieces:
            if cells is main[k] or len(cells) > 200:
                continue
            votes = collections.Counter()
            for ci, cj in cells:
                for ni, nj in around(ci, cj):
                    if sector[nj][ni] not in (-1, k):
                        votes[sector[nj][ni]] += 1
            if votes:
                for ci, cj in cells:
                    sector[cj][ci] = votes.most_common(1)[0][0]
    # open country takes the sector of the nearest built-up cell (the overlay paints only built-up ground)
    queue = collections.deque((i, j) for j in range(rows) for i in range(cols) if sector[j][i] != -1)
    while queue:
        ci, cj = queue.popleft()
        for ni, nj in around(ci, cj):
            if sector[nj][ni] == -1:
                sector[nj][ni] = sector[cj][ci]; queue.append((ni, nj))

    # letters: bands from the south-west end of the city along its long axis would need the angle; reading order is enough:
    # sectors sorted by the row band of their middle, then west to east
    stats = {}
    for j in range(rows):
        for i in range(cols):
            if urban[j][i]:
                s = stats.setdefault(sector[j][i], {"land": 0, "lx": 0.0, "lz": 0.0})
                x, z = centre_of(i, j)
                s["land"] += 1; s["lx"] += x; s["lz"] += z
    # order along the city's long axis (the principal axis of its built-up cells), then across it
    mx = sum(s["lx"] for s in stats.values()) / sum(s["land"] for s in stats.values())
    mz = sum(s["lz"] for s in stats.values()) / sum(s["land"] for s in stats.values())
    sxx = sxz = szz = 0.0
    for j in range(rows):
        for i in range(cols):
            if urban[j][i]:
                x, z = centre_of(i, j); sxx += (x - mx) ** 2; sxz += (x - mx) * (z - mz); szz += (z - mz) ** 2
    angle = 0.5 * math.atan2(2 * sxz, sxx - szz)
    along = (math.cos(angle), math.sin(angle))
    if along[0] * 1.0 - along[1] < 0:
        along = (-along[0], -along[1])
    across = (-along[1], along[0])
    if across[0] + across[1] < 0:
        across = (-across[0], -across[1])
    def key(k):
        cx, cz = stats[k]["lx"] / stats[k]["land"], stats[k]["lz"] / stats[k]["land"]
        return (round(((cx - mx) * along[0] + (cz - mz) * along[1]) / 330.0), (cx - mx) * across[0] + (cz - mz) * across[1])
    order = sorted(stats, key=key)
    rename = {k: n for n, k in enumerate(order)}
    sector = [[rename[k] for k in row] for row in sector]
    ids = string.ascii_uppercase[:count]
    info = {}
    for j in range(rows):
        for i in range(cols):
            k = sector[j][i]
            s = info.setdefault(k, {"land": 0, "lx": 0.0, "lz": 0.0, "min": [cols, rows], "max": [0, 0], "near": set()})
            s["min"] = [min(s["min"][0], i), min(s["min"][1], j)]
            s["max"] = [max(s["max"][0], i), max(s["max"][1], j)]
            if urban[j][i]:
                x, z = centre_of(i, j)
                s["land"] += 1; s["lx"] += x; s["lz"] += z
                for ni, nj in around(i, j):
                    if urban[nj][ni] and sector[nj][ni] != k:
                        s["near"].add(sector[nj][ni])
    out_sectors = []
    for k in range(count):
        s = info[k]
        cx, cz = s["lx"] / s["land"], s["lz"] / s["land"]
        pick = min(((i, j) for j in range(rows) for i in range(cols) if sector[j][i] == k and urban[j][i] and not road[j][i] and unit_of[j][i] != -1),
                   key=lambda c: (centre_of(*c)[0] - cx) ** 2 + (centre_of(*c)[1] - cz) ** 2)
        px, pz = centre_of(*pick)
        out_sectors.append({
            "id": ids[k], "land_m2": round(s["land"] * CELL * CELL), "centroid": [round(cx, 1), round(cz, 1)], "centre": [round(px, 1), round(pz, 1)],
            "bounds": [round(x0 + s["min"][0] * CELL, 1), round(z0 + s["min"][1] * CELL, 1), round((s["max"][0] - s["min"][0] + 1) * CELL, 1), round((s["max"][1] - s["min"][1] + 1) * CELL, 1)],
            "neighbours": sorted(ids[n] for n in s["near"]),
        })
    # a capital letter is built-up ground, a small one open country (the lookup treats both alike; the overlay paints only the first)
    rows_out = ["".join(ids[k] if urban[j][i] else ids[k].lower() for i, k in enumerate(row)) for j, row in enumerate(sector)]
    return {"origin": [round(x0, 2), round(z0, 2)], "cell": CELL, "columns": cols, "rows": rows_out, "sectors": out_sectors}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=11)
    args = parser.parse_args()
    data = build(args.count)
    with open(os.path.join(SRC, "sumo/city_sectors.json"), "w") as handle:
        json.dump(data, handle, separators=(",", ":"))
    lands = [s["land_m2"] for s in data["sectors"]]
    print("land m2:", lands, "spread %.1f%%" % ((max(lands) - min(lands)) / (sum(lands) / len(lands)) * 100))

if __name__ == "__main__":
    main()
