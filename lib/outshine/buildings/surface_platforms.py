"""Fit station platform surfaces to the assembled rail formations."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linprog

from outshine.terrain.ground_surface import polygons
from outshine.transport.elevated_rail import BALLAST_WIDTH
from outshine.transport.rail_approaches import MAXIMUM_RAIL_GRADE
from outshine.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.transport.viaducts import LOWER_CLEARANCE

from .rail_station import BOARDING_EDGE_TOLERANCE_M, BOARDING_HEIGHT_M

PROFILE_SPACING_M = 5.0
BOARDING_SAMPLE_M = 0.5
MINIMUM_BOARDING_RUN_M = 4.0
MAXIMUM_CROSSFALL = 0.02
MAXIMUM_BOARDING_ERROR_M = 0.15


@dataclass(frozen=True, slots=True)
class SurfacePlatform:
    footprint: shapely.Polygon
    origin: np.ndarray
    along: np.ndarray
    across: np.ndarray
    stations: np.ndarray
    elevation: np.ndarray
    crossfall: float
    landing: tuple[np.ndarray, float, float] | None = None
    approach: shapely.LineString | None = None

    @property
    def retaining_edge(self):
        return self.footprint.boundary

    @property
    def breaks(self):
        side = (shapely.get_coordinates(self.footprint) - self.origin) @ self.across
        centre = self.origin + self.stations[1:-1, None] * self.along
        ends = centre[:, None] + np.outer([side.min(), side.max()], self.across)
        edges = shapely.linestrings(ends)
        if self.landing is None:
            return edges
        edge, _, run = self.landing
        blend = shapely.LineString(edge).buffer(run, quad_segs=2).boundary
        return (*edges, blend.intersection(self.footprint))

    def heights(self, ground):
        relative = ground[:, :2] - self.origin
        level = np.interp(
            relative @ self.along, self.stations, self.elevation
        ) + self.crossfall * (relative @ self.across)
        if self.landing is not None:
            edge, toe, run = self.landing
            distance = shapely.distance(
                shapely.points(ground[:, :2]), shapely.LineString(edge)
            )
            level += np.clip(1 - distance / run, 0, 1) * (toe - level)
        return level


def _boarding_samples(area, beds):
    half = BALLAST_WIDTH / 2
    reach = half + BOARDING_EDGE_TOLERANCE_M
    near_platform = area.buffer(reach)
    for bed in beds:
        if not bed.footprint.dwithin(area, BOARDING_EDGE_TOLERANCE_M):
            continue
        axes = bed.running_axes or (shapely.LineString(bed.centreline),)
        for axis in axes:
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


def _fit_platform(area, targets, ceiling):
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
    row = np.arange(len(contact))
    matrix = np.zeros((len(row), count + 2))
    matrix[row, band], matrix[row, band + 1] = 1 - mix, mix
    matrix[:, count] = (xy - origin) @ across
    opposite = -matrix
    matrix[:, -1] = opposite[:, -1] = -1
    along_grade = np.diff(np.eye(count + 2)[:count], axis=0)
    grade_limit = MAXIMUM_RAIL_GRADE * spacing
    crossfall = MAXIMUM_CROSSFALL if len(targets) > 1 else 0.0
    fit = linprog(
        np.r_[np.zeros(count + 1), 1.0],
        A_ub=np.vstack((matrix, opposite, along_grade, -along_grade)),
        b_ub=np.r_[target, -target, grade_limit, grade_limit],
        bounds=[(None, None)] * count
        + [(-crossfall, crossfall), (0, MAXIMUM_BOARDING_ERROR_M)],
        method="highs",
        options={"time_limit": 2.0},
    )
    if not fit.success:
        return None
    height = fit.x[:count]
    slope = float(fit.x[count])
    highest = height.max() + (slope * (boundary @ across)).max()
    if ceiling - highest < LOWER_CLEARANCE["path"]:
        return None
    return SurfacePlatform(area, origin, along, across, stations, height, slope)


def plan_surface_platforms(mapped, halls, occupied, rail_formations):
    if mapped.is_empty or not halls or not rail_formations:
        return ()
    domain = shapely.union_all([hall.footprint for hall in halls])
    obstacles = shapely.union_all(
        [*occupied, *(bed.footprint for bed in rail_formations)], grid_size=1e-6
    )
    result = []
    for area in polygons(
        mapped.intersection(domain).difference(obstacles, grid_size=1e-6)
    ):
        if area.buffer(-0.5).is_empty:
            continue
        targets = tuple(_boarding_samples(area, rail_formations))
        if not targets:
            continue
        ceiling = min(hall.ceiling for hall in halls if hall.footprint.intersects(area))
        platform = _fit_platform(area, targets, ceiling)
        if platform is not None:
            result.append(platform)
    return tuple(result)
