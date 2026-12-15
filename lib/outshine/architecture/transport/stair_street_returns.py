"""Turn a free walk end back up or down to a nearby public street."""

from itertools import pairwise

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area

from .passage_pavement import MAXIMUM_GRADE
from .route_class import NON_PUBLIC
from .stair_continuations import ExitApron
from .stair_walk_profile import MAX_CUT_FILL_M, WalkPanel, WalkVerge
from .stairs import (
    COMPACT_STAIR_WIDTH_M,
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    fit_stairway_with_rest,
)


def _public_edges(routes, search):
    for line, tags in routes:
        if (
            tags.get("class") not in {"minor", "service"}
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not (width := at_grade_width(tags))
            or not line.dwithin(search, width / 2)
        ):
            continue
        for part in shapely.get_parts(line):
            if part.dwithin(search, width / 2):
                yield route_area(part, width).boundary


def _turns(verge, roads, routes):
    end = np.array(verge.edge.centroid.coords[0])
    reach = 4 * verge.edge.length
    search = shapely.Point(end).buffer(reach)
    public = shapely.union_all(list(_public_edges(routes, search))).buffer(2e-6)
    edges = []
    for part in shapely.get_parts(roads.boundary.intersection(search)):
        if part.geom_type == "LineString":
            edges.extend(shapely.LineString(pair) for pair in pairwise(part.coords))
    forward = np.array(verge.footprint.centroid.coords[0]) - end
    for edge in sorted(
        edges, key=lambda e: (e.distance(verge.edge.centroid), e.bounds)
    ):
        if edge.length < COMPACT_STAIR_WIDTH_M:
            continue
        tangent = np.subtract(*edge.coords) / edge.length
        if tangent @ forward < 0:
            tangent *= -1
        normal = tangent[::-1] * [1, -1]
        gap = (edge.coords[0] - end) @ normal
        if gap < 0:
            gap, normal = -gap, -normal
        # Leave a complete landing behind the first riser and another
        # between the top tread and the street. Avoid the junction corner.
        if gap < 2 * GROUND_LANDING_M or normal @ forward >= 0:
            continue
        half = COMPACT_STAIR_WIDTH_M / 2
        for shift in (
            GROUND_LANDING_M,
            (GROUND_LANDING_M + verge.edge.length) / 2,
            verge.edge.length,
        ):
            centre = end + shift * tangent
            target = centre + gap * normal
            rim = np.array([target + half * tangent, target - half * tangent])
            contact = shapely.LineString(rim)
            if not edge.buffer(1e-6).covers(contact) or not public.covers(contact):
                continue
            for advance in (half, 0):
                entry = centre + advance * normal
                first = np.array([entry + half * tangent, entry - half * tangent])
                back = first - GROUND_LANDING_M * normal
                points = np.vstack((first, back, verge.footprint.exterior.coords))
                turn = shapely.MultiPoint(points).convex_hull
                port = shapely.LineString(first)
                boundary = turn.boundary.buffer(2e-6)
                if boundary.covers(port) and boundary.covers(verge.edge):
                    yield turn, entry, target, rim, normal


def _street_return(verge, roads, routes, domain, blocked, height):
    material = verge.pavement
    for turn, start, target, rim, direction in _turns(verge, roads, routes):
        end = target - GROUND_LANDING_M * direction
        axis = shapely.LineString([start, end])
        if not domain.covers(turn) or not domain.covers(shapely.LineString(rim)):
            continue
        samples = height(np.linspace(*rim, 9))
        if not np.isfinite(samples).all() or np.max(abs(np.diff(samples))) > (
            COMPACT_STAIR_WIDTH_M / 8 * MAXIMUM_GRADE
        ):
            continue
        level = float(samples.mean())
        flight = fit_stairway_with_rest(
            axis,
            COMPACT_STAIR_WIDTH_M,
            verge.elevation,
            level,
            material,
            rest_depth=GROUND_LANDING_M,
            max_risers=GROUND_FLIGHT_LIMIT,
        )
        if flight is None:
            continue
        first, last = (shapely.LineString(p.edge) for p in flight.ports)
        arrival = shapely.MultiPoint(
            np.vstack((flight.ports[-1].edge, rim))
        ).convex_hull
        areas = [turn, flight.footprint, arrival]
        footprint = shapely.union_all(areas, grid_size=1e-6)
        if (
            footprint.geom_type != "Polygon"
            or footprint.area < sum(a.area for a in areas) - 1e-5
            or not domain.covers(footprint)
            or blocked(footprint)
        ):
            continue
        # Limit the new retaining edges on the inside of a hillside turn.
        xy = np.vstack((turn.exterior.coords, flight.sections.reshape(-1, 2)))
        levels = np.r_[
            np.full(len(turn.exterior.coords), verge.elevation),
            np.repeat(np.r_[flight.heights, level], 2),
        ]
        if not np.all(abs(height(xy) - levels) <= MAX_CUT_FILL_M):
            continue
        retaining = turn.boundary.difference(
            shapely.union_all([verge.edge, first]), grid_size=1e-6
        )
        landing = WalkPanel(
            turn,
            first,
            verge.elevation,
            GROUND_LANDING_M,
            material,
            start,
            np.zeros(2),
            retaining,
        )
        apron = ExitApron(
            arrival, last, level, GROUND_LANDING_M, material, target, direction, height
        )
        return flight, (landing, apron), axis
    return None


def connect_street_returns(extensions, roads, routes, domain, blockers, height):
    """Publish a turn, stair and street landing together or keep the verge."""
    if not any(isinstance(a, WalkVerge) for _, exits, _ in extensions for a in exits):
        return extensions, ()
    occupied = [
        *(stair.footprint for stair, _, _ in extensions),
        *(a.footprint for _, exits, _ in extensions for a in exits),
    ]
    paths = [
        route_area(part, width)
        for line, tags in routes
        if tags.get("class") == "path" and (width := at_grade_width(tags))
        for part in shapely.get_parts(line)
        if part.intersects(domain)
    ]
    index = shapely.STRtree(shapely.get_parts([*blockers, *paths]))
    result = []
    links = []
    for stair, exits, axis in extensions:
        keep = []
        for apron in exits:
            if not isinstance(apron, WalkVerge):
                keep.append(apron)
                continue

            def blocked(footprint, replacing=apron.footprint):
                neighbours = index.geometries[index.query(footprint)]
                return np.any(
                    shapely.area(
                        shapely.intersection(neighbours, footprint, grid_size=1e-6)
                    )
                    > 1e-5
                ) or any(
                    footprint.intersection(other, grid_size=1e-6).area > 1e-5
                    for other in occupied
                    if other is not replacing
                )

            link = _street_return(apron, roads, routes, domain, blocked, height)
            if link is None:
                keep.append(apron)
            else:
                flight, platforms, _ = link
                occupied.extend([flight.footprint, *(p.footprint for p in platforms)])
                links.append(link)
        result.append((stair, tuple(keep), axis))
    return tuple(result), tuple(links)
