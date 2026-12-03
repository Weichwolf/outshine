"""Seat an evidenced fork on a bridge stem and its approach formation."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M, RailFormation
from .rail_ballast import RailBallastAnchor
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M
from .route_tiles import geography
from .shared_rail import fit_anchored_ground_turnouts

if TYPE_CHECKING:
    from .elevated_rail import ElevatedRailDeck
    from .viaducts import Viaduct


@dataclass(frozen=True, slots=True)
class DeckRailFork:
    deck: "ElevatedRailDeck | Viaduct"
    track: shapely.LineString
    deck_bed: shapely.Geometry
    land_bed: shapely.Geometry
    formation: RailFormation
    products: tuple
    stem: shapely.LineString
    aliases: tuple[shapely.LineString, ...] = ()
    recovered_group: bool = False


def matches_fork_legs(fork, courses, source, recipe):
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


def seat_rail_bridge_fork(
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
    *,
    support,
    protected=None,
    recover_group=False,
):
    start, neighbour = np.asarray(stem.coords[:2])
    tangent = neighbour - start
    tangent /= np.linalg.norm(tangent)
    edge = (
        start + np.array([-1, 1])[:, None] * tangent[::-1] * [-1, 1] * BALLAST_WIDTH / 2
    )
    points = np.vstack((edge, edge - min(PROFILE_SPACING_M, stem.length) * tangent))
    support = support.buffer(RAIL_CONTACT_TOLERANCE_M)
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
    if protected is not None:
        free = free.union(protected, grid_size=1e-6)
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
        recover_group=recover_group,
    )
    if product is None:
        return None
    formation, hardware = product.product()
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
        deck_hardware=((id(deck), track),),
    )
    return DeckRailFork(
        deck,
        track,
        deck_bed,
        ground,
        formation,
        hardware,
        stem,
        recovered_group=product.recovered_group,
    )


def bridge_fork_mouths(source, graph):
    return {
        (
            fork.structure.domain[1],
            tuple(source.metric(*geography(fork.ground.point))[0]),
        ): fork
        for fork in getattr(graph, "rail_bridge_forks", ())
    }
