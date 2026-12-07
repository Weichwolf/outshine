"""Fit the northern motorway exit from the main road to its western approach."""

import numpy as np
import shapely
from outshine.architecture.transport.road_bore_approaches import fit_open_road_approach
from outshine.architecture.transport.road_connection import cubic_road_connection
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.terrain.ground_surface import (
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from shapely.ops import substring

from .north_road_review import _course


def _port(axis, north_m):
    x0, _, x1, _ = axis.bounds
    point = axis.intersection(shapely.LineString([(x0, north_m), (x1, north_m)]))
    if point.geom_type != "Point" or point.is_empty:
        raise ValueError("An approach station must intersect its road once")
    station = axis.project(point)
    tangent = np.subtract(
        axis.interpolate(station + 0.025).coords[0],
        axis.interpolate(station - 0.025).coords[0],
    )
    return (np.asarray(point.coords[0]), tangent), station


def west_courses(source, proposal):
    main, main_travel = _course(source, (proposal["main"],))
    landing, landing_travel = _course(source, (proposal["landing"],))
    if main_travel != 1 or landing_travel != 1:
        raise ValueError("The relocated ramp must keep the northbound movement")
    start, first = _port(main, proposal["start_north_m"])
    finish, last = _port(landing, proposal["finish_north_m"])
    axis = cubic_road_connection(
        start,
        finish,
        handles=proposal["handles"],
        minimum_radius_m=proposal["minimum_radius_m"],
        error_m=0.025,
    )
    if axis is None:
        raise ValueError("No tangent ramp fits the selected stations")
    kept = {
        proposal["main"]: [
            *substring(main, 0, first).coords,
            *list(substring(main, first, main.length).coords)[1:],
        ],
        proposal["replaced"][0]: axis.coords,
        proposal["landing"]: substring(landing, last, landing.length).coords,
    }
    return axis, kept


def fit_west_ramp(axis, source, world, proposal):
    width = proposal["width_m"]
    scope = axis.buffer(width)
    selected = {proposal["main"], proposal["landing"], *proposal["replaced"]}
    occupied = []
    for layer, geometry, tags in source.features:
        if tags.get("id") in selected or not scope.intersects(geometry):
            continue
        if layer in {"building", "water"}:
            occupied.append(geometry)
        elif layer == "transportation" and (metres := at_grade_width(tags)):
            occupied.append(route_area(geometry, metres))

    native = indexed_surface_elevations(world["road"])
    ports = np.array(axis.coords)[[0, -1]]

    def height(xy):
        ground = source.height(xy)
        at_port = (
            np.min(np.linalg.norm(xy[:, None] - ports, axis=2), axis=1) < 2 * width
        )
        paved = native(xy[at_port], ceiling=ground[at_port] + width / 2)
        ground[at_port] = np.where(np.isfinite(paved), paved, ground[at_port])
        return ground

    road = fit_open_road_approach(
        axis,
        width,
        GRADE_LIMITS["motorway"],
        width / 2,
        height,
        shapely.union_all(occupied),
    )
    if road is None:
        raise ValueError("No grade-feasible retained ramp fits the selected ports")
    return road


def replace_west_features(data, tile, source, proposal, kept):
    if tuple(proposal["tile"]) != tile:
        return data
    layer = data["transportation"]
    removed = set(proposal["replaced"][1:])
    stride = WORLD_CELLS >> tile[0]
    origin = np.asarray(tile[1:]) * stride
    rows = []
    for feature in layer["features"]:
        owner = feature["id"]
        if owner in removed:
            continue
        if owner in kept:
            lonlat = np.asarray(kept[owner]) / source.metres + [source.lon, source.lat]
            world = np.asarray([grid_point(*point) for point in lonlat])
            xy = (world - origin) * (layer["extent"] / stride)
            properties = feature["properties"]
            if owner == proposal["replaced"][0]:
                properties = properties | {"width": proposal["width_m"]}
            feature = feature | {
                "properties": properties,
                "geometry": {"type": "LineString", "coordinates": xy.tolist()},
            }
        rows.append(feature)
    return data | {"transportation": layer | {"features": rows}}


def check_west_ramp(source, world, axis, fit, proposal):
    graph = source.transport_graph
    paths = graph.paths
    (link,) = (p for p in paths if p.source[1] == proposal["replaced"][0])
    (main,) = (p for p in paths if p.source[1] == proposal["main"])
    (landing,) = (p for p in paths if p.source[1] == proposal["landing"])
    if (
        link.attributes.directions != (1,)
        or link.nodes[0] not in main.nodes[1:-1]
        or (link.nodes[-1], landing.nodes[0]) not in set(graph.connections("motor"))
        or any(p.source[1] in proposal["replaced"][1:] for p in paths)
    ):
        raise ValueError("The new ramp must retain the outlet and remove the old route")

    roads = indexed_surface_elevations(world["road"])
    xyz = fit.points.reshape(-1, 3)
    probes = xyz[fit.faces].mean(axis=1)
    error = float(np.max(abs(roads(probes[:, :2]) - probes[:, 2])))
    if not np.isfinite(error) or error > 0.003:
        raise ValueError(
            f"The edited world does not expose the ramp pavement: {error:.4f} m"
        )

    stations = np.linspace(0, axis.length, 1 + int(np.ceil(axis.length / 0.25)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    fitted = indexed_surface_elevations((xyz, fit.faces))(xy[1:-1])
    built = roads(xy[1:-1])
    if not np.allclose(fitted, built, rtol=0, atol=0.003):
        raise ValueError("The emitted ramp must remain continuous along its centre")
    grade = float(np.max(abs(np.diff(built) / np.diff(stations[1:-1]))))
    if grade > GRADE_LIMITS["motorway"] + 2e-5:
        raise ValueError(f"The emitted ramp grade exceeds the road limit: {grade:.4f}")

    ends = fit.points[[0, -1], 0, None] + np.linspace(0.1, 0.9, 9)[None, :, None] * (
        fit.points[[0, -1], -1, None] - fit.points[[0, -1], 0, None]
    )
    forward = np.stack((xy[0] - xy[1], xy[-1] - xy[-2]))
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    samples = ends[..., :2] + forward[:, None] * 0.02
    step = float(
        np.max(abs(roads(samples.reshape(-1, 2)).reshape(2, -1) - ends[..., 2]))
    )
    if not np.isfinite(step) or step > 0.025:
        raise ValueError(f"The west ramp leaves a step at a contact: {step:.4f} m")
    return {
        "length_m": axis.length,
        "grade": grade,
        "contact_step_m": step,
        "surface_probes": len(probes),
    }
