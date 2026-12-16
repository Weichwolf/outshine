"""Reconstruct beds within the support of depth observations."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from scipy.spatial import Delaunay, QhullError

from outshine.geometry.geodesy import local_geography, local_metric
from outshine.water.geodetic import local_points
from outshine.water.shore_grade import smoothstep

SHORE_FADE_M = 4.0


def _wet_soundings(source, footprint, record, minimum):
    samples = np.asarray(record["soundings"], dtype=float)
    if (
        samples.ndim != 2
        or samples.shape[1] != 3
        or len(samples) < minimum
        or not np.isfinite(samples).all()
        or np.any(np.abs(samples[:, :2]) > [180, 90])
        or np.any(samples[:, 2] < 0)
        or len(np.unique(samples[:, :2], axis=0)) != len(samples)
    ):
        raise ValueError("finite, distinct longitude, latitude and depth soundings required")
    xy = local_metric(samples[:, 0], samples[:, 1], (source.lon, source.lat), source.metres)
    wet = shapely.intersects_xy(footprint, *xy.T)
    return xy[wet], samples[wet, 2]


def _depth_above_bed(source, body, xy, elevation):
    anchor = np.array([source.lon, source.lat])
    lonlat = local_geography(xy, anchor, source.metres)
    bottom = local_points(anchor, lonlat, elevation)[:, 2] - source.datum
    return np.maximum(body.heights(source, xy) - bottom, 0)


@dataclass(frozen=True, eq=False)
class BedSoundings:
    triangulation: Delaunay
    chart_depths_m: np.ndarray
    support: shapely.Geometry
    mean_sea_above_chart_datum_m: float
    edge_fade_m: float
    join_to_shore: bool = False

    @classmethod
    def fit(cls, source, footprint, record):
        xy, depths = _wet_soundings(source, footprint, record, minimum=3)
        datum = float(record["mean_sea_above_chart_datum_m"])
        fade = float(record["edge_fade_m"])
        maximum_edge = float(record["max_triangle_edge_m"])
        if (
            not np.isfinite([datum, fade, maximum_edge]).all()
            or datum < 0 or min(fade, maximum_edge) <= 0
        ):
            raise ValueError("invalid chart datum or sounding support")
        if len(xy) < 3:
            return None
        try:
            triangulation = Delaunay(xy)
        except QhullError:
            return None
        vertices = triangulation.points[triangulation.simplices]
        edges = np.linalg.norm(vertices - np.roll(vertices, 1, axis=1), axis=2)
        triangles = shapely.polygons(vertices[edges.max(axis=1) <= maximum_edge])
        support = shapely.union_all(triangles[shapely.covered_by(triangles, footprint)])
        if support.is_empty:
            return None
        return cls(
            triangulation, depths, support, datum, fade,
            record.get("join_to_shore", False),
        )

    def chart_depth(self, xy):
        index = self.triangulation.find_simplex(xy, tol=1e-8)
        if np.any(index < 0):
            raise ValueError("chart depth requires a point on the sounding triangulation")
        transform = self.triangulation.transform[index]
        barycentric = np.einsum("nij,nj->ni", transform[:, :2], xy - transform[:, 2])
        weights = np.c_[barycentric, 1 - barycentric.sum(axis=1)]
        depths = self.chart_depths_m[self.triangulation.simplices[index]]
        return np.sum(weights * depths, axis=1)

    def depth(self, source, body, xy, shore_distance, inferred):
        left, bottom, right, top = self.support.bounds
        lower = np.array([left, bottom]) - self.edge_fade_m
        upper = np.array([right, top]) + self.edge_fade_m
        rows = np.flatnonzero(
            (shore_distance > 0) & ((lower <= xy) & (xy <= upper)).all(axis=1)
        )
        points = shapely.points(xy[rows])
        edge = shapely.distance(points, self.support)
        close = edge < self.edge_fade_m
        if not close.any():
            return inferred
        rows, points, edge = rows[close], points[close], edge[close]
        sampled = xy[rows].copy()
        outside = edge > 0
        connected = np.ones(len(rows), dtype=bool)
        if outside.any():
            nearest = shapely.shortest_line(self.support, points[outside])
            sampled[outside] = shapely.get_coordinates(shapely.get_point(nearest, 0))
            connected[outside] = shapely.covered_by(nearest, body.footprint)
        # The chart zero lies below the model's nominal mean sea level.
        height = -(self.chart_depth(sampled) + self.mean_sea_above_chart_datum_m)
        measured = _depth_above_bed(source, body, xy[rows], height)
        if self.join_to_shore:
            # Continue a sampled shoreface toward the fitted zero-depth contact.
            # Fade by the residual distance after accounting for shoreward displacement.
            reach_weight = smoothstep(np.clip(2 * (1 - edge / self.edge_fade_m), 0, 1))
            query_to_shore = shore_distance[rows[outside]]
            support_to_shore = shapely.distance(
                shapely.points(sampled[outside]), body.footprint.boundary,
            )
            span = np.maximum(support_to_shore, query_to_shore)
            measured[outside] *= query_to_shore / span
            edge[outside] = np.maximum(edge[outside] - (span - query_to_shore), 0)
        else:
            reach_weight = smoothstep(np.clip(shore_distance[rows] / SHORE_FADE_M, 0, 1))
        weight = smoothstep(1 - edge / self.edge_fade_m) * connected * reach_weight
        result = inferred.copy()
        result[rows] += (measured - result[rows]) * weight
        return result


@dataclass(frozen=True, eq=False)
class PointBedSoundings:
    xy: np.ndarray
    depth_m: np.ndarray
    support: shapely.Geometry
    reference_water_level_m: float
    edge_fade_m: float

    @classmethod
    def fit(cls, source, footprint, record):
        xy, depths = _wet_soundings(source, footprint, record, minimum=1)
        stage = float(record["reference_water_level_m"])
        reach = float(record["point_support_m"])
        if not np.isfinite([stage, reach]).all() or reach <= 0:
            raise ValueError("point soundings require a finite reference stage and positive support")
        interior = shapely.contains_xy(footprint, *xy.T)
        xy, depths = xy[interior], depths[interior]
        if not len(xy):
            return None
        return cls(xy, depths, shapely.MultiPoint(xy), stage, reach)

    def depth(self, source, body, xy, shore_distance, inferred):
        total = np.zeros(len(xy))
        accumulated = np.zeros(len(xy))
        uncovered = np.ones(len(xy))
        reach = self.edge_fade_m
        boundary = body.footprint.boundary
        for station, depth in zip(self.xy, self.depth_m, strict=True):
            distance2 = np.sum((xy - station)**2, axis=1)
            rows = np.flatnonzero((distance2 < reach**2) & (shore_distance > 0))
            origins = np.broadcast_to(station, (len(rows), 2))
            segments = shapely.linestrings(np.stack((origins, xy[rows]), axis=1))
            # Fade near intervening banks and stop at any land crossing.
            clearance = shapely.distance(segments, boundary)
            shore_fade = min(SHORE_FADE_M, boundary.distance(shapely.Point(station)))
            shore_weight = smoothstep(np.clip(clearance / shore_fade, 0, 1))
            distance = np.sqrt(distance2[rows])
            influence = 1 - smoothstep(np.clip((distance / reach - 0.25) / 0.75, 0, 1))
            influence *= shore_weight
            weight = influence / np.maximum(distance2[rows], 1e-12)
            total[rows] += weight
            accumulated[rows] += weight * depth
            uncovered[rows] *= 1 - influence
        rows = np.flatnonzero(total > 0)
        if not len(rows):
            return inferred
        elevation = self.reference_water_level_m - accumulated[rows] / total[rows]
        measured = _depth_above_bed(source, body, xy[rows], elevation)
        result = inferred.copy()
        result[rows] += (measured - result[rows]) * (1 - uncovered[rows])
        return result


def with_bed_soundings(source, bodies, records):
    if not records:
        return bodies
    by_body = {(record["water_class"], record["source_id"]): record for record in records}
    if len(by_body) != len(records):
        raise ValueError("one bed sounding survey per source water body required")
    result = []
    for body in bodies:
        record = by_body.get((body.water_class, body.source_id))
        if record is not None:
            method = PointBedSoundings if "point_support_m" in record else BedSoundings
            survey = method.fit(source, body.footprint, record)
            if survey is not None:
                body = replace(body, bed_soundings=survey)
        result.append(body)
    return tuple(result)
