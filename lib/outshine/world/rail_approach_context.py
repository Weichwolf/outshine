"""Fit deck-connected plaza rail from its source tiles before clipping it for a view."""

from functools import partial
from math import isfinite

import shapely
from shapely.ops import substring

from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_footprints import building_footprints
from outshine.architecture.buildings.building_foundations import building_foundations
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.transport.elevated_rail import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    deck_rail_mode,
    plan_elevated_rail,
)
from outshine.architecture.transport.paved_rail_approaches import (
    CONTACT_HALF_LENGTH_M,
    PAVEMENT_TIE_REACH_M,
    _crossing_extent,
    _plaza_outlet,
    plan_paved_rail_approaches,
)
from outshine.architecture.transport.rail_approaches import (
    RAIL_CONTACT_TOLERANCE_M,
    plan_rail_approaches,
    rail_neighbors,
)
from outshine.architecture.transport.rail_plaza_tracks import pedestrian_plazas
from outshine.terrain.ground_surface import at_grade_routes
from outshine.terrain.lattice import terrain_height


def _plaza_connections(features, paved, plazas, extent):
    ports, _ = rail_neighbors(features, mode="light_rail")
    for layer, shape, tags in features:
        if (
            layer != "transportation"
            or tags.get("brunnel") != "bridge"
            or deck_rail_mode(tags) != "light_rail"
        ):
            continue
        for bridge in shapely.get_parts(shape):
            if bridge.geom_type != "LineString":
                continue
            for end in (0, -1):
                leads = ports.get(bridge.coords[end], ())
                if len(leads) != 1:
                    continue
                (guide,) = leads
                for part in shapely.get_parts(guide.intersection(plazas)):
                    if (
                        part.geom_type == "LineString"
                        and part.length >= 2 * CONTACT_HALF_LENGTH_M
                    ):
                        exit = max(
                            guide.project(shapely.Point(part.coords[i]))
                            for i in (0, -1)
                        )
                        _, stop = _plaza_outlet(guide, paved, exit)
                        onward = _crossing_extent(guide, paved, stop, guide.length - 6)
                        if onward is not None:
                            stop = onward[1]
                        lead = substring(guide, 0, stop)
                        if lead.intersects(extent):
                            yield shapely.normalize(bridge), lead
                            break


def _site_buildings(features, domain, extent, height):
    mapped = [
        (shape, tags)
        for layer, shape, tags in features
        if layer == "building" and shape.intersects(domain) and not suppressed(tags)
    ]
    outlines, owners = building_footprints([shape for shape, _ in mapped])
    selected = [
        (outline, mapped[index][1])
        for outline, index in zip(outlines, owners, strict=True)
        if outline.intersects(domain) and not extent.intersects(outline)
    ]
    foundations = {
        foundation.footprint: foundation
        for foundation in building_foundations(
            [
                polygon
                for polygon, tags in selected
                if tags.get("render_min_height", 0) == 0
            ],
            height,
        )
    }
    volumes, unknown = [], []
    for polygon, tags in selected:
        floor = tags.get("render_min_height", 0)
        top = tags.get("render_height", 0)
        if floor == 0 and polygon in foundations and top > 0:
            pad = foundations[polygon]
            volumes.append(BuildingVolume(polygon, pad.sole_m, pad.seat_m + top))
        elif floor > 0 and top > floor:
            base = height(shapely.get_coordinates(polygon.representative_point()))[0]
            if isfinite(base):
                volumes.append(BuildingVolume(polygon, base + floor, base + top))
            else:
                unknown.append(polygon)
        else:
            unknown.append(polygon)
    return volumes, shapely.union_all(unknown)


def plan_contextual_plaza_approaches(
    source,
    extent,
    local_paved,
    visible_decks,
    buildings,
    reserved,
    blocked,
    *,
    overhead=(),
    ground_blocked=None,
):
    if getattr(source, "road_terrain", None) is None:
        return {}, ()
    if not any(tags.get("subclass") == "light_rail" for _, tags in local_paved):
        return {}, ()
    terrain = source.road_terrain
    features = tuple(
        item
        for tile, layers in sorted(terrain.vectors.items())
        for item in source.metric_features(
            {"tile": tile}, ("transportation", "building", "water"), layers
        )
    )
    paved = [
        (shape, tags) for layer, shape, tags in features if layer == "transportation"
    ]
    plazas = pedestrian_plazas(paved)
    connections = tuple(_plaza_connections(features, paved, plazas, extent))
    if not connections:
        return {}, ()
    anchors, leads = zip(*connections, strict=True)
    bounds = shapely.union_all([*anchors, *leads]).buffer(PAVEMENT_TIE_REACH_M).bounds
    if (grid := terrain.grid(max(map(abs, bounds)))) is None:
        return {}, ()
    vertices, quads = grid
    workspace = shapely.box(*bounds)
    features = tuple(item for item in features if item[1].intersects(workspace))
    paved = [
        (shape, tags) for layer, shape, tags in features if layer == "transportation"
    ]
    ground = partial(terrain_height, vertices)
    roads = at_grade_routes(paved, workspace)
    water = shapely.union_all(
        [
            shape
            for name, shape, _ in features
            if name == "water" and shape.intersects(workspace)
        ]
    )
    anchor_space = shapely.union_all(anchors).buffer(PAVEMENT_TIE_REACH_M)
    site_buildings, unknown = _site_buildings(
        features, anchor_space, extent, source.covered_height
    )
    decks = plan_elevated_rail(
        features,
        workspace,
        water,
        [*buildings, *site_buildings],
        reserved.union(unknown),
        vertices,
        quads,
        ground,
        ground_routes=roads,
    )
    visible = {track: deck for deck in visible_decks for track in deck.tracks}
    plaza_ports = {lead.coords[0] for lead in leads}
    selected = []
    for deck in decks:
        if not any(
            track.coords[end] in plaza_ports for track in deck.tracks for end in (0, -1)
        ):
            continue
        local = [visible[track] for track in deck.tracks if track in visible]
        if local:
            if any(
                abs(deck.elevation - other.elevation) > RAIL_CONTACT_TOLERANCE_M
                for other in local
            ):
                continue
        elif deck.footprint.intersects(extent):
            continue
        selected.append(deck)
    approaches = plan_rail_approaches(
        selected,
        features,
        workspace,
        blocked,
        vertices,
        quads,
        ground,
        BALLAST_WIDTH,
        BALLAST_DEPTH,
        paved=paved,
        road_space=shapely.union_all(tuple(roads.values())),
        outside_height=source.covered_height,
    )
    fitted = plan_paved_rail_approaches(
        source,
        selected,
        approaches,
        paved,
        vertices,
        blocked,
        features=features,
        graph=source.road_bridge_graph,
        overhead=overhead,
        ground_blocked=ground_blocked,
    )
    fitted = {
        key: approach
        for key, approach in fitted.items()
        if approach.formation.footprint.intersects(extent)
        and approach.grooves.intersection(plazas).length > CONTACT_HALF_LENGTH_M
    }
    outside = tuple(
        deck
        for deck in selected
        if not deck.footprint.intersects(extent)
        and any((track, end) in fitted for track in deck.tracks for end in (0, -1))
    )
    return fitted, outside
