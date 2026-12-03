"""Inferred bed geometry and nearshore transmission."""

from dataclasses import dataclass
from functools import partial

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import index_triangles
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import cut_terrain, route_area
from outshine.water.bed_outcrops import outcrop_depths
from outshine.water.bed_soundings import PointBedSoundings
from outshine.water.navigation import navigation_axes
from outshine.water.optics import BED_MATERIAL, body_optics
from outshine.water.sediment_relief import geographic_bed_grid
from outshine.water.shore_grade import coast_feet, smoothstep
from outshine.water.water_surface import clipped_water

BED_REACH_M = 10.0
BED_TEXEL_M = 0.75
BED_GRID_M = 4.0
OUTCROP_GRID_M = 2.0
BED_PROFILE_REACH_M = 24.0
SHALLOW_STILL_WATER_DEPTH_M = (2.1, 3.0)
SWASH_RIPPLE_DEPTH_M = (0.022, 0.342)
REFINED_FACES = np.array(((0, 3, 5), (3, 1, 4), (5, 4, 2), (3, 4, 5)))


@dataclass(frozen=True)
class WaterBed:
    origin: tuple[float, float]
    transmission: np.ndarray
    ripple_loss: np.ndarray | None = None

    @property
    def transform(self):
        height, width = self.transmission.shape[:2]
        return (*self.origin, 1 / (width * BED_TEXEL_M), 1 / (height * BED_TEXEL_M))

    @property
    def packed(self):
        fields = np.zeros((*self.transmission.shape[:2], 4), dtype="f4")
        fields[..., :3] = self.transmission
        if self.ripple_loss is not None:
            fields[..., 3] = self.ripple_loss
        return fields


def inferred_depth(body, distance):
    if body.control is not None:
        return np.minimum(0.50 * distance, 5.0)
    if body.water_class == "river":
        return np.minimum(0.42 * distance, 4.0)
    if body.bed_profile is not None:
        return body.bed_profile.depth(distance)
    return np.minimum(0.30 * distance, 7.0)


def natural_depth(source, body, xy, distance, lagoon, sediment, seed):
    depth = inferred_depth(body, distance)
    if lagoon is not None:
        depth = lagoon.bed_depth(source, xy, distance, depth, seed)
    if sediment is not None:
        depth = sediment.depth(source, xy, distance, depth, lagoon, seed)
    if body.bed_profile is not None:
        depth = np.clip(depth, 0, body.bed_profile.max_depth_m)
    if body.bed_soundings is not None:
        depth = body.bed_soundings.depth(source, body, xy, distance, depth)
    return depth


def blend_surveyed_depth(source, survey, xy, distance, depth):
    measured, weight = survey.sample(source, xy)
    weight *= smoothstep(np.clip(distance / 2.0, 0, 1))
    return depth + (measured - depth) * weight, weight


def bed_contact_height(
    source, bodies, structures, terrain, *, lagoons=None, sediment=None, seed=0, surveyed=None,
):
    covered = [
        body
        for body in bodies
        if structures.dwithin(body.footprint, BED_PROFILE_REACH_M)
    ]
    if not covered:
        return terrain
    footprints = [body.footprint for body in covered]
    coast = shapely.union_all(footprints).boundary
    index = shapely.STRtree(footprints)
    channels = tuple(draft_strips(source, structures)) if sediment is not None else ()

    def height(xy):
        ground = np.asarray(terrain(xy), dtype=float).copy()
        points = shapely.points(xy)
        samples, owners = index.query(points, predicate="covered_by")
        for i in np.unique(owners):
            rows = samples[owners == i]
            body = covered[i]
            distance = shapely.distance(points[rows], coast)
            key = body.water_class, body.source_id
            survey = (surveyed or {}).get(key)
            lagoon = (lagoons or {}).get(key) if survey is None else None
            relief = sediment if (
                sediment is not None
                and survey is None
                and sediment.applies(body, lagoon)
                and not body_draft_strips(body, channels, structures)
            ) else None
            depth = natural_depth(source, body, xy[rows], distance, lagoon, relief, seed)
            if survey is not None:
                depth, _ = blend_surveyed_depth(source, survey, xy[rows], distance, depth)
            bed = body.heights(source, xy[rows]) - depth
            np.fmin.at(ground, rows, bed)
        return ground

    return height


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


def draft_strips(source, domain):
    profiles = {
        bridge.navigation
        for bridge in getattr(source, "water_bridge_profiles", {}).values()
        if bridge.navigation is not None and bridge.navigation.draft_m is not None
    }
    axes = navigation_axes(getattr(source, "features", ()), profiles)
    for profile in sorted(
        profiles, key=lambda p: (p.waterway_id, p.width_m, p.draft_m)
    ):
        axis = axes.get(profile.waterway_id)
        reach = profile.width_m / 2 + 2 * profile.draft_m
        if axis is not None and axis.dwithin(domain, reach):
            yield axis, route_area(axis, profile.width_m), profile.draft_m


def body_draft_strips(body, strips, extent):
    return [
        (area, draft)
        for axis, area, draft in strips
        if axis.intersects(body.footprint) and area.dwithin(extent, 2 * draft)
    ]


def channel_depth(depth, coast_distance, points, strips):
    for area, draft in strips:
        away = shapely.distance(points, area)
        distance = coast_distance + away
        shore = np.divide(
            coast_distance, distance, out=np.zeros_like(away), where=distance > 0
        )
        fade = np.clip(1 - away / (2 * draft), 0, 1)
        depth = np.maximum(depth, draft * smoothstep(np.minimum(shore, fade)))
    return depth


def split_draft_cells(pieces, strips):
    for area, _ in strips:
        hits = shapely.intersects(pieces, area)
        cut = pieces[hits]
        pieces = np.r_[
            pieces[~hits],
            shapely.intersection(cut, area),
            shapely.difference(cut, area),
        ]
        pieces = pieces[shapely.area(pieces) > 0]
    return pieces


def fit_draft_surface(vertices, faces, depth, water, channels):
    bed = Mesh(vertices, faces)
    correction = np.zeros(len(vertices))
    for area, draft in channels:
        xy, below, above = surface_overlay(bed, water, area)
        # Preserve the bank taper where the requested channel meets dry ground.
        admissible = depth[faces[below]].min(axis=1) >= draft - 1e-8
        xy, below, above = xy[admissible], below[admissible], above[admissible]
        deficit = face_height(bed, below, xy) + draft - face_height(water, above, xy)
        np.maximum.at(correction, faces[below].ravel(), np.repeat(deficit, 3))
    vertices[:, 2] -= correction


def inferred_beds(
    source,
    bodies,
    extent,
    *,
    selected=None,
    surveyed=None,
    outcrops=None,
    reefs=None,
    lagoons=None,
    sediment=None,
    optics=None,
    seed=0,
    water_surface=None,
    shingle=None,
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
    strips = tuple(draft_strips(source, neighborhood))
    water = Mesh(*water_surface) if strips and water_surface is not None else None
    for body in bodies if selected is None else selected:
        key = body.water_class, body.source_id
        regions = outcrops.get(key) if outcrops else None
        survey = surveyed.get(key) if surveyed else None
        reef = reefs.get(key) if reefs and survey is not None else None
        lagoon = lagoons.get(key) if lagoons and survey is None else None
        grid = OUTCROP_GRID_M if regions is not None else BED_GRID_M
        channels = body_draft_strips(body, strips, neighborhood)
        relief = sediment if (
            sediment is not None
            and survey is None
            and regions is None
            and not channels
            and sediment.applies(body, lagoon)
        ) else None
        sampled_points = isinstance(body.bed_soundings, PointBedSoundings)
        shared_grid = (
            regions is None and lagoon is None and relief is None
            and not channels and (body.bed_soundings is None or sampled_points)
        )
        step, phase = (
            geographic_bed_grid(source, grid)
            if shared_grid or relief is not None else (grid, 0.0)
        )
        clip = extent
        if (
            shared_grid
            or regions is not None
            or reef is not None
            or relief is not None
            or body.bed_soundings is not None
        ):
            # Whole cells keep their triangulation across camera crops.
            low, high = (np.asarray(extent.bounds).reshape(2, 2) - phase) / step
            bounds = np.stack((np.floor(low), np.ceil(high))) * step + phase
            clip = shapely.box(*bounds.ravel())
        diffuse_extinction = (
            min(body_optics(body, optics or {}).diffuse_extinction)
            if relief is not None and lagoon is None else None
        )
        crop_planes = shared_grid and reef is None
        for _, footprint in clipped_water((body,), clip):
            if crop_planes and not footprint.intersects(extent):
                continue
            outside = (
                clip.difference(extent)
                if crop_planes and not extent.covers(footprint) else None
            )
            mesh = bed_surface(
                source,
                body,
                footprint,
                coast,
                step,
                regions,
                reef,
                survey,
                seed,
                channels=channels,
                water=water,
                lagoon=lagoon,
                sediment=relief,
                phase=phase,
                diffuse_extinction=diffuse_extinction,
                fixed_diagonal=shared_grid,
                outside=outside,
            )
            if len(mesh[1]):
                if (
                    shingle and survey is None and regions is None and lagoon is None
                    and (gravel := shingle.get(key)) is not None
                ):
                    mesh = gravel.refine(*mesh)
                yield body, mesh


def bed_surface(
    source,
    body,
    footprint,
    coast,
    step,
    regions,
    reef,
    survey,
    seed,
    *,
    channels=(),
    water=None,
    lagoon=None,
    sediment=None,
    phase=0.0,
    diffuse_extinction=None,
    fixed_diagonal=False,
    outside=None,
):
    lo, hi = (np.asarray(footprint.bounds).reshape(2, 2) - phase) / step
    indices = np.stack((np.floor(lo), np.ceil(hi))).astype(int)
    spans, offsets = np.broadcast_to(step, 2), np.broadcast_to(phase, 2)
    axes = [
        np.arange(first, last + 1) * span + offset
        for (first, last), span, offset in zip(indices.T, spans, offsets, strict=True)
    ]
    x, y = np.meshgrid(*(axis[:-1] for axis in axes))
    east, north = np.meshgrid(*(axis[1:] for axis in axes))
    cells = shapely.box(x.ravel(), y.ravel(), east.ravel(), north.ravel())
    # Use a fixed diagonal on complete lattice cells. The Delaunay tie on a
    # rectangle is sensitive to small coordinate changes when recentering.
    full = (
        shapely.covered_by(cells, footprint)
        if fixed_diagonal or sediment is not None or body.bed_soundings is not None
        else np.zeros(len(cells), dtype=bool)
    )
    pieces = shapely.intersection(footprint, cells[~full])
    pieces = pieces[shapely.area(pieces) > 0]
    if channels:
        pieces = split_draft_cells(pieces, channels)
    triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(pieces))
    rings = shapely.get_coordinates(shapely.orient_polygons(triangles)).reshape(-1, 4, 2)
    corners = rings[:, :3]
    if full.any():
        left, bottom, right, top = shapely.bounds(cells[full]).T
        rectangle = np.stack([np.column_stack(pair) for pair in (
            (left, bottom), (right, bottom), (right, top), (left, top),
        )], axis=1)
        interiors = rectangle[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 2)
        corners = np.concatenate((corners, interiors))
    # Midpoints give narrow reaches bed samples even when both banks cut one cell.
    midpoints = (corners + np.roll(corners, -1, axis=1)) * 0.5
    refined = np.concatenate((corners, midpoints), axis=1)[:, REFINED_FACES]
    xy, faces = np.unique(refined.reshape(-1, 2), axis=0, return_inverse=True)
    faces = faces.reshape(-1, 3)
    if reef is not None:
        xy, faces = reef.refine(source, xy, faces)
    if sediment is not None:
        xy, faces = sediment.refine(
            source, xy, faces, coast, lagoon,
            depth_profile=partial(inferred_depth, body), diffuse_extinction=diffuse_extinction,
        )
    points = shapely.points(xy)
    distance = shapely.distance(points, coast)
    depth = natural_depth(source, body, xy, distance, lagoon, sediment, seed)
    if regions:
        depth = outcrop_depths(source, xy, distance, depth, regions, seed)
    if channels:
        depth = channel_depth(depth, distance, points, channels)
    if survey is not None:
        depth, weight = blend_surveyed_depth(source, survey, xy, distance, depth)
        if reef is not None:
            depth = np.maximum(0, depth - reef.relief(source, xy, survey, weight, seed))
    if outside is not None:
        # Keep the solved planes at a crop edge. Interpolating depth retains
        # zero at the wet contact when the level is evaluated in this frame.
        clipped, faces = index_triangles(
            *cut_terrain(np.column_stack((xy, depth)), faces, outside)
        )
        xy, depth = clipped[:, :2], np.maximum(clipped[:, 2], 0)
    vertices = np.column_stack((xy, body.heights(source, xy) - depth))
    if channels and survey is None:
        surface = water if water is not None else Mesh(*body.mesh(source, footprint))
        fit_draft_surface(vertices, faces, depth, surface, channels)
    return vertices, faces


def inferred_bed_surfaces(source, bodies, extent):
    for _, mesh in inferred_beds(source, bodies, extent):
        yield BED_MATERIAL, *mesh


def nearshore_bed(
    shore, extent, *, source=None, optics=None, lagoons=None, sediment=None, seed=0,
    coastal_survey=None, swashes=(),
):
    if not shore.contacts:
        return None
    coast = shapely.union_all(shore.contacts)
    by_body = {id(entry.body): entry for entry in swashes} if source is not None else {}
    reach = max(BED_REACH_M, *(2 * entry.profile.reach_m for entry in swashes)) if by_body else BED_REACH_M
    # Extend only active sandy banks. Other nearshore RGB coverage keeps its old reach.
    strip = coast.buffer(BED_REACH_M, quad_segs=3)
    if by_body:
        strip = shapely.union_all([
            strip, *(entry.contact.buffer(2 * entry.profile.reach_m, quad_segs=3)
                     for entry in by_body.values()),
        ])
    strip = strip.intersection(extent)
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
        points, max_distance=reach, all_matches=False, return_distance=True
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
    ripple_loss = np.zeros(len(rows)) if by_body else None
    channels = tuple(draft_strips(source, extent)) if source is not None else ()
    for i, body in enumerate(shore.bodies):
        uses = body_ids == i
        if not uses.any():
            continue
        key = body.water_class, body.source_id
        lagoon = (lagoons or {}).get(key)
        strips = body_draft_strips(body, channels, extent)
        relief = sediment if (
            source is not None
            and sediment is not None
            and not strips
            and sediment.applies(body, lagoon)
        ) else None
        if source is not None and (relief is not None or body.bed_soundings is not None):
            xy = shapely.get_coordinates(points[rows[uses]])
            depth = natural_depth(source, body, xy, distance[uses], lagoon, relief, seed)
        else:
            depth = inferred_depth(body, distance[uses])
        depth = channel_depth(depth, distance[uses], points[rows[uses]], strips)
        if swash := by_body.get(id(body)):
            xy = shapely.get_coordinates(points[rows[uses]])
            if coastal_survey is not None and key == coastal_survey.key:
                depth, _ = blend_surveyed_depth(
                    source, coastal_survey.bottom, xy, distance[uses], depth,
                )
            smooth_reach = 2 * swash.profile.reach_m
            distance_to_sand = shapely.distance(points[rows[uses]], swash.contact)
            wet = shapely.intersects_xy(body.footprint, *xy.T)
            # Extend one texel across the shore for bilinear sampling on the wet side.
            contact = distance_to_sand <= BED_TEXEL_M
            start, stop = SWASH_RIPPLE_DEPTH_M
            shoal = 1 - smoothstep(np.clip((np.where(wet, depth, 0) - start) / (stop - start), 0, 1))
            margin = 1 - smoothstep(np.clip((distance_to_sand / smooth_reach - 0.70) / 0.30, 0, 1))
            ripple_loss[uses] = shoal * margin * (wet | contact)
        extinction = np.asarray(body_optics(body, optics or {}).extinction)
        transmission[uses] = np.exp(-2.5 * depth[:, None] * extinction)
    off_bank = 1 - smoothstep(np.clip((distance - 7.0) / 3.0, 0, 1))
    # Fade the local product to deep-water shading before the regional seam.
    edge = shapely.distance(points[rows], extent.boundary)
    patch_weight = smoothstep(np.clip(edge / BED_REACH_M, 0, 1))
    indices = np.flatnonzero(mask)[rows]
    values = np.zeros((len(y), len(x), 3), dtype="f4")
    values.reshape(-1, 3)[indices] = (
        transmission * (natural * off_bank * patch_weight)[:, None]
    )
    loss = None
    if ripple_loss is not None:
        loss = np.zeros((len(y), len(x)), dtype="f4")
        loss.flat[indices] = ripple_loss * natural * patch_weight
    return WaterBed(tuple(first * BED_TEXEL_M), values, loss)
