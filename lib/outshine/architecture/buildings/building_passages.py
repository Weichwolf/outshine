"""Recover covered pedestrian connections from mapped tunnel and approach segments."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.footway_joins import public_footway
from outshine.architecture.transport.route_class import NON_PUBLIC
from outshine.geometry.polygons import polygons
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import at_grade_width, route_area

from .building_footprints import building_footprint_omission
from .structures import suppressed

JOIN_TOLERANCE_M = 0.6
PORTAL_OVERLAP_M = 0.9
PORTAL_WIDTH_M = 2.4
GROUND_CEILING_M = 2.6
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
    ground_axis: shapely.LineString | None = None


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


def ground_passages(transport, roofs, extent, height, occupied, water):
    """Follow public ground-floor through routes with two outdoor connections."""
    walks = [
        (part, tags, width)
        for geometry, tags in transport
        if tags.get("class") == "path"
        and tags.get("access") not in NON_PUBLIC
        and tags.get("foot") not in NON_PUBLIC
        and (width := at_grade_width(tags))
        for part in shapely.get_parts(geometry)
        if not part.is_empty
    ]
    axes = [
        (i, line, tags, width)
        for i, (line, tags, width) in enumerate(walks)
        if public_footway(tags)
        and tags.get("level") in (0, "0")
        and line.geom_type == "LineString"
        and len(line.coords) == 2
        and width <= PORTAL_WIDTH_M
    ]
    if not axes or not roofs:
        return
    buildings = shapely.STRtree(list(roofs))
    paths = shapely.STRtree([line for line, _, _ in walks])
    claimed = set(occupied)
    for i, line, tags, width in axes:
        if not extent.covers(line):
            continue
        ends = shapely.get_point(line, [0, -1])
        if any(not any(j != i for j in paths.query(pt, "intersects")) for pt in ends):
            continue
        hits = buildings.query(line, "intersects")
        if len(hits) != 1:
            continue
        footprint = buildings.geometries[hits[0]]
        if footprint in claimed:
            continue
        span = footprint.intersection(line)
        if span.geom_type != "LineString" or span.length < PORTAL_WIDTH_M:
            continue
        xy = np.asarray(span.coords)
        if len(xy) != 2 or np.min(shapely.distance(ends, span)) < 2 * width:
            continue
        along = (xy[1] - xy[0]) / span.length
        corridor = route_area(
            shapely.LineString(xy + np.array([[-1], [1]]) * PORTAL_OVERLAP_M * along),
            width,
        )
        if not extent.covers(corridor) or (
            water is not None and corridor.intersects(water)
        ):
            continue
        if len(buildings.query(corridor, "intersects")) != 1 or any(
            j != i for j in paths.query(corridor, "intersects")
        ):
            continue
        # Both sides must remain supported. Reject grazes and side openings.
        if len(list(polygons(footprint.difference(corridor)))) != 2:
            continue
        samples = shapely.get_coordinates(shapely.segmentize(corridor.boundary, 1))
        z = height(samples)
        if not np.isfinite(z).all():
            continue
        claimed.add(footprint)
        yield (
            footprint,
            BuildingPassage(
                span,
                corridor,
                tags,
                float(z.min()),
                float(z.max()) + GROUND_CEILING_M,
                vault=False,
                ground_axis=line,
            ),
        )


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
