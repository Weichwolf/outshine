"""Estimate longitudinal river stages where a flat polygon would flood a bridge."""

from dataclasses import replace

import numpy as np
import shapely
from scipy.optimize import isotonic_regression

from .connected_water import open_axes
from .river_control import RiverProfile

WATER_MESH_SPACING_M = 24.0


def fit_river_crossings(source, bodies, waterways, height):
    if height is None or not hasattr(source, "metres"):
        return bodies
    bridges = [
        g
        for name, g, tags in getattr(source, "features", ())
        if name == "transportation"
        and tags.get("brunnel") == "bridge"
        and g.geom_type == "LineString"
    ]
    if not bridges:
        return bodies
    index = open_axes([(g, t) for g, t in waterways if t.get("class") == "river"])
    axes = index.geometries
    routes = shapely.STRtree(bridges)
    result = list(bodies)
    for i, body in enumerate(bodies):
        if (
            body.water_class != "river"
            or body.control
            or body.profile
            or body.intermittent
        ):
            continue
        footprint = body.footprint
        spans = routes.geometries[routes.query(footprint, "crosses")]
        if not len(spans):
            continue
        wet_spans = shapely.intersection(spans, footprint)
        reaches = [
            axes[j]
            for j in index.query(footprint, "intersects")
            if shapely.crosses(wet_spans, axes[j]).any()
        ]
        if len(reaches) != 1:
            continue
        axis = reaches[0]
        stations = np.linspace(
            0, axis.length, int(np.ceil(axis.length / WATER_MESH_SPACING_M)) + 1
        )
        points = shapely.line_interpolate_point(axis, stations)
        inside = shapely.covers(footprint, points)
        stations = stations[inside]
        if len(stations) < 2:
            continue
        z = np.asarray(height(shapely.get_coordinates(points[inside])))
        if not np.isfinite(z).all():
            continue
        stage = isotonic_regression(z, increasing=False).x
        if stage[0] <= stage[-1]:
            continue
        profile = RiverProfile(
            np.array([source.lon, source.lat]),
            np.asarray(source.metres),
            axis,
            stations,
            stage - body.level,
        )
        result[i] = replace(body, profile=profile)
    return result
