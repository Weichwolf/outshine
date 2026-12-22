"""Inferred hillslope structure on fitted regional terrain."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, gaussian_filter
from scipy.spatial import cKDTree

from outshine.geometry.polygons import covered_samples, simple_parts
from outshine.geometry.segment_crossings import point_distance_kernel
from outshine.terrain.cover_cache import cached_cover, cover_key
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep


class ReliefObstacles:
    """Conservative distance to a tile's obstacles without dissolving or buffering them."""

    @classmethod
    def build(cls, shapes, margin, *, source=None):
        pitch = margin / 4
        # Bound densification for very long outlines crossing a small tile.
        count = shapely.get_num_coordinates(shapes).sum()
        if count < 512 or margin <= 0 or count + shapely.length(shapes).sum() / pitch > 1_000_000:
            return None
        return cls(shapes, margin, pitch, source)

    def __init__(self, shapes, margin, pitch, source):
        self.margin = margin
        self.pitch = pitch
        self.shapes = shapes
        self.source = source

    @cached_property
    def key(self):
        # All sample sets on this tile share the same obstacle revision.
        geometry = shapely.to_wkb(shapely.GeometryCollection(self.shapes))
        return cover_key(
            self.source, ("relief-clearance-v2", self.margin, self.pitch),
            (np.frombuffer(geometry, dtype=np.uint8), shapely.get_precision(self.shapes)),
        )

    @cached_property
    def parts(self):
        return simple_parts(self.shapes)

    @cached_property
    def samples(self):
        # Densifying a polygon rebuilds and may repair its interior. Sample
        # the original rings instead, keeping the polygons for containment.
        outlines = self.parts.copy()
        polygons = shapely.get_type_id(self.parts) == shapely.GeometryType.POLYGON
        shapely.boundary(self.parts, where=polygons, out=outlines)
        return shapely.get_coordinates(shapely.segmentize(outlines, self.pitch))

    @cached_property
    def tree(self):
        return cKDTree(self.samples, leafsize=32, balanced_tree=False, compact_nodes=False)

    @cached_property
    def areas(self):
        parts = self.parts
        areas = shapely.STRtree(parts[shapely.get_type_id(parts) == shapely.GeometryType.POLYGON])
        shapely.prepare(areas.geometries)
        return areas

    def clearance(self, xy, fade):
        if len(xy) < 512 or getattr(self.source, "cover_cache", None) is None:
            return self._clearance(xy, fade)
        return cached_cover(
            self.source, (self.key, fade), (xy,), (len(xy),), np.float64,
            lambda: self._clearance(xy, fade),
        )

    def _clearance(self, xy, fade):
        half_pitch = self.pitch / 2
        # At a closest point in a segment interior the offset is perpendicular.
        # The nearest sample along that segment is at most half a pitch away.
        # Endpoints are sampled exactly. Subtract the worst squared error to
        # keep every point within one grid diagonal fixed, including corners.
        limit = np.hypot(self.margin + fade, half_pitch)
        reach = np.nextafter(limit, np.inf)
        kernel = point_distance_kernel.get()
        distance = kernel(self.samples, xy, reach) if kernel is not None else None
        if distance is None:
            distance = self.tree.query(xy, distance_upper_bound=reach)[0]
        gap = np.sqrt(np.maximum(0, distance**2 - half_pitch**2)) - self.margin
        gap[distance <= np.hypot(self.margin, half_pitch)] = 0
        # A point deep inside a polygon can be far from all its edges.
        remaining = np.flatnonzero(gap > 0)
        gap[remaining[covered_samples(self.areas, xy[remaining])]] = 0
        return gap


def reserved_points(reserve, xy):
    if isinstance(reserve, ReliefObstacles):
        return reserve.clearance(xy, 0) <= 0
    return shapely.intersects_xy(reserve, *xy.T)


@dataclass(frozen=True, slots=True)
class RegionalIncision:
    field: TerrainExposure
    contact_fade_m: float

    def intersects(self, bounds):
        lo = self.field.centre - self.field.pitch / 2
        hi = lo + self.field.pitch * self.field.weights.shape[::-1]
        return np.all(lo < bounds[2:]) and np.all(hi > bounds[:2])

    def displacement(self, xy, bounds, local_radius, reserve):
        """Tie to the fitted grid at tile joins and around reserved surfaces."""
        xy = np.asarray(xy, dtype=float)
        return protect_regional_relief(
            xy, self.field.sample(xy), bounds, local_radius, reserve, self.contact_fade_m,
        )

    def local_displacement(self, xy, radius):
        """Sample the same channels inside the fitted local terrain window."""
        edge = radius - np.abs(xy).max(axis=1)
        return self.field.sample(xy) * smoothstep(np.clip(edge / self.contact_fade_m, 0, 1))


def _edge_weight(xy, bounds, local_radius, fade_m):
    lo, hi = np.asarray(bounds).reshape(2, 2)
    tile_distance = np.minimum(xy - lo, hi - xy).min(axis=-1)
    local_distance = np.abs(xy).max(axis=-1) - local_radius
    edge = np.minimum(tile_distance, local_distance)
    return smoothstep(np.clip(edge / fade_m, 0, 1))


def _obstacle_weight(reserve, xy, fade_m):
    if isinstance(reserve, ReliefObstacles):
        gap = reserve.clearance(xy, fade_m)
    elif reserve.is_empty:
        return np.ones(len(xy))
    else:
        gap = np.zeros(len(xy))
        outside = ~shapely.intersects_xy(reserve, *xy.T)
        if outside.any():
            gap[outside] = indexed_boundary_distance(reserve.boundary)(xy[outside], fade_m)
    return smoothstep(np.clip(gap / fade_m, 0, 1))


def protect_regional_relief(xy, relief, bounds, local_radius, reserve, fade_m):
    displacement = relief * _edge_weight(xy, bounds, local_radius, fade_m)
    if isinstance(reserve, ReliefObstacles) or not reserve.is_empty:
        active = np.flatnonzero(displacement)
        if active.size:
            displacement[active] *= _obstacle_weight(reserve, xy[active], fade_m)
    return displacement


def regional_hillslope_relief(
    source, xy, gradient, spacing_m, *, reserve=None, bounds=None, local_radius=0,
):
    """Add small slope-aligned relief at wavelengths the grid can resolve."""
    slope = np.linalg.norm(gradient, axis=1)
    strength = smoothstep(np.clip((slope - 0.025) / 0.42, 0, 1))
    active = np.flatnonzero(strength)
    edge = weight = None
    if bounds is not None:
        fade = max(24.0, 2.0 * spacing_m)
        edge = _edge_weight(xy[active], bounds, local_radius, fade)
        interior = edge > 0
        active, edge = active[interior], edge[interior]
        # One clearance query identifies both fixed contacts and the fade
        # on movable ground. Keep the original multiplication order.
        if active.size and reserve is not None:
            weight = _obstacle_weight(reserve, xy[active], fade)
            free = weight > 0
            active, edge, weight = active[free], edge[free], weight[free]
    elif active.size and reserve is not None:
        active = active[~reserved_points(reserve, xy[active])]
    result = np.zeros(len(xy))
    if not active.size:
        return result
    xy = xy[active]
    fall_line = gradient[active] / slope[active, None]
    relief = np.zeros(len(active))
    # patch_density's geographic cells have two different metric side lengths.
    # Use the smaller one for filtering and the downslope sampling distance.
    metres_per_cell = np.min(source.metres / np.array((11600.0, 20000.0)))
    for scale, amplitude, seed in ((26, 1.8, 0x4189), (11, 0.9, 0x81F1), (5, 0.37, 0xD432)):
        wavelength = scale * metres_per_cell
        visible = smoothstep(np.clip((wavelength / spacing_m - 2.0) / 2.0, 0, 1))
        if visible <= 0:
            continue
        offset = 0.40 * wavelength * fall_line
        broad = patch_density(source, xy - offset, seed, scale=scale)
        middle = patch_density(source, xy, seed, scale=scale)
        end = patch_density(source, xy + offset, seed, scale=scale)
        relief += (0.5 * (broad + end) + middle - 1) * (amplitude * visible)
    relief *= strength[active]
    if edge is not None:
        relief *= edge
    if weight is not None:
        relief *= weight
    result[active] = relief
    return result


def regional_channels(area, pitch, recipe):
    """Carve connected channel scales on the same downhill flow network."""
    depth = _channel_section(area, pitch, recipe)
    for name in ("tributaries", "rills"):
        if profile := recipe.get(name):
            branches = _channel_section(area, pitch, profile, feather_heads=True)
            # Take the deeper channel where the footprints overlap.
            np.maximum(depth, branches, out=depth)
    return depth


def _channel_section(area, pitch, profile, *, feather_heads=False):
    minimum = profile["minimum_catchment_m2"]
    channels = area >= minimum
    if not channels.any():
        return np.zeros_like(area)
    distance, indices = distance_transform_edt(
        ~channels, sampling=pitch[::-1], return_indices=True
    )
    upslope = area[tuple(indices)]
    discharge = smoothstep(np.clip(np.log(upslope / minimum) / np.log(32.0), 0, 1))
    narrow, wide = profile["half_width_m"]
    width = narrow + (wide - narrow) * discharge
    depth = profile["maximum_depth_m"] * (0.15 + 0.85 * discharge)
    section = np.clip(distance / width, 0, 1)
    bank = 1 - smoothstep(section)
    if profile.get("v_section", False):
        # Preserve a steep inner bank and a smooth join to the interfluve.
        bank = (1 - section) * (1 - smoothstep(np.clip((section - 0.6) / 0.4, 0, 1)))
    if feather_heads:
        head = smoothstep(np.clip(np.log(upslope / minimum) / np.log(3.0), 0, 1))
        # Remove stair steps at the scale of the routing raster.
        return gaussian_filter(depth * bank * head, sigma=(0.55 * pitch.min() / pitch)[::-1])
    return depth * bank


def bedding_recession(section_height, bed_centres, recession, *, reach_m, maximum_depth_m):
    """Recess soft rock beside estimated contacts with more resistant beds."""
    section_height = np.asarray(section_height, dtype=float)
    bed_centres = np.asarray(bed_centres, dtype=float)
    contacts = (bed_centres[:-1] + bed_centres[1:]) / 2
    contrast = np.diff(recession)
    interval = np.diff(bed_centres)
    reach = np.minimum(reach_m, 0.45 * interval)
    index = np.searchsorted(contacts, section_height)
    depth = np.zeros_like(section_height)
    for neighbour in (index - 1, index):
        inside = (neighbour >= 0) & (neighbour < len(contacts))
        contact = neighbour[inside]
        signed = np.sign(contrast[contact]) * (section_height[inside] - contacts[contact])
        u = signed / reach[contact]
        profile = smoothstep(np.clip(u / 0.27, 0, 1))
        profile *= 1 - smoothstep(np.clip((u - 0.38) / 0.62, 0, 1))
        depth[inside] = np.maximum(depth[inside], np.abs(contrast[contact]) * profile)
    return maximum_depth_m * np.minimum(depth, 1.0)
