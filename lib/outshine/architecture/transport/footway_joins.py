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
    indices = list(eligible)
    lines = np.asarray([paths[i][1] for i in indices])
    xy = shapely.get_coordinates(lines).tolist()
    start = 0
    for i, size in zip(indices, shapely.get_num_coordinates(lines).tolist(), strict=True):
        for j in range(start + 1, start + size - 1):
            arms = junctions.get(tuple(xy[j]))
            if arms is not None:
                arms.extend(((i, tuple(xy[j - 1])), (i, tuple(xy[j + 1]))))
        start += size

    # Keep junction and angle order when fitting the three possible turns.
    centres, ends, widths = [], [], []
    for point, arms in junctions.items():
        if len(arms) != 3:
            continue
        sizes = {paths[i][2] for i, _ in arms}
        if len(sizes) != 1:
            continue
        centres.append(point)
        ends.append([end for _, end in arms])
        widths.append(sizes.pop())
    if centres:
        yield from _turn_polygons(np.asarray(centres), np.asarray(ends), np.asarray(widths))


def _turn_polygons(points, ends, widths):
    """Fit inner tangents in angular order for equal-width three-arm junctions."""
    vectors = ends - points[:, None]
    lengths = np.linalg.norm(vectors, axis=2)
    angles = np.arctan2(vectors[:, :, 1], vectors[:, :, 0])
    order = np.argsort(angles, axis=1)
    ordered = np.take_along_axis(angles, order, axis=1)
    turns = (np.roll(ordered, -1, axis=1) - ordered) % (2 * np.pi)
    rows, slots = np.nonzero(
        lengths.all(axis=1)[:, None] & (turns >= np.pi / 4) & (turns <= 3 * np.pi / 4)
    )
    a, b = order[rows, slots], order[rows, (slots + 1) % 3]
    width = widths[rows]
    # End the turn before halfway to the next vertex on either arm.
    cot = 1 / np.tan(turns[rows, slots] / 2)
    along = width * cot / 2
    reach = np.minimum(2.5 * width, np.minimum(lengths[rows, a], lengths[rows, b]) / 2)
    tangent = np.minimum(width * cot, reach - along)
    keep = tangent >= width / 4
    if not keep.any():
        return
    rows, a, b = rows[keep], a[keep], b[keep]
    u = vectors[rows, a] / lengths[rows, a, None]
    v = vectors[rows, b] / lengths[rows, b, None]
    normal = u[:, ::-1] * [-1, 1]
    corner = points[rows] + along[keep, None] * u + width[keep, None] / 2 * normal
    t = np.linspace(0, 1, 7)[:, None]
    curve = corner[:, None] + tangent[keep, None, None] * ((1 - t) ** 2 * u[:, None] + t**2 * v[:, None])
    yield from shapely.polygons(np.concatenate((points[rows, None], curve), axis=1))
