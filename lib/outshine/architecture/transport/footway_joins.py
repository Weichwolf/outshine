"""Recover short gaps between facing ends of public footways."""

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
