"""Fit observed or terrain-derived waterlines within mapped shoreline corridors."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import at_grade_routes
from outshine.terrain.microrelief import terrain_microrelief
from outshine.vegetation.plant_sites import patch_density
from outshine.water.connected_water import STILL_WATER
from outshine.water.shore_grade import smoothstep

JOIN_M = 12.0
RELIEF_STATION_M = 0.75
INFERRED_OFFSET_M = 1.2
INFERRED_STATION_M = 1.5
INFERRED_EDGE_M = 5.0
CONTACT_FADE_M = 5.0
CONTACT_REACH_M = INFERRED_OFFSET_M + INFERRED_STATION_M + CONTACT_FADE_M
NATURAL_WATER_CLASSES = STILL_WATER | {"ocean", "river", "stream"}


@dataclass(frozen=True, slots=True)
class ShorelineChange:
    dry: shapely.Geometry
    wet: shapely.Geometry


def ring_arc(ring, start, stop):
    if start < stop:
        return shapely.get_coordinates(substring(ring, start, stop))
    first = shapely.get_coordinates(substring(ring, start, ring.length))
    last = shapely.get_coordinates(substring(ring, 0, stop))
    return np.concatenate((first, last[1:]))


def terrain_waterline(source, base, offset, join_m, wet_left):
    """Intersect a sampled bank profile with still water across the shore strip."""
    count = int(np.ceil(base.length / RELIEF_STATION_M)) + 1
    distance = np.linspace(0, base.length, count)
    anchors = shapely.get_coordinates(shapely.line_interpolate_point(base, distance))
    tangent = np.gradient(anchors, axis=0)
    across = tangent[:, ::-1] * ([1, -1] if wet_left else [-1, 1])
    across /= np.maximum(np.linalg.norm(across, axis=1, keepdims=True), 1e-10)
    dry_rise = source.covered_height(anchors + 4 * across) - source.covered_height(anchors)
    slope = np.clip(np.where(np.isfinite(dry_rise), dry_rise / 4, 0.08), 0.05, 0.65)
    edge = smoothstep(np.clip(np.minimum(distance, base.length - distance) / join_m, 0, 1))
    offsets = np.linspace(-offset, offset, 9)
    xy = anchors[:, None] + offsets[None, :, None] * across[:, None]
    heights = terrain_microrelief(source, xy.reshape(-1, 2)).reshape(xy.shape[:2])
    heights *= edge[:, None] * (1 - (offsets / offset) ** 2)
    heights += offsets * slope[:, None]
    rows = np.arange(len(anchors))
    upper = np.argmax(heights >= 0, axis=1)
    lo, hi = heights[rows, upper - 1], heights[rows, upper]
    root = offsets[upper - 1] - lo * (offsets[upper] - offsets[upper - 1]) / (hi - lo)
    return anchors + across * root[:, None]


def fitted_ring(ring, coordinates, max_offset, *, join_m=None, terrain_source=None, wet_left=True):
    end_points = shapely.points(coordinates[[0, -1]])
    if (shapely.distance(end_points, ring) > max_offset).any():
        return None
    start, stop = shapely.line_locate_point(ring, end_points)
    if (stop - start) % ring.length > ring.length / 2:
        start, stop = stop, start
        coordinates = coordinates[::-1]
    if start == stop:
        return None
    base = shapely.LineString(ring_arc(ring, start, stop))
    observed = shapely.LineString(coordinates)
    if (
        shapely.hausdorff_distance(
            shapely.segmentize(base, 2), shapely.segmentize(observed, 2)
        )
        > max_offset
    ):
        return None
    width = JOIN_M if join_m is None else join_m
    if terrain_source is not None:
        trace = terrain_waterline(terrain_source, base, max_offset, width, wet_left)
        return np.concatenate((trace, ring_arc(ring, stop, start)[1:]))
    if join_m is not None:
        # Resolve the taper even when observations are widely spaced.
        coordinates = shapely.get_coordinates(shapely.segmentize(observed, 2.0))
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(coordinates, axis=0), axis=1))]
    length = distance[-1]
    if length <= 0:
        return None
    blend = smoothstep(np.clip(np.minimum(distance, length - distance) / width, 0, 1))
    points = shapely.line_interpolate_point(base, distance / length, normalized=True)
    anchors = shapely.get_coordinates(points)
    trace = anchors + blend[:, None] * (coordinates - anchors)
    return np.concatenate((trace, ring_arc(ring, stop, start)[1:]))


def splice_waterline(footprint, coordinates, max_offset, *, join_m=None, terrain_source=None):
    if footprint.geom_type != "Polygon":
        return footprint
    rings = [footprint.exterior, *footprint.interiors]
    for index, ring in enumerate(rings):
        fitted = fitted_ring(
            shapely.LineString(ring), coordinates, max_offset, join_m=join_m,
            terrain_source=terrain_source, wet_left=bool(shapely.is_ccw(ring)) == (index == 0),
        )
        if fitted is None:
            continue
        rings[index] = fitted
        candidate = shapely.Polygon(rings[0], rings[1:])
        return candidate if candidate.is_valid else footprint
    return footprint


def _civil_surfaces(source, extent):
    buildings, routes = [], []
    for layer, geometry, tags in source.features:
        if layer not in ("building", "transportation") or not geometry.intersects(
            extent
        ):
            continue
        if layer == "building":
            buildings.append(shapely.make_valid(geometry))
        else:
            routes.append((geometry, tags))
    surfaces = at_grade_routes(routes, extent)
    footpaths = surfaces.pop("unpaved path")
    return (*buildings, *surfaces.values()), footpaths


def civil_contacts(source, extent):
    structures, footpaths = _civil_surfaces(source, extent)
    return shapely.union_all(structures), footpaths


def refine_coastal_shorelines(source, bodies, recipes):
    """Publish a shared natural contact away from protected civil works."""
    changes = []
    for recipe in recipes:
        xy = np.asarray(recipe["coordinates_lon_lat"], dtype=float)
        offset = float(recipe["max_offset_m"])
        water_class = recipe.get("water_class", "ocean")
        terrain_source = source if recipe.get("terrain_relief", False) else None
        minimum_points = 2 if terrain_source is not None else 3
        if (
            xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < minimum_points
            or not np.isfinite(xy).all()
        ):
            raise ValueError(
                "coastal waterline requires finite longitude/latitude points"
            )
        if not np.isfinite(offset) or offset <= 0:
            raise ValueError(
                "coastal waterline requires a positive finite displacement bound"
            )
        join_m = recipe.get("join_m")
        if join_m is not None:
            join_m = float(join_m)
            if not np.isfinite(join_m) or join_m <= 0:
                raise ValueError("coastal waterline requires a positive finite join length")
        coordinates = source.metric(*xy.T)
        trace = shapely.LineString(coordinates)
        for index, body in enumerate(bodies):
            if (
                body.water_class != water_class or body.source_id != str(recipe["source_id"])
                or body.water_class not in STILL_WATER | {"ocean"} or body.control is not None
            ):
                continue
            if body.footprint.boundary.distance(trace) > offset:
                continue
            updated = splice_waterline(
                body.footprint, coordinates, offset, join_m=join_m, terrain_source=terrain_source,
            )
            if updated is body.footprint:
                continue
            dry = body.footprint.difference(updated)
            wet = updated.difference(body.footprint)
            change = dry.union(wet)
            if change.is_empty:
                continue
            structures, footpaths = civil_contacts(source, change.buffer(offset))
            # An observed retreat may expose an unpaved walking surface.
            path_conflict = wet if recipe.get("expose_unpaved_paths", False) else change
            if change.intersects(structures) or path_conflict.intersects(footpaths):
                continue
            if any(
                wet.intersects(other.footprint) for other in bodies if other is not body
            ):
                continue
            bodies = (
                *bodies[:index],
                replace(body, footprint=updated),
                *bodies[index + 1 :],
            )
            changes.append(ShorelineChange(dry, wet))
            break
    return bodies, tuple(changes)


def inferred_ring(source, ring, extent, protected, *, wet_left):
    xy = shapely.get_coordinates(ring)
    edges = np.stack((xy[:-1], xy[1:]), axis=1)
    sides = edges[:, 1] - edges[:, 0]
    lengths = np.linalg.norm(sides, axis=1)
    selected = (lengths >= INFERRED_EDGE_M) & shapely.intersects(shapely.linestrings(edges), extent)
    if not selected.any():
        return xy
    rows = np.flatnonzero(selected)
    steps = np.ceil(lengths[rows] / INFERRED_STATION_M).astype(int)
    owners = np.repeat(rows, steps - 1)
    rank = np.concatenate([np.arange(1, count) / count for count in steps])
    anchors = xy[owners] + rank[:, None] * sides[owners]
    points = shapely.points(anchors)
    active = shapely.covers(extent, points)
    if not active.any():
        return xy
    samples = points[active]
    away = shapely.distance(samples, extent.boundary)
    for index in protected:
        (rows, _), distances = index.query_nearest(
            samples, max_distance=CONTACT_REACH_M, return_distance=True, all_matches=False,
        )
        away[rows] = np.minimum(away[rows], distances)
    clearance = INFERRED_OFFSET_M + INFERRED_STATION_M
    contact = smoothstep(np.clip((away - clearance) / CONTACT_FADE_M, 0, 1))
    away_from_vertices = lengths[owners[active]] * np.minimum(rank[active], 1 - rank[active])
    taper = contact * smoothstep(np.clip(away_from_vertices / 2.0, 0, 1))
    if not taper.any():
        return xy
    across = sides[owners[active], ::-1] * ([1, -1] if wet_left else [-1, 1])
    across /= lengths[owners[active], None]
    stations = anchors[active]
    rise = source.covered_height(stations + 4 * across) - source.covered_height(stations)
    grade = np.clip(np.where(np.isfinite(rise), rise / 4, 0.12), 0.07, 0.65)
    # Resolve an inferred low bank contour while keeping all mapped vertices.
    rolls = 0.12 * (2 * patch_density(source, stations, 0x431D, scale=0.90) - 1)
    height = rolls + terrain_microrelief(source, stations)
    offset = -INFERRED_OFFSET_M * np.tanh(height / (grade * INFERRED_OFFSET_M)) * taper
    anchors[active] += offset[:, None] * across
    moved = np.zeros(len(anchors), dtype=bool)
    moved[active] = abs(offset) > 1e-5
    keep = moved.copy()
    # Tie each inferred stretch back to its straight mapped segment before
    # the protected contact and the edge of the sampled domain.
    same_edge = owners[1:] == owners[:-1]
    keep[1:] |= same_edge & moved[:-1]
    keep[:-1] |= same_edge & moved[1:]
    stations = np.concatenate((xy, anchors[keep]))
    order = np.r_[np.arange(len(xy)), owners[keep] + rank[keep]]
    return stations[np.argsort(order)]


def refine_natural_shorelines(source, bodies, extent, *, observed=(), reservations=()):
    """Use a bounded fallback on mapped natural banks with no observed trace."""
    if not bodies:
        return bodies, ()
    eligible = [
        i for i, body in enumerate(bodies)
        if body.water_class in NATURAL_WATER_CLASSES and body.control is None
        and (body.water_class, body.source_id) not in observed
        and body.footprint.geom_type == "Polygon" and body.footprint.boundary.intersects(extent)
    ]
    if not eligible:
        return tuple(bodies), ()
    structures, paths = _civil_surfaces(source, extent)
    hard_edges = (
        geometry for _, geometry, tags in source.features
        if (
            tags.get("barrier") in ("retaining_wall", "flood_wall", "wall")
            or tags.get("man_made") in ("pier", "breakwater", "groyne", "quay")
        ) and geometry.intersects(extent)
    )
    # Distance to a union is the minimum component distance. Intersection
    # with any component vetoes the change. Neither test needs a dissolved
    # outline, so all shores can share the same civil contact index.
    reserved = shapely.STRtree(shapely.get_parts([*structures, paths, *reservations, *hard_edges]))
    footprints = [body.footprint for body in bodies]
    index = shapely.STRtree(footprints)
    result, changes = list(bodies), []
    for i in eligible:
        body = bodies[i]
        footprint = body.footprint
        nearby = index.query(footprint, predicate="dwithin", distance=CONTACT_REACH_M)
        others = nearby[nearby != i]
        protected = (reserved,)
        if len(others):
            protected += (shapely.STRtree(index.geometries[others]),)
        rings = (footprint.exterior, *footprint.interiors)
        outer, *holes = [
            inferred_ring(
                source, ring, extent, protected,
                wet_left=bool(shapely.is_ccw(ring)) == (j == 0),
            )
            for j, ring in enumerate(rings)
        ]
        candidate = shapely.Polygon(outer, holes)
        if not candidate.is_valid or candidate.equals(footprint):
            continue
        dry, wet = footprint.difference(candidate), candidate.difference(footprint)
        if any(tree.query([dry, wet], predicate="intersects").size for tree in protected):
            continue
        result[i] = replace(body, footprint=candidate)
        changes.append(ShorelineChange(dry, wet))
    return tuple(result), tuple(changes)
