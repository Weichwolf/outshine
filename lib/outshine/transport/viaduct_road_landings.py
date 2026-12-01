"""Fit paved junction landings to the terminals of mixed road and rail viaducts."""

from dataclasses import replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.terrain.ground_surface import route_area

from .bridge_approaches import DESIGN_TIE_IN_M
from .bridge_junctions import patch_mesh
from .bridge_passages import route_sections
from .bridges import GUARD_POST_HALF_WIDTH_M
from .road_bridge_networks import fit_bridge_surface
from .road_bridges import _lower_routes
from .road_grades import GRADE_LIMITS, carriageway_width
from .stacked_bridge_approaches import (
    StackedBridgeApproach,
    _retaining_wall,
    shore_ground,
)
from .surface import close_surface
from .viaducts import SLAB_DEPTH

CONTACT_M = 5e-6
PAVEMENT_MESH_STEP_M = 1.2
EDGE_TRIM_M = 0.01


def _candidates(deck, features, contacts, extent):
    for name, axis, tags in features:
        if (
            name != "transportation"
            or id(axis) not in deck.carriageways
            or axis.geom_type != "LineString"
            or tags.get("class") not in GRADE_LIMITS
        ):
            continue
        for carried in (axis, shapely.reverse(axis)):
            xy = carried.coords[0]
            key = tags.get("layer", 1), tuple(np.round(xy, 6))
            ground = contacts.get(key)
            if (
                ground is not None
                and ground.road is not None
                and ground.junction
                and extent.covers(shapely.Point(xy))
            ):
                yield carried, carriageway_width(tags), ground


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
):
    main = approach.road
    overlap = substring(carried, min(carried.length, width + main.width), 0)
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
    arms = tuple(_landing_arms(main, approach.junction, junction, blocked, lower))
    if len(arms) != len(approach.junction):
        return None
    hub = junction.buffer(min(a.width for a in (*arms, main)) / 2, quad_segs=8)
    footprint = (
        shapely.union_all([strip, hub, *(route_area(a.axis, a.width) for a in arms)])
        .difference(deck.footprint)
        .difference(land_bed.buffer(CONTACT_M))
    )
    if (
        footprint.geom_type != "Polygon"
        or footprint.is_empty
        or footprint.intersects(blocked)
    ):
        return None
    width_sections = shapely.linestrings(
        sections[(station > 0) & (station < station[-1])]
    )
    if np.any(
        shapely.length(
            shapely.difference(
                width_sections, footprint.union(on_deck).buffer(CONTACT_M)
            )
        )
        > EDGE_TRIM_M
    ):
        return None
    anchors = tuple(_anchor(arm) for arm in arms)
    mouth = footprint.boundary.intersection(deck.footprint.boundary.buffer(CONTACT_M))
    if mouth.length < width - EDGE_TRIM_M:
        return None
    if _crossings(footprint, main, arms, lower, junction):
        return None
    ground = shore_ground(source, footprint, vertices, quads)
    try:
        top = patch_mesh(footprint, ground.height, np.zeros(2), PAVEMENT_MESH_STEP_M)
        xyz = top.vertices.copy()
        seam = shapely.dwithin(shapely.points(xyz[:, :2]), mouth, CONTACT_M)
        xyz[seam, 2] = deck.height(xyz[seam, :2])
        top = fit_bridge_surface(
            Mesh(xyz, top.triangles),
            (axis, *(a.axis for a in arms)),
            np.array([main.grade, *(a.grade for a in arms)]),
            (*anchors, mouth),
            (),
            (),
            ground,
            source,
            slab_depth=SLAB_DEPTH,
        )
        if top is None:
            return None
        solid = close_surface(top, SLAB_DEPTH)
    except ValueError:
        return None
    retaining = _retaining_wall(top, footprint, ground)
    openings = (*anchors, mouth)
    guards = _guard_runs(
        footprint, retaining, openings, blocked.union(land_bed).union(deck.footprint)
    )
    return on_deck, StackedBridgeApproach(
        footprint,
        footprint,
        footprint,
        openings,
        top,
        solid,
        retaining,
        replaced_surface=shapely.Polygon(),
        guard_runs=guards,
    )


def fit_viaduct_road_landings(
    source, rail_landings, viaducts, extent, blocked, vertices, quads
):
    if not rail_landings or not hasattr(source, "road_bridge_context"):
        return {}
    fitted = {}
    contacts, lower = source.road_bridge_context
    for deck in viaducts:
        rails = [rail for rail in rail_landings if rail.deck is deck]
        if not rails or deck.stack_spacing is not None or deck.shore_approaches:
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
        for axis, width, ground in _candidates(
            deck, source.viaduct_context, contacts, extent
        ):
            draft = _fit_landing(
                source,
                deck,
                axis,
                width,
                ground,
                reserved,
                deck_bed,
                land_bed,
                context,
                vertices,
                quads,
            )
            if draft is None:
                continue
            cap, landing = draft
            landings.append(landing)
            sweeps.append(cap)
            reserved = reserved.union(landing.footprint)
        if landings:
            caps = shapely.union_all(sweeps)
            fitted[id(deck)] = replace(
                deck,
                pavement=deck.pavement.union(caps),
                lane_space=deck.lane_space.union(caps),
                shore_approaches=tuple(landings),
            )
    return fitted
