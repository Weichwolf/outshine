"""Water levels and surfaces shared by local and regional meshes."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import partial
from itertools import islice
from math import isfinite
from typing import TYPE_CHECKING

import numpy as np
import shapely

from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.covered_waterways import (
    candidate_culvert_approaches,
)
from outshine.geometry.geodesy import local_geography
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.water.axis_channels import ChannelProfile, fit_axis_channels
from outshine.water.connected_water import (
    CONTACT_GRID_M,
    STILL_WATER,
    InletProfile,
    fit_open_canals,
    fit_open_inlets,
    is_intermittent,
    is_open_waterway,
    is_water_control,
)
from outshine.water.geodetic import local_points
from outshine.water.river_control import RiverControl, RiverProfile
from outshine.water.river_crossings import WATER_MESH_SPACING_M, fit_river_crossings
from outshine.water.shore_mesh import refine_water_rim

if TYPE_CHECKING:
    from outshine.water.bed_soundings import BedSoundings, PointBedSoundings


LEVEL_CENTRES = (np.arange(24) + 0.5) / 24


@dataclass(frozen=True, slots=True)
class StillWaterBed:
    shore_grade: float
    max_depth_m: float

    def __post_init__(self):
        if not (
            0 < self.shore_grade <= 1
            and 0 < self.max_depth_m < np.inf
        ):
            raise ValueError("still-water beds require a positive shore grade and finite depth")

    def depth(self, distance):
        return self.max_depth_m * np.tanh(self.shore_grade * distance / self.max_depth_m)


@dataclass(frozen=True)
class WaterBody:
    footprint: shapely.Geometry
    level: float
    profile: RiverProfile | InletProfile | None = None
    control: RiverControl | None = None
    water_class: str = ""
    source_id: str = ""
    bed_soundings: "BedSoundings | PointBedSoundings | None" = None
    bed_profile: StillWaterBed | None = None
    intermittent: bool = False
    pending_culvert: bool = False

    def level_at(self, lonlat):
        if self.profile is None:
            return np.full(len(lonlat), self.level)
        return self.level + self.profile.offset(lonlat)

    def heights(self, source, points):
        lonlat = local_geography(points, (source.lon, source.lat), source.metres)
        level = self.level_at(lonlat) + source.datum
        return (
            local_points((source.lon, source.lat), lonlat, level)[:, 2] - source.datum
        )

    def mesh(self, source, footprint, *, bank_stations=None):
        outline = shapely.segmentize(footprint, WATER_MESH_SPACING_M)
        sections = (
            self.profile.sections(outline)
            if isinstance(self.profile, ChannelProfile)
            else None
        )
        vertices, faces = cap_mesh(
            outline, lambda xy: self.heights(source, xy), sections
        )
        if bank_stations is not None:
            return refine_water_rim(vertices, faces, outline.boundary, bank_stations)
        return vertices, faces


def project_still_caps(source, caps):
    """Project independent still-water stages into local Z in one batch."""
    origin = source.lon, source.lat
    samples = np.concatenate(caps)
    lonlat = local_geography(samples[:, :2], origin, source.metres)
    heights = local_points(origin, lonlat, samples[:, 2] + source.datum)[:, 2] - source.datum
    start = 0
    for cap in caps:
        cap[:, 2] = heights[start:start + len(cap)]
        start += len(cap)


def with_still_water_beds(bodies, records):
    if not records:
        return bodies
    profiles = {}
    for row in records:
        key = row["water_class"], str(row["source_id"])
        if key in profiles or key[0] not in STILL_WATER or not key[1]:
            raise ValueError("one still-water bed profile per mapped basin required")
        profiles[key] = StillWaterBed(
            float(row["shore_grade"]), float(row["max_depth_m"])
        )
    return tuple(
        replace(body, bed_profile=profile)
        if body.control is None
        and (profile := profiles.get((body.water_class, body.source_id)))
        else body
        for body in bodies
    )


def water_footprints(features):
    groups = defaultdict(list)
    features = iter(features)
    while batch := tuple(islice(features, 512)):
        shapes, tags = zip(*batch, strict=True)
        repaired = shapely.make_valid(shapes)
        simple = (shapely.get_type_id(repaired) == shapely.GeometryType.POLYGON) & ~shapely.is_empty(repaired)
        repaired[simple] = shapely.orient_polygons(repaired[simple])
        for shape, props, single in zip(repaired, tags, simple, strict=True):
            key = props.get("class", ""), str(props.get("id", ""))
            if single:
                groups[key].append(shape)
            else:
                groups[key].extend(polygons(shape))
    # Only multiple parts of the same mapped reach need dissolving.
    entries = []
    for key, parts in sorted(groups.items()):
        if len(parts) > 1:
            parts = polygons(shapely.union_all(parts))
        entries.extend((key, part) for part in parts)
    # Touching mapped reaches keep their identities. Resolve area overlaps once.
    shapes = [shape for _, shape in entries]
    index = shapely.STRtree(shapes)
    for i, (key, shape) in enumerate(entries):
        earlier = [
            shapes[j] for j in index.query(shape, predicate="intersects") if j < i
        ]
        if earlier:
            for part in polygons(shape.difference(shapely.union_all(earlier))):
                yield key, part
        else:
            yield key, shape


def water_level(body, xy, height, *, complete=False):
    samples = xy[shapely.contains_xy(body, *xy.T)]
    if not len(samples):
        samples = np.asarray(body.representative_point().coords)
    values = np.asarray(height(samples))
    finite = np.isfinite(values)
    if not finite.any() or (complete and not finite.all()):
        return None
    return float(np.median(values[finite]))


def footprint_water_level(body, height, *, complete):
    left, bottom, right, top = body.bounds
    x = left + LEVEL_CENTRES * (right - left)
    y = bottom + LEVEL_CENTRES * (top - bottom)
    xy = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2)
    return water_level(body, xy, height, complete=complete)


def _regional_levels(footprints, height):
    """Sample the same 24 by 24 grid per remote basin in one DEM query."""
    left, bottom, right, top = shapely.bounds(footprints).T
    x = left[:, None] + LEVEL_CENTRES * (right - left)[:, None]
    y = bottom[:, None] + LEVEL_CENTRES * (top - bottom)[:, None]
    shapely.prepare(footprints)
    inside = shapely.contains_xy(footprints[:, None, None], x[:, None, :], y[:, :, None])
    counts = inside.sum(axis=(1, 2))
    # Narrow channels may miss every grid centre. Keep their representative
    # point in the same row order as the nonempty basins.
    missing = counts == 0
    inside[missing, 0, 0] = True
    basin, row, column = np.nonzero(inside)
    xy = np.column_stack((x[basin, column], y[basin, row]))
    if missing.any():
        xy[missing[basin]] = shapely.get_coordinates(shapely.point_on_surface(footprints[missing]))
    values = np.asarray(height(xy))
    for group in np.split(values, np.cumsum(np.maximum(counts, 1))[:-1]):
        valid = group[np.isfinite(group)]
        yield float(np.median(valid)) if len(valid) else None


def _basins(surfaces, domain, controls, levels, height):
    footprints = water_footprints(surfaces)
    if height is None:
        for key, shape in footprints:
            yield key, shape, levels.get(key)
        return
    # Limit the working set to 128 * 576 samples. Local, observed and
    # controlled reaches keep their individual coverage and fallback rules.
    while batch := list(islice(footprints, 128)):
        shapes = np.asarray([shape for _, shape in batch])
        remote = ~shapely.intersects(domain, shapes)
        for i, (key, _) in enumerate(batch):
            if key in controls or key in levels:
                remote[i] = False
        measured = _regional_levels(shapes[remote], height)
        for (key, shape), sample in zip(batch, remote, strict=True):
            level = next(measured) if sample else levels.get(key)
            if not sample or level is not None:
                yield key, shape, level


def water_bodies(
    features,
    domain,
    samples,
    local_height,
    regional_height=None,
    *,
    source=None,
    controls=(),
    still_water_levels=(),
    coarse_height=None,
    batch_regional=False,
):
    surfaces, waterways, axes, barriers = [], [], [], []
    inventory = set()
    intermittent = set()
    for name, geometry, tags in features:
        if name == "water" and tags.get("brunnel") != "tunnel":
            surfaces.append((geometry, tags))
            if tags.get("inventory"):
                inventory.add((tags["class"], str(tags["id"])))
            if is_intermittent(tags):
                intermittent.add((tags.get("class", ""), str(tags.get("id", ""))))
        if is_water_control(tags):
            barriers.append(shapely.make_valid(geometry))
        elif name == "waterway":
            axes.append((geometry, tags))
            if is_open_waterway(tags):
                waterways.append((geometry, tags))
    control_by_key = {}
    for control in controls:
        if source is None or control.key in control_by_key:
            raise ValueError(
                "Water control requires a source frame and a unique mapped ID"
            )
        control_by_key[control.key] = control
    levels = {}
    for observation in still_water_levels:
        key = observation["water_class"], str(observation["source_id"])
        level = float(observation["level_m"])
        if (
            source is None
            or key[0] not in STILL_WATER | {"ocean"}
            or not key[1]
            or key in levels
            or key in control_by_key
            or not isfinite(level)
        ):
            raise ValueError(
                "Fixed water level requires a finite elevation and a unique uncontrolled water ID"
            )
        levels[key] = level - source.datum
    bodies = []
    sampler = regional_height if batch_regional else None
    for key, footprint, level in _basins(surfaces, domain, control_by_key, levels, sampler):
        if control := control_by_key.get(key):
            for part, downstream in control.reaches(source, footprint):
                level = control.downstream_m if downstream else control.upstream_m
                profile = control.profile if downstream else None
                bodies.append(
                    WaterBody(
                        part, level - source.datum, profile, control, *key,
                        intermittent=key in intermittent,
                    )
                )
            continue
        if level is None:
            local = footprint.intersection(domain)
            in_scene = local.area > 0
            if regional_height is not None and (
                key in inventory or key[0] in STILL_WATER or not in_scene
            ):
                level = footprint_water_level(footprint, regional_height, complete=in_scene)
            if level is None and in_scene and coarse_height is not None:
                level = footprint_water_level(footprint, coarse_height, complete=True)
            if level is None and in_scene:
                level = water_level(local, samples, local_height)
        if level is not None:
            bodies.append(
                WaterBody(
                    footprint, level, water_class=key[0], source_id=key[1],
                    intermittent=key in intermittent,
                )
            )
    inlets = fit_open_inlets(bodies, waterways, barriers, source)
    measure_canal = None
    if regional_height is not None:
        measure_canal = partial(footprint_water_level, height=regional_height, complete=True)
    fitted = fit_open_canals(inlets, waterways, barriers, measure_canal)
    fitted = fit_river_crossings(source, fitted, waterways, coarse_height)
    yield from fitted
    if axes and hasattr(source, "metres"):
        for channel in fit_axis_channels(
            source, axes, fitted, barriers,
            candidate_culvert_approaches(getattr(source, "features", ())),
            domain, coarse_height or regional_height or local_height,
        ):
            yield WaterBody(
                channel.footprint,
                channel.level,
                channel.profile,
                water_class=channel.kind,
                source_id=channel.source_id,
                intermittent=channel.intermittent,
                pending_culvert=channel.pending_culvert,
            )


def clipped_water(bodies, domain):
    bodies = iter(bodies)
    while batch := tuple(islice(bodies, 512)):
        if len(batch) < 16:
            for body in batch:
                if body.footprint.intersects(domain):
                    for part in polygons(body.footprint.intersection(domain)):
                        yield body, part
            continue
        shapes = np.asarray([body.footprint for body in batch], dtype=object)
        hits = np.flatnonzero(shapely.intersects(shapes, domain))
        clipped = shapely.intersection(shapes[hits], domain)
        parts, owners = shapely.get_parts(clipped, return_index=True)
        keep = (shapely.get_dimensions(parts) == 2) & ~shapely.is_empty(parts)
        parts = shapely.orient_polygons(parts[keep])
        simple = shapely.get_type_id(parts) == shapely.GeometryType.POLYGON
        for row, part, single in zip(hits[owners[keep]], parts, simple, strict=True):
            if single:
                yield batch[row], part
            else:
                # A nested collection can mix area, line and point contacts.
                for area in polygons(part):
                    yield batch[row], area


def unclaimed_channel_approaches(pending, occupied):
    """Keep the fitted stage on each open reach the structures leave available."""
    occupied = polygonal_area(occupied)
    for body in pending:
        free = body.footprint.difference(occupied, grid_size=CONTACT_GRID_M)
        for part in polygons(free):
            if part.intersection(body.profile.axis).length > CONTACT_GRID_M:
                yield replace(body, footprint=part, pending_culvert=False)


def maximum_water_height(source, bodies, area):
    upper = -np.inf
    for body, footprint in bodies:
        if not footprint.intersects(area):
            continue
        points, faces = body.mesh(source, footprint)
        triangles = points[faces]
        panels = shapely.polygons(triangles[:, :, :2])
        touches = shapely.intersects(panels, area)
        if touches.any():
            upper = max(upper, float(triangles[touches, :, 2].max()))
    return upper
