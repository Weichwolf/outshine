"""Fit mapped side stairs to the edge of a shared viaduct walkway."""

from dataclasses import dataclass
from typing import Protocol

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import at_grade_width, path_material

from .bridges import edge_guards, slab
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .route_graph import NON_PUBLIC
from .stair_landings import LandingPiece, fit_landing
from .stairs import Stairway, draw_suspended_stair, fit_stairway_with_rest
from .surface import close_surface

LANDING_LENGTH_M = 1.2
MAX_RISERS = 18
STRUCTURAL_DEPTH_M = 0.45


class LandingSurface(Protocol):
    def height(self, points: np.ndarray) -> np.ndarray: ...


@dataclass(frozen=True, slots=True)
class ViaductStair:
    deck: LandingSurface
    source: shapely.LineString
    flight: Stairway
    upper: Mesh
    footprint: shapely.Polygon
    mouth_edge: shapely.LineString
    apron: tuple[LandingPiece, ...]
    pier: shapely.Polygon
    pier_top: float


def _mapped_stairs(features, extent):
    for layer, geometry, tags in features:
        if (
            layer != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") != "steps"
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not (width := at_grade_width(tags))
        ):
            continue
        for part in shapely.get_parts(geometry):
            if (
                part.geom_type == "LineString"
                and extent.covers(part)
                and part.is_simple
            ):
                yield (
                    shapely.normalize(shapely.set_precision(part, 1e-6)),
                    width,
                    path_material(tags),
                )


def _deck_contact(line, deck, width, ground_routes):
    points = shapely.get_parts(line.intersection(deck.footprint.boundary))
    if len(points) != 1 or points[0].geom_type != "Point":
        return None
    (mouth,) = points
    if deck.footprint.covers(shapely.Point(line.coords[0])):
        line = shapely.reverse(line)
    end = shapely.Point(line.coords[-1])
    if not deck.footprint.contains(end) or len(
        ground_routes.query(end, "dwithin", 2e-6)
    ):
        return None
    walks = shapely.union_all([area for _, area in deck.walks])
    if line.intersection(walks).length < width / 2:
        return None
    rim = shapely.LineString(deck.footprint.exterior)
    mark = rim.project(mouth)
    edge = substring(rim, mark - width / 2, mark + width / 2)
    if edge.geom_type != "LineString" or len(edge.coords) != 2:
        return None
    if edge.length < width - 1e-6:
        return None
    return line, line.project(mouth), edge


def _upper_landing(flight, mouth, deck):
    tip = flight.ports[-1]
    edge = np.asarray(mouth.coords)
    if (tip.edge[1] - tip.edge[0]) @ (edge[1] - edge[0]) < 0:
        edge = edge[::-1]
    xy = np.concatenate((tip.edge, edge[::-1]))
    footprint = shapely.Polygon(xy)
    if not footprint.is_valid or footprint.area <= 1e-6:
        return None
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    if not shapely.is_ccw(footprint.exterior):
        faces = faces[:, ::-1]
    if abs(shapely.area(shapely.polygons(xy[faces])).sum() - footprint.area) > 1e-6:
        return None
    z = np.r_[[tip.elevation, tip.elevation], deck.height(xy[2:])]
    if np.linalg.norm(_face_gradients(xy, faces, z), axis=1).max() > MAXIMUM_GRADE:
        return None
    return Mesh(np.c_[xy, z], faces), footprint


def stair_pier(flight, ground, roads):
    inner = (flight.sections[:-1] + flight.sections[1:]).mean(axis=1) / 2
    for i in sorted(range(len(inner)), key=lambda j: abs(j - len(inner) / 2)):
        pier = shapely.Point(inner[i]).buffer(0.30, quad_segs=2)
        if roads.intersects(pier) or not flight.footprint.covers(pier):
            continue
        head = flight.heights[i] - STRUCTURAL_DEPTH_M / 2
        if head > ground(shapely.get_coordinates(pier)).max():
            return pier, head
    return None


def _fit_access(
    source, deck, contact, width, material, extent, blocked, water, roads, height
):
    line, station, mouth = contact
    xy = np.asarray(line.coords)
    toe = xy[0]
    forward = xy[1] - toe
    if np.linalg.norm(forward) < 1e-6:
        return None
    outer = toe - forward / np.linalg.norm(forward) * LANDING_LENGTH_M
    bottom = height(toe[None])[0]
    top = deck.height(shapely.get_coordinates(mouth)).mean()
    if not np.isfinite([bottom, top]).all() or top <= bottom + 0.50:
        return None
    for reach in (LANDING_LENGTH_M, 1.8, 2.4):
        if station < reach + LANDING_LENGTH_M:
            continue
        axis = substring(line, 0, station - reach)
        flight = fit_stairway_with_rest(
            axis,
            width,
            bottom,
            top,
            material,
            rest_depth=LANDING_LENGTH_M,
            max_risers=MAX_RISERS,
        )
        if flight is None:
            continue
        landing = _upper_landing(flight, mouth, deck)
        if landing is None:
            continue
        surface, footprint = landing
        structure = footprint.union(flight.footprint, grid_size=1e-6)
        if not extent.covers(structure) or structure.intersection(blocked).area > 1e-6:
            continue
        if footprint.intersection(flight.footprint).area > 1e-6:
            continue
        port = flight.ports[0]
        apron = fit_landing(
            np.stack((outer, toe)),
            (None, port),
            width,
            height,
            extent,
            water,
            flight.footprint,
            material,
            (),
        )
        pier = stair_pier(flight, height, roads)
        if apron is not None and pier is not None and not apron[1].intersects(blocked):
            pieces, _, _ = apron
            return ViaductStair(
                deck,
                source,
                flight,
                surface,
                footprint,
                mouth,
                tuple(pieces),
                *pier,
            )
    return None


def plan_viaduct_stairs(features, decks, extent, occupied, water, roads, height):
    decks = tuple(d for d in decks if d.walks)
    if not decks:
        return ()
    ground_routes = shapely.STRtree(
        [
            geometry
            for name, geometry, tags in features
            if name == "transportation"
            and tags.get("subclass") != "steps"
            and at_grade_width(tags)
            and geometry.geom_type.endswith("LineString")
        ]
    )
    blocked = shapely.union_all([occupied, water, *(d.footprint for d in decks)])
    result = []
    for source, width, material in _mapped_stairs(features, extent):
        available = [
            (deck, contact)
            for deck in decks
            if (contact := _deck_contact(source, deck, width, ground_routes))
            is not None
        ]
        if len(available) != 1:
            continue
        ((deck, contact),) = available
        access = _fit_access(
            source,
            deck,
            contact,
            width,
            material,
            extent,
            blocked,
            water,
            roads,
            height,
        )
        if access is not None:
            result.append(access)
            blocked = shapely.union_all(
                [
                    blocked,
                    access.footprint,
                    access.flight.footprint,
                    *(piece.footprint for piece in access.apron),
                ]
            )
    return tuple(result)


def draw_viaduct_stair(meshes, access, terrain):
    draw_suspended_stair(meshes, access.flight, STRUCTURAL_DEPTH_M)
    mesh = access.upper
    solid = close_surface(mesh, STRUCTURAL_DEPTH_M)
    meshes.add(access.flight.material, mesh.vertices, mesh.triangles)
    meshes.add("bridge deck", solid.vertices, solid.triangles[len(mesh.triangles) :])
    bottom = terrain(shapely.get_coordinates(access.pier)).min() - 0.15
    slab(
        meshes,
        "bridge deck",
        access.pier,
        lambda xy: np.full(len(xy), access.pier_top),
        access.pier_top - bottom,
    )
    edge_guards(
        meshes,
        shapely.orient_polygons(access.footprint),
        access.deck,
        (access.mouth_edge, shapely.LineString(access.flight.ports[-1].edge)),
        all_edges=True,
        join_corners=True,
    )
