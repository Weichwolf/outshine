"""Close steep footways between a fitted bank exit and an existing stair."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area

from .bank_crossing import _fits_ground
from .bank_walk import CrossingExit, _panel, _strip
from .passage_pavement import MAXIMUM_GRADE
from .stair_branches import StairApron
from .stair_continuations import _eligible
from .stair_walk_profile import WalkPanel
from .stairs import GROUND_FLIGHT_LIMIT, GROUND_LANDING_M, fit_stairway_with_rest


def _flight(exit_panel, apron):
    first = shapely.get_coordinates(exit_panel.edge)
    last = shapely.get_coordinates(apron.edge)
    direction = exit_panel.direction
    width = exit_panel.edge.length
    # A skew stair mouth shortens the landing at its inside corner.
    origin = first.mean(axis=0)
    length = ((last - origin) @ direction).min()
    if (
        length <= 2 * GROUND_LANDING_M
        or abs(apron.elevation - exit_panel.elevation) <= MAXIMUM_GRADE * length
    ):
        return
    axis = shapely.LineString(
        [origin + direction * d for d in (GROUND_LANDING_M, length - GROUND_LANDING_M)]
    )
    stair = fit_stairway_with_rest(
        axis,
        width,
        exit_panel.elevation,
        apron.elevation,
        exit_panel.material,
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    if stair is None or np.count_nonzero(np.diff(stair.heights)) < 2:
        return
    start, finish = stair.ports
    entry = _panel(
        _strip(first, start.edge),
        [first, start.edge],
        start.elevation,
        stair.material,
        origin,
        np.zeros(2),
        start.edge,
    )
    # Keep the entire original cap, including the wing beyond the skew edge.
    area = _strip(finish.edge, last).union(apron.footprint, grid_size=1e-6)
    if (
        area.geom_type != "Polygon"
        or area.interiors
        or area.intersection(stair.footprint).area > 1e-5
    ):
        return
    landing = _panel(
        area,
        [finish.edge, last],
        finish.elevation,
        stair.material,
        finish.point,
        np.zeros(2),
        shapely.MultiLineString([finish.edge, last]),
    )
    # Include the landings in the review axis. A retaining face at a
    # flight boundary can otherwise fall just outside the swept strip.
    return stair, (entry, landing), shapely.LineString([origin, last.mean(axis=0)])


def _targets(exit_panel, paths, aprons):
    width = exit_panel.edge.length
    origin = exit_panel.edge.centroid
    for line, t, w in paths:
        if abs(w - width) > 1e-5 or len(line.coords) != 2 or not _eligible(t):
            continue
        if not line.dwithin(origin, 1e-6) or not line.dwithin(
            shapely.Point(exit_panel.rim), 1e-6
        ):
            continue
        for end in line.coords:
            delta = np.array(end) - origin.coords[0]
            if delta @ exit_panel.direction <= exit_panel.reach:
                continue
            # Turning aprons already serve another route. Only a simple
            # receiving apron can be incorporated in the new landing.
            for a in aprons:
                if type(a) is not StairApron or abs(a.edge.length - width) > 1e-5:
                    continue
                if a.edge.centroid.distance(shapely.Point(end)) > 1e-6:
                    continue
                if (
                    np.ptp(shapely.get_coordinates(a.edge) @ exit_panel.direction)
                    > width / 4
                ):
                    continue
                yield line, a


class TerminalLanding(WalkPanel):
    """A free stair end available for a level building connection."""


def _free_landing(apron, stairs, paths, domain, occupied, height):
    """Give the far end of the connected stair a level place to turn around."""
    matches = [
        (stair, stair.ports[1 - i])
        for stair in stairs
        for i, port in enumerate(stair.ports)
        if shapely.LineString(port.edge).equals(apron.edge)
    ]
    if len(matches) != 1:
        return
    stair, port = matches[0]
    if port.elevation >= apron.elevation:
        return
    edge = port.edge
    delta = edge[1] - edge[0]
    outward = delta[::-1] * [-1, 1] / np.linalg.norm(delta)
    rim = edge + GROUND_LANDING_M * outward
    area = _strip(edge, rim)
    if not domain.covers(area) or any(
        b.intersects(area) and area.intersection(b).area > 1e-5 for b in occupied
    ):
        return
    # The incoming stair itself may have a slightly wider map footprint.
    # Leave connected ends to the planner that grades the onward route.
    if any(
        line.dwithin(area, w / 2)
        and not (
            tags.get("subclass") == "steps"
            and line.dwithin(shapely.Point(port.point), 1e-6)
            and line.dwithin(apron.edge.centroid, 1e-6)
        )
        for line, tags, w in paths
    ):
        return
    if np.min(port.elevation - height(rim)) <= GROUND_LANDING_M * MAXIMUM_GRADE:
        return
    panel = _panel(
        area,
        [edge],
        port.elevation,
        stair.material,
        port.point,
        np.zeros(2),
        edge,
        panel_type=TerminalLanding,
    )
    if _fits_ground([], [panel], height):
        return panel


def join_bank_stairs(
    accesses, aprons, routes, pavement, domain, blockers, height, stairs
):
    """Replace the two terrain transitions only when the entire link fits."""
    exits = [p for _, ps, _ in accesses for p in ps if isinstance(p, CrossingExit)]
    if not exits:
        return accesses, set()
    paths = [
        (line, t, w)
        for geom, t in routes
        if t.get("class") == "path" and (w := at_grade_width(t))
        for line in shapely.get_parts(geom)
        if line.geom_type == "LineString" and domain.intersects(line)
    ]
    occupied = [
        pavement,
        *blockers,
        *(f.footprint for f, _, _ in accesses),
        *(p.footprint for _, ps, _ in accesses for p in ps),
    ]
    consumed = set()
    links = []
    for panel in exits:
        targets = list(_targets(panel, paths, aprons))
        if len(targets) != 1:
            continue
        line, apron = targets[0]
        if id(apron) in consumed:
            continue
        flight = _flight(panel, apron)
        if flight is None or not _fits_ground([flight], [], height):
            continue
        stair, landings, _ = flight
        area = shapely.union_all(
            [stair.footprint, *(p.footprint for p in landings)], grid_size=1e-6
        )
        if (
            area.geom_type != "Polygon"
            or area.interiors
            or not domain.covers(area)
            or panel.footprint.difference(area).area > 1e-5
        ):
            continue
        if any(
            b is not panel.footprint
            and b is not apron.footprint
            and area.intersects(b)
            and area.intersection(b).area > 1e-5
            for b in occupied
        ):
            continue
        extra = area.difference(panel.footprint, grid_size=1e-6).difference(
            apron.footprint, grid_size=1e-6
        )
        if any(
            other is not line
            and other.dwithin(extra, w / 2)
            and extra.intersection(route_area(other, w)).area > 1e-5
            for other, _, w in paths
        ):
            continue
        occupied.append(area)
        terminal = _free_landing(apron, stairs, paths, domain, occupied, height)
        if terminal is not None:
            occupied.append(terminal.footprint)
            flight = stair, (*landings, terminal), flight[2]
        links.append(flight)
        consumed.update((id(panel), id(apron)))
    if not consumed:
        return accesses, consumed
    kept = [
        (f, tuple(p for p in ps if id(p) not in consumed), l) for f, ps, l in accesses
    ]
    return (*kept, *links), consumed
