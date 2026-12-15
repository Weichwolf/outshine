"""Share a hillside landing grade with a wider street and its first crossing."""

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import route_area

from .passage_pavement import MAXIMUM_GRADE
from .road_landing_grades import WalkGrade
from .stairs import GROUND_LANDING_M


def _arms(course, axes, width):
    node = course.coords[-1]
    incoming = np.subtract(node, course.coords[-2])
    arms = []
    for line, span, grade, _ in axes:
        if line.coords[-1] == node:
            line = line.reverse()
        if line.coords[0] != node or course.covers(line):
            continue
        delta = np.subtract(line.coords[1], node)
        if np.linalg.norm(delta) == 0 or np.linalg.norm(incoming) == 0:
            return
        alignment = (
            delta @ incoming / (np.linalg.norm(delta) * np.linalg.norm(incoming))
        )
        arms.append((alignment, line, span, grade))
    if len(arms) != 2:
        return
    arms.sort(key=lambda arm: -arm[0])
    (ahead, through, span, grade), (turn, branch, other, limit) = arms
    if ahead <= 0.98 or turn > 0.98 or span <= width or other != span:
        return
    if min(through.length, branch.length) < 4 * span:
        return
    return through, branch, span, grade, limit


def _band(line, width, grade, strict=True):
    return line, width, grade, route_area(line, width), strict


def _walk_rows(walks, street, span, zone):
    crossings = []
    for line, width in walks:
        if (
            line.geom_type != "LineString"
            or len(line.coords) != 2
            or not line.crosses(street)
        ):
            continue
        if not span <= line.length <= 2 * span:
            continue
        if all(shapely.Point(p).distance(street) >= span / 2 for p in line.coords):
            crossings.append((line, width))
    if len(crossings) != 1:
        return
    cross, width = crossings[0]
    for point in cross.coords:
        if not any(
            q is not cross and q.dwithin(shapely.Point(point), w / 2) for q, w in walks
        ):
            return
    rows = [_band(cross, width, MAXIMUM_GRADE, WalkGrade.CROSSING)]
    landing = cross.buffer(GROUND_LANDING_M, quad_segs=4)
    # Keep the landing fixed to walk limits even at the edge of the fit.
    for line, size in walks:
        if line is cross:
            continue
        for part in shapely.get_parts(line.intersection(landing)):
            if part.length > 1e-6:
                rows.append(_band(part, size, MAXIMUM_GRADE, WalkGrade.LANDING))
        for part in shapely.get_parts(line.intersection(zone)):
            if part.geom_type != "LineString":
                continue
            for a, b in zip(part.coords[:-1], part.coords[1:], strict=True):
                segment = shapely.LineString([a, b])
                mode = (
                    WalkGrade.CONNECTED
                    if segment.dwithin(cross, size / 2)
                    else WalkGrade.APPROACH
                )
                rows.append(_band(segment, size, MAXIMUM_GRADE, mode))
    return rows


def crossing_turns(rows, area):
    """Connect crossing ends to offset sidewalk axes in both walking frames."""
    cross, span = next(
        (q, width) for q, width, *_, mode in rows if mode is WalkGrade.CROSSING
    )
    boundary = area.boundary
    landings = [
        (i, q, w)
        for i, (q, w, *_, mode) in enumerate(rows)
        if mode is WalkGrade.LANDING
    ]
    fitted = list(rows)
    for i, line, width in landings:
        if line.distance(boundary) >= width / 2:
            fitted[i] = (*rows[i][:-1], WalkGrade.TURN)
    for end in shapely.points(cross.coords):
        contacts = [
            (line, width) for _, line, width in landings if line.dwithin(end, width / 2)
        ]
        if not contacts:
            continue
        line, width = min(
            contacts,
            key=lambda item: (
                end.distance(item[0]),
                -item[1],
                shapely.normalize(item[0]).wkb,
            ),
        )
        centre = line.interpolate(line.project(end))
        if end.distance(centre) < 1e-5:
            continue
        # Keep a shoulder between the turn and pinned terrain. The original
        # full-width landing constraints remain active all the way to the rim.
        turn = min(GROUND_LANDING_M, span, width)
        link = shapely.LineString([end, centre])
        fitted.append(_band(link, turn, MAXIMUM_GRADE, WalkGrade.TURN))
        if line.distance(boundary) < width / 2:
            free = line.difference(boundary.buffer(width / 2))
            for part in shapely.get_parts(free):
                if part.length > 1e-5 and part.dwithin(centre, 1e-6):
                    fitted.append(_band(part, turn, MAXIMUM_GRADE, WalkGrade.TURN))
    turns = [bed for _, _, _, bed, mode in fitted if mode is WalkGrade.TURN]
    if turns and all(area.covers(bed) for bed in turns):
        return fitted
    return None


def junction_fit(course, core, width, limit, axes, envelope, context, pavement):
    fixed, paths, walk_surfaces = context
    for direction in (1, -1):
        line = course if direction == 1 else course.reverse()
        end = line.project(shapely.Point(core.coords[-1 if direction == 1 else 0]))
        if line.length - end > 2 * width:
            continue
        arms = _arms(line, axes, width)
        if arms is None:
            continue
        through, branch, span, grade, other = arms
        approach = substring(line, max(0, line.length - 2 * span), line.length)
        outgoing = substring(through, 0, 4 * span)
        side = substring(branch, 0, 4 * span)
        zone = shapely.union_all(
            [q.buffer(2 * span, quad_segs=2) for q in (approach, outgoing, side)]
        )
        extension = substring(through, 0, 2 * span)
        walks = [(q, w) for q, w in paths if q.dwithin(zone, w / 2)]
        # Include centre lines just outside the boundary whose pavement
        # still intersects the work area.
        if not walks:
            continue
        window = zone.buffer(max(w for _, w in walks) / 2)
        rows = _walk_rows(walks, extension, span, window)
        if not rows:
            continue
        start = line.project(shapely.Point(core.coords[0 if direction == 1 else -1]))
        target = substring(line, start, line.length)
        main = _band(target, width, limit)
        continuation = _band(extension, span, grade)
        if not pavement.covers(continuation[3]) or not pavement.covers(main[3]):
            continue
        area = envelope.union(zone)
        # Only release ordinary walk pavement covered by the participating
        # path axes. Retain stairs, earlier landings and unmatched surfaces.
        released = (
            shapely.union_all([route_area(q, w) for q, w in walks])
            .intersection(window)
            .buffer(1e-5)
        )

        reserved = [*fixed.geometries[fixed.query(area, "intersects")]]
        reserved.extend(
            p.intersection(area).difference(released)
            for p in walk_surfaces
            if p.intersects(area)
        )
        reserved.extend(
            route_area(q, w)
            for q, w in paths
            if not q.dwithin(zone, w / 2) and q.dwithin(area, w / 2)
        )
        rows = [
            main,
            continuation,
            _band(outgoing, span, grade, False),
            _band(side, span, other, False),
            *rows,
        ]
        yield area, reserved, rows, (through, branch)
