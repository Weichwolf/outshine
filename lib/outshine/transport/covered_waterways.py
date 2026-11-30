"""Join short covered reaches to their mapped upstream and downstream channels."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import pairwise

import numpy as np
import shapely
from scipy.optimize import linprog
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import terrain_triangles
from outshine.transport.bridge_passages import route_sections
from outshine.transport.passage_pavement import profile_triangles, triangle_weights
from outshine.transport.road_tunnels import wall_panels
from outshine.transport.surface import close_surface
from outshine.water.optics import BED_MATERIAL

WIDTH_M = 1.4
HEADROOM_M = 0.72
ROOF_M = 0.18
ROAD_COVER_M = 0.30
FALL = 0.003
MAX_CHUTE_GRADE = 1.0
WATER_DEPTH_M = 0.12
CHANNEL_DEPTH_M = 0.35
SHOULDER_M = 0.15


@dataclass(frozen=True)
class CoveredWaterway:
    source_id: int | str | None
    bed: np.ndarray
    covered: tuple[int, int]
    openings: shapely.Geometry
    footprint: shapely.Geometry
    wet: bool
    rims: tuple
    vertical_scale: float = 1.0


def _mapped_crossings(features):
    starts, ends, covered = defaultdict(set), defaultdict(set), {}
    for layer, geometry, tags in features:
        if layer != "waterway":
            continue
        kind = tags.get("class")
        if kind not in {"stream", "ditch", "drain"}:
            continue
        for line in shapely.get_parts(shapely.set_precision(geometry, 1e-6)):
            if (
                line.geom_type != "LineString"
                or line.is_empty
                or not line.is_simple
                or line.is_ring
            ):
                continue
            if tags.get("brunnel") == "tunnel":
                covered[line] = kind, tags
            elif not tags.get("brunnel"):
                starts[kind, line.coords[0]].add(line)
                ends[kind, line.coords[-1]].add(line)
    for axis, (kind, tags) in covered.items():
        before, after = ends[kind, axis.coords[0]], starts[kind, axis.coords[-1]]
        if len(before) == len(after) == 1 and before != after:
            yield axis, shapely.reverse(next(iter(before))), next(iter(after)), tags


def _lead(axis, roads, free, extent_m):
    for reach in shapely.get_parts(axis.intersection(free)):
        if reach.geom_type != "LineString" or reach.length < WIDTH_M:
            continue
        first, last = [
            axis.project(shapely.Point(xy))
            for xy in (reach.coords[0], reach.coords[-1])
        ]
        enter, leave = sorted((first, last))
        if enter > extent_m or leave - enter < WIDTH_M:
            continue
        portal = axis.interpolate(enter + 2e-6)
        if roads.covers(portal):
            continue
        yield enter, substring(axis, enter + 2e-6, leave)


def _alignment(axis, upstream, downstream, roads, occupied, extent):
    protected = roads.buffer(WIDTH_M / 2 + SHOULDER_M)
    free = extent.buffer(-WIDTH_M / 2).difference(
        protected.union(occupied.buffer(WIDTH_M / 2 + SHOULDER_M))
    )
    leads = [
        min(
            _lead(reach, protected, free, axis.length),
            key=lambda item: item[0],
            default=None,
        )
        for reach in (upstream, downstream)
    ]
    if any(lead is None for lead in leads):
        return None
    before, after = [item[1] for item in leads]
    start, stop = before.coords[0], after.coords[0]
    bore = shapely.LineString([start, stop])
    if not bore.crosses(roads) or not bore.buffer(WIDTH_M / 2).covers(axis):
        return None
    prefix = list(before.coords)[::-1]
    line = shapely.LineString([*prefix, *after.coords])
    layout = route_sections(line, WIDTH_M, spread_miters=True)
    if layout is None:
        return None
    stations, sections, cells, footprint = layout
    if footprint.intersects(occupied) or not extent.covers(footprint):
        return None
    first = int(np.argmin(abs(stations - before.length)))
    last = int(np.argmin(abs(stations - before.length - bore.length)))
    if not 0 < first < last < len(stations) - 1:
        return None
    openings = shapely.union_all(np.r_[cells[:first], cells[last:]], grid_size=1e-6)
    if openings.intersection(roads).area > 1e-7:
        return None
    return stations, sections, footprint, openings, first, last


def _cover_rows(top, roof, ground, terrain_index, roads):
    panels = shapely.polygons(top[roof])
    roof_id, terrain_id = terrain_index.query(panels, "intersects")
    overlap = shapely.intersection(
        panels[roof_id], terrain_index.geometries[terrain_id]
    )
    xy, owner = shapely.get_coordinates(overlap, return_index=True)
    road_xy, road_owner = shapely.get_coordinates(
        shapely.intersection(overlap, roads), return_index=True
    )
    xy, owner = np.vstack((xy, road_xy)), np.r_[owner, road_owner]
    cover = np.r_[np.zeros(len(xy) - len(road_xy)), np.full(len(road_xy), ROAD_COVER_M)]
    design_ground = ground[terrain_id[owner]]
    z = (triangle_weights(design_ground[:, :, :2], xy) * design_ground[:, :, 2]).sum(
        axis=1
    )
    return roof_id[owner], xy, z - cover


def _level_barrel(t, maximum, ground_at_ports, span):
    cover = np.c_[1 - t, t, np.zeros((len(t), 2))]
    depth = HEADROOM_M + ROOF_M
    target = ground_at_ports - depth - SHOULDER_M
    # A barrel has two invert levels. The other variables measure their deviation.
    eye = np.eye(2)
    rise = np.array([[-1, 1, 0, 0], [1, -1, 0, 0]])
    result = linprog(
        [0, 0, 1, 1],
        A_ub=np.vstack((cover, rise, np.c_[eye, -eye], np.c_[-eye, -eye])),
        b_ub=np.r_[maximum - depth, -FALL * span, HEADROOM_M, target, -target],
        bounds=[(z - 2 * HEADROOM_M, z) for z in target] + [(0, None)] * 2,
        method="highs",
    )
    if not result.success or np.max(cover @ result.x + depth - maximum) > 1e-6:
        return None
    return result.x[:2], 1.0


def _chute_barrel(rim, roof, fraction, t, maximum, ground_at_ports, span):
    drop = ground_at_ports[0] - ground_at_ports[1]
    if not HEADROOM_M < drop <= MAX_CHUTE_GRADE * span:
        return None
    points = np.c_[rim, -drop * fraction][roof]
    normal = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    scale = (np.linalg.norm(normal, axis=1) / abs(normal[:, 2])).max()
    depth = scale * (HEADROOM_M + ROOF_M)
    ends = ground_at_ports - depth - SHOULDER_M
    lowering = max(0.0, np.max(ends[0] - t * drop + depth - maximum))
    if lowering > 2 * HEADROOM_M:
        return None
    return ends - lowering, float(scale)


def _invert(station, sections, covered, ground, terrain_index, roads, height):
    first, last = covered
    centre = sections.mean(axis=1)
    span = station[last] - station[first]
    roof = profile_triangles(last - first + 1, width=2)
    rim = sections[first : last + 1].reshape(-1, 2)
    face, xy, maximum = _cover_rows(rim, roof, ground, terrain_index, roads)
    if not len(xy):
        return None
    fraction = np.repeat((station[first : last + 1] - station[first]) / span, 2)
    t = (triangle_weights(rim[roof[face]], xy) * fraction[roof[face]]).sum(axis=1)
    soil = height(centre)
    ports = soil[[first, last]]
    barrel = _level_barrel(t, maximum, ports, span)
    if barrel is None:
        barrel = _chute_barrel(rim, roof, fraction, t, maximum, ports, span)
    if barrel is None:
        return None
    (upstream, downstream), vertical_scale = barrel
    approach = soil[0] - CHANNEL_DEPTH_M
    outlet = min(
        soil[-1] - CHANNEL_DEPTH_M, downstream - FALL * (station[-1] - station[last])
    )
    knot = station[[0, first, last, -1]]
    z = np.interp(station, knot, [approach, upstream, downstream, outlet])
    if np.any(np.diff(z) > -FALL * np.diff(station) + 1e-6):
        return None
    sides = height(sections.reshape(-1, 2)).reshape(-1, 2)
    uncovered = np.r_[np.arange(first), np.arange(last + 1, len(station))]
    if np.any(z[uncovered, None] + WATER_DEPTH_M >= sides[uncovered]):
        return None
    return z, vertical_scale


def _banks(bed, station, covered, footprint, allowed, ground):
    first, last = covered
    rims = []
    for reach, mouth in ((slice(0, first + 1), first), (slice(last, None), last)):
        xy = bed[reach, :, :2]
        depth = ground.heights(xy.reshape(-1, 2)).reshape(-1, 2) - bed[reach, :, 2]
        distance = abs(station[reach] - station[mouth])
        reach_limit = np.minimum(distance * 0.5, 2 * WIDTH_M)
        width = np.clip(1.5 * depth, 0, reach_limit[:, None])
        outward = xy - xy[:, ::-1]
        outward /= np.linalg.norm(outward, axis=2, keepdims=True)
        both = []
        for side in (0, 1):
            toe = xy[:, side]
            rim = toe
            for scale in (1.0, 0.5, 0.25):
                candidate = np.round(
                    toe + scale * width[:, side, None] * outward[:, side], 6
                )
                cells = shapely.polygons(
                    np.stack((toe[:-1], toe[1:], candidate[1:], candidate[:-1]), axis=1)
                )
                cells = cells[shapely.area(cells) > 1e-8]
                if not len(cells) or not shapely.is_valid(cells).all():
                    continue
                band = shapely.union_all(cells, grid_size=1e-6)
                if (
                    abs(band.area - shapely.area(cells).sum()) <= 1e-6
                    and allowed.covers(band)
                    and band.intersection(footprint).area <= 1e-6
                ):
                    rim = candidate
                    footprint = footprint.union(band, grid_size=1e-6)
                    break
            both.append(rim)
        rims.append(np.stack(both, axis=1))
    return tuple(rims), footprint


def plan_covered_waterways(features, extent, roads, occupied, vertices, quads, ground):
    if roads.is_empty:
        return ()

    @cache
    def terrain():
        faces = vertices[terrain_triangles(quads)]
        return faces, shapely.STRtree(shapely.polygons(faces[:, :, :2]))

    planned = []
    for bore, upstream, downstream, tags in _mapped_crossings(features):
        if not bore.crosses(roads):
            continue
        alignment = _alignment(bore, upstream, downstream, roads, occupied, extent)
        if alignment is None:
            continue
        station, sections, footprint, openings, first, last = alignment
        covered = (first, last)
        profile = _invert(station, sections, covered, *terrain(), roads, ground.heights)
        if profile is None:
            continue
        heights, vertical_scale = profile
        bed = np.dstack((sections, np.repeat(heights[:, None], 2, axis=1)))
        allowed = extent.difference(roads.union(occupied), grid_size=1e-6)
        rims, graded = _banks(bed, station, covered, footprint, allowed, ground)
        openings = openings.union(graded.difference(footprint), grid_size=1e-6)
        wet = tags.get("intermittent") not in (1, "1", "yes", "true")
        planned.append(
            CoveredWaterway(
                tags.get("id"),
                bed,
                covered,
                openings,
                graded,
                wet,
                rims,
                vertical_scale,
            )
        )
        occupied = occupied.union(graded, grid_size=1e-6)
    return tuple(planned)


def _open_walls(meshes, profile, ground, *, reverse, rim=None):
    if rim is None:
        rim = profile[:, :2]
    lows, highs = [], []
    for (a, b), (left, right) in zip(pairwise(profile), pairwise(rim), strict=True):
        t = np.r_[0.0, ground.end_breaks(left, right), 1.0]
        lower = a + t[:, None] * (b - a)
        upper_xy = left + t[:, None] * (right - left)
        upper = np.c_[upper_xy, ground.heights(upper_xy)]
        lows.extend(np.stack((lower[:-1], lower[1:]), axis=1))
        highs.extend(np.stack((upper[:-1], upper[1:]), axis=1))
    if lows:
        low, high = np.asarray(lows), np.asarray(highs)
        bank = (np.linalg.norm(high[:, :, :2] - low[:, :, :2], axis=2) > 1e-6).any(
            axis=1
        )
        wall_panels(meshes, low[~bank], high[~bank], reverse=reverse)
        if bank.any():
            points = np.concatenate((low[bank], high[bank, ::-1]), axis=1)
            faces = np.arange(points.size // 3).reshape(-1, 4)[:, [0, 1, 2, 0, 2, 3]]
            faces = faces.reshape(-1, 3)
            meshes.add(
                "ground", points.reshape(-1, 3), faces[:, ::-1] if reverse else faces
            )


def draw_covered_waterway(meshes, waterway, ground):
    bed = waterway.bed
    first, last = waterway.covered
    bottom = bed.reshape(-1, 3)
    faces = profile_triangles(len(bed), width=2)
    meshes.add(BED_MATERIAL, bottom, faces[:, ::-1])
    if waterway.wet:
        meshes.add("water", bottom + [0, 0, WATER_DEPTH_M], faces[:, ::-1])
    interior = bed[first : last + 1]
    ceiling = interior + [0, 0, HEADROOM_M * waterway.vertical_scale]
    roof_depth = ROOF_M * waterway.vertical_scale
    roof_faces = profile_triangles(len(interior), width=2)
    roof = close_surface(
        Mesh(ceiling.reshape(-1, 3) + [0, 0, roof_depth], roof_faces), roof_depth
    )
    meshes.add("bridge deck", roof.vertices, roof.triangles)
    for side in (0, 1):
        spans = np.arange(len(interior) - 1)[:, None] + [0, 1]
        wall_panels(
            meshes, interior[spans, side], ceiling[spans, side], reverse=side == 0
        )
        for profile, rim in zip(
            (bed[: first + 1], bed[last:]), waterway.rims, strict=True
        ):
            _open_walls(
                meshes, profile[:, side], ground, reverse=side == 0, rim=rim[:, side]
            )
    _open_walls(meshes, ceiling[0], ground, reverse=False)
    _open_walls(meshes, ceiling[-1], ground, reverse=True)
