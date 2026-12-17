"""Recover ground traffic incidence where a ramp stops inside a paved junction."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .service_maneuver import SWEEP_MARGIN_M, VEHICLE_WIDTH_OFFSETS_M


@dataclass(frozen=True, slots=True)
class RampExit:
    tip: shapely.Point
    junction: shapely.Point
    street: shapely.LineString
    domain: tuple
    lane_offsets: tuple[float, float]


def _outer_lane(course):
    return 0.5 * course.width * (1 - 1 / course.lanes)


def connect_ramp_courses(courses, domains, ramps, pavement):
    if not ramps:
        return
    ramp_ids = set(ramps)
    index = shapely.STRtree([course.footprint for course in courses])
    axes = shapely.STRtree([course.axis for course in courses])
    clearance = VEHICLE_WIDTH_OFFSETS_M.max() + SWEEP_MARGIN_M
    for i in ramps:
        for end, neighbour in ((0, 1), (-1, -2)):
            ramp = courses[i]
            xy = shapely.get_coordinates(ramp.axis)
            tip = shapely.Point(xy[end])
            if any(j != i for j in axes.query(tip, "intersects")):
                continue
            hosts = [
                j
                for j in index.query(tip, "within")
                if i != j and domains[i] == domains[j]
            ]
            if len(hosts) != 1:
                continue
            j = hosts[0]
            host = courses[j]
            if j in ramp_ids or host.axis.intersects(ramp.axis):
                continue
            tangent = xy[end] - xy[neighbour]
            length = np.linalg.norm(tangent)
            if length <= CONTACT_TOLERANCE_M:
                continue
            reach = min(ramp.width, host.width) / 2
            ray = shapely.LineString([xy[end], xy[end] + tangent * (reach / length)])
            node = ray.intersection(host.axis)
            if node.is_empty or node.geom_type != "Point":
                continue
            link = shapely.LineString([xy[end], node.coords[0]])
            if not pavement.covers(link.buffer(clearance)):
                continue
            # Preserve the approach tangent. A separate short edge would
            # artificially limit the turning radius to the size of the gap.
            xy[end] = node.coords[0]
            axis = shapely.LineString(xy)
            target = shapely.snap(host.axis, node, CONTACT_TOLERANCE_M)
            if not axis.is_simple or not target.intersects(node):
                continue
            strip = link.buffer(ramp.width / 2, cap_style="flat")
            contact = host.footprint.intersection(strip).intersection(pavement)
            exit_contact = ramp.exit_contact
            if ramp.directions == ((1,) if end == -1 else (-1,)):
                exit_contact = RampExit(
                    tip,
                    node,
                    host.axis,
                    domains[i],
                    (_outer_lane(ramp), _outer_lane(host)),
                )
            courses[i] = replace(
                ramp,
                axis=axis,
                footprint=ramp.footprint.union(contact),
                exit_contact=exit_contact,
            )
            courses[j] = replace(host, axis=target)
