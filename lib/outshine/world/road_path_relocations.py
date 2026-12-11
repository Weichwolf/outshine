"""Keep path relocations scoped to their old support and verify the new tread."""

import numpy as np
import shapely

from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_connection import axis_direction
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.route_class import route_class
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    ground_route_parts,
    indexed_surface_elevations,
    path_material,
    route_area,
)

from .road_overpass_replacements import _surface


def retired_path_floors(world, features, footprint, moves):
    retained = ground_route_parts(carried_routes=(move.replacement for move in moves))
    old_by_material = {}
    for move in moves:
        material = path_material(move.properties)
        old_by_material.setdefault(material, []).append(
            route_area(move.replacement.axis, move.width)
        )
    old_pavement = (
        shapely.union_all(
            [area for areas in old_by_material.values() for area in areas]
        )
        .buffer(CONTACT_TOLERANCE_M)
        .intersection(footprint)
    )
    other_paths = shapely.union_all(
        [
            route_area(axis, width)
            for name, geometry, tags in features
            if name == "transportation"
            and route_class(tags) == "path"
            and (width := at_grade_width(tags)) is not None
            and geometry.dwithin(old_pavement, width / 2)
            for part in shapely.get_parts(geometry)
            for axis in retained(part, tags, carriageway=False)
        ]
    )
    cuts = {}
    for material, areas in old_by_material.items():
        spans = world.support.ground_pavement_faces.get(material)
        cut = (
            shapely.union_all(areas)
            .buffer(CONTACT_TOLERANCE_M)
            .intersection(footprint)
            .difference(other_paths)
        )
        if not spans or cut.is_empty:
            continue
        vertices, faces = map(np.asarray, world[material])
        independent_faces = np.ones(len(faces), dtype=bool)
        for span in spans:
            independent_faces[span] = False
        _, unsupported = _surface(
            {material: (vertices, faces[independent_faces])}, material, cut
        )
        cuts[material] = cut.difference(unsupported)
    return cuts


def keeps_path_relocations(world, moves):
    for move in moves:
        area = route_area(move.course, move.width)
        material = path_material(move.properties)
        surface, coverage = _surface(world, material, area, at_grade=True)
        if surface is None or not coverage.buffer(CONTACT_TOLERANCE_M).covers(area):
            return False
        points, faces = surface.vertices, surface.triangles
        panels = shapely.polygons(points[faces, :2])
        within = (
            shapely.area(shapely.intersection(panels, area)) > CONTACT_TOLERANCE_M**2
        )
        slopes = _face_gradients(points[:, :2], faces[within], points[:, 2])
        if not len(slopes) or np.any(
            np.linalg.norm(slopes, axis=1) > MAXIMUM_GRADE + 1e-7
        ):
            return False
        if not _keeps_path_port(world, move, material):
            return False
    return True


def _keeps_path_port(world, move, material):
    old = move.replacement.axis
    east_north = axis_direction(old, old.length)
    outward = east_north / np.linalg.norm(east_north)
    across = outward[::-1] * [-1, 1]
    centre = np.asarray(old.coords[-1])
    port = centre + np.linspace(-0.4, 0.4, 9)[:, None] * move.width * across
    offset = 0.02
    window = shapely.Point(centre).buffer(move.width)
    surface, _ = _surface(world, material, window, at_grade=True)
    if surface is None:
        return False
    height = indexed_surface_elevations((surface.vertices, surface.triangles))
    bounds = height(np.vstack((port - offset * outward, port + offset * outward)))
    return bool(
        np.all(
            abs(np.diff(bounds.reshape(2, -1), axis=0))
            <= (PAVEMENT_SEAM_M + 2 * offset * MAXIMUM_GRADE)
        )
    )
