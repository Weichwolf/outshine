"""Leave a reachable landing where a road crossing receives a footway fork."""

from dataclasses import replace

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import eye, hstack, vstack

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PAVED_WALK_MATERIALS, route_area
from outshine.terrain.wall_ground import WallGround

from .crossing_approaches import _bands, _local_surfaces
from .crossing_corridor import _observed_footway, _plan_corridor
from .junction_grade_constraints import junction_road_sections
from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import CROSSING_CROSSFALL, VEHICLE_WHEELBASE_M
from .pavement_junction_fit import (
    _RETAINED_BUDGET,
    _linear_options,
    _rebuild_crossing,
    _solve,
)
from .pavement_links import LINK_SPACING_M
from .service_walks import _clear_arm, _nearby_paths, _pavement_mesh
from .walk_approach_grades import PASSAGE_WIDTH_M

_GRADE = MAXIMUM_GRADE - 0.0002


def _fork_links(crossing, routes):
    """Find a straight approach with a side turn before its next bend."""
    ends = shapely.get_point(crossing.course, [0, -1])
    axis = _observed_footway(crossing, ends, routes)
    if axis is None:
        return
    width = crossing.width
    for line in (axis, axis.reverse()):
        xy = np.asarray(line.coords)
        for i in range(1, len(xy) - 1):
            leg = shapely.LineString(xy[i : i + 2])
            if not leg.buffer(CONTACT_TOLERANCE_M).covers(crossing.course):
                continue
            near, far = sorted(ends, key=leg.project)
            length = leg.project(near)
            if not width < length <= 6 * width:
                continue
            link = shapely.LineString([xy[i], near])
            for side in _nearby_paths(routes, link, width):
                if not side.crosses(link):
                    continue
                turn = side.intersection(link)
                if link.project(turn) <= 3 * width and turn.distance(near) >= width:
                    yield (
                        xy[i - 1],
                        xy[i],
                        np.array(near.coords[0]),
                        np.array(far.coords[0]),
                    )
                    break


def _turn_datum(previous, node, width, surfaces, reserved):
    # Keep the bend within reach of the fixed edge on its other arm.
    arm = _clear_arm(
        node, previous, width, surfaces, reserved, spacing=LINK_SPACING_M / 4
    )
    if arm is None:
        return None
    leg, _ = arm
    mesh = _pavement_mesh(surfaces, leg.buffer(width))
    heights = WallGround.from_triangles(mesh.vertices[mesh.triangles]).heights(
        np.asarray(leg.coords)
    )
    if not np.isfinite(heights).all():
        return None
    allowance = _GRADE * (leg.length - width / 2)
    return np.clip(heights[0], heights[1] - allowance, heights[1] + allowance)


def _fit_landing(corridor, node, direction, width, datum):
    # Reserve half a width at the bend and a full width at the intervening
    # turn. Minimize the extra rise needed to reach the landing.
    start = (corridor.path.coords[0] - node) @ direction

    def solve(mesh, grid, system, rhs, scale, pinned, height_limit):
        offsets = mesh.vertices[:, :2] - node
        run = offsets @ direction
        across = abs(offsets @ (direction[::-1] * [-1, 1]))
        ids = np.flatnonzero(
            (across <= width / 2 + 0.01 + CONTACT_TOLERANCE_M)
            & (run > start)
            & (run < start + width)
        )
        if not len(ids):
            return None
        rows = eye(system.shape[1], format="csr")[ids]
        matrix = vstack((system, rows, -rows), format="csc")
        scales = np.r_[scale, np.ones(2 * len(ids))]
        rise = datum - mesh.vertices[ids, 2]
        reserve = min(1.5 * width, run[ids].min())
        allowance = _GRADE * (run[ids] - reserve)
        bounds = np.r_[rhs, rise + allowance, -rise + allowance]
        # The extra variable relaxes only the approach height envelope.
        # All pedestrian and vehicle limits on the crossing stay hard.
        slack = np.r_[np.zeros(len(rhs)), np.ones(2 * len(ids))]
        free = matrix[:, :-1][:, ~pinned]
        fit = linprog(
            np.r_[np.zeros(free.shape[1]), 1.0],
            A_ub=hstack((free, -slack[:, None]), format="csc"),
            b_ub=bounds,
            bounds=[(-height_limit, height_limit)] * free.shape[1]
            + [(0, _GRADE * reserve)],
            method="highs-ds",
            options=_linear_options(_RETAINED_BUDGET),
        )
        if not fit.success:
            return None
        return _solve(
            mesh,
            grid,
            matrix,
            bounds + slack * fit.fun,
            scales,
            pinned,
            height_limit,
            budget=_RETAINED_BUDGET,
        )

    return _rebuild_crossing(
        corridor.mesh,
        corridor.area,
        corridor.local,
        corridor.carriageways,
        shapely.Polygon(),
        corridor.bands,
        (_GRADE, CROSSING_CROSSFALL - 0.0002),
        0.5,
        None,
        retessellate=True,
        vehicle_reference=shapely.STRtree(corridor.local["road"][2]),
        solve=solve,
    )


def fork_crossing_fits(crossing, routes, surfaces, extent, reserved, receivers):
    width = crossing.width
    if width <= PASSAGE_WIDTH_M:
        return
    for previous, node, near, far in _fork_links(crossing, routes):
        direction = (near - node) / np.linalg.norm(near - node)
        path = shapely.LineString([near - width / 2 * direction, far])
        strip = route_area(path, width)
        if not extent.covers(strip) or reserved.intersects(strip):
            continue
        datum = _turn_datum(previous, node, width, surfaces, reserved)
        if datum is None:
            continue
        # The outer lattice can stop on a pinned scene edge. Both
        # pedestrian landings and the road crossing must remain whole.
        raw = path.buffer(3 * width).intersection(extent)
        corridor = _plan_corridor(
            path,
            raw,
            width / 4,
            crossing.span.centroid,
            routes,
            surfaces,
            extent,
            reserved,
            receivers,
        )
        if corridor is None or not corridor.area.buffer(CONTACT_TOLERANCE_M).covers(
            strip
        ):
            continue
        panels = np.concatenate(
            [corridor.local[name][2] for name in (*PAVED_WALK_MATERIALS, "road")]
        )
        support = shapely.union_all(
            panels[shapely.intersects(panels, strip)], grid_size=CONTACT_TOLERANCE_M / 2
        )
        if not support.buffer(CONTACT_TOLERANCE_M).covers(strip):
            continue
        ((sweep, frame),) = _bands(path, PASSAGE_WIDTH_M / 2 + 0.01, segments=16)
        band = sweep.union(route_area(path, width + 0.02))
        # Include unchanged wheel contacts beyond the pinned edge.
        window = corridor.area.buffer(VEHICLE_WHEELBASE_M / 2)
        road = _local_surfaces(surfaces, window, ("road",))["road"]
        sections = tuple(
            junction_road_sections(
                routes, lambda xy: xy, corridor.area, shapely.union_all(road[2])
            )
        )
        corridor = replace(
            corridor,
            bands=((band, frame),),
            carriageways=sections,
            local=corridor.local | {"road": road},
        )
        fit = _fit_landing(corridor, node, direction, width, datum)
        if fit is not None:
            yield corridor, fit
