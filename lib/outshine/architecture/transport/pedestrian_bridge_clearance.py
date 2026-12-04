"""Retain connected ground footways where a fitted bridge occupies their edge."""

from collections import defaultdict

import numpy as np
import shapely

from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    _carried_axis_strips,
    _unreplaced_route_axes,
    at_grade_width,
    route_area,
    terrain_triangles,
)

from .elevated_rail import LOWER_CLEARANCE
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .route_graph import NON_PUBLIC
from .viaduct_excavation import pavement_excavation
from .viaducts import SLAB_DEPTH

MINIMUM_CONTACT_AREA_M2 = 0.05


def _walk_observations(features, carried):
    areas, routes = [], []
    for geometry, tags in features:
        if (
            tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "pedestrian"}
            or tags.get("foot") in NON_PUBLIC
            or tags.get("access") in NON_PUBLIC
            or (width := at_grade_width(tags)) is None
        ):
            continue
        key = (tags.get("id"), geometry)
        for part in shapely.get_parts(geometry):
            if part.is_empty:
                continue
            if part.geom_type == "Polygon":
                area = polygonal_area(shapely.make_valid(part))
                if not area.is_empty:
                    areas.append((key, area, width))
            elif part.geom_type == "LineString":
                routes.extend(
                    (key, axis, width)
                    for axis in _unreplaced_route_axes(part, tags, carried)
                )
    return areas, routes


def _connected_walk(area, blocked, rough, entries, radius):
    usable = area.difference(blocked.union(rough), grid_size=1e-6)
    core = usable.buffer(-radius, quad_segs=12)
    return any(
        bool(shapely.dwithin(piece, entries, CONTACT_TOLERANCE_M).all())
        for piece in shapely.get_parts(core)
    )


def pedestrian_bridge_clearance(features, networks, vertices, quads, domain):
    """Return source-scoped trims with the remaining approaches still connected."""
    if not networks:
        return {}
    carried = _carried_axis_strips(
        item for deck in networks for item in deck.ground_replacements
    )
    areas, routes = _walk_observations(features, carried)
    if not areas or not routes:
        return {}
    deck_index = shapely.STRtree([deck.footprint for deck in networks])
    route_index = shapely.STRtree([axis for _, axis, _ in routes])
    widest = max(width for _, _, width in routes)
    faces, rough_index = None, None
    cuts = defaultdict(list)
    accepted = shapely.Polygon()
    for key, area, width in areas:
        reach = area.buffer(3 * width)
        if not domain.covers(reach) or not len(deck_index.query(area, "intersects")):
            continue
        attached = []
        for i in sorted(route_index.query(area, "dwithin", distance=widest / 2)):
            route, axis, path_width = routes[i]
            band = route_area(axis, path_width)
            if band.intersection(area).area >= MINIMUM_CONTACT_AREA_M2:
                attached.append((route, axis, band.intersection(reach), path_width))
        if not attached:
            continue
        entries = [
            part
            for _, axis, _, _ in attached
            for part in shapely.get_parts(axis.intersection(reach).difference(area))
            if part.geom_type == "LineString" and part.length >= width / 2
        ]
        if len(entries) < 2:
            continue
        connected = shapely.union_all(
            [area, *(row[2] for row in attached)], grid_size=1e-6
        )
        if connected.intersects(accepted):
            continue
        if faces is None:
            faces = terrain_triangles(quads)
        margin = SLAB_DEPTH + LOWER_CLEARANCE["path"]
        blocked = shapely.union_all(
            [
                pavement_excavation(
                    networks[i].top,
                    vertices,
                    faces,
                    connected.intersection(networks[i].footprint),
                    contact_margin_m=margin,
                )
                for i in sorted(deck_index.query(connected, "intersects"))
            ],
            grid_size=1e-6,
        )
        if blocked.is_empty:
            continue
        if rough_index is None:
            grade = _face_gradients(vertices[:, :2], faces, vertices[:, 2])
            rough_faces = faces[np.linalg.norm(grade, axis=1) > MAXIMUM_GRADE]
            rough_index = shapely.STRtree(shapely.polygons(vertices[rough_faces, :2]))
        rough = shapely.union_all(
            rough_index.geometries[rough_index.query(connected, "intersects")]
        )
        radius = min(width, *(row[3] for row in attached)) / 2 - CONTACT_TOLERANCE_M
        if radius > 0 and _connected_walk(connected, blocked, rough, entries, radius):
            accepted = accepted.union(connected, grid_size=1e-6)
            for owner, region in [(key, area), *((r, b) for r, _, b, _ in attached)]:
                cut = blocked.intersection(region)
                if cut.area > 0:
                    cuts[owner].append(cut)
    return {
        key: shapely.union_all(areas, grid_size=1e-6) for key, areas in cuts.items()
    }
