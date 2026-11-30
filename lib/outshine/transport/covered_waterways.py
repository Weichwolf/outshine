"""Join short covered reaches to their mapped upstream and downstream channels."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import chain, pairwise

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
class Barrel:
    source_id: int | str | None
    first: int
    last: int
    vertical_scale: float


@dataclass(frozen=True)
class CoveredWaterway:
    bed: np.ndarray
    barrels: tuple[Barrel, ...]
    openings: shapely.Geometry
    footprint: shapely.Geometry
    wet: bool
    banks: tuple


@dataclass(frozen=True)
class Crossing:
    axis: shapely.LineString
    upstream: shapely.LineString
    downstream: shapely.LineString
    source_id: int | str | None
    wet: bool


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
            yield Crossing(
                axis,
                next(iter(before)),
                next(iter(after)),
                tags.get("id"),
                tags.get("intermittent") not in (1, "1", "yes", "true"),
            )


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


def _mouths(crossing, roads, protected, free):
    before, after = [
        min(
            _lead(reach, protected, free, crossing.axis.length),
            key=lambda item: item[0],
            default=None,
        )
        for reach in (shapely.reverse(crossing.upstream), crossing.downstream)
    ]
    if before is None or after is None:
        return None
    before, after = before[1], after[1]
    start, stop = before.coords[0], after.coords[0]
    bore = shapely.LineString([start, stop])
    if not bore.crosses(roads) or not bore.buffer(WIDTH_M / 2).covers(crossing.axis):
        return None
    return shapely.reverse(before), bore, after


def _channel_runs(crossings):
    by_inlet, by_outlet = defaultdict(list), defaultdict(list)
    for i, item in enumerate(crossings):
        by_inlet[item.upstream, item.wet].append(i)
        by_outlet[item.downstream, item.wet].append(i)
    successors = {}
    for key, upstream in by_outlet.items():
        downstream = by_inlet[key]
        if len(upstream) == len(downstream) == 1:
            successors[upstream[0]] = downstream[0]
    for head in sorted(successors.keys() - successors.values()):
        run = [head]
        while run[-1] in successors:
            run.append(successors[run[-1]])
        yield tuple(run)


def _alignment(crossings, roads, occupied, extent):
    protected = roads.buffer(WIDTH_M / 2 + SHOULDER_M)
    free = extent.buffer(-WIDTH_M / 2).difference(
        protected.union(occupied.buffer(WIDTH_M / 2 + SHOULDER_M))
    )
    mouths = [_mouths(item, roads, protected, free) for item in crossings]
    if any(mouth is None for mouth in mouths):
        return None
    line_points = list(mouths[0][0].coords)
    portals = []
    for i, (_, bore, after) in enumerate(mouths):
        portals.append((len(line_points) - 1, len(line_points)))
        line_points.append(bore.coords[-1])
        if i == len(mouths) - 1:
            line_points.extend(after.coords[1:])
            continue
        before = mouths[i + 1][0]
        source = crossings[i].downstream
        enter = source.project(shapely.Point(after.coords[0]))
        leave = source.project(shapely.Point(before.coords[-1]))
        if leave - enter < WIDTH_M:
            return None
        shared = substring(source, enter, leave)
        if not all(part.buffer(1e-5).covers(shared) for part in (before, after)):
            return None
        line_points.extend(shared.coords[1:-1])
        line_points.append(before.coords[-1])
    line = shapely.LineString(line_points)
    layout = route_sections(
        line,
        WIDTH_M,
        spread_miters=True,
        linear_edges=tuple(start for start, _ in portals),
    )
    if layout is None:
        return None
    stations, sections, cells, footprint = layout
    if footprint.intersects(occupied) or not extent.covers(footprint):
        return None
    knots = np.r_[0.0, np.linalg.norm(np.diff(line_points, axis=0), axis=1).cumsum()]
    port_stations = np.searchsorted(stations, knots[np.asarray(portals)])
    covered = tuple(map(tuple, port_stations.tolist()))
    in_open = np.ones(len(cells), dtype=bool)
    for first, last in covered:
        in_open[first:last] = False
    openings = shapely.union_all(cells[in_open], grid_size=1e-6)
    if openings.intersection(roads).area > 1e-7:
        return None
    return stations, sections, footprint, openings, covered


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
    if scale > np.hypot(1.0, MAX_CHUTE_GRADE):
        return None
    depth = scale * (HEADROOM_M + ROOF_M)
    ends = ground_at_ports - depth - SHOULDER_M
    lowering = max(0.0, np.max(ends[0] - t * drop + depth - maximum))
    if lowering > 2 * HEADROOM_M:
        return None
    return ends - lowering, float(scale)


def _fit_barrel(station, sections, ports, ground, terrain_index, roads):
    span = station[-1] - station[0]
    roof = profile_triangles(len(station), width=2)
    rim = sections.reshape(-1, 2)
    face, xy, maximum = _cover_rows(rim, roof, ground, terrain_index, roads)
    if not len(xy):
        return None
    fraction = np.repeat((station - station[0]) / span, 2)
    t = (triangle_weights(rim[roof[face]], xy) * fraction[roof[face]]).sum(axis=1)
    barrel = _level_barrel(t, maximum, ports, span)
    if barrel is None:
        barrel = _chute_barrel(rim, roof, fraction, t, maximum, ports, span)
    return barrel


def _open_reaches(covered, end):
    before = [0, *(last for _, last in covered)]
    after = [*(first for first, _ in covered), end]
    return zip(before, after, strict=True)


def _invert(station, sections, covered, ground, terrain_index, roads, height):
    soil = height(sections.mean(axis=1))
    sides = height(sections.reshape(-1, 2)).reshape(-1, 2)
    z = np.empty(len(station))
    scales = []
    for first, last in covered:
        fitted = _fit_barrel(
            station[first : last + 1],
            sections[first : last + 1],
            soil[[first, last]],
            ground,
            terrain_index,
            roads,
        )
        if fitted is None:
            return None
        ends, scale = fitted
        z[first : last + 1] = np.interp(
            station[first : last + 1], station[[first, last]], ends
        )
        scales.append(scale)
    z[0] = soil[0] - CHANNEL_DEPTH_M
    z[-1] = min(
        soil[-1] - CHANNEL_DEPTH_M,
        z[covered[-1][1]] - FALL * (station[-1] - station[covered[-1][1]]),
    )
    for first, last in _open_reaches(covered, len(station) - 1):
        run = slice(first + 1, last)
        stations = station[run]
        z[run] = np.interp(stations, station[[first, last]], z[[first, last]])
        cap = sides[run].min(axis=1) - WATER_DEPTH_M - 1e-6
        if len(covered) > 1 and len(stations):
            z[run] = (
                np.minimum.accumulate(np.minimum(z[run], cap) + FALL * stations)
                - FALL * stations
            )
        if np.any(z[run] > cap) or np.any(
            np.diff(z[first : last + 1])
            > -FALL * np.diff(station[first : last + 1]) + 1e-6
        ):
            return None
    return z, scales


def _banks(bed, station, covered, footprint, allowed, ground):
    banks = []
    mouths = np.asarray(covered).ravel()
    for start, stop in _open_reaches(covered, len(bed) - 1):
        reach = slice(start, stop + 1)
        xy = bed[reach, :, :2]
        depth = ground.heights(xy.reshape(-1, 2)).reshape(-1, 2) - bed[reach, :, 2]
        contacts = [i for i in (start, stop) if i in mouths]
        distance = abs(station[reach, None] - station[contacts]).min(axis=1)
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
        banks.append((start, stop, np.stack(both, axis=1)))
    return tuple(banks), footprint


def plan_covered_waterways(features, extent, roads, occupied, vertices, quads, ground):
    if roads.is_empty:
        return ()

    @cache
    def terrain():
        faces = vertices[terrain_triangles(quads)]
        return faces, shapely.STRtree(shapely.polygons(faces[:, :, :2]))

    crossings = sorted(
        (item for item in _mapped_crossings(features) if item.axis.crosses(roads)),
        key=lambda item: item.axis.wkb,
    )
    planned, used = [], set()
    for run in chain(_channel_runs(crossings), ((i,) for i in range(len(crossings)))):
        if used.intersection(run):
            continue
        items = [crossings[i] for i in run]
        alignment = _alignment(items, roads, occupied, extent)
        if alignment is None:
            continue
        station, sections, footprint, openings, covered = alignment
        profile = _invert(station, sections, covered, *terrain(), roads, ground.heights)
        if profile is None:
            continue
        heights, scales = profile
        bed = np.dstack((sections, np.repeat(heights[:, None], 2, axis=1)))
        allowed = extent.difference(roads.union(occupied), grid_size=1e-6)
        banks, graded = _banks(bed, station, covered, footprint, allowed, ground)
        openings = openings.union(graded.difference(footprint), grid_size=1e-6)
        barrels = tuple(
            Barrel(item.source_id, first, last, scale)
            for item, (first, last), scale in zip(items, covered, scales, strict=True)
        )
        planned.append(
            CoveredWaterway(bed, barrels, openings, graded, items[0].wet, banks)
        )
        used.update(run)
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


def _draw_barrel(meshes, interior, scale, ground):
    ceiling = interior + [0, 0, HEADROOM_M * scale]
    roof_depth = ROOF_M * scale
    roof_faces = profile_triangles(len(interior), width=2)
    roof = close_surface(
        Mesh(ceiling.reshape(-1, 3) + [0, 0, roof_depth], roof_faces), roof_depth
    )
    meshes.add("bridge deck", roof.vertices, roof.triangles)
    spans = np.arange(len(interior) - 1)[:, None] + [0, 1]
    for side in (0, 1):
        wall_panels(
            meshes, interior[spans, side], ceiling[spans, side], reverse=side == 0
        )
    _open_walls(meshes, ceiling[0], ground, reverse=False)
    _open_walls(meshes, ceiling[-1], ground, reverse=True)


def draw_covered_waterway(meshes, waterway, ground):
    bed = waterway.bed
    bottom = bed.reshape(-1, 3)
    faces = profile_triangles(len(bed), width=2)[:, ::-1]
    meshes.add(BED_MATERIAL, bottom, faces)
    if waterway.wet:
        meshes.add("water", bottom + [0, 0, WATER_DEPTH_M], faces)
    for barrel in waterway.barrels:
        interior = bed[barrel.first : barrel.last + 1]
        _draw_barrel(meshes, interior, barrel.vertical_scale, ground)
    for start, stop, rim in waterway.banks:
        for side in (0, 1):
            _open_walls(
                meshes,
                bed[start : stop + 1, side],
                ground,
                reverse=side == 0,
                rim=rim[:, side],
            )
