"""Join a bridge landing to terrain over a verified at-grade footprint."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .bridge_junctions import patch_mesh
from .heights import HeightBudget, fit_surface_heights
from .passage_pavement import MAXIMUM_GRADE

SEAT_BUDGET = HeightBudget(time_limit_s=2.0)


@dataclass(frozen=True, slots=True)
class BridgeSeat:
    footprint: shapely.Geometry
    work_area: shapely.Geometry
    terrain: Mesh


def seat_ground_mesh(vertices, faces, area):
    xy = vertices[faces, :2]
    lo, hi = np.asarray(area.bounds).reshape(2, 2)
    near = (xy.max(axis=1) >= lo).all(axis=1) & (xy.min(axis=1) <= hi).all(axis=1)
    used, indices = np.unique(faces[near], return_inverse=True)
    return Mesh(vertices[used], indices.reshape(-1, 3))


def _mesh_breaks(mesh, area, contact):
    panels = shapely.polygons(mesh.vertices[mesh.triangles, :2])
    touched = shapely.intersects(panels, contact)
    edges = shapely.get_parts(
        shapely.intersection(shapely.boundary(panels[touched]), area)
    )
    return edges[shapely.get_type_id(edges) == shapely.GeometryType.LINESTRING]


def _seat_matches(surface, other, region):
    xy, first, second = surface_overlay(surface, other, region)
    if not len(xy):
        return False
    delta = face_height(surface, first, xy) - face_height(other, second, xy)
    return abs(delta).max() <= CONTACT_TOLERANCE_M


def seat_joins_ground(seat, ground):
    edge = seat.work_area.boundary
    knots = shapely.get_coordinates(
        shapely.intersection(_mesh_breaks(ground, seat.work_area, edge), edge)
    )
    points = seat.terrain.vertices[:, :2]
    rim = shapely.dwithin(shapely.points(points), edge, CONTACT_TOLERANCE_M)
    xy = np.vstack((shapely.get_coordinates(edge), knots, points[rim]))
    before, after = (
        SurfaceSampler(mesh, xy_tolerance_m=CONTACT_TOLERANCE_M).partition_heights(xy)
        for mesh in (ground, seat.terrain)
    )
    return np.isfinite([before, after]).all() and (
        abs(before - after).max(initial=0) <= CONTACT_TOLERANCE_M
    )


def _patch_covers(surface, area):
    panels = shapely.polygons(surface.vertices[surface.triangles, :2])
    if not shapely.coverage_is_valid(panels):
        return False
    covered = shapely.coverage_union_all(panels)
    return covered.symmetric_difference(area).area <= area.length * CONTACT_TOLERANCE_M


def fit_bridge_seat(pavement, ground, seat, work_area, *, spacing_m=1.25):
    """Fit the ground to a carried pavement and keep the outside terrain fixed."""
    if not np.isfinite(spacing_m) or spacing_m <= 0:
        raise ValueError("positive finite seat mesh spacing required")
    seat = polygonal_area(shapely.set_precision(seat, 1e-6))
    area = shapely.set_precision(work_area, 1e-6)
    if seat.is_empty or not area.contains_properly(seat):
        return None
    pavement = seat_ground_mesh(pavement.vertices, pavement.triangles, seat)
    extents = np.ptp(np.asarray(area.bounds).reshape(2, 2), axis=0)
    if (
        len(ground.triangles) + len(pavement.triangles) > SEAT_BUDGET.max_faces
        or 2 * np.prod(np.ceil(extents / spacing_m) + 2) > SEAT_BUDGET.max_faces
    ):
        return None
    for mesh, footprint in ((pavement, seat), (ground, area)):
        panels = shapely.polygons(mesh.vertices[mesh.triangles, :2])
        nearby = shapely.intersects(panels, footprint)
        if footprint.difference(shapely.union_all(panels[nearby])).area > (
            footprint.length * CONTACT_TOLERANCE_M
        ):
            return None
    native = SurfaceSampler(ground, xy_tolerance_m=CONTACT_TOLERANCE_M)
    deck = SurfaceSampler(pavement, xy_tolerance_m=CONTACT_TOLERANCE_M)
    breaks = (
        seat.boundary,
        *_mesh_breaks(pavement, seat, seat),
        *_mesh_breaks(ground, area, area.boundary),
    )
    try:
        mesh = patch_mesh(
            area,
            native.partition_heights,
            np.asarray(area.centroid.coords[0]),
            spacing_m,
            breaks=breaks,
        )
    except ValueError:
        return None
    if not len(mesh.triangles) or not _patch_covers(mesh, area):
        return None
    xy = mesh.vertices[:, :2]
    points = shapely.points(xy)
    contact = shapely.dwithin(points, seat, CONTACT_TOLERANCE_M)
    limits = shapely.dwithin(points, area.boundary, CONTACT_TOLERANCE_M)
    if not contact.any() or not limits.any() or np.any(contact & limits):
        return None
    fixed = dict(zip(np.flatnonzero(limits), mesh.vertices[limits, 2], strict=True))
    heights = deck.partition_heights(xy[contact])
    if not np.isfinite(heights).all():
        return None
    fixed.update(zip(np.flatnonzero(contact), heights, strict=True))
    frames = np.broadcast_to(np.eye(2) / MAXIMUM_GRADE, (len(mesh.triangles), 2, 2))
    result = fit_surface_heights(
        mesh,
        frames,
        fixed=fixed,
        area_weighted=True,
        bend_length_m=2 * spacing_m,
        budget=SEAT_BUDGET,
    ).mesh
    if result is None or not _seat_matches(result, pavement, seat):
        return None
    fitted = BridgeSeat(seat, area, result)
    return fitted if seat_joins_ground(fitted, ground) else None


def bridge_seats_at_anchors(top, approach, anchors, ground, faces, walkways, protected):
    """Fit a seat where a mapped footway crosses a planned ground approach."""
    seats = []
    for anchor in anchors:
        width = anchor.length
        if width <= CONTACT_TOLERANCE_M:
            continue
        area = polygonal_area(approach.intersection(anchor.buffer(width)))
        if area.is_empty or not len(walkways.query(area, "intersects")):
            continue
        work = area.buffer(width / 4, quad_segs=2)
        if work.intersection(protected).area > 0 or any(
            work.intersection(seat.work_area).area > 0 for seat in seats
        ):
            continue
        native = seat_ground_mesh(ground, faces, work)
        fitted = fit_bridge_seat(top, native, area, work)
        if fitted is not None:
            seats.append(fitted)
    return tuple(seats)
