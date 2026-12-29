"""Keep the walk from a stair hall to an indoor corridor open through both hosts."""

from collections import defaultdict
from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import at_grade_width, path_width

from .building_passages import (
    GROUND_CEILING_M,
    PORTAL_WIDTH_M,
    VAULT_SLAB_M,
    BuildingPassage,
)
from .hall_concourses import opening_piers


def _public_links(transport, starts):
    doors = defaultdict(list)
    walks = []
    for geometry, tags in transport:
        if tags.get("level") not in (None, 0, "0") or tags.get("brunnel"):
            continue
        if tags.get("layer", 0) != 0:
            continue
        if public_footway(tags, subclass="corridor"):
            for line in shapely.get_parts(geometry):
                if line.geom_type == "LineString" and line.is_simple and not line.is_closed and not line.is_empty:
                    doors[line.coords[0]].append((line, tags))
                    doors[line.coords[-1]].append((line.reverse(), tags))
        elif public_footway(tags) and tags.get("level") is not None:
            width = at_grade_width(tags)
            if not width or width > PORTAL_WIDTH_M:
                continue
            for line in shapely.get_parts(geometry):
                if line.geom_type != "LineString" or line.is_empty:
                    continue
                if line.coords[-1] in starts:
                    line = line.reverse()
                if line.coords[0] in starts and line.is_simple and not line.is_closed:
                    walks.append((line, tags, width))
    for line, tags, width in walks:
        branches = doors.get(line.coords[-1])
        if branches:
            yield line, tags, width, branches


def _strip(path, width):
    return path.buffer(
        width / 2, cap_style="square", join_style="mitre", mitre_limit=np.sqrt(2)
    )


def _open_block(block, strip, profile, tags):
    if block.station or block.garage or block.drive or strip.intersects(block.corridor):
        return
    axis = profile.spine.intersection(block.polygon)
    if axis.geom_type != "LineString" or axis.is_empty:
        return
    low, high = profile.floor_range(block.polygon.intersection(strip))
    crown = high + GROUND_CEILING_M
    if crown + VAULT_SLAB_M > block.top + CONTACT_TOLERANCE_M or block.bottom >= crown:
        return
    if block.foundation and block.foundation.sole_m > low:
        return
    # Cutting the whole strip avoids a thin wall on an oblique shared facade.
    cut = block.corridor.union(strip)
    piers = opening_piers(block.polygon, cut)
    if not piers:
        return
    link = BuildingPassage(
        axis, strip, tags, low, crown, vault=False, ground_branches=(axis,)
    )
    return replace(
        block,
        passages=(*block.passages, link),
        corridor=cut,
        piers=piers,
        soffit=max(block.soffit, crown),
    )


def _fit_link(forms, hosts, side, path, tags, width, height, extent, blocked, branch=None):
    indoor = None
    if branch is not None:
        line, corridor_tags = branch
        width = min(width, path_width(corridor_tags))
        path = shapely.LineString([*path.coords, *line.coords[1:]])
        if not path.is_simple or path.is_closed:
            return
        indoor = _strip(line, width)
    strip = _strip(path, width)
    if not extent.covers(strip) or len(blocked.query(strip, "intersects")):
        return
    start, end = shapely.get_point(path, [0, -1])
    opened = received = False
    cuts = {}
    limits = []
    for index in hosts.query(strip, "intersects"):
        block = forms[index]
        if block.minimum_height:
            continue
        if block.polygon.contains(start):
            entry = block.corridor.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
            if not entry.covers(block.polygon.intersection(strip)):
                return
            opened = True
            continue
        cuts[index] = block
        received |= block.polygon.contains(end)
        if indoor is not None:
            low = block.foundation.sole_m if block.foundation else -np.inf
            high = block.top - GROUND_CEILING_M - VAULT_SLAB_M
            limits.append((block.polygon.intersection(strip), low, high))
    if not opened or not received:
        return
    profile = side.to_indoor_door(path, width, height, clearances=limits)
    if profile is None:
        return
    changes = {}
    for index, block in cuts.items():
        props = corridor_tags if indoor is not None and indoor.covers(block.polygon.intersection(path)) else tags
        revised = _open_block(block, strip, profile, props)
        if revised is None:
            return
        changes[index] = revised
    return replace(profile, indoor_floor=indoor), changes


def open_hall_exits(plan, grades, transport, height, extent, obstacles):
    """Publish a floor, all of its openings and the revised occupied space together."""
    starts = {tuple(side.origin): side for _, *sides in grades for side in sides}
    if not starts:
        return plan, grades
    paths = list(_public_links(transport, starts))
    if not paths:
        return plan, grades
    hosts = shapely.STRtree([f.polygon for f in plan.forms])
    blocked = shapely.STRtree(obstacles)
    updates = {}
    for path, tags, width, branches in paths:
        start = path.coords[0]
        if start in updates:
            continue
        args = plan.forms, hosts, starts[start], path, tags, width, height, extent, blocked
        link = _fit_link(*args, branches[0]) if len(branches) == 1 else None
        link = link or _fit_link(*args)
        if link:
            profile, changes = link
            updates[start] = profile
            plan = replace(
                plan,
                walks=(*plan.walks, *(item.passages[-1] for item in changes.values())),
                forms=tuple(changes.get(i, f) for i, f in enumerate(plan.forms)),
            )
    return plan, [
        (main, *(updates.get(tuple(side.origin), side) for side in sides))
        for main, *sides in grades
    ]
