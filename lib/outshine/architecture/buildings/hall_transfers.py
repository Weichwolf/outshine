"""Reserve a level hall extension, a stair and the shared building openings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np
import shapely

from outshine.architecture.transport.platform_surfaces import (
    PLATFORM_NOSING_WIDTH_M,
    PLATFORM_WARNING_WIDTH_M,
)
from outshine.architecture.transport.stair_rests import fit_crossing_rest
from outshine.architecture.transport.stairs import GROUND_LANDING_M, Stairway
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .building_foundations import SINK_M
from .building_passages import VAULT_SLAB_M
from .hall_concourses import opening_piers
from .platform_underpass import FLIGHT_LENGTH_M, HEADROOM_M, MARGIN_M, WALK_WIDTH_M
from .station_flights import END_RESERVE_M, station_flight
from .station_landings import landing_patch

if TYPE_CHECKING:
    from .building_form import BuildingForm


@dataclass(frozen=True, slots=True, eq=False)
class Opening:
    owner: BuildingForm
    corridor: shapely.Geometry
    piers: tuple[shapely.Polygon, ...]
    sole: float
    soffit: float


@dataclass(frozen=True, slots=True, eq=False)
class Transfer:
    approach: shapely.LineString
    floor: shapely.Polygon
    stair: Stairway
    landing: shapely.Polygon
    shaft: shapely.Geometry
    openings: tuple[Opening, ...]


@dataclass(frozen=True, slots=True, eq=False)
class TransferTrial:
    advance: float
    transfer: Transfer | None
    reason: str | None = None
    extensions_mm: tuple[int, ...] = ()
    profile_failure: str | None = None


def _openings(forms, floor, level, stair, landing):
    """Reserve all affected storeys or return no edits at all."""
    corridor = shapely.union_all([floor, stair.footprint, landing], grid_size=1e-6)
    if corridor.geom_type != "Polygon" or corridor.interiors:
        return (), "disconnected envelope"
    proposed = []
    for form in forms:
        if not form.polygon.intersects(corridor):
            continue
        cut = form.polygon.intersection(corridor)
        if cut.area <= CONTACT_TOLERANCE_M**2:
            continue
        levels = stair.heights[shapely.intersects(stair.treads, form.polygon)].tolist()
        if form.polygon.intersects(floor):
            levels.append(level)
        if form.polygon.intersects(landing):
            levels.append(stair.ports[-1].elevation)
        if not levels:
            return (), "unresolved contact"
        foot = form.foundation.sole_m if form.foundation else form.bottom
        low, high = min(levels), max(levels) + HEADROOM_M
        if foot >= high or form.top <= low:
            continue
        if form.station is not None or form.minimum_height:
            return (), "reserved storey"
        if form.foundation is None and foot > low:
            return (), "unsupported foundation"
        soffit = max(high, form.soffit)
        if soffit + VAULT_SLAB_M > form.top:
            return (), "insufficient roof depth"
        combined = form.corridor.union(corridor)
        piers = opening_piers(form.polygon, combined)
        if not piers:
            return (), "lost pier"
        sole = min(foot, low - SINK_M) if form.foundation else foot
        proposed.append(Opening(form, combined, piers, sole, soffit))
    return tuple(proposed), None


def _transfer(hall, platform, axis, forms, extent, rails, advance, stair=None):
    points = np.asarray(axis.coords)
    delta = points[-1] - points[-2]
    length = np.linalg.norm(delta)
    if length + advance < FLIGHT_LENGTH_M + GROUND_LANDING_M:
        return None, "short lower landing"
    direction = delta / length
    end = points[-1] + advance * direction
    start = end - FLIGHT_LENGTH_M * direction
    top = platform.heights(end[None])[0]
    if top <= hall.elevation:
        return None, "no ascent"
    if stair is None:
        stair = station_flight(shapely.LineString([start, end]), hall.elevation, top)
    if stair is None:
        return None, "no stair fit"
    approach = shapely.LineString([*points[:-1], start])
    floor = approach.buffer(WALK_WIDTH_M / 2, cap_style="flat", join_style="mitre")
    landing = shapely.LineString([end, end + GROUND_LANDING_M * direction]).buffer(
        WALK_WIDTH_M / 2, cap_style="flat"
    )
    if len(rails.query(stair.footprint.buffer(MARGIN_M), "intersects")):
        return None, "rail corridor"
    if not platform.footprint.covers(landing):
        return None, "unsupported upper landing"
    if not approach.is_simple or floor.geom_type != "Polygon" or floor.interiors:
        return None, "overlapping runs"
    if not all(extent.covers(part) for part in (floor, stair.footprint, landing)):
        return None, "outside site"
    if floor.intersection(
        stair.footprint
    ).area > CONTACT_TOLERANCE_M * WALK_WIDTH_M or floor.intersects(landing):
        return None, "overlapping runs"
    patch = landing_patch(stair).footprint
    if not platform.footprint.covers(patch):
        return None, "unsupported stair shoulders"
    shaft = stair.footprint.intersection(platform.footprint)
    remaining = platform.footprint.difference(stair.footprint)
    if remaining.geom_type != "Polygon" or remaining.is_empty:
        return None, "divided platform"
    protected = shaft.union(landing).union(patch)
    if any(pad.extent.intersects(protected) for pad in platform.boarding_pads):
        return None, "boarding pad"
    if any(item.approach.intersects(protected) for item in platform.landings):
        return None, "existing landing"
    if any(
        edge.dwithin(
            protected, PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M + MARGIN_M
        )
        for edge in platform.boarding_edges
    ):
        return None, "boarding edge"
    margin = protected.buffer(MARGIN_M)
    if any(
        shapely.intersects_xy(margin, *stop.landings[:, :2].T).any()
        for stop in platform.stops
    ):
        return None, "boarding stop"
    openings, reason = _openings(forms, floor, hall.elevation, stair, landing)
    if reason:
        return None, reason
    return Transfer(approach, floor, stair, landing, shaft, openings), None


def plan_transfers(hall, platform, axis, forms, extent, rails, pavement=()):
    """Advance the upper landing in half-metre steps from the platform lip."""
    if axis.coords[-1] == axis.coords[-2]:
        return (TransferTrial(0.0, None, "no final bearing"),)
    trials = []
    for advance in np.arange(0.0, FLIGHT_LENGTH_M + 0.5, 0.5):
        transfer, reason = _transfer(
            hall, platform, axis, forms, extent, rails, advance
        )
        extensions, failure = (), None
        if transfer is not None and pavement:
            fit = fit_crossing_rest(transfer.stair, pavement, END_RESERVE_M)
            extensions, failure = fit.extensions_mm, fit.reason
            if fit.stair is not transfer.stair:
                revised, failure = _transfer(
                    hall, platform, axis, forms, extent, rails, advance, fit.stair
                )
                if revised is not None:
                    transfer = revised
        trials.append(
            TransferTrial(float(advance), transfer, reason, extensions, failure)
        )
        if transfer is not None:
            break
    return tuple(trials)
