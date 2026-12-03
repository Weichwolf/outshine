"""Connect elevated railway tracks to their mapped ground forks."""

from dataclasses import replace

import shapely
from shapely.ops import substring

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M
from .rail_bridge_forks import (
    bridge_fork_mouths,
    matches_fork_legs,
    seat_rail_bridge_fork,
)
from .rail_parameters import BALLAST_WIDTH
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M


def _coincident_deck_tracks(deck, track, approaches, mouths):
    band = track.buffer(ALIGNMENT_ALLOWANCE_M)
    recipe = deck.track_recipe(track)
    return tuple(
        other
        for other in deck.tracks
        if other != track
        and deck.track_recipe(other) == recipe
        and not track.boundary.intersection(other.boundary).is_empty
        and band.covers(other)
        and all((other, end) not in approaches for end in (0, -1))
        and all(
            (level, end) not in mouths
            for level, _ in deck.layer_footprints
            for end in (other.coords[0], other.coords[-1])
        )
    )


def connect_elevated_rail_forks(
    source,
    decks,
    approaches,
    courses,
    graph,
    extent,
    blocked,
    height,
    tunnels,
    overpasses,
):
    mouths = bridge_fork_mouths(source, graph)
    if not mouths:
        return ()
    occupied = shapely.union_all([blocked, *(deck.footprint for deck in decks)])
    reach = BALLAST_WIDTH + PROFILE_SPACING_M
    found = []
    for deck in decks:
        if deck.mode != "rail":
            continue
        other_decks = shapely.union_all(
            [other.footprint for other in decks if other is not deck]
        )
        for track in deck.tracks:
            if track.length <= 2 * reach:
                continue
            recipe = deck.track_recipe(track)
            for end, axis in ((-1, track), (0, track.reverse())):
                if (track, end) in approaches:
                    continue
                tip = shapely.Point(axis.coords[-1])
                options = [
                    mouths[level, tip.coords[0]]
                    for level, area in deck.layer_footprints
                    if (level, tip.coords[0]) in mouths
                    and area.dwithin(tip, RAIL_CONTACT_TOLERANCE_M)
                ]
                if len(options) != 1:
                    continue
                (fork,) = options
                if not matches_fork_legs(fork, courses, source, recipe):
                    continue
                aliases = _coincident_deck_tracks(deck, track, approaches, mouths)
                protected = shapely.union_all(
                    [
                        other_decks,
                        *(
                            line.buffer(
                                deck.track_recipe(line).sleeper_length_m / 2,
                                cap_style="flat",
                                join_style="mitre",
                            )
                            for line in deck.tracks
                            if line != track and line not in aliases
                        ),
                    ]
                )
                stem = substring(axis, axis.length - reach, axis.length)
                product = seat_rail_bridge_fork(
                    source,
                    deck,
                    track,
                    stem,
                    fork,
                    courses,
                    graph,
                    extent,
                    occupied,
                    height,
                    tunnels,
                    overpasses,
                    support=deck.footprint,
                    protected=protected,
                )
                if product is not None:
                    if aliases:
                        formation = replace(
                            product.formation,
                            deck_hardware=(
                                *product.formation.deck_hardware,
                                *((id(deck), a) for a in aliases),
                            ),
                        )
                        product = replace(product, formation=formation, aliases=aliases)
                    found.append(product)
                    occupied = occupied.union(product.land_bed, grid_size=1e-6)
    return tuple(found)
