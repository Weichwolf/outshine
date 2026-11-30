"""Inferred bed geometry and nearshore transmission."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.water.bed_outcrops import outcrop_depths
from outshine.water.optics import BED_MATERIAL, body_optics
from outshine.water.shore_grade import coast_feet, smoothstep
from outshine.water.water_surface import clipped_water

BED_REACH_M = 10.0
BED_TEXEL_M = 0.75
BED_GRID_M = 4.0
OUTCROP_GRID_M = 2.0
BED_PROFILE_REACH_M = 24.0
SHALLOW_STILL_WATER_DEPTH_M = (2.1, 3.0)
REFINED_FACES = np.array(((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)))


@dataclass(frozen=True)
class WaterBed:
    origin: tuple[float, float]
    transmission: np.ndarray

    @property
    def transform(self):
        height, width = self.transmission.shape[:2]
        return (*self.origin, 1 / (width * BED_TEXEL_M), 1 / (height * BED_TEXEL_M))


def inferred_depth(body, distance):
    if body.control is not None:
        return np.minimum(0.50 * distance, 5.0)
    if body.water_class == "river":
        return np.minimum(0.42 * distance, 4.0)
    return np.minimum(0.30 * distance, 7.0)


def shallow_still_water_weight(body, eye):
    """Fade inferred above-water beds as the camera leaves the shore."""
    if (
        body.water_class not in ("lake", "pond")
        or body.profile is not None
        or body.control is not None
    ):
        return 0.0
    if not body.footprint.dwithin(eye, 2 * BED_REACH_M):
        return 0.0
    distance = body.footprint.boundary.distance(eye)
    return 1 - smoothstep(np.clip(distance / BED_REACH_M - 1, 0, 1))


def inferred_beds(
    source, bodies, extent, *, selected=None, surveyed=None, outcrops=None, reefs=None,
    seed=0,
):
    if extent.is_empty:
        return
    neighborhood = extent.buffer(BED_PROFILE_REACH_M)
    wet = shapely.union_all(
        [body.footprint for body in bodies if neighborhood.intersects(body.footprint)]
    )
    if wet.is_empty:
        return
    coast = wet.boundary
    for body in bodies if selected is None else selected:
        key = body.water_class, body.source_id
        regions = outcrops.get(key) if outcrops else None
        survey = surveyed.get(key) if surveyed else None
        reef = reefs.get(key) if reefs and survey is not None else None
        grid = OUTCROP_GRID_M if regions is not None else BED_GRID_M
        clip = extent
        if regions is not None or reef is not None:
            # Whole cells keep their triangulation across camera crops.
            low, high = np.asarray(extent.bounds).reshape(2, 2) / grid
            clip = shapely.box(*(np.r_[np.floor(low), np.ceil(high)] * grid))
        for _, footprint in clipped_water((body,), clip):
            yield (
                body,
                bed_surface(
                    source, body, footprint, coast, grid, regions, reef, survey, seed
                ),
            )


def bed_surface(source, body, footprint, coast, grid, regions, reef, survey, seed):
    lo, hi = np.asarray(footprint.bounds).reshape(2, 2) / grid
    x, y = np.meshgrid(
        *(np.arange(np.floor(a), np.ceil(b)) * grid for a, b in zip(lo, hi))
    )
    cells = shapely.box(x.ravel(), y.ravel(), x.ravel() + grid, y.ravel() + grid)
    pieces = shapely.intersection(footprint, cells)
    pieces = pieces[shapely.area(pieces) > 0]
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(pieces))
    rings = shapely.get_coordinates(shapely.orient_polygons(triangles)).reshape(
        -1, 4, 2
    )
    corners = rings[:, :3]
    # Midpoints give narrow reaches bed samples even when both banks cut one cell.
    midpoints = (corners + rings[:, 1:]) * 0.5
    refined = np.concatenate((corners, midpoints), axis=1)[:, REFINED_FACES]
    xy, faces = np.unique(refined.reshape(-1, 2), axis=0, return_inverse=True)
    faces = faces.reshape(-1, 3)
    if reef is not None:
        xy, faces = reef.refine(source, xy, faces)
    distance = shapely.distance(shapely.points(xy), coast)
    depth = inferred_depth(body, distance)
    if regions:
        depth = outcrop_depths(source, xy, distance, depth, regions, seed)
    if survey is not None:
        measured, weight = survey.sample(source, xy)
        weight *= smoothstep(np.clip(distance / 2.0, 0, 1))
        depth += (measured - depth) * weight
        if reef is not None:
            depth = np.maximum(0, depth - reef.relief(source, xy, survey, weight, seed))
    vertices = np.column_stack((xy, body.heights(source, xy) - depth))
    return vertices, faces


def inferred_bed_surfaces(source, bodies, extent):
    for _, mesh in inferred_beds(source, bodies, extent):
        yield BED_MATERIAL, *mesh


def nearshore_bed(shore, extent, *, source=None, optics=None):
    if not shore.contacts:
        return None
    coast = shapely.union_all(shore.contacts)
    strip = coast.buffer(BED_REACH_M, quad_segs=3).intersection(extent)
    if strip.is_empty:
        return None
    lo, hi = np.asarray(strip.bounds).reshape(2, 2)
    first = np.floor(lo / BED_TEXEL_M).astype(int) - 1
    stop = np.ceil(hi / BED_TEXEL_M).astype(int) + 1
    x, y = [(np.arange(a, b) + 0.5) * BED_TEXEL_M for a, b in zip(first, stop)]
    xx, yy = np.meshgrid(x, y)
    mask = shapely.contains_xy(strip, xx, yy)
    points = shapely.points(xx[mask], yy[mask])
    index, owners = shore.coast_segments
    (rows, segments), distance = index.query_nearest(
        points, max_distance=BED_REACH_M, all_matches=False, return_distance=True
    )
    if not len(rows):
        return None
    portions = index.geometries[segments]
    foot = coast_feet(portions, points[rows])
    coast_xy = shapely.get_coordinates(foot)
    natural = shore.protection.weight(foot, coast_xy, np.full(len(rows), 2.5))
    body_ids = owners[segments]
    if source is not None:
        for i, body in enumerate(shore.bodies):
            if body.control is not None and body.control.retaining_limits_m is not None:
                uses = body_ids == i
                wall, _ = body.control.retaining_profile(source, coast_xy[uses])
                natural[uses] *= 1 - wall
    # Approximate the two-way path for the shallow above-water proxy.
    transmission = np.zeros((len(rows), 3))
    for i, body in enumerate(shore.bodies):
        uses = body_ids == i
        depth = inferred_depth(body, distance[uses])
        extinction = np.asarray(body_optics(body, optics or {}).extinction)
        transmission[uses] = np.exp(-2.5 * depth[:, None] * extinction)
    off_bank = 1 - smoothstep(np.clip((distance - 7.0) / 3.0, 0, 1))
    # Fade the local product to deep-water shading before the regional seam.
    edge = shapely.distance(points[rows], extent.boundary)
    patch_weight = smoothstep(np.clip(edge / BED_REACH_M, 0, 1))
    values = np.zeros((len(y), len(x), 3), dtype="f4")
    values.reshape(-1, 3)[np.flatnonzero(mask)[rows]] = (
        transmission * (natural * off_bank * patch_weight)[:, None]
    )
    return WaterBed(tuple(first * BED_TEXEL_M), values)
