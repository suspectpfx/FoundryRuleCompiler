"""Independent integer-cell enclosed-void calculation; no geometry-engine operations."""

THRESHOLD_NM2 = 200000
GRID_CELL_LIMIT = 100000


def connected_components(cells):
    remaining = set(cells)
    comps = []
    while remaining:
        seed = remaining.pop()
        todo = [seed]
        comp = {seed}
        while todo:
            i, j = todo.pop()
            for q in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
                if q in remaining:
                    remaining.remove(q)
                    todo.append(q)
                    comp.add(q)
        comps.append(comp)
    return comps


def integer_grid_reference(rects):
    """Independent rectilinear occupancy oracle, not using KLayout geometry ops."""
    if not rects:
        return {"voids": [], "material_components": 0, "material_islands_detected": False}
    xs = sorted({v for r in rects for v in (r[0], r[2])})
    ys = sorted({v for r in rects for v in (r[1], r[3])})
    if (len(xs) - 1) * (len(ys) - 1) > GRID_CELL_LIMIT:
        raise ValueError("Independent oracle cell budget exceeded; result is blocked")
    # Range updates plus a 2D prefix sum avoid scanning every box for each cell.
    ix = {v: i for i, v in enumerate(xs)}
    iy = {v: i for i, v in enumerate(ys)}
    delta = [[0] * len(ys) for _ in xs]
    for x0, y0, x1, y1 in rects:
        if x0 >= x1 or y0 >= y1:
            raise ValueError("Invalid rectangle")
        a, b, c, d = ix[x0], iy[y0], ix[x1], iy[y1]
        delta[a][b] += 1
        delta[a][d] -= 1
        delta[c][b] -= 1
        delta[c][d] += 1
    material = set()
    for i in range(len(xs) - 1):
        row_sum = 0
        for j in range(len(ys) - 1):
            row_sum += delta[i][j]
            delta[i][j] = row_sum + (delta[i - 1][j] if i else 0)
            if delta[i][j] > 0:
                material.add((i, j))
    material_comps = connected_components(material)
    if len(material_comps) > 1:
        # The bounded qualification includes one connected FILM ring only. A
        # second component may be an in-void island or unrelated FILM feature.
        return {
            "voids": [],
            "material_components": len(material_comps),
            "material_islands_detected": True,
        }
    mat = material_comps[0]
    i0 = min(i for i, _ in mat)
    i1 = max(i for i, _ in mat) + 1
    j0 = min(j for _, j in mat)
    j1 = max(j for _, j in mat) + 1
    background = {(i, j) for i in range(i0, i1) for j in range(j0, j1) if (i, j) not in mat}
    voids = []
    for comp in connected_components(background):
        touches_frame = any(i in (i0, i1 - 1) or j in (j0, j1 - 1) for i, j in comp)
        if touches_frame:
            continue
        area = sum((xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j]) for i, j in comp)
        box = [
            min(xs[i] for i, _ in comp),
            min(ys[j] for _, j in comp),
            max(xs[i + 1] for i, _ in comp),
            max(ys[j + 1] for _, j in comp),
        ]
        voids.append(
            {
                "area_nm2": area,
                "bbox_nm": box,
                "state": "violation" if area < THRESHOLD_NM2 else "satisfies",
            }
        )
    return {
        "voids": sorted(voids, key=lambda x: (x["bbox_nm"], x["area_nm2"])),
        "material_components": len(material_comps),
        "material_islands_detected": False,
    }
