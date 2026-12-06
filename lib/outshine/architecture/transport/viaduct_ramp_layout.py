"""Road ramp axes and their contact regions."""

from dataclasses import dataclass

import shapely

from outshine.terrain.ground_surface import path_width, route_area


@dataclass(frozen=True, slots=True)
class RampWidening:
    course: shapely.LineString
    ground: shapely.LineString
    width_m: float
    ground_width_m: float


@dataclass(frozen=True, slots=True)
class RampLayout:
    courses: tuple
    ground: tuple
    carried: tuple[shapely.LineString, ...]
    root: shapely.Geometry
    toes: tuple
    junction: shapely.Point
    rise_m: float
    profile_axes: tuple[shapely.LineString, ...] | None = None
    relayered_axes: tuple[tuple[int, shapely.LineString], ...] = ()
    widenings: tuple[RampWidening, ...] = ()


def walking_crossings(source, axis, width):
    road = route_area(axis, width)
    for name, path, tags in source.viaduct_context:
        if (
            name != "transportation"
            or tags.get("class") != "path"
            or tags.get("subclass") not in {"footway", "path", "pedestrian"}
            or tags.get("layer", 0)
            or tags.get("brunnel")
            or not axis.crosses(path)
        ):
            continue
        crossing = route_area(path, path_width(tags)).intersection(road)
        if crossing.area:
            yield crossing


def first_walking_crossing(source, axis, width):
    first = axis.length
    for crossing in walking_crossings(source, axis, width):
        stations = shapely.line_locate_point(
            axis, shapely.points(shapely.get_coordinates(crossing))
        )
        if len(stations):
            first = min(first, float(stations.min()))
    return first if first < axis.length else None
