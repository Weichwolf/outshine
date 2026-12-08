"""Mount a fitted motorway transition only if the emitted scene preserves its contacts."""

from dataclasses import replace
from itertools import chain

import numpy as np
import shapely

from outshine.architecture.transport.bridge_approaches import DESIGN_TIE_IN_M
from outshine.architecture.transport.road_bridge_networks import CHANNEL_CLEARANCE_M
from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.architecture.transport.road_deck_joints import road_deck_joints
from outshine.architecture.transport.road_deck_profiles import retained_deck_is_lower
from outshine.architecture.transport.road_deck_transition import plan_deck_transition
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_tiles import geography
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    LOWER_CLEARANCE,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    has_matching_surface,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

from .road_overpass_replacements import RAIL_HEADROOM_M, _emitted_soffit, _surface

HEADROOM_ALLOWANCE_M = 0.03


def _lower_surfaces(world, area, *, fitted_only=False):
    rows = [
        *(
            (name, DEFAULT_ROAD_CLEARANCE_M, True)
            for name in sorted(CARRIAGEWAY_MATERIALS)
        ),
        ("sidewalk", LOWER_CLEARANCE["path"], False),
        ("unpaved path", LOWER_CLEARANCE["path"], False),
        ("rail ballast", RAIL_HEADROOM_M, False),
        ("water", CHANNEL_CLEARANCE_M, False),
    ]
    for material, clearance, at_grade in rows:
        floor, domain = _surface(
            world, material, area, at_grade=at_grade, fitted_only=fitted_only
        )
        if floor is not None and not domain.is_empty:
            yield material, floor, domain, clearance


def _approaches_for(transition, approaches):
    originals = transition.joint.departure.deck, transition.joint.arrival.deck
    revised = {
        id(old): terminal.deck
        for old, terminal in zip(originals, transition.terminals, strict=True)
    }
    result = []
    for approach in approaches:
        deck = revised.get(id(approach.span))
        if deck is not None:
            if not deck.footprint.buffer(CONTACT_TOLERANCE_M).covers(
                approach.deck_contact
            ):
                return None
            approach = replace(approach, span=deck)
        result.append(approach)
    return tuple(result)


def motorway_deck_repair(source, world, decks, approaches, radius):
    graph = getattr(source, "transport_graph", None)
    if graph is None or not getattr(graph, "bridge_joints", ()):
        return None
    extent = shapely.box(-radius, -radius, radius, radius)
    joints = road_deck_joints(
        graph,
        chain(source.features, source.viaduct_context),
        decks,
        source.metric,
        extent,
    )
    repaired = {
        (network.outline_layer, network.outline)
        for network in world.architecture.bridge_networks
        if network.outline is not None
    }
    retained_decks = tuple(
        deck
        for deck in world.architecture.bridge_networks
        if deck.road_material in CARRIAGEWAY_MATERIALS
    )
    blocked_decks = (
        *(
            deck
            for deck in world.architecture.bridge_networks
            if deck.road_material not in CARRIAGEWAY_MATERIALS
        ),
        *world.architecture.road_bridges,
    )
    for joint in joints:
        parents = joint.departure, joint.arrival
        if any(
            p.kind != "motorway" or (p.deck.outline_layer, p.deck.footprint) in repaired
            for p in parents
        ):
            continue
        origin = shapely.Point(source.metric(*geography(joint.source_point))[0])
        around = origin.buffer(4 * DESIGN_TIE_IN_M).intersection(extent)
        floors = tuple(_lower_surfaces(world, around))
        exclusions = shapely.union_all(
            [
                *(domain for _, _, domain, _ in floors),
                *(
                    route_area(line, width).buffer(1)
                    for line, tags in source.road_bridge_context[1]
                    if (width := at_grade_width(tags)) and line.intersects(around)
                ),
            ]
        )
        occupied = shapely.union_all(
            [
                *world.architecture.building_footprints,
                *(
                    deck.footprint
                    for deck in decks
                    if deck is not parents[0].deck
                    and deck is not parents[1].deck
                    and (deck.outline_layer, deck.footprint) not in repaired
                ),
                *(deck.footprint for deck in blocked_decks),
            ]
        )
        transition = plan_deck_transition(
            joint,
            max(p.width for p in parents),
            extent,
            tuple((floor, gap + HEADROOM_ALLOWANCE_M) for _, floor, _, gap in floors),
            occupied,
            exclusions,
            retained_decks=tuple(
                deck for deck in retained_decks if around.intersects(deck.footprint)
            ),
            road_clearance=DEFAULT_ROAD_CLEARANCE_M + HEADROOM_ALLOWANCE_M,
        )
        if transition is None:
            continue
        revised_approaches = _approaches_for(transition, approaches)
        if revised_approaches is not None:
            return transition, revised_approaches
    return None


def accepts_deck_transition(transition, before, after):
    if not any(
        network is transition.connection.road
        for network in after.architecture.bridge_networks
    ):
        return False
    try:
        measure_deck_transition(after, transition.connection, transition.width)
    except ValueError:
        return False
    area = shapely.union_all(
        [
            transition.connection.road.footprint,
            *(terminal.retired for terminal in transition.terminals),
        ]
    )
    retained = {
        material: domain for material, _, domain, _ in _lower_surfaces(after, area)
    }
    return all(
        material in retained
        and domain.difference(retained[material].buffer(PAVEMENT_SEAM_M)).area
        <= CONTACT_TOLERANCE_M
        for material, _, domain, _ in _lower_surfaces(before, area)
    )


def publish_deck_transition(world, transition):
    world.architecture.road_deck_transitions = (transition,)
    gaps = world.architecture.road_deck_end_gaps
    if gaps:
        replaced = {
            (way, level): section.buffer(PAVEMENT_SEAM_M)
            for way, level, section in transition.connection.replaced_source_sections
        }
        world.architecture.road_deck_end_gaps = tuple(
            gap
            for gap in gaps
            if (section := replaced.get((gap.source_way, gap.layer))) is None
            or not section.covers(gap.fragment)
        )


def keeps_deck_headroom(world, road, swept):
    for material, underside in (
        ("bridge deck", False),
        ("bridge deck", True),
        ("bridge metal", False),
    ):
        obstacle, domain = _surface(world, material, swept, underside=underside)
        if obstacle is None:
            continue
        xy, a, b = surface_overlay(road.top, obstacle, domain)
        if not len(a):
            continue
        separation = face_height(obstacle, b, xy) - face_height(road.top, a, xy)
        pairs, owners = np.unique(np.c_[a, b], axis=0, return_inverse=True)
        low = np.full(len(pairs), np.inf)
        high = np.full(len(pairs), -np.inf)
        np.minimum.at(low, owners, separation)
        np.maximum.at(high, owners, separation)
        if np.any((high > PAVEMENT_SEAM_M) & (low < DEFAULT_ROAD_CLEARANCE_M)):
            return False
    return True


def _retained_deck_patch(
    world, record, material, expected, overlap, *, underside=False
):
    section = record.faces.get(material)
    if material not in world or section is None:
        raise ValueError("The crossing has no emitted retained deck surface")
    vertices, faces = map(np.asarray, world[material])
    surface, _ = _surface(
        {material: (vertices, faces[section])}, material, overlap, underside=underside
    )
    if surface is None or not has_matching_surface(
        surface, expected, overlap, PAVEMENT_SEAM_M
    ):
        raise ValueError("The crossing loses part of a retained road deck")
    return surface


def _deck_clearances(world, road, pavement, soffit, swept):
    for record in world.road_bridge_surfaces:
        deck = record.network
        if deck is road or deck.road_material not in CARRIAGEWAY_MATERIALS:
            continue
        overlap = road.footprint.intersection(deck.footprint)
        if overlap.area <= CONTACT_TOLERANCE_M**2:
            continue
        below = retained_deck_is_lower(road.top, deck.top, overlap)
        retained = _retained_deck_patch(
            world, record, deck.road_material, deck.top, overlap
        )
        if below:
            yield _minimum_clearance(soffit, retained, overlap), True
            continue
        if any(pier.intersects(swept) for pier in record.piers):
            raise ValueError("A retained pier blocks the transition")
        ceiling = _retained_deck_patch(
            world,
            record,
            "bridge deck",
            Mesh(deck.top.vertices - [0, 0, SLAB_DEPTH], deck.top.triangles),
            overlap,
            underside=True,
        )
        yield _minimum_clearance(ceiling, pavement, overlap), False


def _minimum_clearance(ceiling, floor, domain):
    xy, a, b = surface_overlay(ceiling, floor, domain)
    return float(
        (face_height(ceiling, a, xy) - face_height(floor, b, xy)).min(initial=np.inf)
    )


def measure_deck_transition(world, connection, required_width):
    if "road" not in world or "bridge deck" not in world:
        raise ValueError("The transition must emit pavement and deck structure")
    road = connection.road
    (axis,) = road.axes
    pavement = indexed_surface_elevations(world["road"])
    structure = indexed_surface_elevations(world["bridge deck"])
    stations = np.linspace(
        0.001, axis.length - 0.001, 1 + int(np.ceil(axis.length / 0.1))
    )
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    design = road.height(xy)
    height = pavement(xy, ceiling=design + PAVEMENT_SEAM_M)
    if not np.allclose(height, design, atol=PAVEMENT_SEAM_M, rtol=0):
        raise ValueError("The emitted deck does not carry the motorway course")
    grade = np.max(abs(np.diff(height) / np.diff(stations)))
    if grade > GRADE_LIMITS["motorway"]:
        raise ValueError("The emitted deck exceeds the motorway grade")

    maximum_step = 0.0
    for edge, centre in zip(
        road.deck_seams, (axis.coords[0], axis.coords[-1]), strict=True
    ):
        station = shapely.line_locate_point(edge, shapely.Point(centre))
        lane = station + np.linspace(-required_width / 2, required_width / 2, 65)
        if lane[0] < 0 or lane[-1] > edge.length:
            raise ValueError("The abutment cannot fit the required pavement width")
        offsets = np.linspace(0.03, 0.97, 65) * edge.length
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(edge, np.r_[lane, offsets])
        )
        dx, dy = np.asarray(edge.coords)[-1] - edge.coords[0]
        step = 0.001 * np.array([-dy, dx]) / np.hypot(dx, dy)
        if shapely.contains_xy(road.footprint, *(np.asarray(centre) + step)):
            step = -step
        before = road.height(xy - step)
        after = pavement(xy + step, ceiling=before + PAVEMENT_SEAM_M)
        deck = structure(xy[65:] + step, ceiling=before[65:] + PAVEMENT_SEAM_M)
        after[65:] = np.maximum(after[65:], deck)
        if not np.allclose(before, after, atol=PAVEMENT_SEAM_M, rtol=0):
            raise ValueError("A deck seam loses usable pavement or structural contact")
        maximum_step = max(maximum_step, float(np.max(abs(before - after))))

    soffit = _emitted_soffit(world, road)
    if soffit is None or not has_matching_surface(
        soffit,
        Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles),
        road.footprint,
        PAVEMENT_SEAM_M,
    ):
        raise ValueError("The transition must emit its complete soffit")
    record = next(item for item in world.road_bridge_surfaces if item.network is road)
    emitted = _retained_deck_patch(
        world, record, road.road_material, road.top, road.footprint
    )
    swept = route_area(axis, required_width)
    lower_road, upper_road = np.inf, np.inf
    for material, floor, domain, gap in _lower_surfaces(world, road.footprint):
        clearance = _minimum_clearance(soffit, floor, domain)
        if clearance < gap - CONTACT_TOLERANCE_M:
            raise ValueError(f"The emitted ramp does not clear {material}")
        if material == "road":
            lower_road = min(lower_road, clearance)
    for clearance, below in _deck_clearances(world, road, emitted, soffit, swept):
        if clearance < DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M:
            raise ValueError(
                "The emitted ramp has insufficient clearance at a retained deck"
            )
        if below:
            lower_road = min(lower_road, clearance)
        else:
            upper_road = min(upper_road, clearance)
    if not keeps_deck_headroom(world, road, swept):
        raise ValueError("A bridge surface intrudes into the new ramp's usable width")
    return {
        "length_m": axis.length,
        "pavement_probes": len(stations),
        "maximum_grade": float(grade),
        "maximum_seam_step_m": maximum_step,
        "minimum_road_clearance_m": lower_road if np.isfinite(lower_road) else None,
        "minimum_overhead_road_clearance_m": upper_road
        if np.isfinite(upper_road)
        else None,
    }
