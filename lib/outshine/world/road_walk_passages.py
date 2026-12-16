"""Join retained paths below a ramp as one grade-constrained earthwork."""

from dataclasses import dataclass, replace
from time import monotonic

import numpy as np
import shapely

from outshine.architecture.transport.bridge_passages import PROFILE_REACH_M
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.path_junction_relocation import (
    _ground_paths,
    _movable,
)
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.walk_network_profiles import prepare_walk_network
from outshine.geometry.polygons import polygons
from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, has_matching_surface
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    GroundRouteReplacement,
    indexed_surface_elevations,
    path_material,
    route_area,
)

from .road_deck_repairs import HEADROOM_ALLOWANCE_M
from .road_overpass_replacements import _fits_below, _surface
from .road_surface_contacts import _surface_coverage, owned_road_surface


@dataclass(frozen=True, slots=True)
class _PathSection:
    replacement: GroundRouteReplacement
    width: float
    properties: dict


def _occupied_surfaces(world, window, cuts, building):
    occupied = [building]
    for name in (
        *CARRIAGEWAY_MATERIALS,
        "rail ballast",
        "water",
        "foundation",
        "unpaved path",
    ):
        is_road = name in CARRIAGEWAY_MATERIALS
        _, area = _surface(world, name, window, at_grade=is_road)
        occupied.append(area.difference(cuts) if is_road else area)
    return shapely.union_all(occupied)


def passage_candidates(source, world, layout, ground, cuts, occupied, deadline):
    origin = shapely.Point(layout.axes[0].coords[-1])
    selection = origin.buffer(PROFILE_REACH_M)
    paths = tuple(
        arm
        for arm in _ground_paths(source.features, selection)
        if _movable(arm) and path_material(arm.tags) in PAVED_WALK_MATERIALS
    )
    if not paths:
        return
    reserved = _occupied_surfaces(world, selection, cuts, occupied)
    ribbons = shapely.union_all(
        [route_area(arm.axis, arm.width) for arm in paths], grid_size=1e-6
    )
    spacing = min(PROFILE_SPACING_M, min(arm.width for arm in paths) * 2 / 3)
    for reach in (PROFILE_REACH_M / 2, PROFILE_REACH_M * 0.9, PROFILE_REACH_M):
        if monotonic() >= deadline:
            return
        window = origin.buffer(reach)
        footprint = shapely.union_all(
            [
                part
                for part in polygons(window.intersection(ribbons))
                if part.intersection(layout.footprint).area > CONTACT_TOLERANCE_M**2
            ]
        )
        if (
            footprint.is_empty
            or not ground.extent.covers(footprint)
            or footprint.intersection(reserved).area > CONTACT_TOLERANCE_M**2
        ):
            continue
        parts = tuple(
            _PathSection(
                GroundRouteReplacement(arm.tags["id"], axis), arm.width, arm.tags
            )
            for arm in paths
            for axis in shapely.get_parts(arm.axis.intersection(footprint))
            if axis.geom_type == "LineString" and axis.length > CONTACT_TOLERANCE_M
        )
        if parts:
            yield footprint, window.boundary.intersection(footprint), spacing, parts


def compact_passage(layout, candidate):
    footprint, _, spacing, sections = candidate
    origin = np.asarray(layout.axes[0].coords[-1])
    opening = footprint.intersection(layout.footprint)
    if opening.is_empty:
        return None
    outer_reach = np.linalg.norm(
        shapely.get_coordinates(footprint) - origin, axis=1
    ).max()
    opening_reach = np.linalg.norm(
        shapely.get_coordinates(opening) - origin, axis=1
    ).max()
    minimum_reach = opening_reach + spacing
    if minimum_reach >= outer_reach:
        return None
    window = shapely.Point(origin).buffer((minimum_reach + outer_reach) / 2)
    footprint = shapely.union_all(
        [
            part
            for part in polygons(footprint.intersection(window))
            if part.intersection(opening).area > CONTACT_TOLERANCE_M**2
        ]
    )
    if not footprint.buffer(CONTACT_TOLERANCE_M).covers(opening):
        return None
    parts = tuple(
        replace(part, replacement=replace(part.replacement, axis=axis))
        for part in sections
        for axis in shapely.get_parts(part.replacement.axis.intersection(footprint))
        if axis.geom_type == "LineString" and axis.length > CONTACT_TOLERANCE_M
    )
    ports = window.boundary.intersection(footprint)
    return (footprint, ports, spacing, parts) if parts else None


def prepare_passage(world, ground, footprint, ports, spacing, deadline):
    sources = []
    for material in PAVED_WALK_MATERIALS:
        surface, _ = _surface(world, material, footprint, at_grade=True)
        if surface is not None:
            sources.append(
                indexed_surface_elevations((surface.vertices, surface.triangles))
            )

    def terrain(points):
        z = ground.height(points)
        for height in sources:
            values = height(points)
            known = np.isfinite(values)
            z[known] = values[known]
        return z

    gap = SLAB_DEPTH + LOWER_CLEARANCE["path"] + HEADROOM_ALLOWANCE_M
    try:
        walk = prepare_walk_network(footprint, ports, terrain, spacing, deadline)
    except (ValueError, shapely.GEOSException):
        return None
    return None if walk is None else (walk, gap)


def reserve_passage(road, parts):
    footprint = road.lower_walk_network.footprint
    return replace(
        road,
        lower_routes=road.lower_routes.union(road.footprint.intersection(footprint)),
        pier_exclusions=road.pier_exclusions.union(footprint),
        ground_pavement=road.ground_pavement.difference(footprint),
        ground_replacements=(
            *road.ground_replacements,
            *(part.replacement for part in parts),
        ),
    )


def keeps_passage(world, road):
    passage = getattr(road, "lower_walk_network", None)
    if passage is None:
        return True
    footprint = passage.footprint
    floor, _ = _surface(world, "sidewalk", footprint, at_grade=True)
    if floor is None or not has_matching_surface(
        floor, passage.surface.mesh, footprint, PAVEMENT_SEAM_M
    ):
        return False
    record = next(
        (row for row in world.road_bridge_surfaces if row.network is road), None
    )
    if record is None:
        return False
    opening = footprint.intersection(road.footprint)
    soffit, roof = owned_road_surface(
        world, record, "bridge deck", opening, underside=True
    )
    return bool(
        soffit is not None
        and _surface_coverage(soffit, roof).covers(opening)
        and _fits_below(soffit, floor, opening, LOWER_CLEARANCE["path"])
    )
