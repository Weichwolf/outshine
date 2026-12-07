"""Replay the two authored northern approaches from the Brisbane bore plan."""

from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.buildings.building_foundations import (
    building_foundations,
    uses_foundation,
)
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.road_bore_approaches import fit_road_bore_approach
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.route_tiles import geography
from outshine.contracts import Mesh
from outshine.geometry.clearance import vertical_clearance
from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from shapely.ops import substring


def _course(source, links):
    paths = [path for path in source.transport_graph.paths if path.source[1] in links]
    if {path.source[1] for path in paths} != set(links):
        raise ValueError("Missing fragments of a selected motorway course")
    lines = [
        shapely.LineString(
            source.metric(*np.asarray([geography(n.point) for n in p.nodes]).T)
        )
        for p in paths
    ]
    axis = shapely.line_merge(shapely.MultiLineString(lines))
    if axis.geom_type != "LineString":
        raise ValueError(
            "The motorway must retain a single joined course across source tiles"
        )
    if axis.coords[-1][1] < axis.coords[0][1]:
        axis = shapely.reverse(axis)
    directions = set()
    for path, line in zip(paths, lines, strict=True):
        span = axis.project(shapely.Point(line.coords[-1])) - axis.project(
            shapely.Point(line.coords[0])
        )
        directions.update(np.sign(span) * np.asarray(path.attributes.directions))
    if len(directions) != 1:
        raise ValueError("The selected motorway course must have one travel direction")
    return axis, directions.pop()


def _portal_axis(source, approach, transition, port, width_m):
    tunnel, travel = _course(source, transition["tunnel"])
    surface, exit_travel = _course(source, transition["surface"])
    if travel != exit_travel or tunnel.coords[-1] != surface.coords[0]:
        raise ValueError("The source courses must meet at a common portal node")
    course = shapely.LineString([*tunnel.coords, *list(surface.coords)[1:]])
    west, _, east, _ = course.bounds
    y = approach["surface_tie_north_m"]
    termination = course.intersection(shapely.LineString([(west, y), (east, y)]))
    entry = port.mean(axis=0)
    point = shapely.Point(entry)
    start = course.project(point)
    if point.distance(course) > width_m / 2:
        raise ValueError("The buried plan does not meet its selected approach")
    normal = port[1] - port[0]
    tangent = normal[::-1] * [-1.0, 1.0]
    tangent *= np.sign(tangent[1]) / np.linalg.norm(tangent)
    lead = entry + 2 * width_m * tangent
    observed = substring(course, start + 4 * width_m, course.project(termination))
    coords = [entry, lead, *observed.coords]
    curve, _ = plan_horizontal_axis(
        coords,
        {
            "model": "circle",
            "radius_m": transition["curve_radius_m"],
            "error_m": 0.025,
            "end_guard_m": width_m / 2,
            "maximum_shift_m": width_m / 2,
        },
    )
    return shapely.LineString(curve), travel


def plan_north_approaches(design, source, layout):
    frame, bores, absolute_floor = design
    approach = layout["north_approach"]
    width = layout["bore_width_m"]
    floor = absolute_floor - source.datum
    results = []
    for core, transition in zip(bores, approach["transitions"], strict=True):
        northern_end = 0 if core.axis.coords[0][1] > core.axis.coords[-1][1] else -1
        terminal = core.sections[northern_end]
        port = source.metric(*(terminal / frame.metres + [frame.lon, frame.lat]).T)
        axis, travel = _portal_axis(source, approach, transition, port, width)
        neighborhood = axis.buffer(width)
        own_roads = {*transition["surface"], transition["deferred_ramp"]}
        upper = shapely.union_all(
            [
                route_area(line, width_m)
                for layer, line, tags in source.features
                if layer == "transportation"
                and tags.get("id") not in own_roads
                and (width_m := at_grade_width(tags)) is not None
                and neighborhood.intersects(line)
            ]
        )
        bodies = shapely.union_all(
            [
                area
                for layer, area, _ in source.features
                if layer == "water" and neighborhood.intersects(area)
            ]
        )
        foundations = building_foundations(
            tuple(
                source.buildings_in(
                    neighborhood,
                    select=lambda _, tags: uses_foundation(tags),
                )
            ),
            source.height,
        )
        fitted = fit_road_bore_approach(
            axis,
            width,
            floor,
            GRADE_LIMITS["motorway"],
            approach["maximum_fill_m"],
            source.height,
            foundations=foundations,
            crossings=upper,
            water=bodies,
        )
        if fitted is None:
            raise ValueError(
                f"No feasible northern approach for {transition['tunnel'][0]}"
            )
        start = shapely.LineString(fitted.points[0, [0, -1], :2])
        if start.hausdorff_distance(shapely.LineString(port)) > 0.025:
            raise ValueError("Mismatched cross sections at the buried join")
        results.append((axis, fitted, travel))
    if results[0][1].footprint.intersects(results[1][1].footprint):
        raise ValueError("The two motorway directions must fit without overlap")
    if results[0][2] != -results[1][2]:
        raise ValueError("The approaches must carry opposing directions")
    return results


def _height_mesh(vertices, faces, bounds):
    xyz, triangles = crop_triangles(np.asarray(vertices), np.asarray(faces), bounds)
    a, b = np.moveaxis(xyz[triangles[:, 1:], :2] - xyz[triangles[:, :1], :2], 1, 0)
    projected = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-10
    return Mesh(xyz, triangles[projected])


def check_north_plan(source, approaches, surface, overpass):
    report = []
    existing = indexed_surface_elevations(surface["road"])
    deck = _height_mesh(*surface["bridge deck"], overpass)
    for axis, bore, travel in approaches:
        sampler = indexed_surface_elevations((bore.points.reshape(-1, 3), bore.faces))
        stations = np.linspace(0, axis.length, int(np.ceil(axis.length / 0.25)) + 1)
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
        z = sampler(xy)
        if not np.isfinite(z[1:-1]).all():
            raise ValueError("The emitted approach has a missing carriageway section")
        grade = float(np.max(abs(np.diff(z[1:-1]) / np.diff(stations[1:-1]))))
        if grade > GRADE_LIMITS["motorway"] + 2e-5:
            raise ValueError(f"The emitted motorway approach is too steep: {grade:.4f}")
        tie = bore.points[-1, 0] + np.linspace(0.05, 0.95, 19)[:, None] * (
            bore.points[-1, -1] - bore.points[-1, 0]
        )
        mismatch = float(np.max(abs(existing(tie[:, :2]) - tie[:, 2])))
        if not np.isfinite(mismatch) or mismatch > 0.025:
            raise ValueError(f"The surface carriageway tie differs by {mismatch:.3f} m")
        floor = _height_mesh(bore.points.reshape(-1, 3), bore.faces, overpass)
        clearance = vertical_clearance(floor, deck)
        if not clearance["valid"] or clearance["minimum_clearance_m"] < bore.clearance:
            raise ValueError(
                f"The existing overpass conflicts with the road: {clearance}"
            )
        report.append(
            {
                "length_m": axis.length,
                "sampled_grade": grade,
                "direction": "north" if travel > 0 else "south",
                "surface_tie_error_m": mismatch,
                "overpass_clearance_m": clearance["minimum_clearance_m"],
                "cover_mouth_xy": bore.points[bore.cover[0][-1], :, :2]
                .mean(axis=0)
                .tolist(),
                "floor_absolute_m": [
                    float(bore.points[0, 0, 2] + source.datum),
                    float(z[-2] + source.datum),
                ],
            }
        )
    return report


def north_tunnels(frame, approaches, source):
    def project(xy):
        return source.metric(*(xy / frame.metres + [frame.lon, frame.lat]).T)

    results = []
    for _, bore, _ in approaches:
        points = bore.points.copy()
        points[..., :2] = project(points[..., :2].reshape(-1, 2)).reshape(
            points.shape[:2] + (2,)
        )
        points[..., 2] += frame.datum - source.datum
        results.append(
            replace(
                bore,
                points=points,
                footprint=shapely.transform(bore.footprint, project),
                openings=shapely.transform(bore.openings, project),
            )
        )
    return tuple(results)


def check_north_openings(world, tunnels, radius, overpass):
    extent = shapely.box(-radius, -radius, radius, radius)
    published = world.support.transport_openings
    if published is None:
        raise ValueError("World assembly did not publish the tunnel cuts")
    roads = indexed_surface_elevations(world["road"])
    deck = indexed_surface_elevations(world["bridge deck"])
    deck_mesh = _height_mesh(*world["bridge deck"], overpass)
    ground = tuple(
        indexed_surface_elevations(world[material])
        for material in (*SOIL_MATERIALS, *ROUTE_MATERIALS)
        if material != "road" and material in world
    )
    samples, bridge_clearance = [], []
    for bore in tunnels:
        opening = bore.openings.intersection(extent)
        if opening.difference(published).area > 1e-5:
            raise ValueError("World assembly lost part of the tunnel opening")
        points = bore.points.reshape(-1, 3)
        xy = points[bore.faces, :2].mean(axis=1)
        xy = xy[shapely.contains_xy(opening, *xy.T)]
        if not len(xy):
            raise ValueError("The crop must contain part of the open approach")
        design = indexed_surface_elevations((points, bore.faces))(xy)
        floor = roads(xy, ceiling=design + 0.002)
        top = roads(xy)
        overhead = top > design + 0.002
        if not np.allclose(floor, design, rtol=0, atol=2e-6):
            raise ValueError(
                "The open roadway is missing or displaced in the emitted mesh"
            )
        if any(np.any(sample(xy) > design + 0.002) for sample in ground):
            raise ValueError("The cut left ground or unrelated pavement above the road")
        if np.any(
            overhead & ((top - design < bore.clearance) | ~np.isfinite(deck(xy)))
        ):
            raise ValueError("The cut left an unsupported or low road surface overhead")
        grade = _height_mesh(points, bore.faces, overpass)
        proof = vertical_clearance(grade, deck_mesh)
        if not proof["valid"] or proof["minimum_clearance_m"] < bore.clearance:
            raise ValueError(f"World assembly lost the clear overpass: {proof}")
        bridge_clearance.append(proof["minimum_clearance_m"])
        samples.append(len(xy))
    return {
        "open_carriageway_probes": samples,
        "overpass_clearance_m": bridge_clearance,
    }
