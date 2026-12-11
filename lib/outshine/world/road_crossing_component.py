"""Resolve assembled road contact owners for a coupled crossing fit."""

from collections import defaultdict

import shapely

from outshine.architecture.transport.crossing_profiles import ProfileJoin
from outshine.architecture.transport.road_profile_contacts import (
    affected_road_contacts,
    road_span_joins,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M


def _deck_joins(contacts, decks, first_deck):
    candidates = defaultdict(list)
    for owner, deck in enumerate(decks, first_deck):
        candidates[deck.outline_id, deck.outline_layer].append((owner, deck))
    for owner, connections in enumerate(contacts):
        for connection in connections:
            matches = [
                target
                for target, deck in candidates[
                    connection.outline_id, connection.outline_layer
                ]
                if connection.matches_deck(deck)
            ]
            if len(matches) != 1:
                continue
            for edge in shapely.get_parts(connection.edge):
                if edge.geom_type == "LineString" and edge.length > CONTACT_TOLERANCE_M:
                    yield ProfileJoin(owner, matches[0], edge)


def road_crossing_component(layout, connections, decks, adjustable):
    """Index the new layout first, then installed connections and viaducts."""
    footprints = (
        layout.footprint,
        *(connection.road.footprint for connection in connections),
        *(deck.footprint for deck in decks),
    )
    deck_contacts = (
        tuple(contact for _, contact in layout.deck_joins),
        *(connection.contacts for connection in connections),
    )
    joins = (
        *_deck_joins(deck_contacts, decks, len(connections) + 1),
        *road_span_joins(
            (layout.span_seams, *(item.span_seams for item in connections))
        ),
    )
    return affected_road_contacts(footprints, joins, 0, adjustable)
