"""Fit a local walking landing and stitch its outer border to the ground."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import (
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

from .bridge_junctions import patch_mesh
from .grade_constraints import LANDING_CROSSFALL
from .heights import HeightBudget, fit_surface_heights
from .rail_parameters import BALLAST_WIDTH
from .road_bridge_terrain import BRIDGEHEAD_SOIL_GRADE, CONTACT_TOLERANCE_M
from .route_class import route_class
from .tram_routes import TRAM_BED_WIDTH_M

MAX_LOCAL_REACH_M = 5.0
RAIL_WIDTHS = {"rail": BALLAST_WIDTH, "transit": 2 * TRAM_BED_WIDTH_M}


@dataclass(frozen=True, slots=True)
class WalkLanding:
    footprint: shapely.Polygon
    mesh: Mesh
    walkway: shapely.Polygon


def _vehicle_overlap(area, routes):
    for axis, tags in routes:
        kind = route_class(tags)
        if kind == "path":
            continue
        width = RAIL_WIDTHS.get(kind) or at_grade_width(tags)
        if (
            width
            and axis.dwithin(area, width / 2)
            and route_area(axis, width).intersection(area).area > 1e-7
        ):
            return True
    return False


def fit_walk_landing(ground, axis, tie, grade, protected, buildings, routes):
    ends = shapely.get_coordinates(tie)
    width = tie.length
    if abs(np.diff(ground.height(ends))[0]) <= width * LANDING_CROSSFALL:
        return None
    center = ends.mean(axis=0)
    station = axis.project(shapely.Point(center))
    stop = min(axis.length, station + MAX_LOCAL_REACH_M)
    extension = substring(axis, station, stop)
    if extension.geom_type != "LineString" or extension.length < width:
        return None
    forward = np.asarray(extension.coords[-1]) - center
    reach = stop - station
    if abs(np.linalg.norm(forward) - reach) > 2e-6:
        return None
    frame = np.stack((forward / reach, (ends[1] - ends[0]) / width))
    if abs(frame[0] @ frame[1]) > 1e-6:
        return None

    def region(start, stop, half_width):
        local = [
            [start, -half_width],
            [stop, -half_width],
            [stop, half_width],
            [start, half_width],
        ]
        return shapely.Polygon(center + np.asarray(local) @ frame)

    shoulder = 1.12 * width
    area = region(-1.5 * width, reach + width, shoulder)
    if (
        not ground.extent.covers(area)
        or area.intersection(protected).area > 1e-7
        or any(area.intersection(volume.footprint).area > 1e-7 for volume in buildings)
        or _vehicle_overlap(area, routes)
    ):
        return None
    core = region(-width / 2, reach, width / 2)
    borders = ground.index.geometries[ground.index.query(area, "intersects")]
    segments = shapely.get_parts(shapely.intersection(shapely.boundary(borders), area))
    breaks = shapely.union_all(
        segments[shapely.get_type_id(segments) == shapely.GeometryType.LINESTRING]
    )
    transverse = shapely.LineString(center + np.outer([-shoulder, shoulder], frame[1]))
    raw = patch_mesh(
        area,
        ground.height,
        np.zeros(2),
        width / 3,
        breaks=(*shapely.get_parts(breaks), core.boundary, transverse, tie),
    )
    points = shapely.points(raw.vertices[:, :2])
    border = shapely.dwithin(points, area.boundary, CONTACT_TOLERANCE_M)
    join = shapely.dwithin(points, tie, CONTACT_TOLERANCE_M)
    if join.sum() < 2:
        return None
    z = raw.vertices[:, 2].copy()
    z[join] = ground.height(center[None])[0]
    fixed = np.flatnonzero(border | join)
    faces = shapely.polygons(raw.vertices[raw.triangles, :2])
    road = shapely.area(shapely.intersection(faces, core)) > 1e-8
    frames = np.broadcast_to(
        np.eye(2) / BRIDGEHEAD_SOIL_GRADE, (len(faces), 2, 2)
    ).copy()
    frames[road] = frame / np.array([grade, LANDING_CROSSFALL])[:, None]
    fit = fit_surface_heights(
        raw,
        frames,
        fixed=dict(zip(fixed, z[fixed], strict=True)),
        budget=HeightBudget(time_limit_s=3.5),
        area_weighted=True,
    ).mesh
    return WalkLanding(area, fit, core) if fit is not None else None


def ground_with_landing(ground, landing, footprint):
    points, faces = landing.mesh.vertices, landing.mesh.triangles
    panels = shapely.polygons(points[faces, :2])
    base = ground.index.geometries[ground.index.query(footprint, "intersects")]
    index = shapely.STRtree(np.r_[base, panels])
    heights = indexed_surface_elevations((points, faces))

    def height(xy):
        fitted = heights(xy)
        valid = np.isfinite(fitted)
        fitted[~valid] = ground.height(xy[~valid])
        return fitted

    return SimpleNamespace(height=height, index=index)
