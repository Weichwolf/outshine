"""Fit source-led access routes against the constructed local scene."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE
from outshine.architecture.transport.layered_path_fit import (
    PATH_DEPTH_M,
    fit_layered_span,
    seat_layered_path,
)
from outshine.architecture.transport.layered_path_routes import layered_path_routes
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    has_matching_surface,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    SOIL_MATERIALS,
    GroundRouteReplacement,
)

from .road_overpass_replacements import _surface


def receiving_walk_deck(decks, path, profile):
    edge = shapely.force_2d(profile)
    xyz = np.asarray(profile.coords)
    matches = [
        deck
        for deck in decks
        if isinstance(deck, Viaduct)
        and deck.outline_id is not None
        and deck.outline_layer == path.bridge.route.attributes.domain[1]
        and deck.footprint.covers(edge)
        and shapely.union_all([area for _, area in deck.walks])
        .buffer(CONTACT_TOLERANCE_M)
        .covers(edge)
        and np.allclose(
            deck.height(xyz[:, :2]), xyz[:, 2], rtol=0, atol=PAVEMENT_SEAM_M
        )
    ]
    return matches[0] if len(matches) == 1 else None


def _crosses_height_band(first, second, area, lower, upper):
    xy, a, b = surface_overlay(first, second, area)
    if not len(xy):
        return False
    order = np.lexsort((b, a))
    runs = np.r_[
        0, np.flatnonzero((np.diff(a[order]) != 0) | (np.diff(b[order]) != 0)) + 1
    ]
    delta = (face_height(first, a, xy) - face_height(second, b, xy))[order]
    return (
        (np.maximum.reduceat(delta, runs) > lower)
        & (np.minimum.reduceat(delta, runs) < upper)
    ).any()


def _cap_conflicts(world, full, source_id):
    mesh = full.surface.mesh
    area = full.footprint
    conflicts = []
    for cap in world.unfitted_routes:
        overlap = area.intersection(cap.footprint)
        if overlap.area <= 1e-7:
            continue
        vertices, faces = map(np.asarray, world[cap.material])
        old = Mesh(vertices, faces[cap.faces])
        close = _crosses_height_band(
            old, mesh, overlap, -PATH_DEPTH_M, LOWER_CLEARANCE["path"]
        )
        if close or cap.source_id == source_id:
            conflicts.append((cap.source_id, area.buffer(PAVEMENT_SEAM_M)))
    return tuple(conflicts)


def _fit_candidate(world, source, mapped, seat, host):
    route = seat.route
    footprint = route.footprint
    blockers = [
        _surface(
            world, name, footprint.buffer(1), at_grade=name in CARRIAGEWAY_MATERIALS
        )[1]
        for name in ("water", "rail ballast", *sorted(CARRIAGEWAY_MATERIALS))
    ]
    blocking_ground = shapely.union_all(
        [*blockers, *world.architecture.building_footprints]
    )
    if footprint.intersection(blocking_ground).area > 1e-6:
        return None
    underside, _ = _surface(world, "bridge deck", footprint, underside=True)
    _, foundation_area = _surface(world, "foundation", footprint.buffer(1))
    pier_blockers = blocking_ground.union(foundation_area)
    result = fit_layered_span(seat, host, underside, source.height, pier_blockers)
    if result is None:
        return None
    path, full = result
    source_id = mapped.source.source[1]
    retreat = substring(mapped.ground.axis, 0.0, seat.setbacks_m[1])
    replacements = (GroundRouteReplacement(mapped.ground.route.source[1], retreat),)
    return replace(
        path,
        replaced_routes=replacements,
        blocked_caps=_cap_conflicts(world, full, source_id),
        route_evidence=mapped,
    )


def layered_path_repairs(source, world, radius):
    graph = getattr(source, "transport_graph", None)
    if graph is None:
        return
    extent = shapely.box(-radius, -radius, radius, radius)
    occupied = shapely.Polygon()
    for path in layered_path_routes(graph, source.metric, extent):
        bridge, _ = _surface(world, path.bridge.material, path.bridge.axis.buffer(12.0))
        ground, _ = _surface(
            world, path.ground.material, path.ground.axis.buffer(12.0), at_grade=True
        )
        if bridge is None or ground is None:
            continue
        for seat in seat_layered_path(
            path, bridge, ground, extent, width_m=path.width_m
        ):
            if occupied.intersects(seat.route.footprint):
                continue
            host = receiving_walk_deck(
                world.architecture.viaducts, path, seat.edge_profiles[0]
            )
            if host is None:
                continue
            if (fitted := _fit_candidate(world, source, path, seat, host)) is not None:
                occupied = occupied.union(seat.route.footprint)
                yield fitted
                break


def accepts_layered_path(world, path):
    for part in (path.suspended, path.ground):
        mesh = part.surface.mesh
        route = part.route
        pavement, _ = _surface(world, route.material, route.footprint)
        if pavement is None or not has_matching_surface(
            pavement, mesh, route.footprint, PAVEMENT_SEAM_M
        ):
            return False
        for name in (
            *SOIL_MATERIALS,
            *sorted(CARRIAGEWAY_MATERIALS),
            "rail ballast",
            "water",
            "bridge deck",
        ):
            obstacle, area = _surface(
                world, name, route.footprint, underside=name == "bridge deck"
            )
            if obstacle is None or area.is_empty:
                continue
            if _crosses_height_band(
                obstacle, mesh, area, PAVEMENT_SEAM_M, LOWER_CLEARANCE["path"]
            ):
                return False
    return True
