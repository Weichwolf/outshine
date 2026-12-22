"""Emit the exposed finish between fitted shores and water levels."""

from functools import partial
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.transport.bank_walls import bank_wall_faces
from outshine.geometry.mesh_buffers import (
    boundary_edge_mask,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.surface_overlay import triangle_weights
from outshine.geometry.triangulation import TRIANGLE_EDGES, split_boundary_edges
from outshine.water.optics import BED_MATERIAL
from outshine.water.shore_grade import CONTACT_TOLERANCE_M

WALL_WATERLINE_STATIONS_M = (0.0, 0.045, 0.10, 0.18, 0.27, 0.39, 0.54, 0.72, 0.95, 1.3, 2.0)


def water_stage_contacts(bodies, *, index=None):
    """Find shared rims between caps with independently fitted stages."""
    if len(bodies) < 2:
        return {}
    if index is None:
        index = shapely.STRtree([body.footprint for body in bodies])
    footprints = index.geometries
    contacts = {}
    pairs = index.query(footprints, predicate="intersects")
    for i, j in pairs[:, pairs[0] < pairs[1]].T:
        first, second = bodies[i], bodies[j]
        if first.control is not None and first.control is second.control:
            continue
        still = first.profile is None and second.profile is None
        if still and abs(first.level - second.level) <= CONTACT_TOLERANCE_M:
            continue
        rim = footprints[i].boundary.intersection(footprints[j].boundary, grid_size=1e-6)
        if rim.length > CONTACT_TOLERANCE_M:
            if not still or first.level > second.level:
                contacts.setdefault(id(first), []).append((second, rim))
            if not still or second.level > first.level:
                contacts.setdefault(id(second), []).append((first, rim))
    return contacts


def water_stage_walls(meshes, source, cap, contacts):
    """Close the exposed cap edges down to the neighbouring water surface."""
    if not contacts:
        return
    vertices, faces = cap
    edges = vertices[faces[:, [0, 1, 1, 2, 2, 0]]].reshape(-1, 2, 3)
    for lower, rim in contacts:
        top = boundary_edges(edges, rim)
        if not len(top):
            continue
        level = lower.heights(source, top[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        exposed = (top[:, :, 2] - level > CONTACT_TOLERANCE_M).any(axis=1)
        top, level = clip_wall_to_water(top[exposed], level[exposed])
        # Put the foot just under the lower cap to cover its chord error.
        vertical_faces(meshes, BED_MATERIAL, top, level - 0.005)


def _snap_rim_vertices(vertices, faces, rim, stations):
    xy, owner = np.unique(vertices[:, :2], axis=0, return_inverse=True)
    rim_vertices = np.unique(owner[rim])
    (station, corner), distance = shapely.STRtree(
        shapely.points(xy[rim_vertices])
    ).query_nearest(
        stations,
        max_distance=CONTACT_TOLERANCE_M,
        all_matches=False,
        return_distance=True,
    )
    if not len(corner):
        return vertices
    order = np.argsort(distance, kind="stable")
    chosen, nearest = np.unique(corner[order], return_index=True)
    xy[rim_vertices[chosen]] = shapely.get_coordinates(
        stations[station[order[nearest]]]
    )
    a, b, c = xy[owner[faces]].transpose(1, 0, 2)
    u, v = b - a, c - a
    if np.any(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0] <= 0):
        return vertices
    return np.c_[xy[owner], vertices[:, 2]]


def _split_water_facets(vertices, faces, split):
    if not split:
        return vertices, faces
    parents = np.fromiter(split, dtype=int)
    triangles = vertices[faces[parents]]
    outlines = []
    for corners, stations in zip(triangles[:, :, :2], split.values(), strict=True):
        rim = []
        for slot, corner in enumerate(corners):
            rim.append(corner[None])
            if slot in stations:
                rim.append(stations[slot])
        outlines.append(shapely.Polygon(np.concatenate(rim)))
    parts = shapely.make_valid(outlines)
    panels, owners = shapely.get_parts(
        shapely.constrained_delaunay_triangles(parts), return_index=True
    )
    xy = shapely.get_coordinates(shapely.orient_polygons(panels)).reshape(-1, 4, 2)
    xy = xy[:, :3].reshape(-1, 2)
    base = triangles[np.repeat(owners, 3)]
    z = (triangle_weights(base[:, :, :2], xy) * base[:, :, 2]).sum(axis=1)
    keep = np.ones(len(faces), dtype=bool)
    keep[parents] = False
    new_faces = len(vertices) + np.arange(len(xy)).reshape(-1, 3)
    return np.vstack((vertices, np.c_[xy, z])), np.vstack((faces[keep], new_faces))


def refine_water_rim(vertices, faces, boundary, stations):
    if not len(faces) or stations is None or stations.is_empty:
        return vertices, faces
    low, high = np.asarray(boundary.bounds).reshape(2, 2)
    coordinates = shapely.get_coordinates(stations)
    nearby = np.all(
        (coordinates >= low - CONTACT_TOLERANCE_M)
        & (coordinates <= high + CONTACT_TOLERANCE_M),
        axis=1,
    )
    coordinates = np.unique(coordinates[nearby], axis=0)
    if not len(coordinates):
        return vertices, faces
    edge_indices = faces[:, TRIANGLE_EDGES].reshape(-1, 2)
    edges = vertices[edge_indices]
    rim = np.flatnonzero(boundary_edge_mask(edges, boundary))
    lines = shapely.linestrings(edges[rim, :, :2])
    stations = shapely.points(coordinates)
    points, owners = shapely.STRtree(lines).query_nearest(
        stations,
        max_distance=CONTACT_TOLERANCE_M,
        all_matches=False,
    )
    xy = coordinates[points]
    edges_for_points = edges[rim[owners], :, :2]
    start, end = edges_for_points.transpose(1, 0, 2)
    direction = end - start
    length = np.linalg.norm(direction, axis=1)
    distance = ((xy - start) * direction).sum(axis=1) / length
    interior = (distance > CONTACT_TOLERANCE_M) & (
        length - distance > CONTACT_TOLERANCE_M
    )
    owners, distance, xy = rim[owners[interior]], distance[interior], xy[interior]
    order = np.lexsort((distance, owners))
    owners, xy = owners[order], xy[order]
    snapped = _snap_rim_vertices(vertices, faces, edge_indices[rim], stations)
    if not len(owners):
        return snapped, faces
    offsets = np.r_[0, np.flatnonzero(owners[1:] != owners[:-1]) + 1, len(owners)]
    split = {}
    for lo, hi in pairwise(offsets):
        row, slot = divmod(owners[lo], 3)
        split.setdefault(row, {})[slot] = xy[lo:hi]
    return _split_water_facets(snapped, faces, split)


def join_water_window(draws, water_plan, radius):
    """Share the sampled rim of water bodies that span the local window."""
    window = shapely.box(-radius, -radius, radius, radius).boundary
    wet = shapely.union_all([
        window.intersection(body.footprint).difference(body.footprint.boundary)
        for body in water_plan if body.footprint.intersects(window)
    ])
    if wet.is_empty:
        yield from draws
        return

    stations = {}
    meshes = []
    for name, vertices, faces in draws:
        vertices, faces = np.asarray(vertices), np.asarray(faces, dtype=int).reshape(-1, 3)
        xy = vertices[faces, :2]
        rim = np.abs(xy).max(axis=2) == radius
        edges = {}
        for slot, (a, b) in enumerate(TRIANGLE_EDGES):
            for axis in (0, 1):
                side = xy[:, a, axis]
                aligned = rim[:, a] & rim[:, b] & (np.abs(side) == radius)
                rows = np.flatnonzero(aligned & (side == xy[:, b, axis]))
                midpoints = xy[rows][:, [a, b]].mean(axis=1)
                shared = shapely.dwithin(shapely.points(midpoints), wet, CONTACT_TOLERANCE_M)
                for border in (-radius, radius):
                    selected = rows[shared & (side[rows] == border)]
                    if len(selected):
                        key = axis, border
                        stations.setdefault(key, []).append(vertices[faces[selected][:, [a, b]]])
                        edges.update({(row, slot): key for row in selected})
        meshes.append((name, vertices, faces, edges))

    rims = {}
    for (axis, side), points in stations.items():
        points = np.unique(np.concatenate(points).reshape(-1, 3), axis=0)
        rims[axis, side] = points[np.argsort(points[:, 1 - axis])]
    for name, vertices, faces, edges in meshes:
        yield name, *_split_water_window_edges(vertices, faces, edges, rims)


def _split_water_window_edges(vertices, faces, edges, rims):
    split = {}
    for (row, slot), (axis, side) in edges.items():
        along = 1 - axis
        a, b = TRIANGLE_EDGES[slot]
        first, last = vertices[faces[row, [a, b]], along]
        low, high = sorted((first, last))
        points = rims[axis, side]
        lo = np.searchsorted(points[:, along], low + CONTACT_TOLERANCE_M, side="right")
        hi = np.searchsorted(points[:, along], high - CONTACT_TOLERANCE_M, side="left")
        if lo < hi:
            split.setdefault(row, {})[slot] = points[lo:hi] if first < last else points[lo:hi][::-1]
    return split_boundary_edges(vertices, faces, split)


def retaining_faces(meshes, tops, levels):
    """Sample the fitted vertical face near its own waterline without moving it."""
    delta = tops[:, 1] - tops[:, 0]
    lengths = np.linalg.norm(delta[:, :2], axis=1)
    active = (lengths > 1e-7) & (tops[:, :, 2] > levels).any(axis=1)
    if not active.any():
        return
    # Sample each edge independently, including both end columns. Adjacent
    # edges can belong to different water stages even at the same XY.
    steps = np.ceil(lengths[active] / 0.55).astype(int)
    walls = np.flatnonzero(active)
    ends = np.cumsum(steps + 1)
    first = 0
    while first < len(walls):
        # Keep each wall intact while bounding the temporary panel arrays.
        stop = np.searchsorted(ends, ends[first] + 8192, side="right")
        batch = walls[first:stop]
        _retaining_panels(meshes, tops[batch], delta[batch], levels[batch], steps[first:stop])
        first = stop


def _retaining_panels(meshes, tops, delta, levels, steps):
    owner = np.repeat(np.arange(len(steps)), steps + 1)
    ends = np.cumsum(steps + 1) - 1
    offset = np.arange(len(owner)) - np.repeat(ends - steps, steps + 1)
    t = offset * np.repeat(1.0 / steps, steps + 1)
    t[ends] = 1.
    crest = tops[owner, 0] + t[:, None] * delta[owner]
    bottom = levels[owner, 0] + t * (levels[owner, 1] - levels[owner, 0])
    rows = np.minimum(bottom[:, None] + WALL_WATERLINE_STATIONS_M, crest[:, 2:3])
    z = np.column_stack((rows, crest[:, 2]))

    # Heights increase within a column until the crest clips them. Collapse
    # that suffix and retain the original lexicographic order per wall.
    order = np.lexsort((crest[:, 1], crest[:, 0], owner))
    heights = z[order]
    keep = np.ones_like(heights, dtype=bool)
    keep[:, 1:] = heights[:, 1:] != heights[:, :-1]
    column, row = np.nonzero(keep)
    points = np.column_stack((crest[order[column], :2], heights[column, row]))
    indices = np.empty_like(z, dtype=np.intp)
    indices[order] = (keep.cumsum() - 1).reshape(z.shape)
    start = np.flatnonzero(owner[:-1] == owner[1:])
    a, b = indices[start], indices[start + 1]
    panels = np.stack((a[:, 1:], a[:, :-1], b[:, 1:], b[:, 1:], a[:, :-1], b[:, :-1]), axis=-1)
    valid = np.stack((np.diff(a) != 0, np.diff(b) != 0), axis=-1)
    meshes.add("retaining wall", points, panels.reshape(-1, 3)[valid.ravel()])


def retained_wall_edges(body, source, edges):
    if body.control is None or body.control.retaining_limits_m is None:
        return np.zeros(len(edges), dtype=bool)
    strength, _ = body.control.retaining_profile(source, edges[:, :, :2].mean(axis=1))
    return strength > 0.02


def dry_shore_edges(shore, vertices, faces):
    triangles = vertices[faces]
    a, b, c = triangles[:, :, :2].transpose(1, 0, 2)
    u, v = b - a, c - a
    up = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0] > 1e-12
    # The contact predicate only uses XY midpoints. Expand full XYZ sides
    # after filtering, preserving face order, winding and repeated edges.
    xy = triangles[up, :, :2]
    midpoints = (xy + xy[:, [1, 2, 0]]) * 0.5
    hits = shore.shoreline_indices(midpoints.reshape(-1, 2))
    rows, sides = np.divmod(hits, 3)
    return triangles[np.flatnonzero(up)[rows, None], np.asarray(TRIANGLE_EDGES)[sides]]


def shore_walls(meshes, material, source, shore, banks=None, *, dry_banks=None, patch_ends=None):
    crests = []
    edges = banks if dry_banks is None else dry_banks
    if not shore.contacts or not len(edges):
        return crests
    owners, patches, tops = shore.bank_edges(edges, patch_ends)
    if not len(tops):
        return crests
    if dry_banks is None:
        tops = shore.deform(source, tops[:, ::-1].reshape(-1, 3)).reshape(-1, 2, 3)
    return _wall_faces(meshes, material, source, shore, owners, patches, tops)


class RegionalBanks:
    """Fit shared ground and wall corners once, then emit faces in patch and stage order."""

    def __init__(self, meshes, source, shore):
        self.meshes = meshes
        self.source = source
        self.shore = shore
        self.crests = []
        self.samples = []
        self.count = 0
        self.draws = []

    def ground(self, points):
        # Each mesh owns its compact vertices. Keep the output arrays in
        # place so a later flush cannot change material or triangle order.
        if self.count + len(points) > 1 << 19:
            self.flush()
        points = np.asarray(points, dtype=float)
        self.samples.append(points)
        self.count += len(points)
        return points

    def walls(self, edges, patch_ends):
        if not self.shore.contacts or not len(edges):
            return
        owners, patches, tops = self.shore.bank_edges(edges, patch_ends)
        if len(tops):
            fitted = self.ground(tops[:, ::-1].reshape(-1, 3)).reshape(-1, 2, 3)
            self.draws.append(partial(
                _wall_faces, self.meshes, "regional soil", self.source, self.shore, owners, patches, fitted,
            ))

    def stage(self, surface, stages):
        self.draws.append(partial(water_stage_walls, self.meshes, self.source, surface, stages))

    def flush(self):
        if self.samples:
            points = self.samples[0] if len(self.samples) == 1 else np.concatenate(self.samples)
            heights = self.shore.heights(self.source, points)
            start = 0
            for part in self.samples:
                part[:, 2] = heights[start:start + len(part)]
                start += len(part)
            self.samples.clear()
            self.count = 0
        for draw in self.draws:
            self.crests.extend(draw() or ())
        self.draws.clear()


def _wall_faces(meshes, material, source, shore, owners, patches, tops):
    crests = []
    levels = shore.water_heights(source, tops[:, :, :2].reshape(-1, 2), np.repeat(owners, 2)).reshape(-1, 2)
    exposed = (tops[:, :, 2] > levels + 0.005).any(axis=1)
    if not exposed.any():
        return crests
    owners, patches = owners[exposed], patches[exposed]
    tops, levels = tops[exposed], levels[exposed] - 0.005
    # Ordinary exposed edges have no per-patch finish or guard crest.
    # Keep their existing order in one contiguous wall mesh.
    if shore.revetments is None and all(body.control is None for body in shore.bodies):
        tops, levels = clip_wall_to_water(tops, levels)
        vertical_faces(meshes, material, tops, levels)
        return crests
    # Keep separate crests for guard placement, even on the same water body.
    split = (owners[1:] != owners[:-1]) | (patches[1:] != patches[:-1])
    starts = np.r_[0, np.flatnonzero(split) + 1]
    for start, end in zip(starts, np.r_[starts[1:], len(tops)], strict=True):
        body = shore.bodies[owners[start]]
        top, level = tops[start:end], levels[start:end]
        revetment = shore.revetment_edges(top)
        retained = retained_wall_edges(body, source, top) | revetment
        top, level = clip_wall_to_water(top, level)
        vertical_faces(meshes, material, top[~retained], level[~retained])
        retaining_faces(meshes, top[retained], level[retained])
        bank_wall_faces(meshes, source, body, top[retained], level[retained])
        if revetment.any():
            crests.append((top[revetment], level[revetment] + 0.005))
    return crests


def clip_wall_to_water(top, level):
    rise = top[:, :, 2] - level
    rows, bank = np.nonzero(rise < 0)
    other = 1 - bank
    fraction = -rise[rows, bank] / (rise[rows, other] - rise[rows, bank])
    top[rows, bank] += fraction[:, None] * (top[rows, other] - top[rows, bank])
    level[rows, bank] = top[rows, bank, 2]
    return top, level
