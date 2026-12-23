"""Fit rail structures and approaches from the source tiles they need."""

from dataclasses import replace
from functools import partial
from math import isfinite

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_foundations import building_foundations
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.transport.elevated_rail import (
    canonical_rail_deck_features,
    deck_groups,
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
    plan_rail_approaches,
    rail_neighbors,
)
from outshine.architecture.transport.rail_arch import (
    MAXIMUM_ARCH_M,
    MAXIMUM_BANK_REACH_M,
    MINIMUM_ARCH_M,
)
from outshine.architecture.transport.rail_deck_supports import (
    SUPPORT_RADIUS,
    SUPPORT_SPACING,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    RAIL_CONTACT_TOLERANCE_M,
    TRACK_HALF_WIDTH,
)
from outshine.architecture.transport.rail_plaza_tracks import pedestrian_plazas
from outshine.geometry.polygons import individual_polygons
from outshine.terrain.ground_surface import at_grade_routes
from outshine.terrain.lattice import terrain_height
from outshine.water.water_surface import clipped_water, maximum_water_height

from .rail_deck_context import rail_deck_profiles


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
    outlines, owners = individual_polygons([shape for shape, _ in mapped])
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


def contextual_rail_deck_height(source, point, gauge, reach):
    window = source.route_window(point, reach)
    if window is None or (grid := window.road_terrain.grid(reach)) is None:
        return None
    extent = shapely.box(-reach, -reach, reach, reach)
    features = tuple(
        canonical_rail_deck_features(
            window.features, window.transport_graph, window.metric
        )
    )
    origin = shapely.Point(0, 0)
    water = shapely.union_all([area for name, area, _ in features if name == "water"])
    buildings, unknown = _site_buildings(
        features, extent, shapely.Polygon(), window.covered_height
    )
    vertices, quads = grid
    height = partial(terrain_height, vertices)
    roads = at_grade_routes(
        [(area, tags) for name, area, tags in features if name == "transportation"],
        extent,
    )
    decks = plan_elevated_rail(
        features,
        extent,
        water,
        buildings,
        unknown,
        vertices,
        quads,
        height,
        ground_routes=roads,
        profile_for=rail_deck_profiles(window),
    )
    matches = [
        deck.height([0, 0])
        for deck in decks
        if deck.mode == "rail"
        and extent.boundary.distance(deck.footprint) > TRACK_HALF_WIDTH
        for track in deck.tracks
        if deck.track_recipe(track).gauge_m == gauge
        for end in (0, -1)
        if origin.dwithin(shapely.Point(track.coords[end]), RAIL_CONTACT_TOLERANCE_M)
    ]
    if len(matches) == 1:
        return float(matches[0]) + window.datum - source.datum
    return None


def _water_span_workspace(tracks, water, extent):
    banks = SUPPORT_SPACING + MAXIMUM_BANK_REACH_M
    traces = []
    for axis in tracks:
        for reach in shapely.get_parts(axis.intersection(water)):
            if reach.geom_type != "LineString" or reach.length < MINIMUM_ARCH_M:
                continue
            ends = shapely.points(np.asarray(reach.coords)[[0, -1]])
            first, last = sorted(shapely.line_locate_point(axis, ends))
            if first <= 0 or last >= axis.length:
                continue
            traces.append(
                substring(axis, max(0.0, first - banks), min(axis.length, last + banks))
            )
    if not traces or not any(line.intersects(extent) for line in traces):
        return shapely.Polygon()
    return shapely.union_all(
        shapely.buffer(
            traces, TRACK_HALF_WIDTH + 2 * SUPPORT_RADIUS, cap_style="square"
        )
    )


def plan_contextual_water_decks(
    source, extent, bodies, visible_decks, buildings, reserved, crossings
):
    terrain = getattr(source, "road_terrain", None)
    if terrain is None or not bodies:
        return ()
    context = getattr(source, "viaduct_context", ())
    if not context:
        return ()
    reach = MAXIMUM_BANK_REACH_M + SUPPORT_SPACING
    search = extent.buffer(MAXIMUM_ARCH_M + 2 * reach, join_style="mitre")
    groups = deck_groups(context, search, None, allow_wet=True)
    if not groups:
        return ()
    footprints = [body.footprint for body in bodies]
    # Only water touching a track can create a span. Keep entire bodies
    # and source order so adjacent reaches can still form a single crossing.
    axes = [line for _, _, group, _, _ in groups for line in group]
    hits = np.unique(shapely.STRtree(footprints).query(axes, predicate="intersects")[1])
    if not len(hits):
        return ()
    water = shapely.union_all([footprints[i] for i in hits])
    if water.is_empty:
        return ()
    covered = shapely.union_all(
        [deck.footprint for deck in visible_decks if deck.arch is not None]
    )
    occupied = shapely.union_all(
        [reserved, *(deck.superstructure for deck in visible_decks)]
    )
    decks = []
    support_water = water if len(hits) == len(footprints) else None
    for _, _, group, _, _ in groups:
        workspace = _water_span_workspace(group, water, extent)
        if workspace.is_empty or all(
            covered.covers(line.intersection(water)) for line in group
        ):
            continue
        grid = terrain.grid(max(map(abs, workspace.bounds)))
        if grid is None:
            continue
        vertices, quads = grid
        features = [
            row
            for row in context
            if row[0] == "transportation"
            and row[2].get("brunnel") == "bridge"
            and deck_rail_mode(row[2]) is not None
            and row[1].intersects(workspace)
        ]
        features.extend(
            row
            for tile, layers in terrain.vectors.items()
            for row in source.metric_features(
                {"tile": tile}, ("transportation", "building"), layers
            )
            if row[1].intersects(workspace)
            and (row[0] != "transportation" or row[2].get("brunnel") != "bridge")
        )
        outer, unknown = _site_buildings(
            features, workspace, extent, source.covered_height
        )
        clipped = tuple(clipped_water(bodies, workspace))
        height = partial(terrain_height, vertices)
        # Piers and bracing can extend beyond the track centreline.
        if support_water is None:
            support_water = shapely.union_all(footprints)
        for deck in plan_elevated_rail(
            features,
            workspace,
            support_water,
            [*buildings, *outer],
            occupied.union(unknown),
            vertices,
            quads,
            height,
            water_crossings=crossings,
            water_height=partial(maximum_water_height, source, clipped),
        ):
            if deck.arch is not None and deck.footprint.intersects(extent):
                soles = tuple(
                    float(height(shapely.get_coordinates(pier)).min())
                    for pier in deck.supports
                )
                decks.append(replace(deck, support_sole_m=soles))
                occupied = occupied.union(deck.superstructure)
    return tuple(decks)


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
