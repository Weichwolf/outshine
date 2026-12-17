"""Fit station platform surfaces to the assembled rail formations."""

from dataclasses import dataclass, replace
from itertools import pairwise

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, diags, vstack
from shapely.ops import substring

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE
from outshine.architecture.transport.elevated_rail import deck_rail_mode
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.platform_surfaces import PROFILE_SPACING_M
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_RAIL_GRADE,
    PLATFORM_REACH_M,
    RAIL_CONTACT_TOLERANCE_M,
)
from outshine.architecture.transport.rail_vehicle import (
    CAR_LENGTH_M,
    passenger_clearance,
)
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width, path_width, route_area
from outshine.terrain.wall_ground import WallGround

from .boarding_pads import MAXIMUM_CROSSFALL, BoardingPad
from .rail_station import BOARDING_EDGE_TOLERANCE_M, BOARDING_HEIGHT_M
from .station_stops import (
    BOARDING_SAMPLE_M,
    MAXIMUM_BOARDING_ERROR_M,
    BoardingStop,
    boarding_stop,
)

MINIMUM_BOARDING_RUN_M = 4.0
BOARDING_SEAT_OVERLAP_M = 0.03
MAXIMUM_OUTSIDE_EDGE_ERROR_M = 0.65


@dataclass(frozen=True, slots=True)
class LandingFan:
    footprint: shapely.Polygon
    shoulder: float
    folds: shapely.LineString
    along: np.ndarray
    transverse: np.ndarray
    spread: np.ndarray

    def rise(self, relative):
        limit = np.maximum(0, relative @ self.spread)
        return relative @ self.along + np.clip(
            relative @ self.transverse, -limit, limit
        )


@dataclass(frozen=True, slots=True)
class PlatformLanding:
    edge: np.ndarray
    elevation: float
    run: float
    approach: shapely.LineString
    fan: LandingFan | None = None
    seated: bool = False


@dataclass(frozen=True, slots=True)
class PlatformEndRamp:
    direction: np.ndarray
    toe: float
    run: float
    offsets: np.ndarray
    ground: np.ndarray
    crest: shapely.LineString


@dataclass(frozen=True, slots=True)
class SurfacePlatform:
    footprint: shapely.Polygon
    origin: np.ndarray
    along: np.ndarray
    across: np.ndarray
    stations: np.ndarray
    elevation: np.ndarray
    crossfall: float
    landings: tuple[PlatformLanding, ...] = ()
    open_boundary: shapely.Geometry | None = None
    boarding_edges: tuple[shapely.LineString, ...] = ()
    source_way: int | None = None
    source_layer: int = 0
    on_tunnel_approach: bool = False
    stops: tuple[BoardingStop, ...] = ()
    end_ramp: PlatformEndRamp | None = None
    boarding_pads: tuple[BoardingPad, ...] = ()
    boarding_walks: tuple[shapely.LineString, ...] = ()
    walk_surfaces: tuple[WallGround, ...] = ()
    boarding_anchor: tuple[float, float] | None = None

    @property
    def retaining_edge(self):
        boundary = self.footprint.boundary
        return (
            boundary
            if self.open_boundary is None
            else boundary.difference(self.open_boundary)
        )

    @property
    def breaks(self):
        side = (shapely.get_coordinates(self.footprint) - self.origin) @ self.across
        centre = self.origin + self.stations[1:-1, None] * self.along
        ends = centre[:, None] + np.outer([side.min(), side.max()], self.across)
        edges = shapely.linestrings(ends)
        return (
            *edges,
            *(line for pad in self.boarding_pads for line in pad.breaks),
            *(
                boundary.intersection(self.footprint)
                for landing in self.landings
                if (fan := landing.fan) is not None
                for boundary in (
                    fan.folds,
                    fan.footprint.boundary,
                    fan.footprint.buffer(fan.shoulder).boundary,
                )
            ),
            *((self.end_ramp.crest,) if self.end_ramp else ()),
            *(
                shapely.LineString(landing.edge)
                .buffer(landing.run, quad_segs=2)
                .boundary.intersection(self.footprint)
                for landing in self.landings
            ),
        )

    def heights(self, ground):
        relative = ground[:, :2] - self.origin
        level = np.interp(
            relative @ self.along, self.stations, self.elevation
        ) + self.crossfall * (relative @ self.across)
        for landing in self.landings:
            # A seated landing uses the measured walk surfaces below.
            # A second radial blend would move the adjoining platform lip.
            if landing.seated:
                continue
            distance = shapely.distance(
                shapely.points(ground[:, :2]), shapely.LineString(landing.edge)
            )
            level += np.clip(1 - distance / landing.run, 0, 1) * (
                landing.elevation - level
            )
            if fan := landing.fan:
                distance = shapely.distance(
                    shapely.points(ground[:, :2]), fan.footprint
                )
                weight = np.clip(1 - distance / fan.shoulder, 0, 1)
                rise = fan.rise(ground[:, :2] - landing.edge.mean(axis=0))
                level += weight * (landing.elevation + rise - level)
        if ramp := self.end_ramp:
            distance = relative @ ramp.direction - ramp.toe
            low = np.interp(relative @ self.across, ramp.offsets, ramp.ground)
            high = np.interp(
                (ramp.toe + ramp.run) * (ramp.direction @ self.along),
                self.stations,
                self.elevation,
            ) + self.crossfall * (relative @ self.across)
            level = np.where(
                distance < ramp.run, low + (high - low) * distance / ramp.run, level
            )
        for pad in self.boarding_pads:
            pad.apply(ground[:, :2], level)
        for surface in self.walk_surfaces:
            revised = surface.heights(ground[:, :2])
            use = np.isfinite(revised)
            level[use] = revised[use]
        return level


def _axes(bed):
    return bed.running_axes or (shapely.LineString(bed.centreline),)


def ballast_partition(footprint, rims):
    """Node the bed against platform lips before the ground fills rounding gaps."""
    boundary = shapely.GeometryCollection([edge for edge, _ in rims])
    joined = shapely.snap(footprint, boundary, 2e-6)
    return joined if joined.is_valid else footprint


def platform_rims(platforms, railbeds):
    """Join each shared wall directly from the ballast to the platform lip."""
    if not platforms:
        return {}
    index = shapely.STRtree([bed.footprint for bed in railbeds])
    rims = {}
    for platform in platforms:
        for i in index.query(platform.footprint, "dwithin", 2e-6):
            bed = railbeds[i]
            rims.setdefault(id(bed), []).append(
                (platform.footprint.boundary, platform.heights)
            )
            rims.setdefault(id(platform), []).append(
                (bed.footprint.boundary, platform.heights)
            )
    return rims


def fit_boarding_stops(platforms, formations):
    """Use final landings and tracks after station access has been fitted."""
    if not platforms or not formations:
        return platforms
    index = shapely.STRtree([bed.footprint for bed in formations])
    result = []
    for platform in platforms:
        nearby = index.query(platform.footprint, "dwithin", BOARDING_EDGE_TOLERANCE_M)
        stops = tuple(
            stop
            for i in sorted(nearby)
            for axis in _axes(formations[i])
            if (stop := boarding_stop(platform, axis, formations[i].surface))
            is not None
        )
        result.append(replace(platform, stops=stops))
    return tuple(result)


def _boarding_samples(area, beds, edge_tolerance):
    half = BALLAST_WIDTH / 2
    reach = half + edge_tolerance
    near_platform = area.buffer(reach)
    for bed in beds:
        if not bed.footprint.dwithin(area, edge_tolerance):
            continue
        for axis in _axes(bed):
            for part in shapely.get_parts(axis.intersection(near_platform)):
                if (
                    part.geom_type != "LineString"
                    or part.length < MINIMUM_BOARDING_RUN_M
                ):
                    continue
                count = 1 + int(np.ceil(part.length / BOARDING_SAMPLE_M))
                stations = np.linspace(0, part.length, count)
                points = shapely.line_interpolate_point(part, stations)
                rail = shapely.get_coordinates(points)
                edge = shapely.get_coordinates(
                    shapely.get_point(shapely.shortest_line(points, area), -1)
                )
                difference = edge - rail
                gap = np.linalg.norm(difference, axis=1)
                tangent = np.gradient(rail, axis=0)
                skew = abs((difference * tangent).sum(axis=1))
                use = (gap >= half - 2e-6) & (gap <= reach)
                use &= skew <= 0.3 * gap * np.linalg.norm(tangent, axis=1)
                if (
                    np.count_nonzero(use) * np.diff(stations)[0]
                    < MINIMUM_BOARDING_RUN_M
                ):
                    continue
                head = bed.surface.partition_heights(rail[use]) + RAIL_TOP_ABOVE_BED
                if np.isfinite(head).all():
                    yield edge[use], head + BOARDING_HEIGHT_M


def _through_joints(tracks):
    """Only a unique continuation at each end can extend a short boarding front."""
    short = np.flatnonzero(shapely.length(tracks) < MINIMUM_BOARDING_RUN_M)
    if not len(short):
        return set()
    ends = np.column_stack(
        (shapely.get_point(tracks, 0), shapely.get_point(tracks, -1))
    )
    index = shapely.STRtree(ends.ravel())
    joints = set()
    for i in short:
        sides, hits = index.query(ends[i], "dwithin", RAIL_CONTACT_TOLERANCE_M)
        other = hits // 2 != i
        if np.array_equal(sides[other], [0, 1]) and len(set(hits[other] // 2)) == 2:
            joints.add(i)
    return joints


def seat_platform_fronts(platforms, tracks):
    joints = _through_joints(tracks)
    additions = []
    for area in platforms:
        reach = area.buffer(PLATFORM_REACH_M)
        for i, axis in enumerate(tracks):
            if not area.dwithin(axis, PLATFORM_REACH_M):
                continue
            for part in shapely.get_parts(axis.intersection(reach)):
                if (
                    part.geom_type != "LineString"
                    or part.length <= RAIL_CONTACT_TOLERANCE_M
                    or (part.length < MINIMUM_BOARDING_RUN_M and i not in joints)
                ):
                    continue
                count = 1 + int(np.ceil(part.length / BOARDING_SAMPLE_M))
                points = shapely.line_interpolate_point(
                    part, np.linspace(0, part.length, count)
                )
                rail = shapely.get_coordinates(points)
                front = shapely.get_coordinates(
                    shapely.get_point(shapely.shortest_line(points, area), -1)
                )
                delta = front - rail
                distance = np.linalg.norm(delta, axis=1)
                tangent = np.gradient(rail, axis=0)
                norm = np.linalg.norm(tangent, axis=1)
                lateral = tangent[:, ::-1] * [-1, 1]
                side = np.sign((delta * lateral).sum(axis=1))
                usable = (distance > BALLAST_WIDTH / 2) & (distance <= PLATFORM_REACH_M)
                usable &= abs((delta * tangent).sum(axis=1)) <= 0.3 * distance * norm
                links = np.flatnonzero(
                    usable[:-1] & usable[1:] & (side[:-1] == side[1:])
                )
                if not len(links):
                    continue
                # End samples can project past a platform corner. Square off the cap.
                repeated = np.linalg.norm(np.diff(front, axis=0), axis=1) < 1e-6
                caps = np.r_[False, repeated] | np.r_[repeated, False]
                caps &= norm > 0
                unit = tangent[caps] / norm[caps, None]
                rail[caps] += (delta[caps] * unit).sum(axis=1)[:, None] * unit
                delta = front - rail
                distance = np.linalg.norm(delta, axis=1)
                front += BOARDING_SEAT_OVERLAP_M * np.divide(
                    delta,
                    distance[:, None],
                    out=np.zeros_like(delta),
                    where=distance[:, None] > 0,
                )
                panels = shapely.polygons(
                    np.stack(
                        (rail[links], rail[links + 1], front[links + 1], front[links]),
                        axis=1,
                    )
                )
                additions.extend(shapely.make_valid(panels))
    return shapely.union_all([*platforms, *additions], grid_size=1e-6)


def _lower_platform_profile(stations, band, target):
    """Keep a usable lower frontage when the opposite rail climbs away."""
    cap = np.full(len(stations), np.inf)
    # Bound both ends of each span so interpolation cannot overshoot a rail target.
    np.minimum.at(cap, band, target)
    np.minimum.at(cap, band + 1, target)
    rise = MAXIMUM_RAIL_GRADE * stations
    forward = np.minimum.accumulate(cap - rise) + rise
    backward = np.minimum.accumulate((cap + rise)[::-1])[::-1] - rise
    sampled = np.isfinite(cap)
    level = np.minimum(forward, backward)
    return np.interp(stations, stations[sampled], level[sampled])


def _join_boarding_runs(stations, elevation, contact):
    """Bridge unsampled stretches at constant grade without moving any rail contact."""
    samples = np.sort(contact)
    gaps = np.flatnonzero(np.diff(samples) > PROFILE_SPACING_M)
    if not len(gaps):
        return stations, elevation
    left, right = samples[gaps], samples[gaps + 1]
    inside = np.searchsorted(left, stations) > np.searchsorted(
        right, stations, side="right"
    )
    knots = np.unique(np.r_[stations[~inside], left, right])
    return knots, np.interp(knots, stations, elevation)


def _fit_platform(area, targets, covered, formations):
    xy, target = map(np.concatenate, zip(*targets, strict=True))
    corners = shapely.get_coordinates(area.minimum_rotated_rectangle)
    edges = np.diff(corners, axis=0)
    length = np.linalg.norm(edges, axis=1)
    along = edges[length.argmax()] / length.max()
    across = along[::-1] * [-1, 1]
    origin = np.asarray(area.centroid.coords[0])
    boundary = shapely.get_coordinates(area) - origin
    span = boundary @ along
    count = 1 + int(np.ceil(np.ptp(span) / PROFILE_SPACING_M))
    stations = np.linspace(span.min(), span.max(), count)
    spacing = np.diff(stations)
    contact = (xy - origin) @ along
    band = np.clip(np.searchsorted(stations, contact) - 1, 0, count - 2)
    mix = np.clip((contact - stations[band]) / spacing[band], 0.0, 1.0)
    outside = ~shapely.dwithin(shapely.points(xy), covered, 2e-6)
    # Opposite approaches can have different grades. Fit the common deck
    # first, then accept only continuous boarding runs within tolerance.
    outside_limit = (
        MAXIMUM_BOARDING_ERROR_M
        if outside.all() and len(targets) == 1
        else MAXIMUM_OUTSIDE_EDGE_ERROR_M
    )
    # Split signed crossfall into two nonnegative slopes. Among equally
    # good rail fits prefer a level deck, even with disjoint boarding runs.
    lateral = (xy - origin) @ across
    columns = np.column_stack(
        (
            band,
            band + 1,
            np.full(len(xy), count),
            np.full(len(xy), count + 1),
            count + 2 + outside,
        )
    )
    weights = np.column_stack((1 - mix, mix, lateral, -lateral, -np.ones(len(xy))))
    rows = np.repeat(np.arange(len(xy)), 5)
    shape = (len(xy), count + 4)
    matrix = csr_matrix((weights.ravel(), (rows, columns.ravel())), shape=shape)
    weights[:, :4] *= -1
    opposite = csr_matrix((weights.ravel(), (rows, columns.ravel())), shape=shape)
    along_grade = diags((-1.0, 1.0), (0, 1), shape=(count - 1, count + 4))
    grade_limit = MAXIMUM_RAIL_GRADE * spacing
    crossfall = MAXIMUM_CROSSFALL if len(targets) > 1 else 0.0
    penalty = CONTACT_TOLERANCE_M / MAXIMUM_CROSSFALL
    fit = linprog(
        np.r_[np.zeros(count), penalty, penalty, 1.0, 1.0],
        A_ub=vstack((matrix, opposite, along_grade, -along_grade), format="csr"),
        b_ub=np.r_[target, -target, grade_limit, grade_limit],
        bounds=[(None, None)] * count
        + [
            (0, crossfall),
            (0, crossfall),
            (0, MAXIMUM_BOARDING_ERROR_M),
            (0, outside_limit),
        ],
        method="highs",
        options={"time_limit": 2.0},
    )

    def deck(elevation, crossfall):
        knots, levels = _join_boarding_runs(stations, elevation, contact)
        platform = SurfacePlatform(
            area, origin, along, across, knots, levels, crossfall
        )
        return replace(
            platform, boarding_edges=tuple(_boarding_edges(platform, targets))
        )

    if fit.success:
        shared = deck(fit.x[:count], float(fit.x[count] - fit.x[count + 1]))
        if (
            len(targets) == 1
            or not covered.is_empty
            or fit.x[-1] <= MAXIMUM_BOARDING_ERROR_M
            or fit_boarding_stops((shared,), formations)[0].stops
        ):
            return shared
    elif fit.status == 2 and covered.is_empty and len(targets) > 1:
        shared = None
    else:
        return None
    lower = deck(_lower_platform_profile(stations, band, target), 0.0)
    return lower if fit_boarding_stops((lower,), formations)[0].stops else shared


def _headroom(platform, halls):
    for hall in halls:
        roof = hall.footprint.intersection(platform.footprint)
        if roof.area <= 1e-6:
            continue
        vertices = np.vstack(
            (
                shapely.get_coordinates(roof),
                shapely.get_coordinates(shapely.intersection(platform.breaks, roof)),
            )
        )
        if hall.ceiling - np.max(platform.heights(vertices)) < LOWER_CLEARANCE["path"]:
            return False
    return True


def _rim_runs(ring, xy, goal):
    """Connect consecutive rail samples along one platform rim in either direction."""
    vertices = shapely.get_coordinates(ring)
    knots = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(vertices, axis=0), axis=1))]
    length = knots[-1]
    stations = shapely.line_locate_point(ring, shapely.points(xy))
    advance = np.diff(stations)
    advance -= length * np.rint(advance / length)
    # Include corners on either side of the arbitrary ring origin.
    knots = np.concatenate([knots[:-1] + shift for shift in (-length, 0, length)])
    start = stations[:-1]
    stop = start + advance
    low = np.searchsorted(knots, np.minimum(start, stop) + 1e-9)
    high = np.searchsorted(knots, np.maximum(start, stop) - 1e-9)
    run = [xy[0]]
    levels = [goal[0]]
    for i, step in enumerate(advance):
        if abs(step) > 1.5 * BOARDING_SAMPLE_M:
            if len(run) > 1:
                yield np.asarray(run), np.asarray(levels)
            run, levels = [], []
        elif high[i] > low[i]:
            corners = np.arange(low[i], high[i])
            if step < 0:
                corners = corners[::-1]
            fraction = (knots[corners] - start[i]) / step
            run.extend(vertices[corners % (len(vertices) - 1)])
            levels.extend(goal[i] + fraction * (goal[i + 1] - goal[i]))
        run.append(xy[i + 1])
        levels.append(goal[i + 1])
    if len(run) > 1:
        yield np.asarray(run), np.asarray(levels)


def _boarding_edges(platform, targets):
    rings = shapely.STRtree(shapely.get_rings(platform.footprint))
    for xy, goal in targets:
        owner = rings.nearest(shapely.points(xy))
        # Interpolate only between two accepted rail targets on the same rim.
        valid = np.abs(platform.heights(xy) - goal) <= MAXIMUM_BOARDING_ERROR_M + 1e-7
        gaps = (np.diff(owner) != 0) | ~valid[:-1] | ~valid[1:]
        for ids in np.split(np.arange(len(xy)), np.flatnonzero(gaps) + 1):
            if len(ids) < 2:
                continue
            ring = rings.geometries[owner[ids[0]]]
            for rim, levels in _rim_runs(ring, xy[ids], goal[ids]):
                valid = (
                    np.abs(platform.heights(rim) - levels)
                    <= MAXIMUM_BOARDING_ERROR_M + 1e-7
                )
                breaks = np.flatnonzero(~valid[:-1] | ~valid[1:]) + 1
                for section in np.split(rim, breaks):
                    if len(section) < 2:
                        continue
                    edge = shapely.LineString(section)
                    if edge.length >= MINIMUM_BOARDING_RUN_M:
                        yield edge


def plan_surface_platforms(
    mapped,
    halls,
    occupied,
    rail_formations,
    extent,
    *,
    edge_tolerance=BOARDING_EDGE_TOLERANCE_M,
    continuations=(),
):
    if mapped.is_empty or not rail_formations:
        return ()
    domain = shapely.union_all([hall.footprint for hall in halls])
    obstacles = shapely.union_all(
        [
            *occupied,
            *(bed.footprint for bed in rail_formations),
            *(
                track.buffer(BALLAST_WIDTH / 2, cap_style="flat")
                for track in continuations
            ),
        ],
        grid_size=1e-6,
    )
    axes = tuple(
        axis
        for bed in rail_formations
        for axis in _axes(bed)
        if mapped.dwithin(axis, PLATFORM_REACH_M)
    )
    axes += continuations
    outlines = tuple(polygons(mapped))
    sources = shapely.STRtree(outlines)
    seated = seat_platform_fronts(outlines, axes)
    available = polygonal_area(seated.intersection(extent)).difference(
        polygonal_area(obstacles), grid_size=1e-6
    )
    clearance = passenger_clearance(available, axes, step=BOARDING_SAMPLE_M)
    result = []
    open_boundary = extent.boundary.buffer(2e-6)
    for area in polygons(available.difference(clearance, grid_size=1e-6)):
        if not area.intersects(mapped):
            continue
        covered = domain.intersection(area)
        for candidate in (area, *polygons(covered)) if covered.area > 0 else (area,):
            if candidate.buffer(-0.5).is_empty:
                continue
            targets = tuple(
                _boarding_samples(candidate, rail_formations, edge_tolerance)
            )
            if not targets:
                continue
            platform = _fit_platform(candidate, targets, covered, rail_formations)
            if platform is None or not _headroom(platform, halls):
                continue
            if platform.boarding_edges:
                # The visible lip moves with the camera. Keep the centre of
                # the source island even when several islands share an OSM way.
                hits = sources.query(candidate, "intersects")
                if len(hits):
                    source = (
                        outlines[hits[0]]
                        if len(hits) == 1
                        else max(
                            (outlines[i] for i in hits),
                            key=lambda part: part.intersection(candidate).area,
                        )
                    )
                    platform = replace(
                        platform, boarding_anchor=source.boundary.centroid.coords[0]
                    )
                result.append(replace(platform, open_boundary=open_boundary))
                if candidate is area:
                    break
    return tuple(result)


def _platform_half_width(line, mapped, width):
    """Continue a surveyed island along its open centreline."""
    half = width / 2
    ends = shapely.points([line.coords[0], line.coords[-1]])
    if not shapely.dwithin(ends, mapped, half).any():
        return half
    overlap = max(
        shapely.get_parts(line.intersection(mapped)),
        key=lambda part: part.length,
        default=None,
    )
    if (
        overlap is None
        or overlap.length <= width
        or not shapely.dwithin(ends, overlap, half).any()
    ):
        return half
    count = 1 + int(np.ceil(overlap.length / width))
    sample = shapely.line_interpolate_point(
        overlap, np.linspace(0, overlap.length, count)
    )
    return max(half, float(np.median(shapely.distance(sample, mapped.boundary))))


def _platform_paths(transport, mapped, extent=None):
    for geometry, tags in transport:
        if (
            tags.get("subclass") != "platform"
            or tags.get("class") != "path"
            or tags.get("level")
            or tags.get("indoor")
            or tags.get("brunnel")
            or not geometry.geom_type.endswith("LineString")
            or (width := at_grade_width(tags)) is None
        ):
            continue
        for line in shapely.get_parts(geometry):
            if (
                line.is_ring
                or (extent is not None and not extent.intersects(line))
                or mapped.covers(line)
            ):
                continue
            half = _platform_half_width(line, mapped, width)
            yield line, line.buffer(half, cap_style="flat")


def _ground_tracks(transport):
    for geometry, tags in transport:
        if deck_rail_mode(tags) and not tags.get("brunnel") and not tags.get("layer"):
            yield from (
                line
                for line in shapely.get_parts(geometry)
                if line.geom_type == "LineString"
            )


def station_footprint(transport, mapped):
    """Group full platform sources before the local ground partition clips them."""
    paths = [area for _, area in _platform_paths(transport, mapped)]
    if not paths:
        return mapped
    tracks = shapely.STRtree(list(_ground_tracks(transport)))
    return shapely.union_all(
        [
            mapped,
            *(
                area
                for area in paths
                if len(tracks.query(area, "dwithin", PLATFORM_REACH_M))
            ),
        ]
    )


def _clipped_tracks(transport, rails, extent):
    """Recover one car length of clearance beyond a cropped station track."""
    crop = extent.buffer(-BALLAST_WIDTH / 2).boundary
    short = [
        axis
        for bed in rails
        for axis in _axes(bed)
        if axis.length < CAR_LENGTH_M and axis.dwithin(crop, RAIL_CONTACT_TOLERANCE_M)
    ]
    if not short:
        return
    lines = shapely.STRtree(
        [
            line
            for line in _ground_tracks(transport)
            if line.length >= CAR_LENGTH_M and line.crosses(extent)
        ]
    )
    for axis in short:
        for start, end in ((0, -1), (-1, 0)):
            tip = shapely.Point(axis.coords[end])
            if not tip.dwithin(crop, RAIL_CONTACT_TOLERANCE_M):
                continue
            origin = shapely.Point(axis.coords[start])
            for i in lines.query(tip, "dwithin", RAIL_CONTACT_TOLERANCE_M):
                line = lines.geometries[i]
                if not line.dwithin(origin, RAIL_CONTACT_TOLERANCE_M):
                    continue
                a, b = line.project(origin), line.project(tip)
                if abs(abs(b - a) - axis.length) > RAIL_CONTACT_TOLERANCE_M:
                    continue
                guide = substring(
                    line, a, np.clip(b + np.sign(b - a) * CAR_LENGTH_M, 0, line.length)
                )
                if guide.length >= CAR_LENGTH_M and guide.crosses(extent):
                    yield guide


def _continues_at_boundary(platform, crossing, continuations):
    if not continuations or not platform.footprint.dwithin(
        crossing, RAIL_CONTACT_TOLERANCE_M
    ):
        return False
    reach = BALLAST_WIDTH / 2 + BOARDING_EDGE_TOLERANCE_M
    return any(
        edge.dwithin(track, reach)
        for track in continuations
        for edge in platform.boarding_edges
    )


def _platform_walk_strips(line, width, islands, extent, stairs, excluded):
    """Recover a pinched walkway between two full-width runs on one platform."""
    if not line.is_simple or not line.intersects(extent):
        return
    for index in islands.query(line, "intersects"):
        island = islands.geometries[index]
        inner = island.buffer(-width / 2)
        runs = sorted(
            (
                line.project(shapely.Point(part.coords[0])),
                line.project(shapely.Point(part.coords[-1])),
            )
            for part in shapely.get_parts(line.intersection(inner))
            if part.length >= MINIMUM_BOARDING_RUN_M
        )
        for (_, start), (end, _) in pairwise(runs):
            axis = substring(line, start, end)
            if (
                not extent.intersects(axis)
                or axis.difference(island).length > MINIMUM_BOARDING_RUN_M
                or not island.buffer(width / 2).covers(axis)
            ):
                continue
            strip = route_area(axis, width)
            # Leave stair mouths open. Recover the lost width on the opposite
            # side only where a flight runs alongside the path.
            adjacent = stairs.geometries[stairs.query(strip, "intersects")]
            if len(adjacent):
                opening = shapely.union_all(adjacent)
                if axis.intersects(opening):
                    continue
                for side in (-width, width):
                    flank = axis.buffer(side, single_sided=True)
                    if flank.disjoint(opening):
                        strip = strip.union(flank.intersection(opening.buffer(width)))
                strip = strip.difference(opening)
            if (
                not strip.intersects(island.exterior)
                or len(islands.query(strip, "intersects")) != 1
            ):
                continue
            extra = strip.difference(island, grid_size=1e-6)
            if any(extra.intersects(ring) for ring in island.interiors) or any(
                area.intersects(extra) for area in excluded
            ):
                continue
            yield strip


def _platform_walk_outlines(transport, mapped, extent, excluded):
    """Seat longitudinal footways and isolated tips before fitting track clearances."""
    if mapped.is_empty:
        return mapped
    walks = [
        (line, tags)
        for geometry, tags in transport
        if tags.get("class") == "path" and tags.get("subclass") != "platform"
        for line in shapely.get_parts(geometry)
        if line.geom_type == "LineString" and not line.is_empty
    ]
    index = shapely.STRtree([line for line, _ in walks])
    islands = shapely.STRtree(list(polygons(mapped)))
    stairs = shapely.STRtree(
        [
            route_area(line, path_width(tags))
            for line, tags in walks
            if tags.get("subclass") == "steps"
        ]
    )
    strips = []
    for i, (line, tags) in enumerate(walks):
        if tags.get("subclass") != "footway" or line.length < MINIMUM_BOARDING_RUN_M:
            continue
        width = at_grade_width(tags)
        if (
            not width
            or width >= MINIMUM_BOARDING_RUN_M
            or tags.get("indoor")
            or line.is_closed
        ):
            continue
        if tags.get("access") not in NON_PUBLIC and tags.get("foot") not in NON_PUBLIC:
            strips.extend(
                _platform_walk_strips(line, width, islands, extent, stairs, excluded)
            )
        for start, stop in (
            (0, MINIMUM_BOARDING_RUN_M),
            (line.length, line.length - MINIMUM_BOARDING_RUN_M),
        ):
            tip = line.interpolate(start)
            if not extent.dwithin(tip, width) or mapped.covers(tip):
                continue
            nearby = islands.query(tip, "dwithin", width / 2)
            if len(nearby) != 1:
                continue
            island = islands.geometries[nearby[0]]
            strip = route_area(substring(line, start, stop), width)
            overhang = strip.difference(island, grid_size=1e-6)
            if (
                overhang.geom_type == "Polygon"
                and tip.buffer(width).covers(overhang)
                and island.exterior.intersects(strip)
                and len(islands.query(strip, "intersects")) == 1
                and not any(j != i for j in index.query(overhang, "dwithin", 1e-6))
                and not any(area.intersects(overhang) for area in excluded)
            ):
                strips.append(strip)
    return shapely.union_all([mapped, *strips], grid_size=1e-6) if strips else mapped


def fit_platform_layout(transport, mapped, halls, occupied, rails, extent, *, excluded):
    if not rails:
        return ()
    mapped = _platform_walk_outlines(transport, mapped, extent, excluded)
    paths = tuple(_platform_paths(transport, mapped, extent))
    if paths:
        # A centreline can continue a mapped platform beyond its surveyed end.
        outline = shapely.union_all(
            [mapped, *(area for _, area in paths)], grid_size=1e-6
        )
        blocked = shapely.union_all(excluded).difference(mapped, grid_size=1e-6)
        crossing = shapely.union_all(
            [
                line.intersection(extent.boundary)
                for line, _ in paths
                if line.length >= CAR_LENGTH_M and line.crosses(extent)
            ]
        )
        continuations = (
            ()
            if crossing.is_empty
            else tuple(_clipped_tracks(transport, rails, extent))
        )
        fitted = plan_surface_platforms(
            outline,
            halls,
            (*occupied, blocked),
            rails,
            extent,
            continuations=continuations,
        )
        resolved = [
            platform
            for platform in fit_boarding_stops(fitted, rails)
            if platform.stops
            or platform.footprint.relate_pattern(mapped, "2********")
            or _continues_at_boundary(platform, crossing, continuations)
        ]
    else:
        resolved = list(plan_surface_platforms(mapped, halls, occupied, rails, extent))
    elevated = shapely.STRtree(
        [
            axis
            for axis, tags in transport
            if deck_rail_mode(tags)
            and ((tags.get("layer") or 0) > 0 or tags.get("brunnel") == "bridge")
            and axis.geom_type.endswith("LineString")
        ]
    )
    reserved = [*occupied, *excluded, *(item.footprint for item in resolved)]
    candidates = sorted(
        (
            (tags["layer"], tags["id"], geometry)
            for geometry, tags in transport
            if tags.get("id")
            and tags.get("subclass") == "platform"
            and (tags.get("layer") or 0) > 0
            and not tags.get("brunnel")
            and not tags.get("level")
            and not tags.get("indoor")
        ),
        key=lambda row: (row[0], row[1], row[2].wkb),
    )
    for layer, way, geometry in candidates:
        for outline in platform_outlines(geometry):
            local = outline.intersection(extent)
            if local.is_empty:
                continue
            reach = local.buffer(BALLAST_WIDTH / 2 + BOARDING_EDGE_TOLERANCE_M)
            if len(elevated.query(reach, "intersects")):
                continue
            fitted = plan_surface_platforms(outline, halls, reserved, rails, extent)
            resolved.extend(
                replace(item, source_way=way, source_layer=layer) for item in fitted
            )
            reserved.extend(item.footprint for item in fitted)
    return tuple(resolved)


def station_walk_reservations(mapped, walks, tracks):
    if mapped.is_empty or not tracks:
        return mapped, walks
    # Rounded footway ends can extend beyond a mapped platform. Fit them
    # with its edge, leaving separate paths and crossings as reservations.
    half = BALLAST_WIDTH / 2
    reach = mapped.buffer(half)
    axes = shapely.STRtree(tracks)
    edges, paths = [], []
    for part in polygons(walks):
        if (
            axes.query(part, "dwithin", half).size
            and part.dwithin(mapped, 1e-6)
            and reach.covers(part)
            and not axes.query(part, "intersects").size
        ):
            edges.append(part)
        else:
            paths.append(part)
    if edges:
        mapped = shapely.union_all([mapped, *edges], grid_size=1e-6)
        walks = shapely.union_all(paths, grid_size=1e-6)
    return _fit_platform_edges(mapped, axes), walks


def _fit_platform_edges(mapped, index):
    half = BALLAST_WIDTH / 2
    result = []
    for platform in polygons(mapped):
        approaches = index.geometries[index.query(platform, "dwithin", half)]
        alongside = approaches[
            shapely.relate_pattern(approaches, platform, "F********")
        ]
        if not len(alongside):
            result.append(platform)
            continue
        railbeds = shapely.union_all(
            shapely.buffer(alongside, half, cap_style="square", join_style="mitre"),
            grid_size=1e-6,
        )
        revised = platform.difference(railbeds, grid_size=1e-6)
        core = revised.buffer(-0.5)
        result.append(
            revised
            if revised.geom_type == "Polygon"
            and not core.is_empty
            and shapely.get_num_geometries(core)
            <= shapely.get_num_geometries(platform.buffer(-0.5))
            else platform
        )
    return shapely.union_all(result, grid_size=1e-6)
