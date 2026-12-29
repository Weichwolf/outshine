"""Fit a public walk from a stair hall through adjoining indoor corridors."""

from collections import defaultdict
from dataclasses import dataclass, replace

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
from .concourse_ramps import connect_concourses
from .hall_concourses import opening_piers


def _corridor_chain(doors, point):
    """Follow only unambiguous continuations, regardless of source direction."""
    visited = set()
    previous = None
    while point not in visited:
        visited.add(point)
        onward = [part for part in doors.get(point, ()) if part is not previous]
        if len(onward) != 1:
            return
        previous = onward[0]
        line, tags = previous
        if point != line.coords[0]:
            line = line.reverse()
        point = line.coords[-1]
        if point in visited:
            return
        yield line, tags


@dataclass(frozen=True)
class _ExitWalk:
    approach: shapely.LineString
    tags: dict
    width: float
    corridors: tuple

    def alternatives(self):
        if self.corridors:
            yield self
            if len(self.corridors) > 1:
                yield replace(self, corridors=self.corridors[:1])
        yield replace(self, corridors=())

    def host_tags(self, footprint):
        parts = ((self.approach, self.tags), *self.corridors)
        return max(parts, key=lambda part: part[0].intersection(footprint).length)[1]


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
                if line.geom_type != "LineString" or line.is_empty:
                    continue
                if line.is_simple and not line.is_closed:
                    part = line, tags
                    doors[line.coords[0]].append(part)
                    doors[line.coords[-1]].append(part)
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
        if line.coords[-1] in doors:
            chain = tuple(_corridor_chain(doors, line.coords[-1]))
            yield _ExitWalk(line, tags, width, chain)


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


def _fit_link(forms, hosts, side, walk, height, extent, blocked):
    path, width = walk.approach, walk.width
    indoor = None
    if walk.corridors:
        points = [path.coords[-1]]
        for line, tags in walk.corridors:
            width = min(width, path_width(tags))
            points.extend(line.coords[1:])
        path = shapely.LineString([*path.coords[:-1], *points])
        if not path.is_simple or path.is_closed:
            return
        indoor = _strip(shapely.LineString(points), width)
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
        revised = _open_block(block, strip, profile, walk.host_tags(block.polygon))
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
    for path in paths:
        start = path.approach.coords[0]
        if start in updates:
            continue
        for walk in path.alternatives():
            link = _fit_link(
                plan.forms, hosts, starts[start], walk, height, extent, blocked
            )
            if not link:
                continue
            profile, changes = link
            updates[start] = profile
            plan = replace(
                plan,
                walks=(*plan.walks, *(item.passages[-1] for item in changes.values())),
                forms=tuple(changes.get(i, f) for i, f in enumerate(plan.forms)),
            )
            break
    grades = [
        (main, *(updates.get(tuple(side.origin), side) for side in sides))
        for main, *sides in grades
    ]
    return connect_concourses(plan, grades, transport, hosts, blocked)
