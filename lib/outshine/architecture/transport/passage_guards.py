"""Place edge protection beside exposed portions of fitted walking passages."""

import numpy as np
import shapely

from outshine.architecture.buildings.rail_station import BOARDING_HEIGHT_M
from outshine.architecture.buildings.station_stops import MAXIMUM_BOARDING_ERROR_M
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)

from .stair_guards import EDGE_DROP_M, EDGE_PROBE_M, MIN_RUN_M, draw_guard_run

DROP_M = EDGE_DROP_M
PROBE_M = EDGE_PROBE_M
INTERVAL_M = 0.35
SLOT_REACH_M = 2.0
OPENING_CLEARANCE_M = 0.05
FASCIA_INSET_M = 0.012
WALL_MATERIALS = ("wall", "street base", "foundation", "retaining wall", "glass")


def _local_faces(mesh, bounds):
    vertices, faces = map(np.asarray, mesh)
    xy = vertices[faces, :2]
    lower, upper = bounds
    inside = (xy.max(axis=1) >= lower).all(axis=1) & (xy.min(axis=1) <= upper).all(
        axis=1
    )
    return vertices, faces[inside]


def _surrounding_height(meshes, bounds):
    soil, routes = (
        [
            indexed_surface_elevations(_local_faces(meshes[m], bounds))
            for m in names
            if m in meshes and len(meshes[m][1])
        ]
        for names in (SOIL_MATERIALS, ROUTE_MATERIALS)
    )

    def height(xy, floor):
        candidates = [np.full(len(xy), -np.inf), *(s(xy) for s in soil)]
        candidates.extend(s(xy, ceiling=floor + 0.13) for s in routes)
        return np.maximum.reduce(candidates)

    return height


def _wall_probes(meshes, bounds):
    parts = [np.empty((0, 3, 3))]
    for name, mesh in meshes.items():
        if name.startswith(WALL_MATERIALS) and len(mesh[1]):
            vertices, faces = _local_faces(mesh, bounds)
            parts.append(vertices[faces])
    walls = np.concatenate(parts)
    xy = walls[:, :, :2]
    spans = shapely.box(*np.c_[xy.min(axis=1), xy.max(axis=1)].T)
    index = shapely.STRtree(spans)

    def blocks(edge, inward, level):
        start = edge + 0.03 * inward
        delta = -PROBE_M * inward
        end = start + delta
        rays = shapely.box(*np.c_[np.minimum(start, end), np.maximum(start, end)].T)
        rows, faces = index.query(rays)
        direction = np.c_[delta[rows], np.zeros(len(rows))]
        base, middle, corner = walls[faces].transpose(1, 0, 2)
        u, v = middle - base, corner - base
        cross = np.cross(direction, v)
        det = np.einsum("ij,ij->i", u, cross)
        inv = np.divide(1.0, det, out=np.zeros_like(det), where=abs(det) > 1e-10)
        wall = np.ones(len(edge), dtype=bool)
        for height in (0.22, 0.85):
            up = np.c_[start[rows], level[rows] + height] - base
            across = np.cross(up, u)
            a = np.einsum("ij,ij->i", up, cross) * inv
            b = np.einsum("ij,ij->i", direction, across) * inv
            t = np.einsum("ij,ij->i", v, across) * inv
            hit = (inv != 0) & (a >= 0) & (b >= 0) & (a + b <= 1) & (t >= 0) & (t <= 1)
            solid = np.zeros(len(edge), dtype=bool)
            solid[rows[hit]] = True
            wall &= solid
        return wall

    return blocks


def _guard_open_side(meshes, height, edge, directions, openings, extent, ground, walls):
    axis = shapely.LineString(edge)
    reference = np.r_[0, np.linalg.norm(np.diff(edge, axis=0), axis=1).cumsum()]
    for part in shapely.get_parts(axis.difference(openings)):
        if part.geom_type != "LineString" or not part.length:
            continue
        xy = shapely.get_coordinates(shapely.segmentize(part, INTERVAL_M))
        along = shapely.line_locate_point(axis, shapely.points(xy))
        inward = np.stack(
            [np.interp(along, reference, n) for n in directions.T], axis=1
        )
        inward /= np.linalg.norm(inward, axis=1, keepdims=True)
        inset = xy + FASCIA_INSET_M * inward
        z = height(inset)
        centres = (xy[:-1] + xy[1:]) * 0.5
        probes = centres - PROBE_M * inward[:-1]
        planned = np.isfinite(z[:-1]) & np.isfinite(z[1:])
        level = (z[:-1] + z[1:]) * 0.5
        drop = level - ground(probes, level)
        guarded = planned & shapely.intersects_xy(extent, *probes.T) & (drop >= DROP_M)
        rows = np.flatnonzero(guarded)
        guarded[rows] &= ~walls(centres[rows], inward[rows], level[rows])
        starts = np.flatnonzero(guarded & ~np.r_[False, guarded[:-1]])
        stops = np.flatnonzero(guarded & ~np.r_[guarded[1:], False]) + 1
        distance = np.r_[0, np.linalg.norm(np.diff(xy, axis=0), axis=1).cumsum()]
        position = np.c_[inset, z]
        for a, b in zip(starts, stops, strict=True):
            span = distance[a : b + 1]
            tangents = np.diff(position[a : b + 1], axis=0) / np.diff(span)[:, None]
            corners = (abs(np.diff(tangents, axis=0)) > 1e-6).any(axis=1)
            knots = span[np.r_[True, corners, True]]
            draw_guard_run(meshes, knots, position, inward, distance, compact=True)


def draw_passage_guards(meshes, passages, extent):
    for floor in passages:
        openings = list(floor.side_openings)
        if floor.joined_edge is not None:
            openings.append(floor.joined_edge)
        bounds = np.asarray(floor.footprint.bounds).reshape(2, 2) + [
            [-PROBE_M],
            [PROBE_M],
        ]
        ground = _surrounding_height(meshes, bounds)
        walls = _wall_probes(meshes, bounds)
        sections = floor.route.sections
        sides = sections.transpose(1, 0, 2)
        rim = floor.footprint.boundary.buffer(CONTACT_TOLERANCE_M)
        if shapely.covers(rim, shapely.linestrings(sides)).all():
            edges = zip(sides, sides[::-1] - sides, strict=True)
        else:
            openings.extend(shapely.linestrings(sections[[0, -1]]))
            edges = _guard_rim(floor.footprint)
        passages_open = shapely.union_all(openings).buffer(OPENING_CLEARANCE_M)
        for edge, direction in edges:
            _guard_open_side(
                meshes,
                floor.surface.partition_heights,
                edge,
                direction,
                passages_open,
                extent,
                ground,
                walls,
            )


def _guard_rim(footprint):
    for polygon in polygons(shapely.orient_polygons(footprint)):
        for ring in (polygon.exterior, *polygon.interiors):
            yield _ring_frame(ring)


def _ring_frame(ring):
    edge = np.asarray(ring.coords)
    along = np.diff(edge, axis=0)
    normal = along[:, ::-1] * [-1, 1] / np.linalg.norm(along, axis=1)[:, None]
    inward = normal + np.roll(normal, 1, axis=0)
    return edge, np.vstack((inward, inward[0]))


def _platform_rims(footprint):
    # Closing detects narrow slots without changing the platform itself.
    # A long indentation has most of its perimeter on the real edge.
    # Never place a rail across the artificial mouth.
    for part in polygons(shapely.orient_polygons(footprint)):
        for ring in part.interiors:
            yield ring, ring, None
        shell = shapely.Polygon(part.exterior)
        closed = shell.buffer(SLOT_REACH_M, join_style="mitre").buffer(
            -SLOT_REACH_M, join_style="mitre"
        )
        for slot in polygons(closed.difference(shell)):
            if slot.area < MIN_RUN_M**2:
                continue
            boundary = slot.buffer(CONTACT_TOLERANCE_M)
            rim = part.exterior.intersection(boundary)
            if rim.length >= 0.8 * slot.length:
                yield part.exterior, rim, boundary


def _rim_sections(ring):
    # End runs at corners so posts sit back from adjacent columns.
    # Carry short facets into a longer run instead of dropping them.
    edge, directions = _ring_frame(shapely.remove_repeated_points(ring))
    lengths = np.linalg.norm(np.diff(edge, axis=0), axis=1)
    stations = np.r_[0, lengths.cumsum()]
    start = 0
    for end in range(1, len(edge)):
        if (
            end < len(edge) - 1
            and min(stations[end] - stations[start], stations[-1] - stations[end])
            < MIN_RUN_M
        ):
            continue
        section = slice(start, end + 1)
        yield edge[section], directions[section]
        start = end


def _boarding_track(meshes, platform, opening, bounds):
    # A terminal track can look like a long slot. Reserve it at boarding
    # level even when only a short length has fitted door contacts.
    if "rail head" not in meshes or not len(meshes["rail head"][1]):
        return False
    vertices, faces = _local_faces(meshes["rail head"], bounds)
    heads = vertices[faces]
    hits = shapely.intersects_xy(opening, *heads[:, :, :2].mean(axis=1).T)
    if not hits.any():
        return False
    heads = heads[hits]
    levels = platform.heights(heads[:, :, :2].mean(axis=1))
    drop = levels - heads[:, :, 2].max(axis=1)
    return np.any(abs(drop - BOARDING_HEIGHT_M) <= MAXIMUM_BOARDING_ERROR_M)


def draw_platform_opening_guards(meshes, platforms, extent):
    """Protect drops into holes and narrow slots, preserving stair and rail access."""
    for platform in platforms:
        rims = list(_platform_rims(platform.footprint))
        if not rims:
            continue
        openings = shapely.union_all(
            [
                *platform.boarding_edges,
                *(shapely.LineString(landing.edge) for landing in platform.landings),
            ]
        ).buffer(OPENING_CLEARANCE_M)
        for ring, rim, slot in rims:
            bounds = np.asarray(rim.bounds).reshape(2, 2) + [[-PROBE_M], [PROBE_M]]
            opening = shapely.Polygon(ring) if slot is None else slot
            if _boarding_track(meshes, platform, opening, bounds):
                continue
            ground = _surrounding_height(meshes, bounds)
            walls = _wall_probes(meshes, bounds)
            for edge, directions in _rim_sections(ring):
                keep_open = openings
                if slot is not None:
                    side = shapely.LineString(edge)
                    if not side.intersects(slot):
                        continue
                    outside = side.difference(slot)
                    # Retain a short return to the corner at the open end.
                    if outside.length > min(side.length / 2, SLOT_REACH_M):
                        keep_open = shapely.union_all(
                            [openings, outside.buffer(CONTACT_TOLERANCE_M)]
                        )
                _guard_open_side(
                    meshes,
                    platform.heights,
                    edge,
                    directions,
                    keep_open,
                    extent,
                    ground,
                    walls,
                )
