"""Compare approaches to covered walks while keeping side junctions fixed."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PAVED_WALK_MATERIALS, at_grade_width

from .crossing_approaches import _local_surfaces
from .passage_side_walks import SideReturn, side_return
from .retained_bends import fit_retained_bend
from .retaining_contacts import pavement_retaining_contacts
from .road_grades import SHOULDER_GRADE
from .service_walks import _nearby_paths, _pavement_mesh, _walk_obstruction
from .walk_approach_grades import PASSAGE_WIDTH_M


@dataclass(frozen=True, slots=True)
class PassageApproach:
    """A graded proposal pending wall, side access and drainage design."""

    course: shapely.LineString
    footprint: shapely.Polygon
    floor: Mesh
    links: tuple
    direct: shapely.LineString
    side_returns: tuple[SideReturn, ...] = ()


def passage_retaining_contacts(plan, ground):
    """Seat the whole approach while leaving each shared landing open."""
    if len(plan.side_returns) != len(plan.links):
        return None
    openings = shapely.union_all([side.seam for side in plan.side_returns])
    clearance = openings.buffer(2 * CONTACT_TOLERANCE_M)
    walls = []
    for walk in (plan, *plan.side_returns):
        rim = walk.footprint.boundary.buffer(CONTACT_TOLERANCE_M)
        contact = pavement_retaining_contacts(
            walk.floor, ground, rim.difference(clearance)
        )
        if contact is None:
            return None
        walls.append(contact)
    return tuple(np.concatenate(parts) for parts in zip(*walls, strict=True))


def _layouts(plan, gate, width):
    """Retain the fork landing and shorten the first return in whole widths."""
    points = np.array(plan.course.coords)
    direction = points[1] - points[0]
    length = np.linalg.norm(direction)
    along = direction / length
    points[0] += width / 2 * along
    direct = shapely.LineString([points[0], points[-1], gate])
    yield direct
    for steps in reversed(range(int(length / width))):
        folded = points.copy()
        folded[1:3] -= steps * width * along
        if (folded[1] - folded[0]) @ along < width:
            continue
        yield shapely.LineString([*folded, gate])


def _side_links(routes, leg, width):
    for axis in _nearby_paths(routes, leg, width):
        ends = shapely.get_point(axis, [0, -1])
        near = shapely.dwithin(ends, leg, PASSAGE_WIDTH_M / 2)
        if near.sum() != 1:
            continue
        link = axis if near[0] else axis.reverse()
        if shapely.Point(link.coords[0]).distance(leg.boundary) > width:
            yield link


def _mesh(local, names):
    xyz = np.concatenate([local[k][0][local[k][1]] for k in names]).reshape(-1, 3)
    return Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))


def passage_approaches(passage, returns, routes, surfaces, reserved):
    width = at_grade_width(passage.properties)
    axis = passage.ground_axis
    for plan in returns:
        turn = shapely.Point(plan.course.coords[-1])
        if not axis.boundary.dwithin(turn, CONTACT_TOLERANCE_M):
            continue
        portal = min(
            passage.route.coords, key=lambda xy: turn.distance(shapely.Point(xy))
        )
        # Put the upper seam just outside the facade on the fitted floor.
        access = shapely.LineString([turn, portal])
        if access.length <= width:
            continue
        gate = access.interpolate(-PASSAGE_WIDTH_M / 4).coords[0]
        leg = shapely.LineString([turn, gate])
        links = tuple(_side_links(routes, leg, width))
        if not links:
            continue
        window = plan.footprint.union(leg).buffer(2 * width)
        local = _local_surfaces(surfaces, window, tuple(surfaces))
        pavement = _mesh(local, PAVED_WALK_MATERIALS)
        ground = _mesh(local, local)
        layouts = _layouts(plan, gate, width)
        direct = next(layouts)
        for course in (direct, *layouts):
            area = course.buffer(width / 2, cap_style="flat", join_style="mitre")
            if (
                not course.is_simple
                or area.intersects(reserved)
                or _walk_obstruction(local, area)
            ):
                continue
            floor = fit_retained_bend(
                course,
                area,
                width,
                course,
                leg,
                pavement,
                ground,
                SHOULDER_GRADE,
                full_width=True,
                side_links=links,
                maximum_change_m=2 * width,
            )
            if floor is not None:
                sides = []
                for link in links:
                    contact = _pavement_mesh(surfaces, link.buffer(width))
                    candidate = side_return(
                        link, area, floor, width, contact, reserved, surfaces
                    )
                    if candidate is not None:
                        sides.append(candidate)
                yield PassageApproach(course, area, floor, links, direct, tuple(sides))
                break
