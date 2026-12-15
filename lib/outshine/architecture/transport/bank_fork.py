"""Continue a hillside road and stair walk through an uphill T junction."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area

from .bank_crossing import _fits_ground
from .bank_junction import _grades
from .bank_walk import MAX_RETAINED_M, CrossingExit, KerbApproach, _panel, _strip
from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS
from .stair_continuations import _eligible
from .stairs import GROUND_FLIGHT_LIMIT, GROUND_LANDING_M, fit_counted_stairway


def _next_crossing(walk, paths, origin, up, span):
    start = shapely.get_coordinates(walk.edge)
    width = walk.edge.length
    axis = walk.direction
    # Find the next full crossing on the same public walk.
    hits = []
    used = []
    for line, t, w in paths:
        if abs(w - width) > 1e-5 or not _eligible(t):
            continue
        if line.buffer(1e-5).covers(shapely.LineString([walk.edge.centroid, walk.rim])):
            used.append(line)
        if len(line.coords) != 2:
            continue
        a, b = np.asarray(line.coords)
        if (b - a) @ up < 0:
            a, b = b, a
        distance = (a - start.mean(axis=0)) @ axis
        if (
            abs((a - start.mean(axis=0)) @ up) < width / 3
            and 3 * width < distance < 3 * span
            and (b - origin) @ up > span / 2
            and (b - a) @ up > 0.98 * line.length
        ):
            hits.append((line, distance))
    if len(hits) != 1 or len(used) != 1:
        return
    cross, distance = hits[0]
    return used[0], cross, distance


def _side_arm(section, near, up, span, paths, pavement, domain, height):
    """Set the through level from the highest point on the uphill tie."""

    def cut(y):
        line = shapely.LineString(section(y)).intersection(pavement)
        if line.geom_type == "LineString" and span * 0.9 < line.length < 1.2 * span:
            return np.asarray(line.coords)[[0, -1]]

    first = cut(near)
    if first is None:
        return
    border = pavement.boundary.buffer(2e-6)
    for reach in np.arange(span, span / 2, -span / 40):
        last = cut(near + reach)
        if last is None:
            continue
        side = _strip(first, last)
        kerbs = shapely.MultiLineString(list(zip(first, last, strict=True)))
        if (
            not border.covers(kerbs)
            or side.difference(pavement).area > 1e-6
            or not domain.covers(side)
            or any(line.distance(side) < w / 2 for line, _, w in paths)
        ):
            continue
        break
    else:
        return
    climb = last.mean(axis=0) - first.mean(axis=0)
    length = np.linalg.norm(climb)
    limit = GRADE_LIMITS["minor"]
    target = height(np.linspace(*last, 41))
    # Budget against the shorter normal run. Reserve the transverse
    # relief for triangles spanning different heights at the terrain tie.
    fall = min(MAXIMUM_GRADE, ROAD_CROSSFALL_LIMIT) * 0.9
    level = target.max() + np.ptp(target) - reach * limit * 0.90 - near * fall
    if not np.isfinite(level) or np.ptp(target) > ROAD_CROSSFALL_LIMIT * span:
        return
    gradient = fall * up
    side_panel = KerbApproach(
        side,
        shapely.LineString(),
        level + near * fall,
        0,
        "road",
        first[0],
        gradient,
        kerbs,
        climb / length,
        up,
        last,
        height,
    )
    return side_panel, level, fall, first


def _ascent(walk, walkway, distance, z, span):
    width = walk.edge.length
    start = shapely.get_coordinates(walk.edge)
    axis = walk.direction
    n = int(np.ceil((z - walk.elevation) / 0.18))
    if not 2 <= n <= GROUND_FLIGHT_LIMIT:
        return
    flight_length = 0.06 + (n - 1) * 0.3
    if distance - width / 2 - flight_length < 2 * GROUND_LANDING_M:
        return
    a = start.mean(axis=0) + GROUND_LANDING_M * axis
    b = a + flight_length * axis
    line = shapely.LineString([a, b])
    stair = fit_counted_stairway(
        line, width, (walk.elevation, z), n, walk.material, minimum_going=0.30
    )
    if stair is None:
        return
    bottom, top = (port.edge for port in stair.ports)
    foot = _panel(
        _strip(start, bottom),
        [start, bottom],
        walk.elevation,
        walk.material,
        a,
        np.zeros(2),
        bottom,
    )
    landing = walkway.intersection(_strip(top, top + 4 * span * axis))
    if (
        landing.geom_type != "Polygon"
        or landing.is_empty
        or not landing.boundary.buffer(2e-6).covers(shapely.LineString(top))
    ):
        return
    cap = _panel(landing, [top], z, walk.material, b, np.zeros(2), top)
    return stair, foot, cap, line


def _fork(tie, walk, paths, pavement, domain, height):
    axis = walk.direction
    origin = tie.lip.mean(axis=0)
    up = axis[::-1] * [1, -1]
    if up @ tie.gradient < 0:
        up = -up
    width = walk.edge.length
    span = np.ptp((tie.lip - origin) @ up)
    start = shapely.get_coordinates(walk.edge)
    offset = (start - origin) @ up
    if (
        len(tie.lip) != 2
        or axis @ tie.direction < 0.99
        or not span / 2 < -offset.max() < span
        or not 0 < (start.mean(axis=0) - origin) @ axis < span
    ):
        return
    next_crossing = _next_crossing(walk, paths, origin, up, span)
    if next_crossing is None:
        return
    path, cross, distance = next_crossing

    def section(y):
        p = origin + y * up
        return np.array([p - span * axis, p + 4 * span * axis])

    near = span / 2 + width / 10
    side = _side_arm(section, near, up, span, paths, pavement, domain, height)
    if side is None:
        return
    side_panel, level, fall, first = side
    gradient = fall * up
    limit = GRADE_LIMITS["minor"]
    # Only extend through an uninterrupted terminal corridor. A side or
    # end cut inside the pavement would leave a transverse retaining wall.
    window = _strip(section(-span), section(near))
    across = tie.lip[1] - tie.lip[0]
    edge = np.array([origin - across, origin + across])
    forward = _strip(edge, edge + 4 * span * tie.direction)
    area = pavement.intersection(window).intersection(forward)
    far = shapely.LineString(edge + 4 * span * tie.direction)
    if area.intersects(far) or area.intersects(shapely.LineString(section(-span))):
        return
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or not area.boundary.buffer(1e-5).covers(
            shapely.MultiLineString([tie.lip, first])
        )
    ):
        return
    # The flat ends of two road ribbons can leave a thin wedge at the bend.
    # Close only narrow gaps within the junction.
    area = (
        area.buffer(0.04, join_style="mitre")
        .buffer(-0.04, join_style="mitre")
        .intersection(domain)
    )
    if area.geom_type != "Polygon" or area.interiors:
        return
    opening = route_area(cross, width).intersection(domain)
    if not opening.intersects(area):
        return
    kerb = offset.max()
    head = opening.difference(pavement)
    lower = _strip(section(-span), section(kerb))
    apron = head.difference(lower)
    plane = _panel(area, [tie.lip, first], level, "road", origin, gradient)
    approach = replace(tie, terrain=plane.heights)
    if not _grades(approach, limit) or not _grades(side_panel, limit):
        return
    walkway = (
        route_area(path, width)
        .intersection(domain)
        .intersection(_strip(start, start + 4 * span * axis))
    )
    if (
        walkway.geom_type != "Polygon"
        or walkway.intersects(shapely.LineString(start + 4 * span * axis))
        or not walkway.intersects(opening)
    ):
        return
    ascent = _ascent(walk, walkway, distance, level + kerb * fall, span)
    if ascent is None:
        return
    stair, foot, cap, line = ascent
    top = stair.ports[-1].edge
    ramp = _panel(apron, [], level, walk.material, origin, gradient)
    # Carry the crossing plane along the narrow verge. Independent
    # retaining faces here would leave a trench between parallel guards.
    lip = top[np.argmax((top - origin) @ up)]
    strip = np.array([lip, lip + width * up])
    verge = (
        _strip(strip, strip + 4 * span * axis)
        .intersection(domain)
        .difference(area)
        .difference(opening)
    )
    if (
        apron.is_empty
        or verge.is_empty
        or not cap.footprint.dwithin(apron, 1e-6)
        or not verge.dwithin(area, 1e-6)
        or verge.intersection(pavement).area > 1e-5
    ):
        return
    shoulder = _panel(verge, [], level, "ground", origin, gradient)
    # Suppress retaining faces and guards at shared edges.
    panels = [plane, ramp, cap, side_panel, shoulder]
    for i, p in enumerate(panels):
        other = shapely.union_all(
            [domain.boundary, *(q.footprint.boundary for q in panels if q is not p)]
        )
        panels[i] = replace(p, rim=p.rim.difference(other.buffer(4e-6)))
    flight = stair, (foot, *panels), line
    return approach, flight, (path, cross)


def continue_bank_forks(accesses, routes, pavement, domain, blockers, height):
    """Replace the terrain blends only after the complete fork fits."""
    panels = [p for _, ps, _ in accesses for p in ps]
    ties = [p for p in panels if isinstance(p, KerbApproach) and p.material == "road"]
    if not ties:
        return accesses
    paths = [
        (g, t, w)
        for l, t in routes
        if t.get("class") == "path" and (w := at_grade_width(t))
        for g in shapely.get_parts(l)
        if g.geom_type == "LineString" and g.intersects(domain)
    ]
    occupied = [*blockers, *(f.footprint for f, _, _ in accesses)]
    for tie in ties:
        for walk in panels:
            if not isinstance(walk, CrossingExit):
                continue
            result = _fork(tie, walk, paths, pavement, domain, height)
            if result is None:
                continue
            approach, flight, used = result
            if not _fits_ground(
                [flight], [approach], height, cut=walk.edge.length, fill=MAX_RETAINED_M
            ):
                continue
            pieces = [flight[0].footprint, *(p.footprint for p in flight[1])]
            area = shapely.union_all(pieces, grid_size=1e-6)
            if (
                area.geom_type != "Polygon"
                or area.interiors
                or area.area < sum(p.area for p in pieces) - 1e-5
                or area.difference(domain).area > 1e-5
                or walk.footprint.difference(area).area > 1e-5
                or any(
                    area.intersects(b) and area.intersection(b).area > 1e-5
                    for b in [
                        *occupied,
                        *(p.footprint for p in panels if p is not walk),
                    ]
                )
                or any(
                    g not in used
                    and g.dwithin(area, w / 2)
                    and area.intersection(route_area(g, w)).area > 1e-5
                    for g, _, w in paths
                )
            ):
                continue
            updated = [
                (f, tuple(approach if p is tie else p for p in ps if p is not walk), l)
                for f, ps, l in accesses
            ]
            return (*updated, flight)
    return accesses
