from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap, index_triangles
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .road_bridge_piers import (
    RoadBridgePier,
    draw_road_bridge_piers,
    fit_road_bridge_pier,
)
from .supports import SupportVolume, SupportVolumeBuilder
from .surface import close_surface


@dataclass(frozen=True, slots=True)
class RoadBridgeBent:
    columns: tuple[RoadBridgePier, RoadBridgePier]
    footprint: shapely.Polygon
    crosshead: Mesh
    bearing_area: shapely.Polygon
    bearing: SupportVolume


def _plane(shape, height):
    buffer = MeshBuffers()
    add_polygon_cap(buffer, "cap", shape, lambda _: height)
    vertices, faces = map(np.asarray, buffer["cap"])
    return Mesh(*index_triangles(vertices, faces))


def _clears_lower_surfaces(underside, shape, clearances):
    for lower, domain, required in clearances:
        overlap = shape.intersection(domain)
        if overlap.area <= CONTACT_TOLERANCE_M**2:
            continue
        xy, a, b = surface_overlay(underside, lower, overlap, boundary=True)
        if not len(xy) or np.any(
            face_height(underside, a, xy) - face_height(lower, b, xy)
            < required - CONTACT_TOLERANCE_M
        ):
            return False
    return True


def fit_road_bridge_bent(
    ground,
    deck_soffit,
    seat,
    column_centres,
    *,
    pier_radius_m,
    bearing_radius_m,
    beam_depth_m,
    bearing_depth_m,
    footing_depth_m,
    minimum_exposed_m,
    maximum_span_m,
    reserved,
    blocked,
    clearances,
):
    dimensions = (
        pier_radius_m,
        bearing_radius_m,
        beam_depth_m,
        bearing_depth_m,
        footing_depth_m,
        minimum_exposed_m,
        maximum_span_m,
    )
    if (
        not np.isfinite(dimensions).all()
        or min(dimensions) <= 0
        or bearing_depth_m <= CONTACT_TOLERANCE_M
    ):
        raise ValueError("positive finite bridge bent dimensions required")
    centres = np.asarray(column_centres, dtype=float)
    point = shapely.Point(seat)
    if centres.shape != (2, 2) or not np.isfinite(centres).all():
        raise ValueError("two finite XY column centres required")
    axis = shapely.LineString(centres)
    if (
        not 2 * pier_radius_m < axis.length <= maximum_span_m
        or axis.distance(point) > CONTACT_TOLERANCE_M
    ):
        return None
    feet = shapely.buffer(shapely.points(centres), pier_radius_m, quad_segs=3)
    cap = axis.buffer(pier_radius_m, cap_style="square")
    bearing_area = point.buffer(bearing_radius_m, quad_segs=3)
    if (
        shapely.intersects(reserved, feet).any()
        or cap.intersects(blocked)
        or not cap.covers(bearing_area)
    ):
        return None

    plane = _plane(cap, 0)
    xy, _, faces = surface_overlay(plane, deck_soffit, cap)
    if not len(xy):
        return None
    cap_height = float(face_height(deck_soffit, faces, xy).min()) - bearing_depth_m
    top = Mesh(plane.vertices + [0, 0, cap_height], plane.triangles)
    bottom = Mesh(top.vertices - [0, 0, beam_depth_m], top.triangles)
    if not _clears_lower_surfaces(bottom, cap, clearances):
        return None
    bearing, _ = SupportVolumeBuilder(top, deck_soffit).build(
        bearing_area, minimum_height_m=bearing_depth_m - CONTACT_TOLERANCE_M
    )
    if bearing is None:
        return None
    builder = SupportVolumeBuilder(ground, bottom)
    columns = tuple(
        fit_road_bridge_pier(builder, foot, footing_depth_m, minimum_exposed_m)
        for foot in feet
    )
    if None in columns:
        return None
    return RoadBridgeBent(
        columns, cap, close_surface(top, beam_depth_m), bearing_area, bearing
    )


def draw_road_bridge_bents(meshes, bents):
    for bent in bents:
        for part in bent.crosshead, bent.bearing.body:
            meshes.add("bridge deck", part.vertices, part.triangles)
        draw_road_bridge_piers(meshes, bent.columns)
