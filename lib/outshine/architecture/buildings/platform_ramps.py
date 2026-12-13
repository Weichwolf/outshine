"""Join exposed platform ends to open terrain without crossing a track."""

from dataclasses import replace
from itertools import pairwise

import numpy as np
import shapely

from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    MINIMUM_END_CROSSFALL_REACH_M,
)
from outshine.architecture.transport.stair_branches import StairApron
from outshine.terrain.ground_surface import ROAD_WIDTH, at_grade_width

from .station_walks import JOIN_RUN_M, MAXIMUM_TOE_CORRECTION_M, open_crossing_walk
from .surface_platforms import (
    BOARDING_SAMPLE_M,
    MINIMUM_BOARDING_RUN_M,
    PlatformEndRamp,
    PlatformLanding,
)


def _end_ramp(platform, edge, direction, height, extent, blocked):
    join = shapely.LineString(edge)
    top = platform.heights(edge)
    level = top.mean()
    if np.max(abs(top - level)) > MAXIMUM_TOE_CORRECTION_M:
        return None
    # The cubic apron blend has peak derivative 1.5 at its midpoint.
    rise = np.max(abs(level - height(edge)))
    reach = max(MINIMUM_END_CROSSFALL_REACH_M, 1.5 * rise / MAXIMUM_GRADE)
    if not np.isfinite(reach):
        return None
    for _ in range(3):
        far = edge + direction * reach
        outline = shapely.Polygon(np.vstack([edge, far[::-1]]))
        clearance = shapely.Polygon(
            np.vstack([edge, far[::-1] + direction * JOIN_RUN_M])
        )
        if (
            not extent.covers(clearance)
            or blocked.query(clearance, predicate="intersects").size
        ):
            return None
        apron = StairApron(outline, join, level, reach, "paving")
        stations = np.linspace(0, reach, 1 + int(np.ceil(reach / BOARDING_SAMPLE_M)))
        section = np.vstack((edge, edge.mean(axis=0)))
        xy = section + stations[:, None, None] * direction
        points = xy.reshape(-1, 2)
        z = apron.heights(np.column_stack([points, height(points)])).reshape(-1, 3)
        if not np.isfinite(z).all():
            return None
        grade = np.max(abs(np.diff(z, axis=0))) / stations[1]
        if grade <= MAXIMUM_GRADE:
            return apron
        reach *= grade / MAXIMUM_GRADE
    return None


def platform_ramp(platform, height, extent, obstacles):
    if platform.landings or not platform.boarding_edges:
        return None
    width = ROAD_WIDTH["path"]
    rim = shapely.orient_polygons(platform.footprint).exterior
    boarding = shapely.union_all(platform.boarding_edges)
    blocked = shapely.STRtree(obstacles)
    for a, b in sorted(
        pairwise(rim.coords), key=lambda e: -np.linalg.norm(np.subtract(*e))
    ):
        segment = shapely.LineString((a, b))
        if segment.length < width:
            break
        tangent = np.subtract(b, a) / segment.length
        centre = np.mean((a, b), axis=0)
        edge = centre + np.array([[-0.5], [0.5]]) * width * tangent
        join = shapely.LineString(edge)
        if join.dwithin(boarding, JOIN_RUN_M):
            continue
        direction = tangent[::-1] * [1, -1]
        inside = centre - JOIN_RUN_M * direction
        if not platform.footprint.covers(shapely.Point(inside).buffer(width / 2)):
            continue
        ramp = _end_ramp(platform, edge, direction, height, extent, blocked)
        if ramp is None or ramp.footprint.intersection(platform.footprint).area > 1e-6:
            continue
        approach = shapely.LineString((inside, centre))
        landing = PlatformLanding(edge, ramp.elevation, JOIN_RUN_M, approach)
        opening = join.buffer(1e-5)
        if platform.open_boundary is not None:
            opening = opening.union(platform.open_boundary)
        return replace(platform, landings=(landing,), open_boundary=opening), ramp
    return None


def connect_open_platforms(platforms, formations, height, extent, obstacles):
    blocked = [*obstacles, *(bed.footprint for bed in formations)]
    result, ramps = [], []
    for p in platforms:
        if p.on_tunnel_approach:
            access = platform_ramp(
                p,
                height,
                extent,
                [*blocked, *(q.footprint for q in platforms if q is not p)],
            )
            if access:
                p, ramp = access
                ramps.append(ramp)
                blocked.append(ramp.footprint)
        result.append(p)
    return tuple(result), tuple(ramps)


def _walk_end(platform, route, height):
    """Keep the through walk at grade and rise inside the non-boarding end."""
    origin, along, across = platform.origin, platform.along, platform.across
    points = shapely.get_coordinates(platform.footprint) - origin
    span = points @ along
    contact = (
        shapely.get_coordinates(route.intersection(platform.footprint)) - origin
    ) @ along
    if not len(contact):
        return None
    sign = 1 if contact.min() - span.min() < span.max() - contact.max() else -1
    direction = sign * along
    toe = (sign * contact).max() + JOIN_RUN_M
    boarding = (shapely.get_coordinates(platform.boarding_edges) - origin) @ direction
    if toe >= boarding.min():
        return None
    side = points @ across
    limits = np.array([side.min() - 1, side.max() + 1])

    def section(at):
        return origin + at * direction + np.outer(limits, across)

    cut = shapely.LineString(section(toe)).intersection(platform.footprint)
    if cut.geom_type != "LineString" or cut.length < ROAD_WIDTH["path"]:
        return None
    xy = shapely.get_coordinates(
        cut.interpolate(
            np.linspace(0, cut.length, 1 + int(np.ceil(cut.length / BOARDING_SAMPLE_M)))
        )
    )
    offsets = (xy - origin) @ across
    ground = height(xy)
    if not np.isfinite(ground).all():
        return None
    # The ramp twists from the ground crossfall to the boarding crossfall.
    # Reserve slope for both before choosing the longitudinal run.
    crossfall = max(
        abs(platform.crossfall), np.max(abs(np.diff(ground) / np.diff(offsets)))
    )
    if crossfall >= MAXIMUM_GRADE:
        return None
    grade = np.sqrt(MAXIMUM_GRADE**2 - crossfall**2)
    end = (sign * span).max()

    def beyond(at):
        return shapely.Polygon(np.vstack([section(at), section(end + 1)[::-1]]))

    shape = platform.footprint.intersection(beyond(toe))
    if shape.geom_type != "Polygon" or shape.intersects(route):
        return None
    for crest in np.arange(toe + BOARDING_SAMPLE_M, end, BOARDING_SAMPLE_M):
        run = crest - toe
        top = platform.heights(xy + direction * run)
        # Reserve the change in rise across the width for diagonal mesh edges.
        rise = top - ground
        if np.max(abs(rise)) + np.ptp(rise) <= run * grade:
            break
    else:
        return None
    level = beyond(crest)
    edges = tuple(
        part
        for edge in platform.boarding_edges
        for part in shapely.get_parts(edge.intersection(level))
        if part.length >= MINIMUM_BOARDING_RUN_M
    )
    if not edges:
        return None
    ramp = PlatformEndRamp(
        direction, toe, run, offsets, ground, shapely.LineString(section(crest))
    )
    return replace(platform, footprint=shape, boarding_edges=edges, end_ramp=ramp)


def fit_crossing_walks(platforms, transport, panels, height, halls):
    if not platforms or not panels:
        return platforms
    crossings = shapely.STRtree([axis for p in panels for axis in p.axes])
    walks = [
        (line, width)
        for geom, tags in transport
        if tags.get("subclass") == "footway" and (width := at_grade_width(tags))
        for line in shapely.get_parts(geom)
        if line.geom_type == "LineString" and crossings.query(line, "intersects").size
    ]
    result = []
    for platform in platforms:
        if platform.boarding_edges and not platform.landings:
            for line, width in walks:
                if line.crosses(platform.footprint) and line.boundary.disjoint(
                    platform.footprint
                ):
                    walk = line.buffer(width / 2, cap_style="flat", join_style="mitre")
                    fitted = _walk_end(platform, walk, height)
                    if fitted is not None and open_crossing_walk(
                        halls, walk, platform.footprint, height
                    ):
                        platform = fitted
                        break
        result.append(platform)
    return tuple(result)
