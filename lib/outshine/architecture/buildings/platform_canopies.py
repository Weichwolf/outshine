"""Recover open platform roofs when vector tiles omit the building subtype."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import polygons
from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.elevated_rail import TRACK_HALF_WIDTH
from outshine.architecture.transport.rail_approaches import rail_neighbors
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE

MINIMUM_PLATFORM_OVERLAP = 0.6
MINIMUM_ROOF_ASPECT = 3.0
CLIPPED_EDGE_TOLERANCE_M = 0.20
SUPPORT_SPACING = 12.0
SUPPORT_RADIUS = 0.16
ROOF_SKIN = 0.24


@dataclass(frozen=True)
class PlatformCanopy:
    footprint: shapely.Polygon
    platform: shapely.Geometry
    axis: tuple[float, float]
    roof_height: float
    rail_space: shapely.Geometry


def _alias(footprint, roof):
    if footprint.area <= 0 or not roof.footprint.intersects(footprint):
        return False
    shared = footprint.intersection(roof.footprint)
    if shared.area < 0.97 * footprint.area:
        return False
    edges = footprint.boundary.intersection(
        roof.footprint.boundary.buffer(CLIPPED_EDGE_TOLERANCE_M)
    )
    return edges.length >= 0.5 * footprint.length


def platform_canopies(features, footprints, routes=None):
    platforms = shapely.STRtree(
        [
            p
            for name, geom, tags in features
            if name == "transportation"
            and tags.get("subclass") == "platform"
            and not tags.get("layer")
            and not tags.get("brunnel")
            and not tags.get("level")
            for p in polygons(shapely.make_valid(geom))
        ]
    )
    if not len(platforms.geometries):
        return {}
    tracks = rail_neighbors(features)[1] if routes is None else shapely.STRtree(routes)
    canopies = {}
    full_roofs = []
    for footprint, tags in sorted(footprints, key=lambda pair: -pair[0].area):
        roof_height = tags.get("render_height", 0)
        if tags.get("render_min_height", 0) != 0 or not 3.5 <= roof_height <= 7.0:
            continue
        candidates = platforms.geometries[platforms.query(footprint, "intersects")]
        if not len(candidates):
            continue
        existing = next(
            (
                plan
                for plan in full_roofs
                if plan.roof_height == roof_height and _alias(footprint, plan)
            ),
            None,
        )
        if existing is not None:
            canopies[footprint] = existing
            continue
        cover = shapely.area(shapely.intersection(footprint, candidates))
        match = candidates[cover.argmax()]
        if cover.max() < MINIMUM_PLATFORM_OVERLAP * footprint.area:
            continue
        box = np.asarray(footprint.minimum_rotated_rectangle.exterior.coords)[:4]
        edges = np.diff(box[:3], axis=0)
        lengths = np.linalg.norm(edges, axis=1)
        span, width = max(lengths), min(lengths)
        if span < MINIMUM_ROOF_ASPECT * width:
            continue
        axis = edges[lengths.argmax()] / span
        across = axis[::-1] * [-1, 1]
        rails = tracks.geometries[tracks.query(footprint, "dwithin", width)]
        if not len(rails):
            continue
        parallel = []
        centre = box.mean(axis=0)
        for line in rails:
            for part in shapely.get_parts(line.intersection(footprint.buffer(width))):
                if part.geom_type != "LineString" or part.length < span / 2:
                    continue
                points = shapely.get_coordinates(part)
                offset = (points - centre) @ across
                if abs((points[-1] - points[0]) @ axis) >= 0.75 * part.length:
                    parallel.append(float(np.median(offset)))
        edge = max(width / 2 - TRACK_HALF_WIDTH, width / 4)
        if not parallel or min(parallel) >= -edge or max(parallel) <= edge:
            continue
        nearby = tracks.geometries[tracks.query(footprint, "dwithin", TRACK_HALF_WIDTH)]
        rail_space = shapely.union_all(
            shapely.buffer(
                nearby, TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre"
            )
        ).intersection(footprint.buffer(TRACK_HALF_WIDTH))
        support_zone = footprint.intersection(match).difference(rail_space)
        if support_zone.buffer(-SUPPORT_RADIUS).is_empty:
            continue
        plan = PlatformCanopy(
            footprint, match, tuple(axis), float(roof_height), rail_space
        )
        full_roofs.append(plan)
        canopies[footprint] = plan
    return canopies


def draw_platform_canopies(meshes, canopies, extent, height, rail_mesh):
    rail_index = rail_tops = None
    if canopies and rail_mesh is not None:
        faces = np.asarray(rail_mesh[0])[rail_mesh[1]]
        rail_index = shapely.STRtree(shapely.polygons(faces[:, :, :2]))
        rail_tops = faces[:, :, 2].max(axis=1)
    for canopy in canopies:
        _draw_canopy(meshes, canopy, extent, height, rail_index, rail_tops)


def _draw_canopy(meshes, canopy, extent, height, rail_index, rail_tops):
    axis = np.asarray(canopy.axis)
    for roof in polygons(canopy.footprint.intersection(extent)):
        xy = shapely.get_coordinates(roof)
        along = xy @ axis
        lo, hi = along.min(), along.max()
        if hi - lo < 4:
            continue
        platform_floor = roof.intersection(canopy.platform).difference(
            canopy.rail_space
        )
        available = platform_floor.buffer(-SUPPORT_RADIUS)
        if available.is_empty:
            continue
        centre = np.asarray(available.representative_point().coords)[0]
        stations = np.arange(lo + SUPPORT_SPACING / 2, hi, SUPPORT_SPACING)
        points = centre + (stations - centre @ axis)[:, None] * axis
        supports = shapely.buffer(shapely.points(points), SUPPORT_RADIUS, quad_segs=2)
        supports = supports[shapely.covers(platform_floor, supports)]
        if not len(supports):
            foot = platform_floor.representative_point().buffer(SUPPORT_RADIUS)
            if not platform_floor.covers(foot):
                continue
            supports = [foot]
        top = (
            max(height(xy).max(), float(height(centre[None, :])[0]))
            + canopy.roof_height
        )
        if rail_index is not None:
            under = rail_index.query(roof, "intersects")
            if len(under):
                headroom = LOWER_CLEARANCE["rail"] + ROOF_SKIN
                top = max(top, rail_tops[under].max() + headroom)
        slab(
            meshes,
            "bridge deck",
            roof,
            lambda points, z=top: np.full(len(points), z),
            ROOF_SKIN,
        )
        for post in supports:
            bottom = float(height(shapely.get_coordinates(post)).min())
            slab(
                meshes,
                "bridge deck",
                post,
                lambda points, z=top - ROOF_SKIN: np.full(len(points), z),
                top - ROOF_SKIN - bottom,
            )
