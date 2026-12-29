"""Fit a sloping indoor aisle between two already seated public passages."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import path_width

from .building_passages import GROUND_CEILING_M, JOIN_TOLERANCE_M, BuildingPassage
from .hall_concourses import opening_piers


def _indoor_aisles(transport):
    for geometry, tags in transport:
        if not public_footway(tags) or tags.get("indoor") not in (1, "yes"):
            continue
        if tags.get("brunnel") or tags.get("level") is None:
            continue
        for line in shapely.get_parts(geometry):
            if line.geom_type == "LineString" and line.is_simple and not line.is_empty:
                yield line, tags


def _fit(block, side, hall, axis, tags):
    width = min(side.width, path_width(tags), path_width(hall.link.properties))
    strip = axis.buffer(width / 2, cap_style="flat")
    if not block.polygon.contains(strip) or strip.intersects(hall.main):
        return
    ramp = side.to_concourse(axis, width, strip, hall)
    if ramp is None:
        return
    sole = block.foundation.sole_m if block.foundation else block.bottom
    if (
        min(ramp.levels) < sole
        or max(ramp.levels) + GROUND_CEILING_M > block.soffit + CONTACT_TOLERANCE_M
    ):
        return
    entry = strip.intersection(side.indoor_floor)
    exit_pad = strip.intersection(hall.link.corridor)
    if not entry.area or not exit_pad.area:
        return
    for walk, joint, level in (
        (side, entry, ramp.levels[0]),
        (ramp, entry, ramp.levels[0]),
        (ramp, exit_pad, ramp.levels[1]),
    ):
        if any(abs(h - level) > CONTACT_TOLERANCE_M for h in walk.floor_range(joint)):
            return
    # A third passage would need its own junction and grade fit.
    tip = shapely.Point(axis.coords[0])
    if any(
        part is not hall.link
        and not part.route.dwithin(tip, CONTACT_TOLERANCE_M)
        and part.corridor.intersects(strip)
        for part in block.passages
    ):
        return
    # The full cut crosses both reveals. Only the ceiling and lights need
    # the exposed part between them. Rejoining clipped strips can leave a wall.
    clear = strip.difference(block.corridor)
    if clear.geom_type != "Polygon" or clear.is_empty or clear.interiors:
        return
    cut = block.corridor.union(strip)
    piers = opening_piers(block.polygon, cut)
    if not piers:
        return
    passage = BuildingPassage(
        axis,
        clear,
        tags,
        min(ramp.levels),
        block.soffit,
        vault=False,
        ground_branches=(axis,),
    )
    return ramp, replace(
        block, corridor=cut, piers=piers, passages=(*block.passages, passage)
    )


def _matching_aisles(aisles, level, first, last, axis):
    for line, tags in aisles:
        if tags["level"] not in (level, str(level)) or tags.get("layer") not in (
            None,
            level,
        ):
            continue
        if not line.dwithin(first, JOIN_TOLERANCE_M) or not line.dwithin(
            last, JOIN_TOLERANCE_M
        ):
            continue
        if line.buffer(JOIN_TOLERANCE_M).covers(axis):
            yield tags


def _connection(plan, side, halls, aisles, hosts, blocked):
    tip = shapely.Point(side.spine.coords[-1])
    candidates = hosts.query(tip, "within")
    if len(candidates) != 1:
        return
    index = candidates[0]
    block = plan.forms[index]
    for passage in block.passages:
        hall = halls.get(id(passage))
        if hall is None:
            continue
        end = shapely.Point(passage.route.coords[-1])
        axis = shapely.LineString((tip, end))
        for tags in _matching_aisles(aisles, hall.source_layer, tip, end, axis):
            result = _fit(block, side, hall, axis, tags)
            if result is None:
                continue
            ramp, revised = result
            occupied = blocked.query(ramp.indoor_floor, "intersects")
            if any(blocked.geometries[i] is not hall.footprint for i in occupied):
                continue
            if np.any(hosts.query(ramp.indoor_floor, "intersects") != index):
                continue
            return index, revised, ramp


def connect_concourses(plan, grades, transport, hosts, blocked):
    halls = {id(h.link): h for h in plan.halls if h.link}
    if not halls or not any(
        side.indoor_floor is not None for _, *sides in grades for side in sides
    ):
        return plan, grades
    aisles = tuple(_indoor_aisles(transport))
    fitted = []
    for entry in grades:
        ramps = []
        for side in entry[1:]:
            if side.indoor_floor is None:
                continue
            joint = _connection(plan, side, halls, aisles, hosts, blocked)
            if joint is None:
                continue
            index, block, ramp = joint
            plan = replace(
                plan,
                forms=(*plan.forms[:index], block, *plan.forms[index + 1 :]),
                walks=(*plan.walks, block.passages[-1]),
            )
            ramps.append(ramp)
        fitted.append((*entry, *ramps))
    return plan, fitted
