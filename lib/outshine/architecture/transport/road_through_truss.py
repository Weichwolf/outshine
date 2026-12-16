"""Fit above-deck steel spans between existing road bearings."""

from dataclasses import dataclass
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.affinity import affine_transform
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import indexed_surface_elevations

from .bridge_truss import draw_through_truss
from .deck_clearance import SLAB_DEPTH
from .road_bridge_bents import _clears_lower_surfaces
from .viaducts import DEFAULT_ROAD_CLEARANCE_M


@dataclass(frozen=True, slots=True)
class RoadThroughTruss:
    mesh: Mesh
    footprint: shapely.Geometry
    bearings: tuple[shapely.Point, shapely.Point]


def _clears_carriageway(steel, owners, count, area, deck):
    crossing = area.intersection(deck.footprint)
    if crossing.area <= CONTACT_TOLERANCE_M**2:
        return True
    xy, structural, road = surface_overlay(steel, deck.top, crossing, boundary=True)
    if not len(xy):
        return False
    gap = face_height(steel, structural, xy) - face_height(deck.top, road, xy)
    lowest, highest = np.full(count, np.inf), np.full(count, -np.inf)
    np.minimum.at(lowest, owners[structural], gap)
    np.maximum.at(highest, owners[structural], gap)
    return (
        (highest <= CONTACT_TOLERANCE_M)
        | (lowest >= DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M)
    ).all()


def fit_road_through_truss(
    deck, axis, stations, ground, blocked, clearances, *, maximum_span_m, deadline
):
    """Return steel geometry only when both the pavement and crossing volumes remain clear."""
    first, last = stations
    if (
        monotonic() >= deadline
        or not 0 <= first < last <= axis.length
        or last - first > maximum_span_m
    ):
        return None
    path = np.asarray(substring(axis, first, last).coords)
    origin = path[0]
    chord = path[-1] - origin
    span = np.linalg.norm(chord)
    if span <= CONTACT_TOLERANCE_M:
        return None
    direction = chord / span
    across = direction[::-1] * [-1, 1]
    frame = np.stack((direction, across))
    along = (path - origin) @ direction
    if np.any(np.diff(along) <= CONTACT_TOLERANCE_M):
        return None
    local = affine_transform(deck.footprint, [*frame.ravel(), *(-frame @ origin)])
    _, left, _, right = local.bounds
    local = local.intersection(shapely.box(0, left - 1, span, right + 1))
    if local.geom_type != "Polygon" or local.is_empty:
        return None
    footprint = affine_transform(local, [*frame.T.ravel(), *origin])
    pavement_height = indexed_surface_elevations(
        (deck.top.vertices, deck.top.triangles)
    )

    def height(points):
        at = (points - origin) @ direction
        guide = np.stack(
            [np.interp(at, along, coordinate) for coordinate in path.T], axis=-1
        )
        return pavement_height(guide.reshape(-1, 2)).reshape(at.shape)

    members = []

    def add(_material, vertices, faces):
        members.append(Mesh(vertices, faces))

    span_deck = SimpleNamespace(
        footprint=footprint, origin=origin, direction=direction, height=height
    )
    draw_through_truss(
        SimpleNamespace(add=add),
        span_deck,
        path[[0, -1]],
        None,
        DEFAULT_ROAD_CLEARANCE_M,
        0.75 * SLAB_DEPTH,
        shapely.Polygon(),
    )
    if not members:
        return None
    vertices, faces, offset = [], [], 0
    for member in members:
        vertices.append(member.vertices)
        faces.append(member.triangles + offset)
        offset += len(member.vertices)
    points, triangles = np.concatenate(vertices), np.concatenate(faces)
    if monotonic() >= deadline or not np.isfinite(points).all():
        return None
    parts = shapely.polygons(points[triangles, :2])
    active = shapely.area(parts) > CONTACT_TOLERANCE_M**2
    area = shapely.union_all(parts[active])
    owners = np.repeat(np.arange(len(members)), [len(f) for f in faces])[active]
    steel = Mesh(points, triangles[active])
    if (
        area.intersection(blocked).area > CONTACT_TOLERANCE_M**2
        or not _clears_carriageway(steel, owners, len(members), area, deck)
        or not _clears_lower_surfaces(steel, area, ((ground, area, 0), *clearances))
        or monotonic() >= deadline
    ):
        return None
    return RoadThroughTruss(
        Mesh(points, triangles), area, tuple(shapely.points(path[[0, -1]]))
    )
