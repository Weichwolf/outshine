"""Recover covered pedestrian connections from mapped tunnel and approach segments."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import at_grade_width, route_area

from .building_footprints import building_footprint_omission
from .structures import suppressed

JOIN_TOLERANCE_M = 0.6
PORTAL_OVERLAP_M = 0.9
PORTAL_WIDTH_M = 2.4
VAULT_RISE_M = 0.85
VAULT_HEIGHT_M = 3.0
VAULT_SLAB_M = 0.4
MIN_PASSAGE_BUILDING_M = VAULT_HEIGHT_M + VAULT_SLAB_M


def passage_axis(passage):
    xy = shapely.get_coordinates(passage.route)
    origin, end = xy[[0, -1]]
    baseline = end - origin
    length = np.linalg.norm(baseline)
    if length < PORTAL_WIDTH_M:
        return
    along = baseline / length
    normal = np.array([-along[1], along[0]])
    if np.max(np.abs((xy - origin) @ normal)) > 1e-6:
        return
    return origin, end, along, normal


def vault_profile(crown):
    radius = PORTAL_WIDTH_M / 2
    angle = np.linspace(-np.pi / 2, np.pi / 2, 25)
    radial = np.column_stack((np.sin(angle), np.cos(angle)))
    inner = radial * [radius, VAULT_RISE_M] + [0, crown - VAULT_RISE_M]
    return inner, radial


def vault_panels(passage, cut, crown):
    if not passage.vault:
        return
    frame = passage_axis(passage)
    if frame is None:
        return
    origin, end, along, normal = frame
    lateral, elevation = vault_profile(crown)[0].T
    start = origin - PORTAL_OVERLAP_M * along
    stop = end + PORTAL_OVERLAP_M * along
    for lo, hi, lo_z, hi_z in zip(
        lateral[:-1], lateral[1:], elevation[:-1], elevation[1:], strict=True
    ):
        panel = shapely.Polygon(
            [
                start + lo * normal,
                stop + lo * normal,
                stop + hi * normal,
                start + hi * normal,
            ]
        )
        slope = (hi_z - lo_z) / (hi - lo)
        yield cut.intersection(panel), normal, lo_z, (origin @ normal + lo), slope


@dataclass(frozen=True)
class WalkCover:
    footprint: shapely.Geometry
    floor: SurfaceSampler
    width_m: float


@dataclass(frozen=True)
class BuildingPassage:
    route: shapely.LineString
    corridor: shapely.Polygon
    properties: dict
    floor_m: float
    crown_m: float
    vault: bool = True
    cover: WalkCover | None = None


def _passage_cuts(transport, footprints, extent):
    tunnels = [
        (g, t)
        for g, t in transport
        if t.get("class") == "path" and t.get("brunnel") == "tunnel"
    ]
    if not footprints or not tunnels:
        return
    buildings = shapely.STRtree(footprints)
    walks = shapely.STRtree(
        [
            line
            for geometry, tags in transport
            if tags.get("class") == "path" and at_grade_width(tags)
            for line in shapely.get_parts(geometry)
            if line.geom_type == "LineString"
        ]
    )
    for geometry, tags in tunnels:
        for line in shapely.get_parts(geometry.intersection(extent)):
            if line.geom_type != "LineString" or line.length < PORTAL_WIDTH_M:
                continue
            xy = shapely.get_coordinates(shapely.remove_repeated_points(line))
            ends = xy[[0, -1]]
            contacts, _ = walks.query(shapely.points(ends), "dwithin", JOIN_TOLERANCE_M)
            if len(np.unique(contacts)) != 2:
                continue
            directions = ends - xy[[1, -2]]
            exterior = ends + PORTAL_OVERLAP_M * (
                directions / np.linalg.norm(directions, axis=1)[:, None]
            )
            if buildings.query(shapely.points(exterior), "intersects").size:
                continue
            for footprint in buildings.geometries[buildings.query(line, "intersects")]:
                if not footprint.buffer(JOIN_TOLERANCE_M).covers(line):
                    continue
                corridor = route_area(
                    shapely.LineString(np.vstack([exterior[0], xy, exterior[1]])),
                    PORTAL_WIDTH_M,
                )
                yield footprint, line, corridor, tags


def passage_wings(footprints, transport, extent):
    """Infer missing parts only where a connected walk passes through a hidden outline."""
    parents = [
        shape
        for shape, tags in footprints
        if suppressed(tags)
        and not tags.get("render_min_height")
        and tags.get("render_height", 0) > MIN_PASSAGE_BUILDING_M
    ]
    if not parents:
        return
    parts = shapely.STRtree(
        [shape for shape, tags in footprints if not suppressed(tags)]
    )
    routes = {}
    for parent, line, corridor, _ in _passage_cuts(transport, parents, extent):
        # A clipped endpoint cannot establish a portal. Existing parts own their cuts.
        if extent.covers(corridor) and not len(parts.query(corridor, "intersects")):
            routes.setdefault(parent, []).append(line)
    if not routes:
        return
    ground = [(g, width) for g, tags in transport if (width := at_grade_width(tags))]
    axes = shapely.STRtree([g for g, _ in ground])
    claimed = []
    for parent, tags in footprints:
        if parent not in routes:
            continue
        occupied = list(parts.geometries[parts.query(parent, "intersects")])
        occupied.extend(wing for wing in claimed if parent.intersects(wing))
        for index in axes.query(parent, "intersects"):
            axis, width = ground[index]
            for part in shapely.get_parts(axis):
                if part.intersection(parent).length > JOIN_TOLERANCE_M:
                    occupied.append(route_area(part, width))
        remainder = parent.difference(shapely.union_all(occupied))
        for wing in polygons(remainder):
            tolerance = wing.buffer(JOIN_TOLERANCE_M)
            if not any(tolerance.covers(line) for line in routes[parent]):
                continue
            if building_footprint_omission(wing, tags) is not None:
                continue
            claimed.append(wing)
            yield wing, {key: value for key, value in tags.items() if key != "hide_3d"}


def building_passages(transport, footprints, extent, height):
    passages = {}
    for footprint, line, corridor, tags in _passage_cuts(transport, footprints, extent):
        floor_tags = tags | {"brunnel": None, "layer": 0}
        samples = shapely.get_coordinates(
            shapely.segmentize(shapely.GeometryCollection([line, corridor.boundary]), 1)
        )
        elevations = height(samples)
        passages.setdefault(footprint, []).append(
            BuildingPassage(
                line,
                corridor,
                floor_tags,
                float(elevations.min()),
                float(elevations.max()) + VAULT_HEIGHT_M,
            )
        )
    return passages
