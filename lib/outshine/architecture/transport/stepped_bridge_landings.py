"""Join stair bridge ramp mouths to the walkable surface on each bank."""

import numpy as np
import shapely

from outshine.architecture.transport.stair_landings import landing_pieces
from outshine.architecture.transport.stepped_bridge import bridge_frame, local_deck, ramp_footprints


def _mouth(deck, sides, end):
    start, _, finish, _ = deck.bounds
    rays = shapely.linestrings([[(start - 1, y), (finish + 1, y)] for y in sides])
    points = [
        shapely.get_coordinates(part) for part in shapely.intersection(deck, rays)
    ]
    if any(len(xy) == 0 for xy in points):
        return None
    edge = np.array(
        [xy[xy[:, 0].argmin() if end == 0 else xy[:, 0].argmax()] for xy in points]
    )
    if not deck.boundary.buffer(2e-6).covers(shapely.LineString(edge)):
        return None
    return edge


def _landing(deck, local, frame, sides, end, paths, domain, blocked, height):
    steps = deck.steps
    edge = _mouth(local, sides, end)
    if edge is None:
        return ()
    risers = steps.stations[1:-1]
    indices = np.searchsorted(risers, edge[:, 0])
    if indices[0] != indices[1]:
        return ()
    bridge_z = steps.tread_height(edge[:, 0], steps.treads[indices])
    bridge_xy = deck.span.origin + edge @ frame
    width = sides[1] - sides[0]
    sign = -1 if end == 0 else 1
    reach = width * np.arange(1, 25) / 8
    outside = edge[:, 0].min() if end == 0 else edge[:, 0].max()
    target_xy = (
        bridge_xy + (outside + sign * reach[:, None] - edge[:, 0])[..., None] * frame[0]
    )
    caps = shapely.linestrings(target_xy)
    bank = shapely.Point(deck.stair_route.banks[end])
    for material in ("paving", "sidewalk"):
        for path in shapely.get_parts(paths[material]):
            if not path.covers(bank):
                continue
            attached = shapely.covers(path, caps)
            for target, cap in zip(
                target_xy[attached],
                caps[attached],
                strict=True,
            ):
                footprint = shapely.Polygon([*bridge_xy, *target[::-1]])
                if path.covers(footprint):
                    return ()
                if (
                    not domain.covers(footprint)
                    or blocked.intersection(footprint).area > 2e-6
                ):
                    continue
                terrain_z = height(target)
                if not np.isfinite(terrain_z).all() or np.any(
                    abs(terrain_z - bridge_z)
                    > 0.12 * np.linalg.norm(target - bridge_xy, axis=1)
                ):
                    continue
                sections = np.array([shapely.LineString(bridge_xy), cap])
                values = np.stack(
                    (np.c_[bridge_z, np.zeros(2)], np.c_[terrain_z, np.ones(2)])
                )
                return landing_pieces(footprint, sections, values, (), material)[0]
    return ()


def stepped_bridge_landings(crossings, paths, domain, height, obstacles):
    candidates = [
        deck
        for deck in crossings
        if deck.steps is not None and deck.steps.retrofit is not None
    ]
    if not candidates:
        return
    blocked = shapely.union_all([*obstacles, *(deck.footprint for deck in crossings)])
    for deck in candidates:
        frame = bridge_frame(deck.span)
        local = local_deck(deck.footprint, deck.span, frame)
        ramps = ramp_footprints(local, deck.steps)
        if not ramps:
            continue
        sides = ramps[0].bounds[1::2]
        for end, marked in enumerate(deck.steps.ramp_flights):
            if not marked:
                continue
            path_y = (deck.stair_route.banks[end] - deck.span.origin) @ frame[1]
            shoulder = min(sides[0], path_y), max(sides[1], path_y)
            pieces = _landing(
                deck, local, frame, shoulder, end, paths, domain, blocked, height
            )
            if not pieces and sides != shoulder:
                pieces = _landing(
                    deck, local, frame, sides, end, paths, domain, blocked, height
                )
            if pieces:
                yield from pieces
                blocked = shapely.union_all(
                    [blocked, *(piece.footprint for piece in pieces)]
                )
