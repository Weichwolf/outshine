import shapely

from outshine.terrain.ground_surface import (
    at_grade_width,
    ground_route_parts,
    ground_route_source,
    mapped_lane_count,
    route_area,
)

from .bridge_lane_layout import (
    MINIMUM_LANE_WIDTH_M,
    allows_lane_markings,
    lane_divider_paint,
)
from .route_class import route_class
from .route_graph import ROADS, _attributes

TWO_WAY_MARKED_CLASSES = {"primary", "secondary", "tertiary", "trunk"}


def _lane_count(tags, width):
    kind = route_class(tags)
    if (
        not allows_lane_markings(tags)
        or tags.get("junction") == "roundabout"
        or kind in {"track", "raceway"}
    ):
        return 0
    traffic = _attributes(tags)
    if not traffic.public_modes.intersection({"motor", "bus"}):
        return 0
    count = mapped_lane_count(tags)
    if not count and len(traffic.directions) == 2 and kind in TWO_WAY_MARKED_CLASSES:
        count = 2
    return count if count >= 2 and width / count >= MINIMUM_LANE_WIDTH_M else 0


def ground_lane_markings(routes, pavement, reserved, widths, replacements):
    if pavement.is_empty:
        return ()
    domain = pavement.difference(reserved)
    if domain.is_empty:
        return ()
    window = shapely.box(*pavement.bounds)
    retained = ground_route_parts(carried_routes=replacements)
    courses, footprints, owners = [], [], []
    for geometry, tags in routes:
        width = at_grade_width(tags)
        if width is None or route_class(tags) not in ROADS:
            continue
        for part in shapely.get_parts(geometry):
            if part.geom_type != "LineString" or part.is_empty:
                continue
            axis = shapely.normalize(part)
            actual = widths.get(axis, width)
            if not axis.dwithin(window, actual / 2):
                continue
            owner = ground_route_source(axis, tags)
            count = _lane_count(tags, actual)
            for course in retained(axis, tags, carriageway=True):
                envelope = route_area(course, actual).intersection(window)
                if envelope.is_empty:
                    continue
                footprints.append(envelope)
                owners.append(owner)
                if count:
                    courses.append((axis, actual, count, owner, envelope))
    if not courses:
        return ()
    index = shapely.STRtree(footprints)
    paint = []
    for axis, width, count, owner, envelope in courses:
        intersections = [
            index.geometries[i]
            for i in index.query(envelope, "intersects")
            if owners[i] != owner
        ]
        available = envelope.intersection(domain).difference(
            shapely.union_all(intersections)
        )
        if available.is_empty:
            continue
        course_paint = lane_divider_paint(axis, width, count, window=available)
        if course_paint:
            paint.extend(
                shapely.get_parts(
                    shapely.union_all(course_paint).intersection(available)
                )
            )
    return tuple(part for part in paint if part.geom_type == "Polygon")
