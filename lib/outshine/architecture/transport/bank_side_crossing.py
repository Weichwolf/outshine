"""Meet an uphill side street at the level of an existing stair landing."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import route_area

from .bank_crossing import _fits_ground
from .bank_junction import _grades
from .bank_walk import (
    MAX_RETAINED_M,
    CrossingExit,
    KerbApproach,
    _panel,
    _strip,
    replacement_area,
)
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS
from .stair_continuations import _eligible


def _terminal_strip(edge, direction, domain, surface):
    # Stop at an open scene boundary. Never cut a new step across a route.
    end = edge + 8 * np.linalg.norm(edge[1] - edge[0]) * direction
    strip = _strip(edge, end).intersection(domain)
    if (
        strip.geom_type != "Polygon"
        or strip.is_empty
        or strip.intersects(shapely.LineString(end))
        or strip.difference(surface).area > 1e-5
    ):
        return
    return strip


def _crossing(arm, walk, paths, pavement, domain):
    width = walk.edge.length
    edge = shapely.get_coordinates(walk.edge)
    if arm.direction @ walk.direction < 0.99 or not walk.edge.dwithin(
        shapely.LineString(arm.lip), 2 * width
    ):
        return
    road = _terminal_strip(arm.lip, arm.direction, domain, pavement)
    if road is None:
        return
    kerbs = road.boundary.difference(
        shapely.union_all([domain.boundary, shapely.LineString(arm.lip)]).buffer(2e-6)
    )
    if not pavement.boundary.buffer(2e-6).covers(kerbs):
        return
    walks = []
    crossings = []
    for line, t, w in paths:
        if abs(w - width) > 1e-5 or not _eligible(t):
            continue
        if line.dwithin(walk.edge.centroid, 1e-6) and line.dwithin(
            shapely.Point(walk.rim), 1e-6
        ):
            walks.append(line)
        elif (
            len(line.coords) == 2
            and line.intersection(road).length
            >= shapely.LineString(arm.lip).length * 0.9
        ):
            crossings.append(line)
    if len(walks) != 1 or len(crossings) != 1:
        return
    path, cross = walks[0], crossings[0]
    strip = _terminal_strip(edge, walk.direction, domain, route_area(path, width))
    opening = route_area(cross, width).intersection(domain)
    if (
        strip is None
        or not strip.intersects(opening)
        or not opening.intersects(domain.boundary)
        or opening.intersection(pavement).difference(road).area > 1e-5
    ):
        return
    # Fill the verge right up to the two inside kerbs.
    a, b = min(
        ((p, q) for p in arm.lip for q in edge),
        key=lambda pair: np.linalg.norm(pair[0] - pair[1]),
    )
    far = np.array([a + 8 * width * arm.direction, b + 8 * width * walk.direction])
    gap = _strip(np.array([a, b]), far)
    if not gap.is_valid or domain.intersects(shapely.LineString(far)):
        return
    verge = gap.intersection(domain).difference(opening)
    return road, strip.union(opening).difference(road), verge, opening, (path, cross)


def _grade(arm, walk, road, foot, verge, opening, area, domain, height):
    # Cross the whole street on the landing plane, then resume climbing
    # on a shared grade beyond the far edge of the crossing.
    level = walk.elevation
    along = walk.direction
    start = shapely.get_coordinates(walk.edge).mean(axis=0)
    end = start + ((shapely.get_coordinates(opening) - start) @ along).max() * along
    across = along[::-1] * [1, -1]
    extent = np.linalg.norm(arm.lip[1] - arm.lip[0]) * 3
    if np.max((arm.lip - end) @ along) >= 0:
        return
    line = end + np.array([-extent, extent])[:, None] * across
    uphill = _strip(line, line + extent * along)
    lower = _panel(road, [arm.lip], level, "road", end, np.zeros(2))
    approach = replace(arm, terrain=lower.heights)
    if not _grades(approach, GRADE_LIMITS["minor"]):
        return
    rim = area.boundary.difference(
        shapely.union_all(
            [domain.boundary, walk.edge, shapely.LineString(arm.lip)]
        ).buffer(4e-6)
    )
    samples = shapely.get_coordinates(foot.intersection(uphill))
    if not len(samples):
        return
    tail = samples[np.argmax((samples - end) @ along)]
    reach = (tail - end) @ along
    if reach <= 0:
        return
    slope = np.clip(
        (height(tail[None])[0] - level) / reach, -MAXIMUM_GRADE, MAXIMUM_GRADE
    )
    works = []
    for surface, material in [(road, "road"), (foot, walk.material), (verge, "ground")]:
        for piece, grade in [
            (surface.difference(uphill), 0),
            (surface.intersection(uphill), slope),
        ]:
            if piece.area <= 1e-8:
                continue
            panel = _panel(
                polygonal_area(piece), [], level, material, end, along * grade
            )
            works.append(
                replace(
                    panel, rim=panel.footprint.boundary.intersection(rim.buffer(2e-6))
                )
            )
    return approach, works


def complete_side_crossing(accesses, flight, paths, pavement, domain, blockers, height):
    """Keep the existing return unless both approaches can be replaced."""
    arms = [
        p for p in flight[1] if isinstance(p, KerbApproach) and p.material == "road"
    ]
    if len(arms) != 1:
        return accesses
    arm = arms[0]
    panels = [p for _, ps, _ in accesses for p in ps]
    for walk in panels:
        if not isinstance(walk, CrossingExit):
            continue
        site = _crossing(arm, walk, paths, pavement, domain)
        if site is None:
            continue
        road, foot, verge, opening, used = site
        area = replacement_area(
            [road, foot, verge], walk, accesses, domain, blockers, paths, used
        )
        if area is None:
            continue
        plan = _grade(arm, walk, road, foot, verge, opening, area, domain, height)
        if plan is None:
            continue
        approach, works = plan
        if not _fits_ground(
            [], [approach, *works], height, cut=walk.edge.length, fill=MAX_RETAINED_M
        ):
            continue

        replacements = {id(walk): works, id(arm): (approach,)}
        return tuple(
            (f, tuple(q for p in ps for q in replacements.get(id(p), (p,))), axis)
            for f, ps, axis in accesses
        )
    return accesses
