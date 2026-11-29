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
from .tram_rails import RAIL_HEAD_WIDTH_M, track_strips


def _deck_tails(decks, extent, reserved_tracks):
    tails = {}
    boundary = extent.boundary
    for deck in decks:
        if deck.mode != "rail":
            continue
        for track in deck.tracks:
            if (track, 0) in reserved_tracks or (track, -1) in reserved_tracks:
                continue
            for incoming in (track, shapely.reverse(track)):
                if shapely.dwithin(
                    boundary,
                    shapely.Point(incoming.coords[0]),
                    RAIL_CONTACT_TOLERANCE_M,
                ):
                    tails.setdefault(incoming.coords[-1], []).append(
                        (deck, track, incoming)
                    )
    return tails


def fit_deck_crossing(
    outline, layout, decks, extent, height, tunnels, overpasses, reserved_tracks
):
    tails = _deck_tails(decks, extent, reserved_tracks)
    carried = []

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
            carried.append((deck, track, start))
            return shapely.reverse(joined) if reverse else joined
        return axis

    combined = replace(
        layout,
        diamonds=tuple(
            replace(diamond, axes=tuple(map(extend, diamond.axes)))
            for diamond in layout.diamonds
        ),
    )
    if not carried or len({id(deck) for deck, _, _ in carried}) != 1:
        return None
    deck = carried[0][0]
    deck_z = deck.elevation + BALLAST_DEPTH
    support = shapely.union_all(
        [
            track.buffer(
                BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
            ).intersection(deck.footprint)
            for _, track, _ in carried
        ],
        grid_size=GRID_M,
    )
    domain = outline.union(support, grid_size=GRID_M)
    if domain.geom_type != "Polygon":
        return None
    hardware = plan_switch_hardware(combined, combined.axes, domain)
    if hardware is None:
        return None
    owned = {track for _, track, _ in carried}
    neighbours = tuple(track for track in deck.tracks if track not in owned)
    if neighbours:
        head_offset = (DEFAULT_RECIPE.gauge_m + RAIL_HEAD_WIDTH_M) / 2
        independent = shapely.union_all(
            track_strips(neighbours, head_offset, RAIL_HEAD_WIDTH_M)
        )
        keep_clear = hardware.heads.union(hardware.flangeways, grid_size=GRID_M)
        if independent.intersection(keep_clear).area > 1e-6:
            return None
    contacts = np.asarray([point for _, _, point in carried])
    allowance = float(np.max(abs(deck_z - BALLAST_DEPTH - height(contacts))))
    try:
        bed, _ = fit_shared_ballast(
            domain,
            combined.axes,
            height,
            tunnels,
            overpasses=overpasses,
            approach_adjustment_m=allowance,
            fixed_deck=(support, deck_z),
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
        deck_hardware=tuple((id(deck), track) for _, track, _ in carried),
    )
    return formation, switch_meshes(hardware, combined, domain, bed)
