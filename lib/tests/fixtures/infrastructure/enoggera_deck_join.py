"""Replay a replacement for the discontinuous upper Enoggera motorway join."""

from itertools import chain

import shapely
from outshine.architecture.transport.road_deck_joints import road_deck_joints
from outshine.architecture.transport.road_deck_transition import plan_deck_transition
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
)
from outshine.terrain.ground_surface import (
    at_grade_width,
    route_area,
)
from outshine.world.road_deck_repairs import measure_deck_transition


def enoggera_deck_join(source, decks, design, radius, floor, replaced):
    joints = road_deck_joints(
        source.transport_graph,
        chain(source.features, source.viaduct_context),
        decks,
        source.metric,
        shapely.box(-radius, -radius, radius, radius),
    )
    if len(joints) != 1:
        raise ValueError(
            f"Expected one unambiguous deck joint in the review, found {len(joints)}"
        )
    joint = joints[0]
    approaches = joint.departure, joint.arrival
    evidence = [
        [approach.deck.outline_id, approach.source_way] for approach in approaches
    ]
    if evidence != design["expected_evidence"]:
        raise ValueError(f"The directed deck joint changed: {evidence}")
    occupied = shapely.union_all(
        [
            deck.footprint
            for deck in decks
            if deck is not approaches[0].deck
            and deck is not approaches[1].deck
            and deck.footprint != replaced
        ]
    )
    reservations = shapely.union_all(
        [
            route_area(line, width).buffer(1)
            for line, tags in source.road_bridge_context[1]
            if (width := at_grade_width(tags))
        ]
    )
    transition = plan_deck_transition(
        joint,
        design["pavement_width_m"],
        shapely.box(-radius, -radius, radius, radius),
        ((floor, DEFAULT_ROAD_CLEARANCE_M + design["headroom_allowance_m"]),),
        occupied,
        reservations,
    )
    if transition is None:
        raise ValueError("No deck transition fits the bounded setback search")
    return (
        transition.replace_decks(decks),
        transition.connection,
        {
            "setbacks_m": transition.setbacks_m,
            "vertical_adjustment_m": transition.vertical_adjustment_m,
            "tested_pairs": transition.tested_pairs,
        },
    )


def measure_deck_join(world, connection, required_width):
    report = measure_deck_transition(world, connection, required_width)
    if report["minimum_road_clearance_m"] is None:
        raise ValueError("The replay must exercise the lower roads")
    return report
