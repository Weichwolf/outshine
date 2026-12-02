"""Reconstruct a surveyed coastal bed within the support of chart soundings."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from scipy.spatial import Delaunay, QhullError

from outshine.water.geodetic import local_points
from outshine.water.shore_grade import smoothstep

SHORE_FADE_M = 4.0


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
        samples = np.asarray(record["soundings"], dtype=float)
        datum = float(record["mean_sea_above_chart_datum_m"])
        fade = float(record["edge_fade_m"])
        maximum_edge = float(record["max_triangle_edge_m"])
        if (
            samples.ndim != 2
            or samples.shape[1] != 3
            or len(samples) < 3
            or not np.isfinite(samples).all()
            or np.any(np.abs(samples[:, :2]) > [180, 90])
            or np.any(samples[:, 2] < 0)
            or len(np.unique(samples[:, :2], axis=0)) != len(samples)
            or not np.isfinite([datum, fade, maximum_edge]).all()
            or datum < 0
            or min(fade, maximum_edge) <= 0
        ):
            raise ValueError("finite, distinct longitude, latitude and chart depth soundings required")
        xy = (samples[:, :2] - [source.lon, source.lat]) * source.metres
        wet = shapely.intersects_xy(footprint, *xy.T)
        if np.count_nonzero(wet) < 3:
            return None
        try:
            triangulation = Delaunay(xy[wet])
        except QhullError:
            return None
        vertices = triangulation.points[triangulation.simplices]
        edges = np.linalg.norm(vertices - np.roll(vertices, 1, axis=1), axis=2)
        triangles = shapely.polygons(vertices[edges.max(axis=1) <= maximum_edge])
        support = shapely.union_all(triangles[shapely.covered_by(triangles, footprint)])
        if support.is_empty:
            return None
        return cls(
            triangulation, samples[wet, 2], support, datum, fade,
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
        anchor = np.array([source.lon, source.lat])
        lonlat = xy[rows] / source.metres + anchor
        bottom = local_points(anchor, lonlat, height)[:, 2] - source.datum
        measured = np.maximum(body.heights(source, xy[rows]) - bottom, 0)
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
            survey = BedSoundings.fit(source, body.footprint, record)
            if survey is not None:
                body = replace(body, bed_soundings=survey)
        result.append(body)
    return tuple(result)
