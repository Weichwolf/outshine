"""Fit a rail crossing supported by both a deck and the adjoining ground."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.geometry.sampling import SurfaceSampler

from .elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_approaches import RAIL_CONTACT_TOLERANCE_M, RailFormation
from .rail_ballast import fit_shared_ballast
from .rail_switch_hardware import (
    DEFAULT_RECIPE,
    GRID_M,
    plan_switch_hardware,
    switch_meshes,
)
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M, TrackLayout
from .tram_rails import RAIL_HEAD_WIDTH_M, track_strips


def _deck_tails(decks, reserved_tracks):
    tails = {}
    for deck in decks:
        if deck.mode != "rail":
            continue
        for track in deck.tracks:
            if (track, 0) in reserved_tracks or (track, -1) in reserved_tracks:
                continue
            for incoming in (track, shapely.reverse(track)):
                tails.setdefault(incoming.coords[-1], []).append(
                    (deck, track, incoming)
                )
    return tails


def fit_deck_crossing(
    outline,
    layout,
    decks,
    extent,
    height,
    tunnels,
    overpasses,
    reserved_tracks,
    *,
    joint_layout=None,
    blocked=None,
    occupied=None,
):
    tails = _deck_tails(decks, reserved_tracks)
    carried = []
    outer = extent.boundary

    def extend(axis):
        for reverse in (False, True):
            ground = shapely.reverse(axis) if reverse else axis
            options = tails.get(ground.coords[0], ())
            if len(options) != 1:
                continue
            deck, track, incoming = options[0]
            start = np.asarray(ground.coords[0])
            before = start - incoming.coords[-2]
            after = np.asarray(ground.coords[1]) - start
            direction_error = np.linalg.norm(
                before / np.linalg.norm(before) - after / np.linalg.norm(after)
            )
            if direction_error * BALLAST_WIDTH > RAIL_CONTACT_TOLERANCE_M:
                continue
            joined = shapely.LineString([*incoming.coords[:-1], *ground.coords])
            if not joined.is_simple:
                continue
            at_crop = shapely.dwithin(
                outer, shapely.Point(incoming.coords[0]), RAIL_CONTACT_TOLERANCE_M
            )
            carried.append((deck, track, start, at_crop))
            return shapely.reverse(joined) if reverse else joined
        return axis

    combined = replace(
        layout,
        diamonds=tuple(
            replace(diamond, axes=tuple(map(extend, diamond.axes)))
            for diamond in layout.diamonds
        ),
    )
    if not carried or len({id(deck) for deck, _, _, _ in carried}) != 1:
        return None
    deck = carried[0][0]
    product = None
    if all(at_crop for _, _, _, at_crop in carried):
        product = _fit_formation(
            outline,
            combined,
            deck,
            tuple(track for _, track, _, _ in carried),
            height,
            tunnels,
            overpasses,
            np.asarray([point for _, _, point, _ in carried]),
            layout,
        )
    if product is not None or joint_layout is None:
        return product
    return _fit_joint_component(
        outline,
        deck,
        joint_layout(),
        extent,
        blocked,
        occupied,
        height,
        tunnels,
        overpasses,
        reserved_tracks,
    )


def _ballast_outline(axes):
    return shapely.union_all(
        shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"),
        grid_size=GRID_M,
    )


def _local_axis(axis, extent):
    part = axis.intersection(extent)
    return part if part.geom_type == "LineString" and part.length > GRID_M else None


def _component_layout(network, extent, seed):
    ordinary = []
    for axis in network.ordinary:
        if (
            shapely.dwithin(axis, seed, BALLAST_WIDTH / 2)
            and (part := _local_axis(axis, extent)) is not None
        ):
            ordinary.append(part)
    turnouts = []
    for turn in network.turnouts:
        if any(
            shapely.dwithin(axis, seed, BALLAST_WIDTH / 2)
            for axis in (turn.main, turn.branch)
        ):
            main = _local_axis(turn.main, extent)
            branch = _local_axis(turn.branch, extent)
            if main is not None and branch is not None:
                turnouts.append(replace(turn, main=main, branch=branch))
    diamonds = []
    for diamond in network.diamonds:
        a, b = diamond.axes
        if not shapely.dwithin(a.intersection(b), seed, BALLAST_WIDTH / 2):
            continue
        axes = tuple(_local_axis(axis, extent) for axis in diamond.axes)
        if all(axis is not None for axis in axes):
            diamonds.append(replace(diamond, axes=axes))
    return TrackLayout(tuple(ordinary), tuple(turnouts), tuple(diamonds))


def _fit_joint_component(
    outline,
    deck,
    network,
    extent,
    blocked,
    occupied,
    height,
    tunnels,
    overpasses,
    reserved,
):
    seed = outline.union(deck.footprint, grid_size=GRID_M)
    layout = _component_layout(network, extent, seed)
    if not layout.diamonds or not layout.turnouts:
        return None
    axis_band = shapely.union_all(layout.axes).buffer(ALIGNMENT_ALLOWANCE_M + GRID_M)
    owned = tuple(
        track
        for track in deck.tracks
        if axis_band.covers(track)
        and (track, 0) not in reserved
        and (track, -1) not in reserved
    )
    if not owned:
        return None
    bands = _ballast_outline(layout.axes)
    half_width = BALLAST_WIDTH / 2
    yard = bands.buffer(half_width, quad_segs=3).buffer(-half_width, quad_segs=3)
    bed_area = bands.union(yard, grid_size=GRID_M).intersection(
        extent, grid_size=GRID_M
    )
    ground = bed_area.difference(blocked.union(occupied), grid_size=GRID_M)
    ground = ground.difference(deck.footprint, grid_size=GRID_M)
    contacts = np.asarray([track.coords[end] for track in owned for end in (0, -1)])
    contacts = contacts[shapely.dwithin(ground, shapely.points(contacts), GRID_M)]
    if not len(contacts):
        return None
    return _fit_formation(
        ground,
        layout,
        deck,
        owned,
        height,
        tunnels,
        overpasses,
        contacts,
        layout,
        deck_bed=bed_area.intersection(deck.footprint, grid_size=GRID_M),
    )


def _fit_formation(
    outline,
    combined,
    deck,
    owned,
    height,
    tunnels,
    overpasses,
    contacts,
    layout,
    *,
    deck_bed=None,
):
    deck_z = deck.elevation + BALLAST_DEPTH
    support = _ballast_outline(owned).intersection(deck.footprint, grid_size=GRID_M)
    infill = None
    if deck_bed is not None:
        support = support.union(deck_bed, grid_size=GRID_M)
        infill = deck_bed.difference(_ballast_outline(deck.tracks), grid_size=GRID_M)
    domain = outline.union(support, grid_size=GRID_M)
    if domain.geom_type != "Polygon":
        pieces = [
            part
            for part in shapely.get_parts(domain)
            if support.difference(part, grid_size=GRID_M).is_empty
        ]
        if len(pieces) != 1:
            return None
        domain = pieces[0]
        outline = outline.intersection(domain, grid_size=GRID_M)
    hardware = plan_switch_hardware(combined, combined.axes, domain)
    if hardware is None:
        return None
    neighbours = tuple(track for track in deck.tracks if track not in owned)
    if neighbours:
        head_offset = (DEFAULT_RECIPE.gauge_m + RAIL_HEAD_WIDTH_M) / 2
        independent = shapely.union_all(
            track_strips(neighbours, head_offset, RAIL_HEAD_WIDTH_M)
        )
        keep_clear = hardware.heads.union(hardware.flangeways, grid_size=GRID_M)
        if independent.intersection(keep_clear).area > 1e-6:
            return None
    allowance = float(np.max(abs(deck_z - BALLAST_DEPTH - height(contacts))))
    below = tuple(
        t for t in tunnels if domain.intersects(t.footprint.difference(t.openings))
    )
    parts = shapely.get_parts(shapely.intersection(combined.axes, domain))
    courses = parts[
        (shapely.get_type_id(parts) == 1) & (shapely.length(parts) > GRID_M)
    ]
    try:
        bed, _ = fit_shared_ballast(
            domain,
            courses,
            height,
            below,
            overpasses=overpasses,
            approach_adjustment_m=allowance,
            fixed_deck=(support, lambda xy: np.full(len(xy), deck_z)),
        )
        surface = SurfaceSampler(bed, xy_tolerance_m=4e-6, height_tolerance_m=4e-6)
    except ValueError:
        return None
    ground = outline.difference(support, grid_size=GRID_M)
    if ground.is_empty:
        return None
    seam = ground.boundary.intersection(support.boundary.buffer(2 * GRID_M))
    formation = RailFormation(
        ground,
        np.asarray(max(layout.axes, key=shapely.length).coords),
        surface,
        running_axes=(
            *layout.fixed_axes,
            *(
                turn.branch if branch else turn.main
                for turn, branch in zip(
                    layout.turnouts, hardware.positions, strict=True
                )
            ),
        ),
        open_ends=(seam,),
        deck_hardware=tuple((id(deck), track) for track in owned),
    )
    return formation, switch_meshes(
        hardware, combined, domain, bed, ballast_infill=infill
    )
