"""Seat an evidenced fork on a bridge stem and its approach formation."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygons
from outshine.geometry.sampling import SurfaceSampler

from .bridge_passages import PROFILE_SPACING_M
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M, RailFormation
from .rail_ballast import RailBallastAnchor
from .rail_deck_turnouts import DeckRailTurnout
from .rail_fork_handoffs import RailForkHandoff, fit_rail_fork_handoff
from .rail_hardware import rail_foot_reach
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_switch_hardware import DEFAULT_RECIPE, plan_switch_hardware, switch_meshes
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
    handoff: RailForkHandoff | None = None
    retained_ground: tuple[tuple[RailFormation, tuple], ...] = ()
    crossover: DeckRailTurnout | None = None


def _crossover_pose(fork, layout, previous):
    if fork.crossover is None:
        return ()
    carried = fork.crossover.turnout
    mouths = tuple(
        shapely.Point(axis.coords[-1]) for axis in (carried.main, carried.branch)
    )
    covered = [False, False]
    for formation, _ in previous:
        if formation.gauge_m != fork.formation.gauge_m:
            continue
        for axis in formation.running_axes or (
            shapely.LineString(formation.centreline),
        ):
            for i, point in enumerate(mouths):
                covered[i] |= axis.boundary.dwithin(point, RAIL_CONTACT_TOLERANCE_M)
    if covered[0] == covered[1]:
        return ()
    mouth = mouths[int(covered[1])]
    for i, switch in enumerate(layout.turnouts):
        if switch.main.coords[0] != carried.main.coords[0]:
            continue
        matches = tuple(
            axis.dwithin(mouth, RAIL_CONTACT_TOLERANCE_M)
            for axis in (switch.main, switch.branch)
        )
        if matches[0] != matches[1]:
            return ((i, matches[1]),)
    return ()


def retune_fork_to_ground_routes(fork, gaps, *, previous=()):
    full = fork.handoff.formation
    layout = full.layout
    if layout is None or not layout.turnouts:
        return None
    crossover = _crossover_pose(fork, layout, previous)
    if not gaps:
        if not crossover:
            return None
        ((index, branch),) = crossover
        switch = layout.turnouts[index]
        if (switch.branch if branch else switch.main) in fork.formation.running_axes:
            return None
    corridors = shapely.union_all(
        shapely.buffer(gaps, ALIGNMENT_ALLOWANCE_M, cap_style="flat")
    )
    required = list(crossover)
    for i, turn in enumerate(layout.turnouts):
        main_only = turn.main.difference(turn.branch.buffer(ALIGNMENT_ALLOWANCE_M))
        branch_only = turn.branch.difference(turn.main.buffer(ALIGNMENT_ALLOWANCE_M))
        main = main_only.intersection(corridors).length >= BALLAST_WIDTH
        branch = branch_only.intersection(corridors).length >= BALLAST_WIDTH
        if main != branch:
            required.append((i, branch))
    if not required:
        return None
    hardware = plan_switch_hardware(
        layout,
        layout.axes,
        full.footprint,
        DEFAULT_RECIPE,
        required_positions=required,
    )
    if hardware is None:
        return None
    axes = (
        *layout.fixed_axes,
        *(
            turn.branch if branch else turn.main
            for turn, branch in zip(layout.turnouts, hardware.positions, strict=True)
        ),
    )
    if axes == fork.formation.running_axes:
        return None
    return replace(
        fork,
        formation=replace(fork.formation, running_axes=axes),
        products=switch_meshes(hardware, layout, full.footprint, full.surface.mesh),
    )


def extend_fork_approach(fork, previous, height, tunnels, overpasses):
    result = fit_rail_fork_handoff(
        fork.handoff,
        previous,
        height,
        tunnels,
        tuple(above for above in overpasses if above is not fork.deck),
        deck=fork.deck.footprint,
        deck_height=fork.deck.height,
    )
    if result is None:
        return None
    bed, tails = result
    seated = _seated_formation(bed.formation, fork.deck.footprint, fork.handoff.support)
    if seated is None:
        return None
    deck_bed, land = seated
    kept = list(tails)
    bearing = shapely.union_all(
        [
            bed.hardware.sleepers.buffer(RAIL_CONTACT_TOLERANCE_M),
            *shapely.buffer(
                bed.layout.axes,
                rail_foot_reach(land.gauge_m) + RAIL_CONTACT_TOLERANCE_M,
                cap_style="flat",
                join_style="mitre",
            ),
        ]
    )
    ground = land.footprint
    for formation, products in previous:
        if formation.running_axes or formation.deck_hardware:
            continue
        if not formation.footprint.intersects(ground):
            continue
        shared = formation.footprint.intersection(ground)
        if (
            shared.area <= 1e-6
            or bearing.intersects(shared)
            or any(
                formation.footprint.intersection(tail.footprint).area > 1e-6
                for tail, _ in kept
            )
            or formation.footprint.intersection(deck_bed).area > 1e-6
        ):
            continue
        room = ground.difference(shared, grid_size=1e-6)
        if room.geom_type == "Polygon":
            ground = room
            kept.append((formation, products))
    _, hardware = bed.product()
    return replace(
        fork,
        deck_bed=deck_bed,
        land_bed=ground,
        formation=replace(
            land, footprint=ground, deck_hardware=fork.formation.deck_hardware
        ),
        products=hardware,
        handoff=replace(fork.handoff, formation=bed.formation),
        retained_ground=tuple(kept),
    )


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
    crossover=None,
    check_ground=False,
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
    if crossover is not None:
        strip = strip.union(
            crossover.footprint.buffer(BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M)
        )
    free = occupied.difference(strip.intersection(support), grid_size=1e-6)
    if protected is not None:
        free = shapely.union_all(
            [*polygons(free), *polygons(protected)], grid_size=1e-6
        )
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
    if crossover is not None:
        paths = next(
            (
                turn
                for turn in product.layout.turnouts
                if turn.main.coords[0] == crossover.turnout.main.coords[0]
            ),
            None,
        )
        if paths is None or not shapely.union_all((paths.main, paths.branch)).buffer(
            ALIGNMENT_ALLOWANCE_M
        ).covers(
            shapely.MultiLineString((crossover.turnout.main, crossover.turnout.branch))
        ):
            return None
    seated = _seated_formation(product.formation, deck.footprint, support)
    if seated is None:
        return None
    deck_bed, land = seated
    _, hardware = product.product()
    owners = (track,) if crossover is None else (track, crossover.track)
    return DeckRailFork(
        deck,
        track,
        deck_bed,
        land.footprint,
        replace(land, deck_hardware=tuple((id(deck), owner) for owner in owners)),
        hardware,
        stem,
        handoff=RailForkHandoff(product.formation, anchor, free, extent, support)
        if product.recovered_group or crossover is not None or check_ground
        else None,
        crossover=crossover,
    )


def _seated_formation(formation, deck, support):
    deck_bed = formation.footprint.intersection(deck, grid_size=1e-6)
    if not support.covers(deck_bed):
        return None
    ground = formation.footprint.difference(deck, grid_size=1e-6)
    if ground.geom_type != "Polygon" or ground.is_empty:
        return None
    seam = ground.boundary.intersection(deck.boundary.buffer(RAIL_CONTACT_TOLERANCE_M))
    return deck_bed, replace(
        formation,
        footprint=ground,
        open_ends=(*shapely.get_parts(seam), *formation.open_ends[1:]),
        layout=None,
    )


def bridge_fork_mouths(source, graph):
    return {
        (
            fork.structure.domain[1],
            tuple(source.metric(*geography(fork.ground.point))[0]),
        ): fork
        for fork in getattr(graph, "rail_bridge_forks", ())
    }
