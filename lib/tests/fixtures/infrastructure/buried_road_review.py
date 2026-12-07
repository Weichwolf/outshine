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


def _foundations(source, footprint):
    areas = source.buildings_in(footprint, select=lambda _, tags: uses_foundation(tags))
    return min(
        (
            item.sole_m
            for item in building_foundations(tuple(areas), source.coarse_height)
        ),
        default=np.inf,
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
        bore = level_road_bore(axis, width)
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
    if any(
        area.intersects(footprint)
        for layer, area, _ in source.features
        if layer == "water"
    ):
        raise ValueError("This covered design requires dry overburden")
    samples = shapely.get_coordinates(shapely.segmentize(footprint, PROFILE_SPACING_M))
    overburden = min(
        source.coarse_height(samples).min(), _foundations(source, footprint)
    )
    if not np.isfinite(overburden):
        raise ValueError("Missing elevations for the covered road plan")
    crown = np.floor(overburden + source.datum - 2 * MINIMUM_COVER_M)
    return source, bores, crown - LINING_DEPTH - PREFERRED_CLEARANCE


def _surface_minimum(world, area):
    grid_m = 1e-6
    lower, upper = np.array(area.bounds).reshape(2, 2)
    overlaps, lowest = [], np.inf
    for material in (*SOIL_MATERIALS, *ROUTE_MATERIALS):
        vertices, faces = world.get(material, ((), ()))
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


def check_bores(design, source, world, radius):
    frame, bores, absolute_floor = design
    bounds = (-radius, -radius, radius, radius)
    extent = shapely.box(*bounds)

    def project(xy):
        return source.metric(*(xy / frame.metres + [frame.lon, frame.lat]).T)

    floor = absolute_floor - source.datum
    ceiling = floor + PREFERRED_CLEARANCE
    products, counts, cover = [], [], []
    for bore in bores:
        local = shapely.transform(bore.axis, project)
        axis = local.intersection(extent)
        footprint = shapely.transform(bore.footprint, project).intersection(extent)
        if (
            axis.geom_type != "LineString"
            or shapely.intersects_xy(extent, *np.asarray(local.coords)[[0, -1]].T).any()
        ):
            raise ValueError("A covered continuation needs two external ends")
        cover_m = min(
            _surface_minimum(world, footprint), _foundations(source, footprint)
        )
        cover_m -= ceiling + LINING_DEPTH
        if not np.isfinite(cover_m) or cover_m < MINIMUM_COVER_M:
            raise ValueError(f"Insufficient finished overburden: {cover_m:.3f} m")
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
        counts.append(len(points))
        cover.append(cover_m)
    return products, {
        "bore_samples": counts,
        "bore_cover_m": cover,
        "bore_floor_absolute_m": absolute_floor,
        "bore_clearance_m": PREFERRED_CLEARANCE,
    }
