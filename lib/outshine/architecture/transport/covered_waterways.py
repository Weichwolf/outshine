"""Join short covered reaches to their mapped upstream and downstream channels."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from itertools import chain, pairwise

import numpy as np
import shapely
from scipy.optimize import linprog
from shapely.ops import substring

from outshine.architecture.transport.bridge_passages import route_sections
from outshine.architecture.transport.passage_pavement import (
    profile_triangles,
    triangle_weights,
)
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.waterway_confluence import fit_confluence
from outshine.architecture.transport.waterway_shore import (
    bank_sections,
    draw_bank,
    draw_open_water,
)
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
    terrain_triangles,
)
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
class CoveredJunction:
    bed: Mesh
    perimeter: tuple[int, ...]
    footprint: shapely.Geometry
    wet: bool
    scale: float

    @property
    def openings(self):
        return shapely.Polygon()


@dataclass(frozen=True)
class ChannelProfile:
    station: np.ndarray
    sections: np.ndarray
    covered: tuple
    heights: np.ndarray
    scales: tuple
    outlet: shapely.LineString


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


def candidate_culvert_approaches(features):
    crossings = tuple(_mapped_crossings(features))
    if not crossings:
        return ()
    roads = shapely.STRtree([
        route_area(axis, width)
        for name, axis, tags in features
        if name == "transportation" and (width := at_grade_width(tags)) is not None
    ])
    return tuple(
        approach
        for crossing in crossings
        if len(roads.query(crossing.axis, predicate="crosses"))
        for approach in (crossing.upstream, crossing.downstream)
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
    return stations, sections, covered, mouths[-1][2]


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


def _level_barrel(t, maximum, ground_at_ports, span, inlet_limit):
    cover = np.c_[1 - t, t, np.zeros((len(t), 2))]
    depth = HEADROOM_M + ROOF_M
    target = ground_at_ports - depth - SHOULDER_M
    upper = np.minimum(target, [inlet_limit, np.inf])
    lower = target - 2 * HEADROOM_M
    if np.any(upper < lower):
        return None
    # A barrel has two invert levels. The other variables measure their deviation.
    eye = np.eye(2)
    rise = np.array([[-1, 1, 0, 0], [1, -1, 0, 0]])
    result = linprog(
        [0, 0, 1, 1],
        A_ub=np.vstack((cover, rise, np.c_[eye, -eye], np.c_[-eye, -eye])),
        b_ub=np.r_[maximum - depth, -FALL * span, HEADROOM_M, target, -target],
        bounds=[*zip(lower, upper, strict=True), (0, None), (0, None)],
        method="highs",
    )
    if not result.success or np.max(cover @ result.x + depth - maximum) > 1e-6:
        return None
    return result.x[:2], 1.0


def _chute_barrel(rim, roof, fraction, t, maximum, ground_at_ports, span, inlet_limit):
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
    lowering = max(
        0.0, ends[0] - inlet_limit, np.max(ends[0] - t * drop + depth - maximum)
    )
    if lowering > 2 * HEADROOM_M:
        return None
    return ends - lowering, float(scale)


def _fit_barrel(station, sections, ports, ground, terrain_index, roads, inlet_limit):
    span = station[-1] - station[0]
    roof = profile_triangles(len(station), width=2)
    rim = sections.reshape(-1, 2)
    face, xy, maximum = _cover_rows(rim, roof, ground, terrain_index, roads)
    if not len(xy):
        return None
    fraction = np.repeat((station - station[0]) / span, 2)
    t = (triangle_weights(rim[roof[face]], xy) * fraction[roof[face]]).sum(axis=1)
    barrel = _level_barrel(t, maximum, ports, span, inlet_limit)
    if barrel is None:
        barrel = _chute_barrel(
            rim, roof, fraction, t, maximum, ports, span, inlet_limit
        )
    return barrel


def _open_reaches(covered, end):
    before = [0, *(last for _, last in covered)]
    after = [*(first for first, _ in covered), end]
    return zip(before, after, strict=True)


def _open_bed_limits(sections, ground):
    for i, (start, stop) in enumerate(pairwise(sections)):
        weights, caps = [], []
        for left, right in zip(start, stop, strict=True):
            t = ground.end_breaks(left, right)
            if not len(t):
                continue
            xy = left + t[:, None] * (right - left)
            weights.append(np.c_[1 - t, t])
            caps.append(ground.heights(xy) - WATER_DEPTH_M - 1e-6)
        if caps:
            yield i, np.concatenate(weights), np.concatenate(caps)


def _lower_open_bed(z, limits):
    for i, weight, cap in limits:
        pair = z[i : i + 2]
        excess = weight @ pair - cap
        above = excess > 0
        if not above.any():
            continue
        free = np.array([i > 0, i + 2 < len(z)])
        movable = weight[above] @ free
        if not np.all(movable > 0):
            return False
        pair[free] -= np.max(excess[above] / movable)
    return True


def _raise_open_bed(z, distance, target, limits):
    raise_by = np.r_[0.0, np.maximum(0.0, target - z[1:-1]), 0.0]
    if not raise_by.any():
        return
    fraction = np.ones(len(z))
    for i, weight, ceiling in limits:
        pair = slice(i, i + 2)
        wanted = weight @ raise_by[pair]
        positive = wanted > 0
        if positive.any():
            slack = np.maximum(0.0, ceiling - weight @ z[pair])
            np.minimum(
                fraction[pair],
                np.min(slack[positive] / wanted[positive]),
                out=fraction[pair],
            )
    maximum_grade = np.max(-np.diff(z) / np.diff(distance))
    cap = z + raise_by * fraction
    # Propagate each cap in both directions, keeping the original steepest fall.
    upstream = np.minimum.accumulate(cap + FALL * distance) - FALL * distance
    downstream = cap + maximum_grade * distance
    downstream = (
        np.minimum.accumulate(downstream[::-1])[::-1] - maximum_grade * distance
    )
    z[1:-1] = np.maximum(z[1:-1], np.minimum(upstream, downstream)[1:-1])


@dataclass(frozen=True, slots=True)
class _OpenBed:
    distance: np.ndarray
    bank: np.ndarray
    target: np.ndarray
    limits: tuple[tuple[int, np.ndarray, np.ndarray], ...]

    def outlet_limit(self, inlet):
        # All interior stations must lie above the minimum-fall line to the outlet.
        rise = FALL * (self.distance[-1] - self.distance)
        maximum = min(inlet - rise[0], np.min(self.bank - rise[1:-1], initial=np.inf))
        for i, weight, ceiling in self.limits:
            if i == 0:
                bound = (ceiling - weight[:, 0] * inlet) / weight[:, 1] - rise[1]
            else:
                bound = ceiling - weight @ rise[i : i + 2]
            maximum = min(maximum, bound.min())
        return float(maximum)

    def valid(self, z):
        return (
            np.isfinite(z).all()
            and np.all(np.diff(z) <= -FALL * np.diff(self.distance) + 1e-6)
            and np.all(z[1:-1] <= self.bank + 1e-6)
            and all(
                (weight @ z[i : i + 2] <= ceiling + 1e-6).all()
                for i, weight, ceiling in self.limits
            )
        )

    def fit(self, z):
        stations = self.distance[1:-1]
        z[1:-1] = np.minimum(
            np.interp(stations, self.distance[[0, -1]], z[[0, -1]]), self.bank
        )
        if _lower_open_bed(z, self.limits):
            z[1:-1] = np.minimum.accumulate(z[1:-1] + FALL * stations) - FALL * stations
        if not self.valid(z):
            z[1:-1] = z[-1] + FALL * (self.distance[-1] - stations)
            if not self.valid(z):
                return False
        _raise_open_bed(z, self.distance, self.target, self.limits)
        return self.valid(z)


def _open_bed(station, sections, ground):
    interior = sections[1:-1]
    sides = ground.heights(interior.reshape(-1, 2)).reshape(-1, 2)
    bank = sides.min(axis=1) - WATER_DEPTH_M - 1e-6
    terrain = ground.heights(interior.mean(axis=1)) - CHANNEL_DEPTH_M
    return _OpenBed(
        station - station[0],
        bank,
        np.minimum(terrain, bank),
        tuple(_open_bed_limits(sections, ground)),
    )


def _fit_open_reaches(z, station, sections, reaches, ground):
    for first, last in reaches:
        if first != last:
            reach = slice(first, last + 1)
            if not _open_bed(station[reach], sections[reach], ground).fit(z[reach]):
                return False
    return True


def _invert(station, sections, covered, faces, terrain_index, roads, ground):
    soil = ground.heights(sections.mean(axis=1))
    if not np.isfinite(soil).all():
        return None
    z = np.empty(len(station))
    scales = []
    z[0] = soil[0] - CHANNEL_DEPTH_M
    upstream = 0
    for first, last in covered:
        reach = slice(upstream, first + 1)
        approach = (
            _open_bed(station[reach], sections[reach], ground)
            if upstream != first
            else None
        )
        inlet_limit = (
            approach.outlet_limit(z[upstream]) if approach is not None else np.inf
        )
        fitted = _fit_barrel(
            station[first : last + 1],
            sections[first : last + 1],
            soil[[first, last]],
            faces,
            terrain_index,
            roads,
            inlet_limit,
        )
        if fitted is None:
            return None
        ends, scale = fitted
        z[first : last + 1] = np.interp(
            station[first : last + 1], station[[first, last]], ends
        )
        scales.append(scale)
        if approach is not None and not approach.fit(z[reach]):
            return None
        upstream = last
    if upstream != len(station) - 1:
        reach = slice(upstream, None)
        outlet = _open_bed(station[reach], sections[reach], ground)
        z[-1] = min(soil[-1] - CHANNEL_DEPTH_M, outlet.outlet_limit(z[upstream]))
        if not outlet.fit(z[reach]):
            return None
    return z, tuple(scales)


def _banks(bed, station, covered, footprint, allowed, ground):
    banks = []
    mouths = np.asarray(covered).ravel() if covered else (0,)
    for start, stop in _open_reaches(covered, len(bed) - 1):
        if start == stop:
            continue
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


def _profile(items, roads, occupied, extent, terrain, ground):
    alignment = _alignment(items, roads, occupied, extent)
    if alignment is None:
        return None
    station, sections, covered, outlet = alignment
    fitted = _invert(station, sections, covered, *terrain(), roads, ground)
    if fitted is None:
        return None
    return ChannelProfile(station, sections, covered, *fitted, outlet)


def _channel_footprint(sections, covered):
    cells = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    in_open = np.ones(len(cells), dtype=bool)
    for first, last in covered:
        in_open[first:last] = False
    return shapely.union_all(cells, grid_size=1e-6), shapely.union_all(
        cells[in_open], grid_size=1e-6
    )


def _make_channel(profile, items, allowed, ground):
    sections, covered = profile.sections, profile.covered
    footprint, openings = _channel_footprint(sections, covered)
    bed = np.dstack((sections, np.repeat(profile.heights[:, None], 2, axis=1)))
    banks, graded = _banks(bed, profile.station, covered, footprint, allowed, ground)
    openings = openings.union(graded.difference(footprint), grid_size=1e-6)
    barrels = tuple(
        Barrel(item.source_id, first, last, scale)
        for item, (first, last), scale in zip(
            items, covered, profile.scales, strict=True
        )
    )
    return CoveredWaterway(bed, barrels, openings, graded, items[0].wet, banks)


def _shorten(profile, sections, inverts, scale, ground):
    first, last = profile.covered[-1]
    xy = np.vstack((profile.sections[:first], sections))
    station = profile.station[: last + 1].copy()
    station[-1] = station[first] + np.linalg.norm(
        sections[1].mean(axis=0) - sections[0].mean(axis=0)
    )
    z = np.r_[profile.heights[:first], inverts]
    reaches = _open_reaches(profile.covered, last)
    if not _fit_open_reaches(z, station, xy, reaches, ground):
        return None
    return ChannelProfile(
        station, xy, profile.covered, z, (*profile.scales[:-1], scale), profile.outlet
    )


def _join_outlet(profiles, roads, occupied, extent, terrain, ground):
    first, second = profiles
    if not first.outlet.equals_exact(second.outlet, 1e-6):
        return None
    tail = route_sections(first.outlet, WIDTH_M, spread_miters=True)
    if tail is None:
        return None
    station, sections, _, tail_footprint = tail
    stems = np.asarray([item.sections[list(item.covered[-1])] for item in profiles])
    inverts = np.asarray([item.heights[list(item.covered[-1])] for item in profiles])
    faces, index = terrain()
    fitted = fit_confluence(
        stems,
        sections[0],
        inverts,
        WIDTH_M,
        HEADROOM_M + ROOF_M,
        MAX_CHUTE_GRADE,
        FALL,
        lambda points, triangles: _cover_rows(points, triangles, faces, index, roads),
    )
    if fitted is None:
        return None
    shortened = [
        _shorten(item, stem, fitted.inverts[[i, i + 2]], fitted.scale, ground)
        for i, (item, stem) in enumerate(zip(profiles, fitted.stems, strict=True))
    ]
    if any(item is None for item in shortened):
        return None
    chamber = shapely.Polygon(fitted.bed.vertices[list(fitted.perimeter), :2])
    footprints = [
        _channel_footprint(item.sections, item.covered)[0] for item in shortened
    ]
    pieces = [*footprints, chamber, tail_footprint]
    joined = shapely.union_all(pieces, grid_size=1e-6)
    if (
        joined.geom_type != "Polygon"
        or abs(joined.area - sum(part.area for part in pieces)) > 1e-6
        or not extent.covers(joined)
        or joined.intersects(occupied)
        or tail_footprint.intersection(roads).area > 1e-7
    ):
        return None
    z = np.empty(len(station))
    z[0] = fitted.inverts[5]
    z[-1] = min(
        ground.heights(sections[-1].mean(axis=0)[None])[0] - CHANNEL_DEPTH_M,
        z[0] - FALL * station[-1],
    )
    if not _fit_open_reaches(z, station, sections, [(0, len(z) - 1)], ground):
        return None
    return (
        shortened,
        fitted,
        chamber,
        ChannelProfile(station, sections, (), z, (), first.outlet),
        joined,
    )


def _assemble_confluence(runs, crossings, roads, occupied, extent, terrain, ground):
    branches = [[crossings[i] for i in run] for run in runs]
    profiles = [
        _profile(branch, roads, occupied, extent, terrain, ground)
        for branch in branches
    ]
    if any(profile is None for profile in profiles):
        return None
    group = _join_outlet(profiles, roads, occupied, extent, terrain, ground)
    if group is None:
        return None
    shortened, fitted, chamber, tail, reserved = group
    wet = branches[0][-1].wet
    allowed = extent.difference(roads.union(occupied).union(reserved), grid_size=1e-6)
    channels = [
        _make_channel(profile, items, allowed, ground)
        for profile, items in zip(shortened, branches, strict=True)
    ]
    footprint, cut = _channel_footprint(tail.sections, ())
    bed = np.dstack((tail.sections, np.repeat(tail.heights[:, None], 2, axis=1)))
    banks, graded = _banks(bed, tail.station, (), footprint, allowed, ground)
    outlet = CoveredWaterway(
        bed, (), cut.union(graded.difference(footprint)), graded, wet, banks
    )
    junction = CoveredJunction(fitted.bed, fitted.perimeter, chamber, wet, fitted.scale)
    products = (*channels, junction, outlet)
    footprint = shapely.union_all([item.footprint for item in products], grid_size=1e-6)
    if abs(footprint.area - sum(item.footprint.area for item in products)) > 1e-6:
        return None
    return products, footprint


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
    runs = list(_channel_runs(crossings))
    grouped = set(chain.from_iterable(runs))
    by_outlet = defaultdict(list)
    for run in chain(runs, ((i,) for i in range(len(crossings)) if i not in grouped)):
        end = crossings[run[-1]]
        by_outlet[end.downstream, end.wet].append(run)
    planned, used = [], set()
    for branches in by_outlet.values():
        if len(branches) != 2:
            continue
        result = _assemble_confluence(
            branches, crossings, roads, occupied, extent, terrain, ground
        )
        if result is None:
            continue
        products, footprint = result
        planned.extend(products)
        used.update(chain.from_iterable(branches))
        occupied = occupied.union(footprint, grid_size=1e-6)
    for run in chain(runs, ((i,) for i in range(len(crossings)))):
        if used.intersection(run):
            continue
        items = [crossings[i] for i in run]
        profile = _profile(items, roads, occupied, extent, terrain, ground)
        if profile is None:
            continue
        allowed = extent.difference(roads.union(occupied), grid_size=1e-6)
        channel = _make_channel(profile, items, allowed, ground)
        planned.append(channel)
        used.update(run)
        occupied = occupied.union(channel.footprint, grid_size=1e-6)
    return tuple(planned)


def _open_walls(meshes, profile, ground, *, reverse):
    sections = tuple(bank_sections(profile, ground, profile[:, :2]))
    draw_bank(meshes, sections, reverse=reverse)


def _draw_roof(meshes, ceiling, roof_faces, scale):
    roof_depth = ROOF_M * scale
    roof = close_surface(Mesh(ceiling + [0, 0, roof_depth], roof_faces), roof_depth)
    meshes.add("bridge deck", roof.vertices, roof.triangles)


def _draw_barrel(meshes, interior, scale, ground, *, tail):
    ceiling = interior + [0, 0, HEADROOM_M * scale]
    roof_faces = profile_triangles(len(interior), width=2)
    _draw_roof(meshes, ceiling.reshape(-1, 3), roof_faces, scale)
    spans = np.arange(len(interior) - 1)[:, None] + [0, 1]
    for side in (0, 1):
        wall_panels(
            meshes, interior[spans, side], ceiling[spans, side], reverse=side == 0
        )
    _open_walls(meshes, ceiling[0], ground, reverse=False)
    if tail:
        _open_walls(meshes, ceiling[-1], ground, reverse=True)


def _draw_junction(meshes, junction, ground):
    bed, faces = junction.bed.vertices, junction.bed.triangles
    _draw_bed(meshes, bed, faces, junction.wet)
    ceiling = bed + [0, 0, HEADROOM_M * junction.scale]
    _draw_roof(meshes, ceiling, faces, junction.scale)
    edges = np.c_[junction.perimeter, np.roll(junction.perimeter, -1)]
    walls = edges[edges[:, 0] // 2 != edges[:, 1] // 2]
    wall_panels(meshes, bed[walls], ceiling[walls])
    _open_walls(meshes, ceiling[4:6], ground, reverse=True)


def _draw_bed(meshes, points, faces, wet):
    meshes.add(BED_MATERIAL, points, faces)
    if wet:
        meshes.add("water", points + [0, 0, WATER_DEPTH_M], faces)


def draw_covered_waterway(meshes, waterway, ground):
    if isinstance(waterway, CoveredJunction):
        _draw_junction(meshes, waterway, ground)
        return
    bed = waterway.bed
    bottom = bed.reshape(-1, 3)
    faces = profile_triangles(len(bed), width=2)[:, ::-1]
    meshes.add(BED_MATERIAL, bottom, faces)
    for barrel in waterway.barrels:
        interior = bed[barrel.first : barrel.last + 1]
        _draw_barrel(
            meshes,
            interior,
            barrel.vertical_scale,
            ground,
            tail=barrel.last < len(bed) - 1,
        )
        if waterway.wet:
            points = interior.reshape(-1, 3) + [0, 0, WATER_DEPTH_M]
            meshes.add(
                "water", points, profile_triangles(len(interior), width=2)[:, ::-1]
            )
    for start, stop, rim in waterway.banks:
        edges = tuple(
            tuple(bank_sections(bed[start : stop + 1, side], ground, rim[:, side]))
            for side in (0, 1)
        )
        for side, sections in enumerate(edges):
            draw_bank(
                meshes,
                sections,
                reverse=side == 0,
                ground=ground,
                depth=WATER_DEPTH_M,
                wet=waterway.wet,
            )
        if waterway.wet:
            draw_open_water(meshes, edges, WATER_DEPTH_M)
