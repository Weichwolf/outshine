"""Connect mapped rail forks to mixed-use viaduct tracks."""

from dataclasses import replace

import shapely
from shapely.ops import substring

from outshine.geometry.route_sections import PROFILE_SPACING_M
from outshine.terrain.ground_surface import route_area

from .elevated_rail import track_without_fork_stems
from .rail_bridge_forks import (
    bridge_fork_mouths,
    matches_fork_legs,
    seat_rail_bridge_fork,
)
from .rail_parameters import BALLAST_WIDTH
from .viaduct_rail_landings import _landing_products, _sweep_products


def connect_viaduct_forks(
    source,
    decks,
    landings,
    turnouts,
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
        return landings
    occupied = shapely.union_all(
        [blocked, *(a.land_bed for a in landings), *(f.footprint for f, _ in turnouts)]
    )
    resolved = list(landings)
    reach = BALLAST_WIDTH + PROFILE_SPACING_M
    for deck in decks:
        reservation = shapely.union_all(
            [deck.lane_space, *(area for _, area in deck.walks)]
        )
        support = deck.footprint.difference(reservation)
        for track in deck.tracks:
            if track.axis.length <= 2 * reach:
                continue
            candidates = []
            for axis in (track.axis, track.axis.reverse()):
                fork = mouths.get((deck.outline_layer, axis.coords[-1]))
                if fork is None or not matches_fork_legs(
                    fork, courses, source, track.recipe
                ):
                    continue
                stem = substring(axis, axis.length - reach, axis.length)
                contact = seat_rail_bridge_fork(
                    source,
                    deck,
                    track.axis,
                    stem,
                    fork,
                    courses,
                    graph,
                    extent,
                    occupied.union(
                        shapely.union_all([item.land_bed for _, item in candidates])
                    ),
                    height,
                    tunnels,
                    overpasses,
                    support=support,
                )
                if contact is not None:
                    candidates.append((stem, contact))
            if not candidates:
                continue
            stems, forks = zip(*candidates, strict=True)
            previous = [
                i
                for i, a in enumerate(resolved)
                if a.deck is deck and a.track == track.axis
            ]
            if len(previous) > 1 or (previous and len(stems) != 1):
                continue
            if previous:
                (index,) = previous
                landing = resolved[index]
                station = landing.rail_axis.project(shapely.Point(stems[0].coords[0]))
                prefix = replace(
                    landing,
                    rail_axis=substring(
                        landing.rail_axis, station, landing.rail_axis.length
                    ),
                )
                products = _landing_products((prefix,), track.recipe, extent)
                if products is None:
                    continue
                resolved[index] = replace(prefix, products=products)
            else:
                middle = track_without_fork_stems(track.axis, stems)
                if middle is None:
                    continue
                deck_bed = route_area(middle, BALLAST_WIDTH).intersection(support)
                products = _sweep_products(
                    middle, deck, track.recipe, extent, deck_bed, extent
                )
                if products is None:
                    continue
                first, *remaining = forks
                first = replace(
                    first,
                    deck_bed=first.deck_bed.union(deck_bed),
                    products=(*products, *first.products),
                )
                forks = (first, *remaining)
            resolved.extend(forks)
            occupied = occupied.union(
                shapely.union_all([a.land_bed for a in forks]), grid_size=1e-6
            )
    return tuple(resolved)
