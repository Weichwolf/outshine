"""Visible faces of overlapping prismatic building parts."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.geometry import LineString, box

from outshine.architecture.buildings.structures import suppressed

FLAT_ROOF_DEPTH_M = 0.27
FACE_EPSILON_M = 1e-6
MIN_PARENT_COVERAGE = 0.9


@dataclass(frozen=True)
class BuildingVolume:
    footprint: shapely.Polygon
    bottom: float
    top: float


def building_neighbours(footprints, volumes):
    if not footprints:
        return []
    owned = [(i, volume) for i, parts in enumerate(volumes) for volume in parts]
    shapes = [part.footprint for _, part in owned]
    index = shapely.STRtree(shapes)
    result = [[] for _ in footprints]
    rank = [(shape.area, i) for i, shape in enumerate(footprints)]
    for i, j in index.query(footprints, predicate="intersects").T:
        owner, volume = owned[j]
        if i != owner:
            result[i].append((volume, rank[owner] < rank[i]))
    return result


def _coverage(child_shapes, parent_shapes):
    child_area = shapely.area(child_shapes)
    overlap = shapely.area(shapely.intersection(child_shapes, parent_shapes))
    return np.divide(
        overlap, child_area, out=np.zeros_like(overlap), where=child_area > 0
    )


def outline_matches(geometries, parents, children):
    if not parents or not children:
        return
    shapes = np.asarray(geometries, dtype=object)
    index = shapely.STRtree(shapes[parents])
    child_ids, parent_ids = index.query(shapes[children], predicate="intersects")
    child_ids = np.asarray(children)[child_ids]
    parent_ids = np.asarray(parents)[parent_ids]
    coverage = _coverage(shapes[child_ids], shapes[parent_ids])
    eligible = coverage >= MIN_PARENT_COVERAGE
    child_ids, parent_ids = child_ids[eligible], parent_ids[eligible]
    coverage = coverage[eligible]
    parent_area = shapely.area(shapes[parent_ids])
    for child, parent, fraction, area in zip(
        child_ids, parent_ids, coverage, parent_area, strict=True
    ):
        yield child, parent, (-fraction, area)


def building_groups(geometries, properties):
    parents = [
        i
        for i, p in enumerate(properties)
        if suppressed(p) and p.get("render_height", 0) >= 6.4
    ]
    children = [i for i, p in enumerate(properties) if not suppressed(p)]
    groups = {}
    for child, parent, rank in sorted(
        outline_matches(geometries, parents, children),
        key=lambda match: (match[2], match[1]),
    ):
        groups.setdefault(child, int(parent))
    return groups


def stacked_facade_bases(outlines, groups, lots, eligible, low, tops):
    """Start nested parts of one mapped complex on the highest supporting deck."""
    members = {}
    for i, lot in enumerate(lots):
        if eligible[i] and lot in groups:
            members.setdefault(groups[lot], []).append(i)

    bases = low.copy()
    # Only a lower, shorter volume in the same complex can support a
    # facade. Reject self contacts and impossible heights before overlay.
    shared = [parts for parts in members.values() if len(parts) > 1]
    if not shared:
        return bases
    rows = np.concatenate(shared)
    group = np.repeat(np.arange(len(shared)), list(map(len, shared)))
    plans = np.asarray(outlines, dtype=object)[np.asarray(lots)[rows]]
    index = shapely.STRtree(plans)
    height = tops - low
    batch = max(1, (1 << 16) // len(rows))
    for start in range(0, len(rows), batch):
        child, parent = index.query(plans[start:start + batch])
        child += start
        i, j = rows[child], rows[parent]
        use = (group[child] == group[parent]) & (low[i] < tops[j])
        use &= (tops[j] < tops[i]) & (height[j] < height[i])
        if use.any():
            coverage = _coverage(plans[child[use]], plans[parent[use]])
            supported = coverage >= MIN_PARENT_COVERAGE
            np.maximum.at(bases, i[use][supported], tops[j[use][supported]])
    return bases


def obstructed_spans(line, footprint, origin, axis, outward, length, owns_face):
    if not footprint.intersects(line):
        return []
    intersections = shapely.get_coordinates(footprint.boundary.intersection(line))
    stations = np.unique(
        np.r_[0, np.clip((intersections - origin) @ axis, 0, length), length]
    )
    begin, end = stations[:-1], stations[1:]
    middle = origin + ((begin + end) * 0.5)[:, None] * axis
    probe = FACE_EPSILON_M * outward
    blocked = shapely.contains_xy(footprint, *(middle + probe).T)
    if owns_face:
        blocked |= shapely.contains_xy(
            footprint, *(middle - probe).T
        ) & shapely.dwithin(footprint.boundary, shapely.points(middle), FACE_EPSILON_M)
    return zip(begin[blocked], end[blocked], strict=True)


def exposed_wall(a, b, bottom, top, neighbours):
    """Return a clipped (along-wall metres, elevation) polygon or None for a full wall."""
    length = np.linalg.norm(b - a)
    if length <= FACE_EPSILON_M or not neighbours:
        return None
    axis = (b - a) / length
    outward = np.array([axis[1], -axis[0]])
    line = LineString([a, b])
    cuts = []
    for volume, owns_face in neighbours:
        low = max(bottom, volume.bottom)
        high = min(top, volume.top)
        if high - low <= FACE_EPSILON_M:
            continue
        cuts.extend(
            box(start, low, stop, high)
            for start, stop in obstructed_spans(
                line, volume.footprint, a, axis, outward, length, owns_face
            )
            if stop - start > FACE_EPSILON_M
        )
    if cuts:
        return box(0, bottom, length, top).difference(shapely.union_all(cuts))
    return None


def exposed_cap(footprint, height, neighbours, *, underside=False):
    hidden = []
    for volume, owns_face in neighbours:
        low = height - volume.bottom
        high = volume.top - height
        inward, outward = (high, low) if underside else (low, high)
        if inward >= -FACE_EPSILON_M and (
            outward > FACE_EPSILON_M
            or (owns_face and outward >= -FACE_EPSILON_M and inward > FACE_EPSILON_M)
        ):
            hidden.append(volume.footprint)
    return footprint.difference(shapely.union_all(hidden)) if hidden else footprint
