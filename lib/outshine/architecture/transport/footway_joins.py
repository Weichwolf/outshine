"""Connect public footways and fit turns between their walking strips."""

import numpy as np
import shapely


def public_footway(tags, *, subclass="footway"):
    return (
        tags.get("class") == "path"
        and tags.get("subclass") == subclass
        and tags.get("footway") != "crossing"
        and tags.get("access") in (None, "yes", "public", "permissive")
        and tags.get("foot") not in ("no", "private")
    )


def footway_joins(paths, nodes, eligible):
    ends = [
        (point, arms[0][1], arms[0][0])
        for point, arms in nodes.items()
        if len(arms) == 1 and arms[0][0] in eligible
    ]
    if len(ends) < 2:
        return
    tips, previous, ids = zip(*ends, strict=True)
    tips = np.asarray(tips)
    radii = np.array([paths[i][2] / 2 for i in ids])
    points = shapely.points(tips)
    left, right = shapely.STRtree(points).query(
        points, predicate="dwithin", distance=radii
    )
    directions = tips - previous
    lengths = np.linalg.norm(directions, axis=1)
    directions /= np.where(lengths > 0, lengths, 1)[:, None]
    pairs = []
    for i, j in zip(left, right, strict=True):
        if i >= j or ids[i] == ids[j]:
            continue
        gap = tips[j] - tips[i]
        reach = np.linalg.norm(gap)
        if reach > radii[j]:
            continue
        a, b = directions[i], directions[j]
        if a @ b > -0.9 or min(a @ gap, -b @ gap) < reach / np.sqrt(2):
            continue
        pairs.append((i, j))
    if not pairs:
        return
    degree = np.bincount(np.ravel(pairs))
    across = directions[:, ::-1] * [-1, 1] * radii[:, None]
    for i, j in pairs:
        if degree[i] == degree[j] == 1:
            caps = [tips[k] + sign * across[k] for k in (i, j) for sign in (-1, 1)]
            yield shapely.MultiPoint(caps).convex_hull


def footway_turns(paths, nodes, eligible, bounds):
    """Ease the inside edges of public walking junctions without narrowing any arm."""
    if len(eligible) < 2:
        return
    # Each tangent extends at most 2.5 widths along an arm, plus half
    # a width across it. Discard distant junctions before fitting curves.
    margin = 3 * max(paths[i][2] for i in eligible)
    west, south, east, north = bounds
    # A side walk can terminate on an interior vertex of an unsplit through walk.
    # Only add its two directions to existing endpoint keys.
    junctions = {
        p: list(arms)
        for p, arms in nodes.items()
        if west - margin <= p[0] <= east + margin
        and south - margin <= p[1] <= north + margin
        and all(i in eligible for i, _ in arms)
    }
    if not junctions:
        return
    t = np.linspace(0, 1, 7)[:, None]
    for i in eligible:
        coords = list(paths[i][1].coords)
        for j in range(1, len(coords) - 1):
            arms = junctions.get(coords[j][:2])
            if arms is not None:
                arms.extend(((i, coords[j - 1][:2]), (i, coords[j + 1][:2])))
    for point, arms in junctions.items():
        # Keep crossroads and more complex plazas under their own layout.
        if len(arms) != 3:
            continue
        widths = {paths[i][2] for i, _ in arms}
        if len(widths) != 1:
            continue
        width = widths.pop()
        vectors = np.array([end for _, end in arms]) - point
        lengths = np.linalg.norm(vectors, axis=1)
        if not lengths.all():
            continue
        angles = np.arctan2(vectors[:, 1], vectors[:, 0])
        order = np.argsort(angles)
        directions = vectors / lengths[:, None]
        for a, b in zip(order, np.roll(order, -1), strict=True):
            angle = (angles[b] - angles[a]) % (2 * np.pi)
            if not np.pi / 4 <= angle <= 3 * np.pi / 4:
                continue
            # The parallel edges meet half a width times cot(angle/2) along
            # each arm. End the turn before halfway to the next vertex.
            cot = 1 / np.tan(angle / 2)
            along = width * cot / 2
            reach = min(2.5 * width, min(lengths[a], lengths[b]) / 2)
            tangent = min(width * cot, reach - along)
            if tangent < width / 4:
                continue
            u, v = directions[a], directions[b]
            corner = point + along * u + width / 2 * np.array([-u[1], u[0]])
            curve = corner + tangent * ((1 - t) ** 2 * u + t**2 * v)
            yield shapely.Polygon([point, *curve])
