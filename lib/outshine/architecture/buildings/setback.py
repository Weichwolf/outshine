"""Fit a recessed living or mechanical storey inside a freestanding block."""

from dataclasses import dataclass

import shapely

from .building_colours import building_seed
from .entrances import DOOR_WIDTH_M, STREET_STOREY_M
from .facade_layout import BAY_PITCH_M, STOREY_PITCH_M, has_window_bays
from .facade_site import RESIDENTIAL
from .roof_plant import plant_footprint


@dataclass(frozen=True)
class Setback:
    plan: shapely.Polygon
    base: float
    mechanical: bool


TOWER_MIN_M = 20 * STOREY_PITCH_M


def tower_crown(footprint, height, top, tags):
    """Reserve service levels within the mapped envelope on broad flat roofs."""
    if (
        height < TOWER_MIN_M
        or footprint.area < (4 * BAY_PITCH_M) ** 2
        or tags.get("historic") not in (None, "no", False)
        or tags.get("roof:shape", tags.get("roof_shape")) not in (None, "flat")
        or tags.get("building")
        not in RESIDENTIAL | {None, "yes", "hotel", "commercial", "office"}
        or not has_window_bays(footprint, tags)
    ):
        return None
    plan = plant_footprint(footprint, tower=True)
    if plan is None:
        return None
    floors = round(height / STOREY_PITCH_M)
    levels = 2 if floors >= 40 else 1
    return Setback(plan, top - levels * height / floors, True)


def setback_storey(form, tags, neighbours=()):
    if not form.passages and not form.windows.clerestory:
        crown = tower_crown(form.polygon, form.top - form.bottom, form.top, tags)
        if crown is not None and all(
            v.top <= crown.base or v.bottom > form.top for v, _ in neighbours
        ):
            return crown
    if neighbours:
        return None
    height = form.top - form.bottom - STREET_STOREY_M
    floors = round(height / STOREY_PITCH_M)
    if (
        floors < 4
        or form.minimum_height
        or form.group is not None
        or form.passages
        or form.windows.clerestory
        or tags.get("building")
        not in RESIDENTIAL | {None, "yes", "office", "commercial"}
        or tags.get("historic") not in (None, "no", False)
        or tags.get("roof:shape", tags.get("roof_shape")) not in (None, "flat")
        or tags.get("building:part") not in (None, "no")
    ):
        return None
    plan = ribbon_floor(form.polygon, building_seed(tags, None, None))
    mechanical = plan is None
    if mechanical:
        plan = plant_footprint(form.polygon)
    if plan is None:
        return None
    return Setback(plan, form.top - height / floors, mechanical)


def ribbon_floor(footprint, seed):
    if seed is None or seed % 3 == 0:
        return None
    # A single usable floor plate with room for a central stair and two bays.
    depth = BAY_PITCH_M * (0.45 + 0.1 * ((seed >> 4) % 4))
    plan = footprint.buffer(-depth, join_style="mitre")
    if (
        not isinstance(plan, shapely.Polygon)
        or plan.area < 6 * BAY_PITCH_M**2
        or plan.buffer(-BAY_PITCH_M, join_style="mitre").is_empty
    ):
        return None
    # Reject wings joined by a neck too narrow for a door-width passage.
    circulation = plan.buffer(-DOOR_WIDTH_M / 2)
    if not isinstance(circulation, shapely.Polygon) or circulation.is_empty:
        return None
    # Narrow spurs may disappear completely under erosion.
    if not circulation.buffer(DOOR_WIDTH_M).covers(plan):
        return None
    return plan
