"""Seat a fitted pavement on a grade-limited cut or fill."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import HeightBudget, fit_surface_heights

DEFAULT_BUDGET = HeightBudget()


def _edge_breaks(mesh, seam, area):
    edges = shapely.boundary(shapely.polygons(mesh.vertices[mesh.triangles, :2]))
    touches = shapely.intersects(edges, seam)
    edges = edges[touches]
    crossings = shapely.get_coordinates(shapely.intersection(edges, seam))
    guides = shapely.get_parts(shapely.intersection(edges, area))
    return crossings, guides[
        shapely.get_type_id(guides) == shapely.GeometryType.LINESTRING
    ]


def _contacts(sampler, fitted, seam, knots, points):
    nearby = shapely.dwithin(shapely.points(points), seam, CONTACT_TOLERANCE_M)
    xy = np.vstack((knots, points[nearby]))
    before, after = sampler.partition_heights(xy), fitted.partition_heights(xy)
    return np.isfinite([before, after]).all() and (
        abs(before - after).max(initial=0) <= CONTACT_TOLERANCE_M
    )


def fit_pavement_earthworks(
    pavement,
    ground,
    work_area,
    *,
    maximum_grade,
    spacing_m=1.25,
    budget=DEFAULT_BUDGET,
):
    """Fit a shoulder in a caller-owned dry ground area around the pavement."""
    if (
        not np.isfinite([maximum_grade, spacing_m]).all()
        or min(maximum_grade, spacing_m) <= 0
    ):
        raise ValueError("positive finite earthwork grade and spacing required")
    if not len(ground.triangles) or not len(pavement.mesh.triangles):
        return None
    if len(ground.triangles) + len(pavement.mesh.triangles) > budget.max_faces:
        return None
    paved_area = shapely.set_precision(pavement.footprint, 1e-6)
    area = work_area.difference(paved_area, grid_size=1e-6)
    pieces = shapely.get_parts(area)
    touched = (
        shapely.length(
            shapely.intersection(shapely.boundary(pieces), paved_area.boundary)
        )
        > CONTACT_TOLERANCE_M
    )
    if not touched.any():
        return None
    area = shapely.union_all(pieces[touched])
    sizes = np.ptp(np.asarray(area.bounds).reshape(2, 2), axis=0)
    if 2 * np.prod(np.ceil(sizes / spacing_m) + 2) > budget.max_faces:
        return None
    roadway = area.boundary.intersection(paved_area.boundary)
    outside = area.boundary.difference(roadway)

    ground_sampler = SurfaceSampler(ground, xy_tolerance_m=CONTACT_TOLERANCE_M)
    paved_sampler = SurfaceSampler(pavement.mesh, xy_tolerance_m=CONTACT_TOLERANCE_M)
    road_knots, road_breaks = _edge_breaks(pavement.mesh, roadway, area)
    road_xy = pavement.mesh.vertices[:, :2]
    on_seam = shapely.dwithin(shapely.points(road_xy), roadway, CONTACT_TOLERANCE_M)
    road_knots = np.vstack((road_knots, road_xy[on_seam]))
    ground_knots, ground_breaks = _edge_breaks(ground, outside, area)
    mesh = patch_mesh(
        area,
        lambda xy: np.zeros(len(xy)),
        np.asarray(area.centroid.coords[0]),
        spacing_m,
        breaks=(*road_breaks, *ground_breaks),
    )
    if (
        not len(mesh.triangles)
        or len(mesh.triangles) > budget.max_faces
        or len(mesh.vertices) > budget.max_vertices
    ):
        return None
    xy = mesh.vertices[:, :2]
    panels = shapely.polygons(xy[mesh.triangles])
    if not shapely.coverage_is_valid(panels):
        return None
    footprint = shapely.coverage_union_all(panels)
    if footprint.symmetric_difference(area).area > area.length * CONTACT_TOLERANCE_M:
        return None

    points = shapely.points(xy)
    road = shapely.dwithin(points, roadway, CONTACT_TOLERANCE_M)
    exterior = shapely.dwithin(points, outside, CONTACT_TOLERANCE_M)
    if not road.any():
        return None
    prior = ground_sampler.partition_heights(xy)
    if not np.isfinite(prior).all():
        return None
    heights = prior.copy()
    heights[road] = paved_sampler.partition_heights(xy[road])
    corners = road & exterior
    if (
        not np.isfinite(heights).all()
        or abs(heights[corners] - prior[corners]).max(initial=0) > CONTACT_TOLERANCE_M
    ):
        return None
    pins = np.flatnonzero(road | exterior)
    mesh = Mesh(np.c_[xy, prior], mesh.triangles)
    result = fit_surface_heights(
        mesh,
        np.broadcast_to(np.eye(2) / maximum_grade, (len(mesh.triangles), 2, 2)),
        fixed=dict(zip(pins, heights[pins], strict=True)),
        area_weighted=True,
        bend_length_m=2 * spacing_m,
        budget=budget,
    ).mesh
    if result is None:
        return None
    fitted = SurfaceSampler(result, xy_tolerance_m=CONTACT_TOLERANCE_M)
    points = shapely.get_coordinates(footprint.boundary)
    if not (
        _contacts(paved_sampler, fitted, roadway, road_knots, points)
        and _contacts(ground_sampler, fitted, outside, ground_knots, points)
    ):
        return None
    return BridgeJunction(footprint, result)
