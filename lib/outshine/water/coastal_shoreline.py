"""Insert registered waterline observations into fitted coastal footprints."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.terrain.ground_surface import at_grade_routes
from outshine.water.shore_grade import smoothstep

JOIN_M = 12.0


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


def fitted_ring(ring, coordinates, max_offset, *, join_m=None):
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
    if join_m is not None:
        # Resolve the taper even when observations are widely spaced.
        coordinates = shapely.get_coordinates(shapely.segmentize(observed, 2.0))
    width = JOIN_M if join_m is None else join_m
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(coordinates, axis=0), axis=1))]
    length = distance[-1]
    if length <= 0:
        return None
    blend = smoothstep(np.clip(np.minimum(distance, length - distance) / width, 0, 1))
    points = shapely.line_interpolate_point(base, distance / length, normalized=True)
    anchors = shapely.get_coordinates(points)
    trace = anchors + blend[:, None] * (coordinates - anchors)
    return np.concatenate((trace, ring_arc(ring, stop, start)[1:]))


def splice_waterline(footprint, coordinates, max_offset, *, join_m=None):
    if footprint.geom_type != "Polygon":
        return footprint
    rings = [footprint.exterior, *footprint.interiors]
    for index, ring in enumerate(rings):
        fitted = fitted_ring(shapely.LineString(ring), coordinates, max_offset, join_m=join_m)
        if fitted is None:
            continue
        rings[index] = fitted
        candidate = shapely.Polygon(rings[0], rings[1:])
        return candidate if candidate.is_valid else footprint
    return footprint


def civil_contacts(source, extent):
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
    return shapely.union_all((*buildings, *surfaces.values())), footpaths


def refine_coastal_shorelines(source, bodies, recipes):
    """Publish a shared contact for a bounded observation away from civil works."""
    changes = []
    for recipe in recipes:
        xy = np.asarray(recipe["coordinates_lon_lat"], dtype=float)
        offset = float(recipe["max_offset_m"])
        if xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < 3 or not np.isfinite(xy).all():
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
            if body.water_class != "ocean" or body.source_id != str(
                recipe["source_id"]
            ):
                continue
            if body.footprint.boundary.distance(trace) > offset:
                continue
            updated = splice_waterline(body.footprint, coordinates, offset, join_m=join_m)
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
