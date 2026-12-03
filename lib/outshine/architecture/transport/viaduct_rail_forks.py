"""Fit a mapped rail switch whose common stem lies on a viaduct."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import route_area

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M, RailFormation
from .rail_ballast import RailBallastAnchor
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M
from .route_tiles import geography
from .shared_rail import fit_anchored_ground_turnouts
from .viaduct_rail_landings import _landing_products, _sweep_products
from .viaducts import Viaduct


@dataclass(frozen=True, slots=True)
class ViaductRailFork:
    deck: Viaduct
    track: shapely.LineString
    deck_bed: shapely.Geometry
    land_bed: shapely.Geometry
    formation: RailFormation
    products: tuple


def _matches_ground_legs(fork, courses, source, recipe):
    legs = []
    for nodes, axis in courses:
        if nodes[0] == fork.ground:
            legs.append(axis)
        elif nodes[-1] == fork.ground:
            legs.append(axis.reverse())
    if len(legs) != 2:
        return False
    for axis in legs:
        design = source.rail_design_for(axis)
        if design is None or design.track != recipe:
            return False
    peers = source.metric(*np.asarray([geography(p) for p in fork.ground_spokes]).T)
    start = np.asarray(legs[0].coords[0])
    rays = shapely.linestrings(
        np.stack((np.broadcast_to(start, peers.shape), peers), axis=1)
    )
    approach = shapely.buffer(rays, RAIL_CONTACT_TOLERANCE_M)
    probes = [substring(axis, 0, min(axis.length, PROFILE_SPACING_M)) for axis in legs]
    return (
        shapely.covers(approach, probes).all()
        or shapely.covers(approach, probes[::-1]).all()
    )


def _seat_fork(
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
):
    start, neighbour = np.asarray(stem.coords[:2])
    tangent = neighbour - start
    tangent /= np.linalg.norm(tangent)
    edge = (
        start + np.array([-1, 1])[:, None] * tangent[::-1] * [-1, 1] * BALLAST_WIDTH / 2
    )
    points = np.vstack((edge, edge - min(PROFILE_SPACING_M, stem.length) * tangent))
    reservation = shapely.union_all(
        [deck.lane_space, *(area for _, area in deck.walks)]
    )
    support = deck.footprint.difference(reservation).buffer(RAIL_CONTACT_TOLERANCE_M)
    if not support.covers(shapely.Polygon(points[[0, 1, 3, 2]])):
        return None

    def carried_height(xy):
        return deck.height(xy) + BALLAST_DEPTH

    reference = SurfaceSampler(
        Mesh(np.c_[points, carried_height(points)], [[0, 1, 3], [0, 3, 2]]),
        xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M,
    )
    anchor = RailBallastAnchor(stem, shapely.LineString(edge), reference)
    strip = stem.buffer(BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M, cap_style="square")
    free = occupied.difference(strip.intersection(support), grid_size=1e-6)
    courses = (*courses, ((replace(fork.ground, cut=()), fork.ground), stem))
    product = fit_anchored_ground_turnouts(
        courses,
        graph,
        extent,
        free,
        height,
        tunnels,
        tuple(above for above in overpasses if above is not deck),
        anchor,
        source.rail_design_for,
        fixed_deck=(deck.footprint, carried_height),
    )
    if product is None:
        return None
    formation, hardware = product
    deck_bed = formation.footprint.intersection(deck.footprint, grid_size=1e-6)
    if not support.covers(deck_bed):
        return None
    ground = formation.footprint.difference(deck.footprint, grid_size=1e-6)
    if ground.geom_type != "Polygon" or ground.is_empty:
        return None
    seam = ground.boundary.intersection(
        deck.footprint.boundary.buffer(RAIL_CONTACT_TOLERANCE_M)
    )
    formation = replace(
        formation,
        footprint=ground,
        open_ends=tuple(shapely.get_parts(seam)),
        layout=None,
        deck_hardware=((id(deck), track.axis),),
    )
    return ViaductRailFork(deck, track.axis, deck_bed, ground, formation, hardware)


def _track_without_fork_stems(track, stems):
    first, last = 0.0, track.length
    for stem in stems:
        station = track.project(shapely.Point(stem.coords[0]))
        if stem.coords[-1] == track.coords[0]:
            first = station
        else:
            last = station
    return substring(track, first, last) if first < last else None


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
    mapped = getattr(graph, "rail_bridge_forks", ())
    if not mapped:
        return landings
    mouths = {
        (
            fork.structure.domain[1],
            tuple(source.metric(*geography(fork.ground.point))[0]),
        ): fork
        for fork in mapped
    }
    occupied = shapely.union_all(
        [blocked, *(a.land_bed for a in landings), *(f.footprint for f, _ in turnouts)]
    )
    resolved = list(landings)
    reach = BALLAST_WIDTH + PROFILE_SPACING_M
    for deck in decks:
        for track in deck.tracks:
            if track.axis.length <= 2 * reach:
                continue
            candidates = []
            for axis in (track.axis, track.axis.reverse()):
                fork = mouths.get((deck.outline_layer, axis.coords[-1]))
                if fork is None or not _matches_ground_legs(
                    fork, courses, source, track.recipe
                ):
                    continue
                stem = substring(axis, axis.length - reach, axis.length)
                contact = _seat_fork(
                    source,
                    deck,
                    track,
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
                middle = _track_without_fork_stems(track.axis, stems)
                if middle is None:
                    continue
                deck_bed = route_area(middle, BALLAST_WIDTH).intersection(
                    deck.footprint
                )
                deck_bed = deck_bed.difference(
                    shapely.union_all(
                        [deck.lane_space, *(area for _, area in deck.walks)]
                    )
                )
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
