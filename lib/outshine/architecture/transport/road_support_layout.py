"""Fit bridge supports between established bearings."""

from dataclasses import replace
from time import monotonic

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .deck_clearance import SLAB_DEPTH
from .road_bridge_bents import fit_road_bridge_bent
from .road_bridge_piers import fit_road_bridge_pier
from .road_bridges import PIER_INTERVAL_M
from .road_through_truss import fit_road_through_truss
from .supports import SupportVolumeBuilder

PIER_RADIUS_M = 0.8
STATION_STEP_M = 0.5
MAX_REPAIR_INTERVALS = 4
MAX_CROSSHEAD_SPAN_M = 12.0
MAX_COLUMN_REACH_M = 8.0


def _station_chain(stations):
    scores = {stations[0]: (0, 0.0)}
    previous = {}
    for i, station in enumerate(stations[1:], 1):
        choice = None
        for index in range(i - 1, -1, -1):
            prior = stations[index]
            gap = station - prior
            if gap > PIER_INTERVAL_M + CONTACT_TOLERANCE_M:
                break
            if gap <= 2 * PIER_RADIUS_M or prior not in scores:
                continue
            count, uneven = scores[prior]
            proposal = (count + 1, uneven + (PIER_INTERVAL_M - gap) ** 2, prior)
            if choice is None or proposal < choice:
                choice = proposal
        if choice is None:
            continue
        count, uneven, prior = choice
        scores[station] = count, uneven
        previous[station] = prior
    end = stations[-1]
    if end not in scores:
        return None
    chain = []
    while (end := previous[end]) != stations[0]:
        chain.append(end)
    return chain[::-1]


def _candidate(axis, station, deck, reserved, blocked):
    middle = np.asarray(axis.interpolate(station).coords[0])
    post = shapely.Point(middle).buffer(PIER_RADIUS_M, quad_segs=3)
    if (
        deck.footprint.covers(post)
        and not reserved.intersects(post)
        and not blocked.intersects(post)
    ):
        return post
    forward = np.asarray(axis.interpolate(station + 0.1).coords[0]) - np.asarray(
        axis.interpolate(station - 0.1).coords[0]
    )
    length = np.linalg.norm(forward)
    if not length:
        return None
    side = forward[::-1] * [-1, 1] / length
    feet = []
    for sign in (-1, 1):
        for reach in np.arange(2.0, MAX_COLUMN_REACH_M + 0.01, 0.25):
            xy = middle + (sign * reach) * side
            foot = shapely.Point(xy).buffer(PIER_RADIUS_M, quad_segs=3)
            if not reserved.intersects(foot) and not blocked.intersects(foot):
                feet.append(xy)
                break
        else:
            return None
    if np.linalg.norm(feet[1] - feet[0]) > MAX_CROSSHEAD_SPAN_M:
        return None
    return middle, feet


def _axis_interval(axis, removed, retained):
    old = shapely.points([part.centroid.coords[0] for part in removed])
    if not shapely.dwithin(axis, old, CONTACT_TOLERANCE_M).all():
        return None
    others = shapely.points([part.centroid.coords[0] for part in retained])
    stations = shapely.line_locate_point(
        axis, others[shapely.dwithin(axis, others, CONTACT_TOLERANCE_M)]
    )
    lower, upper = (
        np.min(shapely.line_locate_point(axis, old)),
        np.max(shapely.line_locate_point(axis, old)),
    )
    start, stop = (
        stations[stations < lower].max(initial=-np.inf),
        stations[stations > upper].min(initial=np.inf),
    )
    if stop - start > MAX_REPAIR_INTERVALS * PIER_INTERVAL_M or np.any(
        (start < stations) & (stations < stop)
    ):
        return None
    return float(start), float(stop)


def fit_road_support_run(
    deck, axis, stations, ground, reserved, blocked, clearances, deadline
):
    start, stop = stations
    if not 0 <= start < stop <= axis.length:
        return None
    locations = {}
    for station in np.arange(start + STATION_STEP_M, stop, STATION_STEP_M):
        if monotonic() >= deadline:
            return None
        if (
            candidate := _candidate(axis, station, deck, reserved, blocked)
        ) is not None:
            locations[station] = candidate
    soffit = Mesh(deck.top.vertices - [0, 0, SLAB_DEPTH], deck.top.triangles)
    builder = SupportVolumeBuilder(ground, soffit)
    fitted = {}
    while monotonic() < deadline:
        chain = _station_chain([start, *locations, stop])
        if chain is None:
            return None
        bents, piers, footprints = [], [], []
        for station in chain:
            if monotonic() >= deadline:
                return None
            candidate = locations[station]
            if station not in fitted:
                if isinstance(candidate, shapely.Polygon):
                    result = fit_road_bridge_pier(builder, candidate, 1.0, 0.25)
                else:
                    seat, feet = candidate
                    result = fit_road_bridge_bent(
                        ground,
                        soffit,
                        seat,
                        feet,
                        pier_radius_m=PIER_RADIUS_M,
                        bearing_radius_m=0.65,
                        beam_depth_m=SLAB_DEPTH,
                        bearing_depth_m=0.12,
                        footing_depth_m=1.0,
                        minimum_exposed_m=0.25,
                        maximum_span_m=MAX_CROSSHEAD_SPAN_M,
                        reserved=reserved,
                        blocked=blocked,
                        clearances=clearances,
                    )
                fitted[station] = result
            result = fitted[station]
            if result is None or any(
                shape.intersects(result.footprint) for shape in footprints
            ):
                del locations[station]
                break
            footprints.append(result.footprint)
            (piers if isinstance(candidate, shapely.Polygon) else bents).append(result)
        else:
            return tuple(piers), tuple(bents)
    return None


def fit_road_support_layout(
    deck, removed, emitted, ground, reserved, blocked, clearances, deadline
):
    if not removed or any(
        foot.covers(bearing)
        for truss in deck.through_trusses
        for bearing in truss.bearings
        for foot in removed
    ):
        return None
    if deck.through_trusses:
        blocked = shapely.union_all(
            [blocked, *(truss.footprint for truss in deck.through_trusses)]
        )
    retained = tuple(
        part for part in emitted if all(part is not old for old in removed)
    )
    if len(retained) < 2:
        return None
    intervals = [
        (axis, span)
        for axis in deck.axes
        if (span := _axis_interval(axis, removed, retained)) is not None
    ]
    if len(intervals) != 1:
        return None
    ((axis, stations),) = intervals
    fitted = fit_road_support_run(
        deck,
        axis,
        stations,
        ground,
        shapely.union_all([reserved, *retained]),
        shapely.union_all([blocked, *retained]),
        clearances,
        deadline,
    )
    if fitted is None:
        truss = fit_road_through_truss(
            deck,
            axis,
            stations,
            ground,
            blocked,
            clearances,
            maximum_span_m=2 * PIER_INTERVAL_M,
            deadline=deadline,
        )
        if truss is None:
            return None
        return replace(
            deck,
            pier_exclusions=shapely.union_all([deck.pier_exclusions, *removed]),
            through_trusses=(*deck.through_trusses, truss),
        )
    piers, bents = fitted
    return replace(
        deck,
        pier_exclusions=shapely.union_all([deck.pier_exclusions, *removed]),
        bents=(*deck.bents, *bents),
        relocated_piers=(*deck.relocated_piers, *piers),
    )
