"""Fit paved approaches to mapped road terminals on viaducts."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.route_sections import route_sections
from outshine.terrain.ground_surface import route_area

from .bridge_approaches import (
    DESIGN_TIE_IN_M,
    bridge_approach_sets,
    bridge_contact_kind,
    road_tie_in,
)
from .bridge_junctions import patch_mesh
from .bridge_passages import GRADE_CHANGE_PER_M
from .bridges import GUARD_POST_HALF_WIDTH_M
from .deck_clearance import SLAB_DEPTH
from .road_bridge_networks import fit_bridge_surface
from .road_bridges import APPROACH_SLOPE_SAMPLE_M, DECK_END_STEP_M, _lower_routes
from .road_grades import GRADE_LIMITS, carriageway_width
from .route_class import route_directions
from .stacked_bridge_approaches import (
    StackedBridgeApproach,
    _retaining_wall,
    shore_ground,
)
from .surface import close_surface
from .viaducts import Viaduct

CONTACT_M = 5e-6
PAVEMENT_MESH_STEP_M = 1.2
EDGE_TRIM_M = 0.01
MINIMUM_PAVED_SERVICE_WIDTH_M = 3.0


def _candidates(deck, roads, contacts, extent):
    for key, (axis, tags) in roads.items():
        if key not in deck.carriageways:
            continue
        kind = bridge_contact_kind(tags)
        directions = route_directions(tags)
        for inward, carried in ((1, axis), (-1, shapely.reverse(axis))):
            xy = carried.coords[0]
            key = tags.get("layer", 1), tuple(np.round(xy, 6))
            ground = contacts[kind].get(key)
            if ground is None or ground.road is None:
                continue
            if kind == "busway" and not (
                (ground.entry and inward in directions)
                or (ground.exit and -inward in directions)
            ):
                continue
            if extent.covers(shapely.Point(xy)):
                yield carried, carriageway_width(tags), ground


def _road_tie_candidates(source, deck, approach):
    if approach.junction:
        yield approach, False
        yield approach, True
        return
    arm = approach.road
    look = arm.axis.interpolate(DESIGN_TIE_IN_M)
    height = source.height(shapely.get_coordinates(look))[0]
    rise = abs(deck.height(approach.points[:1])[0] - height)
    if not np.isfinite(rise):
        return
    transition = rise / arm.grade + arm.grade / GRADE_CHANGE_PER_M
    reach = max(DESIGN_TIE_IN_M, transition + 2 * APPROACH_SLOPE_SAMPLE_M)
    for distance in (reach, reach + 6 * arm.width):
        course = road_tie_in(arm.axis, arm.width, distance)
        if course is not None:
            yield replace(approach, road=replace(arm, axis=course)), False


def _approach_candidates(source, deck, carried, approach, shared_with_rail):
    if shared_with_rail:
        yield from _road_tie_candidates(source, deck, approach)
        return
    mouth = shapely.Point(carried.coords[0])
    if not mouth.dwithin(deck.pavement, approach.road.width / 2):
        return
    xy = np.asarray(mouth.coords)
    step = abs(deck.height(xy)[0] - source.height(xy)[0])
    if step > DECK_END_STEP_M:
        yield from _road_tie_candidates(source, deck, replace(approach, junction=()))


def _anchor(arm):
    a, b = np.asarray(arm.axis.coords)[-2:]
    side = (b - a)[::-1] * [-1, 1]
    return shapely.LineString(
        b + np.outer([-0.5, 0.5], side * arm.width / np.linalg.norm(side))
    )


def _crossings(footprint, main, arms, context, junction):
    axes = [arm.axis for arm in (*arms, main)]
    pads = shapely.union_all([route_area(a.axis, a.width) for a in (*arms, main)])
    return tuple(
        _lower_routes(
            footprint,
            [shapely.Point(a.coords[0]) for a in axes],
            axes,
            context,
            landings=((junction, pads),),
        )
    )


def _landing_arms(main, arms, junction, forbidden, context):
    limited = tuple(
        replace(arm, axis=substring(arm.axis, 0, min(DESIGN_TIE_IN_M, arm.axis.length)))
        for arm in arms
    )
    patches = [route_area(a.axis, a.width) for a in limited]
    crossings = _crossings(shapely.union_all(patches), main, limited, context, junction)
    avoid = shapely.union_all([forbidden, *(area for area, _, _ in crossings)])
    for arm, patch in zip(limited, patches, strict=True):
        overlap = patch.intersection(avoid)
        run = arm.axis.length
        if overlap.area > CONTACT_M**2:
            at = shapely.line_locate_point(
                arm.axis, shapely.points(shapely.get_coordinates(overlap))
            )
            run = min(run, float(at.min()) - arm.width / 2)
        if run <= arm.width:
            return
        yield replace(arm, axis=substring(arm.axis, 0, run - CONTACT_M))


def _guard_runs(footprint, retaining, openings, occupied):
    edges = retaining[:, :2].copy()
    edges[:, :, 2] += SLAB_DEPTH
    delta = edges[:, 1, :2] - edges[:, 0, :2]
    lengths = np.linalg.norm(delta, axis=1)
    valid = lengths > CONTACT_M
    edges = edges[valid]
    right = delta[valid, ::-1] * [1, -1] / lengths[valid, None]
    probe = edges[:, :, :2].mean(axis=1) + CONTACT_M * right
    reverse = shapely.intersects_xy(footprint, *probe.T)
    edges[reverse] = edges[reverse, ::-1, :]
    clearance = shapely.union_all([*openings, occupied]).buffer(
        GUARD_POST_HALF_WIDTH_M + CONTACT_M
    )
    selected = shapely.get_parts(
        shapely.difference(shapely.linestrings(edges), clearance)
    )
    lines = [
        s for s in selected if s.geom_type == "LineString" and s.length > CONTACT_M
    ]
    continuous = shapely.line_merge(shapely.MultiLineString(lines), directed=True)
    return tuple(shapely.get_parts(continuous))


def _fit_landing(
    source,
    deck,
    carried,
    width,
    approach,
    blocked,
    deck_bed,
    land_bed,
    lower,
    vertices,
    quads,
    *,
    compact_junction=False,
    receiving_ground=None,
):
    main = approach.road
    deck_entry = carried.intersection(deck.footprint)
    if deck_entry.geom_type != "LineString" or deck_entry.is_empty:
        return None
    entry = float(min(carried.project(shapely.Point(xy)) for xy in deck_entry.coords))
    overlap = substring(carried, min(carried.length, entry + width + main.width), 0)
    axis = shapely.remove_repeated_points(
        shapely.LineString([*overlap.coords, *main.axis.coords]), tolerance=1e-7
    )
    taper = min(main.axis.length / 2, 2 * max(width, main.width))
    ribbon = route_sections(
        axis,
        main.width,
        width_profile=(
            [0, overlap.length, overlap.length + taper, axis.length],
            [width, width, main.width, main.width],
        ),
        spread_miters=True,
    )
    if ribbon is None:
        return None
    station, sections, _, strip = ribbon
    on_deck = strip.intersection(deck.footprint)
    if (
        on_deck.is_empty
        or on_deck.intersection(shapely.union_all([a for _, a in deck.walks])).area
        > CONTACT_M
        or on_deck.intersection(deck_bed).area > CONTACT_M
    ):
        return None
    junction = shapely.Point(main.axis.coords[-1])
    if compact_junction:
        arms = tuple(
            replace(arm, axis=substring(arm.axis, 0, MINIMUM_PAVED_SERVICE_WIDTH_M / 2))
            for arm in approach.junction
        )
    else:
        arms = tuple(_landing_arms(main, approach.junction, junction, blocked, lower))
    if len(arms) != len(approach.junction):
        return None
    hub = (
        junction.buffer(min(a.width for a in (*arms, main)) / 2, quad_segs=8)
        if arms
        else shapely.Polygon()
    )
    junction_pavement = shapely.union_all(
        [hub, *(route_area(a.axis, a.width) for a in arms)]
    )
    footprint = (
        strip.union(junction_pavement)
        .difference(deck.footprint)
        .difference(land_bed.buffer(CONTACT_M))
    )
    crossings = _crossings(footprint, main, arms, lower, junction)
    trim = (
        not arms
        and main.inferred_service_width
        and min(width, main.width) > MINIMUM_PAVED_SERVICE_WIDTH_M
    )
    if trim:
        blocked = shapely.union_all([blocked, *(area for area, _, _ in crossings)])
        footprint = footprint.difference(blocked.buffer(CONTACT_M))
        driving_strip = route_area(axis, MINIMUM_PAVED_SERVICE_WIDTH_M).difference(
            deck.footprint
        )
        if not footprint.buffer(CONTACT_M).covers(driving_strip):
            return None
    elif crossings:
        return None
    if (
        footprint.geom_type != "Polygon"
        or footprint.is_empty
        or footprint.intersects(blocked)
    ):
        return None
    width_sections = shapely.linestrings(
        sections[(station > 0) & (station < station[-1])]
    )
    if not trim and np.any(
        shapely.length(
            shapely.difference(
                width_sections, footprint.union(on_deck).buffer(CONTACT_M)
            )
        )
        > EDGE_TRIM_M
    ):
        return None
    anchors = tuple(_anchor(arm) for arm in (arms or (main,)))
    mouth = footprint.boundary.intersection(deck.footprint.boundary.buffer(CONTACT_M))
    if mouth.length < width - EDGE_TRIM_M:
        return None
    ground = shore_ground(source, footprint, vertices, quads)
    joins = (*anchors, mouth)
    smooth = not arms or compact_junction
    run = axis.intersection(footprint) if smooth else axis
    if run.geom_type != "LineString" or run.is_empty:
        return None
    shoulders = ()
    contact_bands = ()
    if smooth:
        edges = (mouth,) if compact_junction else joins
        bands = tuple(edge.buffer(APPROACH_SLOPE_SAMPLE_M) for edge in edges)
        contact_bands = tuple(band.intersection(footprint) for band in bands)
        shoulders = tuple(band.boundary.intersection(footprint) for band in bands)
        if receiving_ground is not None and not compact_junction:
            shoulders = (*shoulders, *receiving_ground.breaks_in(contact_bands[0]))
    pavement_edge = ()
    if compact_junction:
        pavement_edge = (
            footprint.boundary.intersection(junction_pavement.buffer(CONTACT_M)),
        )
        shoulders = (*shoulders, *ground.sections.breaks_in(junction_pavement))
    try:
        top = patch_mesh(
            footprint,
            ground.height,
            np.zeros(2),
            PAVEMENT_MESH_STEP_M,
            breaks=shoulders,
        )
        xyz = top.vertices.copy()
        if receiving_ground is not None and smooth and not compact_junction:
            toe = shapely.dwithin(
                shapely.points(xyz[:, :2]), contact_bands[0], CONTACT_M
            )
            xyz[toe, 2] = receiving_ground.heights(xyz[toe, :2])
        deck_edge = shapely.union_all((mouth, *contact_bands[-1:]))
        seam = shapely.dwithin(shapely.points(xyz[:, :2]), deck_edge, CONTACT_M)
        xyz[seam, 2] = deck.height(xyz[seam, :2])
        top = fit_bridge_surface(
            Mesh(xyz, top.triangles),
            (run, *(a.axis for a in arms)),
            np.array([main.grade, *(a.grade for a in arms)]),
            (*joins, *contact_bands, *pavement_edge),
            (),
            (),
            ground,
            source,
            slab_depth=SLAB_DEPTH,
            limit_grade_change=smooth,
        )
        if top is None:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except ValueError:
        return None
    retaining = _retaining_wall(top, footprint, ground)
    openings = joins
    guards = _guard_runs(
        footprint, retaining, openings, blocked.union(land_bed).union(deck.footprint)
    )
    outside = next(
        (
            part
            for part in shapely.get_parts(carried.difference(deck.footprint))
            if part.geom_type == "LineString"
            and part.dwithin(shapely.Point(carried.coords[0]), CONTACT_M)
        ),
        None,
    )
    return on_deck, StackedBridgeApproach(
        footprint,
        footprint,
        footprint,
        openings,
        top,
        solid,
        retaining,
        relayered_axes=((deck.outline_layer, outside),) if outside is not None else (),
        replaced_surface=shapely.Polygon(),
        guard_runs=guards,
    )


def fit_viaduct_road_landings(
    source,
    rail_landings,
    viaducts,
    extent,
    blocked,
    vertices,
    quads,
    *,
    ground_sections=None,
):
    rail_roads = frozenset().union(
        *(entry.deck.carriageways for entry in rail_landings)
    )
    busway_decks = {
        id(deck): deck.carriageways
        for deck in viaducts
        if isinstance(deck, Viaduct)
        and deck.stack_spacing is None
        and not deck.shore_approaches
        and not (deck.tracks or deck.steel_truss or deck.prescribed_profile)
    }
    busway_roads = frozenset().union(*busway_decks.values())
    if not (rail_roads or busway_roads):
        return {}
    sources = (source.features,)
    if rail_roads:
        sources += (getattr(source, "viaduct_context", ()),)
    roads = {
        id(axis): (axis, tags)
        for features in sources
        for name, axis, tags in features
        if name == "transportation"
        and axis.geom_type == "LineString"
        and tags.get("class") in GRADE_LIMITS
        and (
            id(axis) in rail_roads
            or (id(axis) in busway_roads and tags["class"] == "busway")
        )
    }
    if not roads or not hasattr(source, "road_bridge_context"):
        return {}
    fitted = {}
    motor, lower = source.road_bridge_context
    contacts = bridge_approach_sets(source, motor, roads.values())
    for deck in viaducts:
        rails = [rail for rail in rail_landings if rail.deck is deck]
        if (
            not isinstance(deck, Viaduct)
            or deck.stack_spacing is not None
            or deck.shore_approaches
        ):
            continue
        candidates = {
            key: roads[key]
            for key in roads
            if key in deck.carriageways
            and (
                rails
                or (id(deck) in busway_decks and roads[key][1]["class"] == "busway")
            )
        }
        if not candidates:
            continue
        other = shapely.union_all([d.footprint for d in viaducts if d is not deck])
        reserved = blocked.union(other)
        deck_bed = shapely.union_all([rail.deck_bed for rail in rails])
        land_bed = shapely.union_all([rail.land_bed for rail in rails])
        # Exact fitted beds replace the coarse width for those mapped track axes.
        track = shapely.union_all(
            [shapely.LineString(rail.formation.centreline) for rail in rails]
        ).buffer(CONTACT_M)
        context = tuple(
            (axis, tags)
            for axis, tags in lower
            if tags.get("class") != "rail"
            or axis.intersection(extent).difference(track).length > CONTACT_M
        )
        landings, sweeps = [], []
        for axis, width, ground in _candidates(deck, candidates, contacts, extent):
            for candidate, compact_junction in _approach_candidates(
                source, deck, axis, ground, bool(rails)
            ):
                draft = _fit_landing(
                    source,
                    deck,
                    axis,
                    width,
                    candidate,
                    reserved,
                    deck_bed,
                    land_bed,
                    context,
                    vertices,
                    quads,
                    compact_junction=compact_junction,
                    receiving_ground=ground_sections()
                    if ground_sections and not rails
                    else None,
                )
                if draft is not None:
                    cap, landing = draft
                    landings.append(landing)
                    sweeps.append(cap)
                    reserved = reserved.union(landing.footprint)
                    break
        if landings:
            caps = shapely.union_all(sweeps)
            fitted[id(deck)] = replace(
                deck,
                pavement=deck.pavement.union(caps),
                lane_space=deck.lane_space.union(caps),
                shore_approaches=tuple(landings),
            )
    return fitted
