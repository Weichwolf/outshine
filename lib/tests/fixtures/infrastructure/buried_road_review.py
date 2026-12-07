"""Check a planned road interior against the finished site in each crop."""

import numpy as np
import shapely
from outshine.architecture.buildings.building_foundations import (
    building_foundations,
    uses_foundation,
)
from outshine.architecture.transport.bridge_passages import PROFILE_SPACING_M
from outshine.architecture.transport.buried_rail import MINIMUM_COVER_M
from outshine.architecture.transport.buried_road import crop_road_bore, level_road_bore
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.road_tunnels import (
    LINING_DEPTH,
    PREFERRED_CLEARANCE,
)
from outshine.architecture.transport.route_class import route_directions
from outshine.geometry.surface_overlay import triangle_weights
from outshine.terrain.ground_surface import (
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)
from outshine.water.optics import BED_MATERIAL
from outshine.water.water_bed import bed_contact_height, inferred_beds
from outshine.water.water_surface import water_bodies


def _foundations(source, footprint):
    areas = source.buildings_in(footprint, select=lambda _, tags: uses_foundation(tags))
    return min(
        (
            item.sole_m
            for item in building_foundations(tuple(areas), source.coarse_height)
        ),
        default=np.inf,
    )


def _water(source, extent):
    return tuple(
        body
        for body in water_bodies(
            source.features,
            extent,
            np.empty((0, 2)),
            source.coarse_height,
            source.covered_height,
            source=source,
            coarse_height=source.coarse_height,
        )
        if not body.pending_culvert
    )


def plan_bores(source, layout):
    bounds = shapely.box(*layout["bore_plan_bounds_m"])
    width = layout["bore_width_m"]
    routes = {
        tags["id"]: (shapely.line_merge(axis, directed=True), route_directions(tags))
        for layer, axis, tags in source.features
        if layer == "transportation" and tags.get("id") in layout["retained_bores"]
    }
    bores = []
    for key in layout["retained_bores"]:
        observed, directions = routes[key]
        if observed.geom_type != "LineString" or len(directions) != 1:
            raise ValueError("Each motorway bore needs a directed through route")
        axis = observed.intersection(bounds)
        if axis.geom_type != "LineString" or axis.is_empty:
            raise ValueError("An observed motorway must cross the covered plan")
        travel = observed.project(shapely.Point(axis.coords[-1])) - observed.project(
            shapely.Point(axis.coords[0])
        )
        if travel * directions[0] < 0:
            axis = shapely.reverse(axis)
        curve, _ = plan_horizontal_axis(
            shapely.get_coordinates(axis),
            {
                "model": "circle",
                "radius_m": layout["bore_curve_radius_m"],
                "error_m": 0.025,
                "end_guard_m": width / 2,
                "maximum_shift_m": width / 2,
            },
        )
        bore = level_road_bore(shapely.LineString(curve), width)
        if bore is None:
            raise ValueError("Motorway section needs a feasible road strip")
        bores.append(bore)
    first, second = bores
    forward = np.subtract(first.axis.coords[-1], first.axis.coords[0])
    backward = np.subtract(second.axis.coords[-1], second.axis.coords[0])
    if forward @ backward >= 0:
        raise ValueError("The two bores must carry opposite directions")
    if first.footprint.distance(second.footprint) < LINING_DEPTH:
        raise ValueError("Insufficient separation between motorway bores")
    footprint = first.footprint.union(second.footprint)
    water = _water(source, bounds)
    terrain = bed_contact_height(source, water, footprint, source.coarse_height)
    samples = shapely.get_coordinates(shapely.segmentize(footprint, PROFILE_SPACING_M))
    overburden = min(terrain(samples).min(), _foundations(source, footprint))
    if not np.isfinite(overburden):
        raise ValueError("Missing elevations for the covered road plan")
    crown = np.floor(overburden + source.datum - 2 * MINIMUM_COVER_M)
    return source, bores, crown - LINING_DEPTH - PREFERRED_CLEARANCE


def _surface_minimum(meshes, area):
    if area.is_empty:
        return np.inf
    grid_m = 1e-6
    lower, upper = np.array(area.bounds).reshape(2, 2)
    overlaps, lowest = [], np.inf
    for vertices, faces in meshes:
        if not len(faces):
            continue
        triangles = np.asarray(vertices)[faces]
        xy = triangles[..., :2]
        near = np.all(xy.max(axis=1) >= lower, axis=1) & np.all(
            xy.min(axis=1) <= upper, axis=1
        )
        triangles = triangles[near]
        polygons = shapely.polygons(triangles[..., :2])
        hits = shapely.intersection(polygons, area)
        covered = (shapely.area(hits) > 0) & (shapely.area(polygons) > 1e-10)
        if not covered.any():
            continue
        overlaps.extend(hits[covered])
        xy, owners = shapely.get_coordinates(hits[covered], return_index=True)
        xyz = triangles[covered][owners]
        weights = triangle_weights(xyz[..., :2], xy)
        lowest = min(lowest, (weights * xyz[..., 2]).sum(axis=1).min())
    uncovered = area.difference(shapely.union_all(overlaps, grid_size=grid_m))
    if uncovered.area > 2 * grid_m * area.length:
        raise ValueError("The bore footprint has missing overburden surfaces")
    return lowest


def check_bores(design, source, world, radius, *, require_crossing=False):
    frame, bores, absolute_floor = design
    bounds = (-radius, -radius, radius, radius)
    extent = shapely.box(*bounds)

    def project(xy):
        return source.metric(*(xy / frame.metres + [frame.lon, frame.lat]).T)

    floor = absolute_floor - source.datum
    ceiling = floor + PREFERRED_CLEARANCE
    products, counts, cover, wet_cover, wet_length = [], [], [], [], []
    water = _water(source, extent)
    wet = shapely.union_all([body.footprint for body in water])
    stage = indexed_surface_elevations(world["water"]) if require_crossing else None
    ground = tuple(
        world.get(name, ((), ())) for name in (*SOIL_MATERIALS, *ROUTE_MATERIALS)
    )
    for bore in bores:
        local = shapely.transform(bore.axis, project)
        axis = local.intersection(extent)
        footprint = shapely.transform(bore.footprint, project).intersection(extent)
        if (
            axis.geom_type != "LineString"
            or shapely.intersects_xy(extent, *np.asarray(local.coords)[[0, -1]].T).any()
        ):
            raise ValueError("A covered continuation needs two external ends")
        wet_area = footprint.intersection(wet)
        beds = tuple(mesh for _, mesh in inferred_beds(source, water, wet_area))
        roof = ceiling + LINING_DEPTH
        cover_m = (
            min(
                _surface_minimum(ground, footprint.difference(wet)),
                _foundations(source, footprint),
            )
            - roof
        )
        wet_cover_m = _surface_minimum(beds, wet_area) - roof
        minimum = min(cover_m, wet_cover_m)
        if not np.isfinite(minimum) or minimum < MINIMUM_COVER_M:
            raise ValueError(f"Insufficient finished overburden: {minimum:.3f} m")
        if require_crossing:
            traversal = axis.intersection(wet)
            if (
                traversal.geom_type != "LineString"
                or traversal.is_empty
                or wet.intersects(shapely.get_point(axis, 0))
                or wet.intersects(shapely.get_point(axis, -1))
            ):
                raise ValueError("The wet traversal must enter and leave at two banks")
            samples = shapely.get_coordinates(shapely.segmentize(traversal, 0.5))[1:-1]
            if not np.isfinite(stage(samples)).all():
                raise ValueError("Missing water surface above the inferred riverbed")
            wet_length.append(traversal.length)
            wet_cover.append(wet_cover_m)
        layers = tuple(
            crop_road_bore(bore, floor, PREFERRED_CLEARANCE, project, bounds)
        )
        (road, lining) = (indexed_surface_elevations(item[1:]) for item in layers)
        points = shapely.get_coordinates(shapely.segmentize(axis, 0.25))[1:-1]
        if not np.allclose(road(points), floor, rtol=0, atol=1e-6) or not np.allclose(
            lining(points), ceiling, rtol=0, atol=1e-6
        ):
            raise ValueError("The bore must have continuous floor and ceiling surfaces")
        products.extend(layers)
        products.extend((BED_MATERIAL, *mesh) for mesh in beds)
        counts.append(len(points))
        cover.append(cover_m)
    report = {
        "bore_samples": counts,
        "bore_cover_m": cover,
        "bore_floor_absolute_m": absolute_floor,
        "bore_clearance_m": PREFERRED_CLEARANCE,
    }
    if require_crossing:
        report |= {"wet_bore_m": wet_length, "bed_cover_m": wet_cover}
    return products, report
