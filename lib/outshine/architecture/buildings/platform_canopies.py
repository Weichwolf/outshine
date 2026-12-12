"""Identify platform roof observations and retain their boarding geometry."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.architecture.transport.elevated_rail import (
    TRACK_HALF_WIDTH,
    deck_rail_mode,
)
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_approaches import rail_neighbors

MINIMUM_PLATFORM_OVERLAP = 0.6
MINIMUM_ROOF_ASPECT = 3.0
CLIPPED_EDGE_TOLERANCE_M = 0.20
SUPPORT_RADIUS = 0.16


@dataclass(frozen=True)
class PlatformCanopy:
    footprint: shapely.Polygon
    platform: shapely.Geometry
    roof_height: float
    rail_space: shapely.Geometry
    platform_layer: int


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


def _parallel_offsets(tracks, footprint, width, span, centre, axis):
    vicinity = footprint.buffer(width)
    across = axis[::-1] * [-1, 1]
    for rail in tracks.geometries[tracks.query(footprint, "dwithin", width)]:
        for part in shapely.get_parts(rail.intersection(vicinity)):
            if part.geom_type != "LineString" or part.length < span / 2:
                continue
            points = shapely.get_coordinates(part)
            if abs((points[-1] - points[0]) @ axis) >= 0.75 * part.length:
                yield float(np.median((points - centre) @ across))


def _covered_platform(footprint, boarding, candidates):
    areas, layers = zip(*(boarding[index] for index in candidates), strict=True)
    covered = shapely.intersection(footprint, areas)
    sizes = shapely.area(covered)
    minimum = MINIMUM_PLATFORM_OVERLAP * footprint.area
    best = sizes.argmax()
    if sizes[best] >= minimum:
        return areas[best], layers[best]
    used = {layer for layer, size in zip(layers, sizes, strict=True) if size > 1e-6}
    if sizes.sum() < minimum or (len(used) > 1 and used != {0, 1}):
        return None
    combined = shapely.union_all(covered[sizes > 1e-6], grid_size=1e-6)
    if combined.geom_type == "Polygon" and combined.area >= minimum:
        return combined, max(used)
    return None


def platform_canopies(features, footprints, routes=None):
    boarding = [
        (p, tags.get("layer", 0))
        for name, geom, tags in features
        if name == "transportation"
        and tags.get("subclass") == "platform"
        and tags.get("layer", 0) >= 0
        and not tags.get("brunnel")
        and not tags.get("level")
        for p in platform_outlines(geom)
    ]
    platforms = shapely.STRtree([p for p, _ in boarding])
    if not len(platforms.geometries):
        return {}
    tracks = rail_neighbors(features)[1] if routes is None else shapely.STRtree(routes)
    elevated = shapely.STRtree(
        [
            part
            for name, geom, tags in features
            if name == "transportation"
            and deck_rail_mode(tags)
            and (tags.get("layer", 0) > 0 or tags.get("brunnel") == "bridge")
            for part in shapely.get_parts(geom)
            if part.geom_type == "LineString"
        ]
    )
    canopies = {}
    full_roofs = []
    for footprint, tags in sorted(footprints, key=lambda pair: -pair[0].area):
        roof_height = tags.get("render_height", 0)
        if tags.get("render_min_height", 0) != 0 or not 3.5 <= roof_height <= 7.0:
            continue
        candidates = platforms.query(footprint, "intersects")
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
        covered = _covered_platform(footprint, boarding, candidates)
        if covered is None:
            continue
        match, layer = covered
        if layer and tags.get("building") not in (None, "yes", "roof", "train_station"):
            continue
        box = np.asarray(footprint.minimum_rotated_rectangle.exterior.coords)[:4]
        edges = np.diff(box[:3], axis=0)
        lengths = np.linalg.norm(edges, axis=1)
        span, width = max(lengths), min(lengths)
        if span < MINIMUM_ROOF_ASPECT * width:
            continue
        axis = edges[lengths.argmax()] / span
        centre = box.mean(axis=0)
        if (
            layer
            and next(
                _parallel_offsets(elevated, footprint, width, span, centre, axis), None
            )
            is not None
        ):
            continue
        parallel = tuple(
            _parallel_offsets(tracks, footprint, width, span, centre, axis)
        )
        edge = max(width / 2 - TRACK_HALF_WIDTH, width / 4)
        if not parallel or min(parallel) >= -edge or max(parallel) <= edge:
            continue
        nearby = tracks.geometries[tracks.query(footprint, "dwithin", TRACK_HALF_WIDTH)]
        # Reserve the end clearance too, or a walkway corner clips the terminal.
        rail_space = shapely.union_all(
            shapely.buffer(nearby, TRACK_HALF_WIDTH, join_style="mitre")
        ).intersection(footprint.buffer(TRACK_HALF_WIDTH))
        support_zone = footprint.intersection(match).difference(rail_space)
        if support_zone.buffer(-SUPPORT_RADIUS).is_empty:
            continue
        plan = PlatformCanopy(footprint, match, float(roof_height), rail_space, layer)
        full_roofs.append(plan)
        canopies[footprint] = plan
    return canopies


def _annex_outline(footprint, edges, tracks):
    contacts = edges.geometries[edges.query(footprint, "intersects")]
    shared = shapely.length(shapely.intersection(contacts, footprint.boundary))
    if not np.any(shared >= footprint.boundary.length / 4):
        return footprint
    near = tracks.geometries[tracks.query(footprint, "dwithin", TRACK_HALF_WIDTH)]
    if not len(near) or shapely.intersects(near, footprint).any():
        return footprint
    clear = shapely.union_all(
        shapely.buffer(near, TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )
    fitted = footprint.difference(clear, grid_size=1e-6)
    if fitted.geom_type == "Polygon" and fitted.area >= footprint.area / 2:
        return fitted
    return footprint


def fit_platform_annexes(features, footprints, canopies, routes):
    edges = shapely.STRtree(
        [
            plan.footprint.buffer(CLIPPED_EDGE_TOLERANCE_M)
            for plan in canopies
            if plan.platform_layer > 0
        ]
    )
    if not len(edges.geometries):
        return footprints
    tracks = rail_neighbors(features)[1] if routes is None else shapely.STRtree(routes)
    return tuple(
        (
            _annex_outline(footprint, edges, tracks)
            if footprint.area <= (2 * TRACK_HALF_WIDTH) ** 2
            and tags.keys() <= {"id", "render_height", "render_min_height"}
            and not tags.get("render_min_height")
            else footprint,
            tags,
        )
        for footprint, tags in footprints
    )
