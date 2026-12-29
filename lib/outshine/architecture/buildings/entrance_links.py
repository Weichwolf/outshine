"""Join a stranded crossing to the foot of a fixed street entrance."""

import numpy as np
import shapely

from outshine.architecture.transport.hillside_walks import TurningSpace
from outshine.architecture.transport.pavement_link_layouts import (
    LINK_REACH_M,
    LINK_WIDTH_M,
    PavementLinkLayout,
)
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .entrances import RISER_M, WALK_WIDTH_M
from .stair_approaches import _stair_landing


def _landing(front):
    # Retain the stair toe and allow up to one kerb at the street edge.
    walk = front.walk
    if (
        front.stairs is None
        or walk is None
        or walk.courses
        or not front.approach.buffer(CONTACT_TOLERANCE_M).covers(walk.footprint)
        or np.max(abs(walk.mesh.vertices[:, 2] - front.ground)) > RISER_M
    ):
        return None
    toe, landing = _stair_landing(front)
    normal = (landing - toe) / (WALK_WIDTH_M / 2)
    axis = shapely.LineString([toe, toe + WALK_WIDTH_M * normal])
    depth = walk.footprint.intersection(axis).length
    centre = toe + depth / 2 * normal
    if not walk.footprint.covers(shapely.Point(centre).buffer(LINK_WIDTH_M / 2)):
        return None
    return centre, normal[::-1] * [-1, 1]


def _terminal(crossing):
    if not crossing.marked or crossing.connected_course is None:
        return None
    ports = shapely.get_coordinates(crossing.course)[[0, -1]]
    path = shapely.get_coordinates(crossing.connected_course)
    distances = np.linalg.norm(ports[:, None] - path[[0, -1]], axis=2)
    i, j = np.unravel_index(distances.argmin(), distances.shape)
    if distances[i, j] > PASSAGE_WIDTH_M:
        return None
    incoming = path if j else path[::-1]
    start = ports[i]
    direction = start - ports[1 - i]
    direction /= np.linalg.norm(direction)
    # The old path may end slightly inside its landing. Keep its whole trace.
    if (incoming[-1] - start) @ direction > CONTACT_TOLERANCE_M:
        return None
    if distances[i, j] <= CONTACT_TOLERANCE_M:
        incoming = incoming[:-1]
    return incoming, start, start + PASSAGE_WIDTH_M * direction


def entrance_links(crossings, fronts):
    terminals = [(c, t) for c in crossings if (t := _terminal(c)) is not None]
    if not terminals:
        return
    landings = [
        (key, p) for key, front in fronts.items() if (p := _landing(front)) is not None
    ]
    if not landings:
        return
    sites = shapely.STRtree([shapely.Point(p) for _, (p, _) in landings])
    for crossing, (incoming, start, bend) in terminals:
        i = sites.nearest(shapely.Point(bend))
        key, (centre, along) = landings[i]
        front = fronts[key]
        if np.linalg.norm(bend - centre) > LINK_REACH_M or front.walk.courses:
            continue
        # Enter parallel to the facade so the inner edge clears the stair rail.
        sign = 1 if (bend - centre) @ along >= 0 else -1
        lead = centre + sign * WALK_WIDTH_M * along
        course = shapely.LineString([start, bend, lead, centre])
        traversal = shapely.LineString([*incoming, *course.coords])
        if not traversal.is_simple or course.length > LINK_REACH_M:
            continue
        strip = course.buffer(LINK_WIDTH_M / 2, cap_style="flat", quad_segs=16)
        floor = front.walk.footprint
        area = strip.union(floor)
        if (
            area.geom_type != "Polygon"
            or area.interiors
            or area.intersects(front.stairs.buffer(-CONTACT_TOLERANCE_M))
        ):
            continue
        turn = TurningSpace(floor, shapely.LineString(), front.ground)
        yield key, crossing, PavementLinkLayout(course, traversal, area, landing=turn)
