"""Continuous crown area and height from the generated woodland roots."""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import cached_property
from math import pi, sqrt

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.geometry.raster import paint_cells
from outshine.geometry.segment_crossings import segment_distance
from outshine.terrain.cover_cache import cached_cover
from outshine.vegetation.canopy_light import STAND_LIGHT_BLEND_M
from outshine.water.shore_grade import smoothstep

CROWN_ENVELOPE_TEXEL_M = 6.0
# Preserve the variance of the earlier splat, blur and interpolation.
# The envelope still has a final interpolation in the renderer.
CROWN_FOOTPRINT_RADIUS_M = sqrt(8 * (9.0**2 + 12.0**2 / 3))
CROWN_ENVELOPE_RADIUS_M = sqrt(8 * (3.0**2 + CROWN_ENVELOPE_TEXEL_M**2 / 6))
CROWN_QUERY_BATCH = 8192
RECEIVER_BATCH = 4096
COLUMN_WIDTH_M = 128
GRID_BATCH_SAMPLES = 1024**2 // np.dtype(float).itemsize
crown_grid_kernel = ContextVar("crown_grid_kernel", default=None)


def _resolved_height(depth, area_height):
    mean = np.divide(area_height, depth, out=np.zeros_like(depth), where=depth > 0)
    return (-np.expm1(-depth) * mean).astype(np.float32)


class CrownPlan:
    """Index ordered crown positions on demand for grids and irregular receivers."""

    def __init__(self, xy, area):
        self.xy = np.ascontiguousarray(xy, dtype=float)
        self.area = np.asarray(area)

    @cached_property
    def roots(self):
        return cKDTree(self.xy)

    @cached_property
    def _span(self):
        x = self.xy[:, 0]
        return x.min(), x.max()

    @cached_property
    def _columns(self):
        # Regular grid tiles only need a rectangular range, not nearest neighbours.
        columns = np.floor(self.xy[:, 0] / COLUMN_WIDTH_M)
        order = np.argsort(columns, kind="stable")
        return columns[order], order, self.xy[order, 1]

    def _window(self, low, high):
        x, y = self.xy.T
        if len(x) < CROWN_QUERY_BATCH or (low[0] <= self._span[0] and high[0] >= self._span[1]):
            return np.flatnonzero((x >= low[0]) & (x <= high[0]) & (y >= low[1]) & (y <= high[1]))
        columns, order, north = self._columns
        start = columns.searchsorted(np.floor(low[0] / COLUMN_WIDTH_M))
        stop = columns.searchsorted(np.floor(high[0] / COLUMN_WIDTH_M), side="right")
        ys = north[start:stop]
        rows = order[start:stop][(ys >= low[1]) & (ys <= high[1])]
        xs = x[rows]
        # Keep the original order of additions at every receiver.
        return np.sort(rows[(xs >= low[0]) & (xs <= high[0])])

    def moments(self, points, radius, height=None):
        """Integrate projected area with a normalized compact radial kernel."""
        depth = np.zeros(len(points))
        area_height = np.zeros_like(depth) if height is not None else None
        if not self.roots.n:
            return depth, area_height
        lower, upper = self.roots.mins - radius, self.roots.maxes + radius
        nearby = np.flatnonzero(np.all((points >= lower) & (points <= upper), axis=1))
        normalization = 3 / (pi * radius**2)
        for start in range(0, len(nearby), RECEIVER_BATCH):
            rows = nearby[start:start + RECEIVER_BATCH]
            # Query each receiver tree just once, without building a sparse matrix.
            receivers = cKDTree(points[rows], balanced_tree=False)
            pairs = receivers.sparse_distance_matrix(self.roots, radius, output_type="ndarray")
            root = pairs["j"]
            weight = self.area[root] * normalization * (1 - (pairs["v"] / radius)**2)**2
            depth[rows] = np.bincount(pairs["i"], weights=weight, minlength=len(rows))
            if area_height is not None:
                area_height[rows] = np.bincount(pairs["i"], weights=weight * height[root], minlength=len(rows))
        return depth, area_height

    def grid_moments(self, origin, first, size, pitch, radius, *, height=None, metric=None):
        """Scatter crowns onto a regular grid in terrain or projected beam coordinates."""
        return self._grid(origin, first, size, pitch, radius, height, metric, resolve=False)

    def _grid(self, origin, first, size, pitch, radius, height, metric, *, resolve):
        lower = origin + (first + 0.5) * pitch
        upper = origin + (first + size - 0.5) * pitch
        extent = np.full(2, radius) if metric is None else radius * np.linalg.norm(np.linalg.inv(metric), axis=0)
        candidates = self._window(lower - extent, upper + extent)
        roots = self.xy[candidates]
        width, length = np.ceil(2 * extent / pitch).astype(int)
        # Complete the square in x. For an oblique ellipse each row shifts
        # by -shear * dy and spans at most two horizontal half-chords.
        shear = 0.0
        half_chord = extent[0]
        if metric is not None:
            gram = metric @ metric.T
            chord = radius / sqrt(gram[0, 0])
            chord_width = int(np.ceil(2 * chord / pitch))
            if chord_width < width:
                shear = gram[0, 1] / gram[0, 0]
                half_chord, width = chord, chord_width
        kernel = crown_grid_kernel.get()
        # The GPU bins fixed rectangles. Keep row-dependent starts on the CPU.
        if kernel is not None and half_chord == extent[0] and len(roots) >= 1024:
            args = (
                roots, self.area[candidates], origin, first, size, pitch, radius, lower,
                None if height is None else height[candidates], extent, metric,
            )
            if resolve:
                field = kernel(*args, resolve=True)
                if field is not None:
                    return field
            result = kernel(*args)
            if result is not None:
                return _resolved_height(*result) if resolve else result
        depth = np.zeros(size.prod())
        area_height = np.zeros_like(depth) if height is not None else None
        offsets_x, offsets_y = np.arange(width), np.arange(length)
        # Limit temporary arrays when grazing beams stretch the shadow footprint.
        batch_size = max(1, min(CROWN_QUERY_BATCH, GRID_BATCH_SAMPLES // (width * length)))
        normalization = 3 / (pi * radius**2)
        for start in range(0, len(roots), batch_size):
            batch = slice(start, start + batch_size)
            positions = roots[batch]
            bottom = np.ceil((positions[:, 1] - lower[1] - extent[1]) / pitch).astype(int)
            y = bottom[:, None] + offsets_y
            dy = origin[1] + (y + first[1] + 0.5) * pitch - positions[:, 1, None]
            start_x = positions[:, 0, None] - lower[0] - half_chord
            if shear:
                start_x = start_x - shear * dy
            left = np.ceil(start_x / pitch).astype(int)
            x = left[:, :, None] + offsets_x
            dx = origin[0] + (x + first[0] + 0.5) * pitch - positions[:, 0, None, None]
            dy = dy[:, :, None]
            if metric is None:
                distance_squared = dx**2 + dy**2
            else:
                distance_squared = (
                    (dx * metric[0, 0] + dy * metric[1, 0])**2
                    + (dx * metric[0, 1] + dy * metric[1, 1])**2
                )
            # Accumulate in root order. Broadcasting a root's area and height
            # avoids gathering both and three indices for every covered pixel.
            pixel = y[:, :, None] * size[0] + x
            weight = np.maximum(1 - distance_squared / radius**2, 0)
            weight *= weight
            root = candidates[batch]
            weight *= (self.area[root] * normalization)[:, None, None]
            if height is not None:
                moment = weight * height[root, None, None]
            if x.min() < 0 or x.max() >= size[0] or y.min() < 0 or y.max() >= size[1]:
                valid = (x >= 0) & (x < size[0]) & (y[:, :, None] >= 0) & (y[:, :, None] < size[1])
                pixel, weight = pixel[valid], weight[valid]
                if height is not None:
                    moment = moment[valid]
            np.add.at(depth, pixel.ravel(), weight.ravel())
            if height is not None:
                np.add.at(area_height, pixel.ravel(), moment.ravel())
        return _resolved_height(depth, area_height) if resolve else (depth, area_height)

    def cover(self, coverage):
        return RootedCrownCover(self, CrownSupport(coverage))

    def envelope(self, height, coverage, *, floor=None):
        spacing = CROWN_ENVELOPE_TEXEL_M
        low, high = np.asarray(coverage.bounds).reshape(2, 2)
        first = np.floor(low / spacing).astype(int) - 4
        stop = np.ceil(high / spacing).astype(int) + 4
        lower = first * spacing
        size = stop - first
        return CrownEnvelope(
            self, np.asarray(height), CrownSupport(coverage),
            tuple(size[::-1]), (*lower, *(1 / (spacing * size))), floor,
        )


class CrownSupport:
    def __init__(self, coverage):
        self.coverage = coverage
        self.boundary = coverage.boundary
        self.interior = coverage.buffer(-STAND_LIGHT_BLEND_M)
        self.segments = None
        if coverage.geom_type in ("Polygon", "MultiPolygon") and shapely.get_num_coordinates(self.boundary) <= 256:
            xy, owner = shapely.get_coordinates(shapely.get_parts(self.boundary), return_index=True)
            keep = owner[:-1] == owner[1:]
            self.segments = xy[:-1][keep], xy[1:][keep]
        shapely.prepare(self.coverage)
        shapely.prepare(self.interior)

    def _distance(self, points):
        # Only boundary segments within the blend width can change a
        # receiver. Most fringe blocks touch just one straight edge.
        if self.segments is None or len(points) < 128:
            return shapely.distance(self.boundary, shapely.points(points))
        x, y = points.T
        low = np.array([x.min(), y.min()]) - STAND_LIGHT_BLEND_M
        high = np.array([x.max(), y.max()]) + STAND_LIGHT_BLEND_M
        a, b = self.segments
        near = np.all((np.minimum(a, b) <= high) & (np.maximum(a, b) >= low), axis=1)
        if near.sum() > 8:
            return shapely.distance(self.boundary, shapely.points(points))
        distance = np.full(len(x), STAND_LIGHT_BLEND_M)
        for (x0, y0), (x1, y1) in zip(a[near], b[near], strict=True):
            np.minimum(distance, segment_distance(x, y, x0, y0, x1, y1), out=distance)
        return distance

    def weights(self, points):
        x, y = points.T
        covered = shapely.intersects_xy(self.coverage, x, y)
        fringe = covered & ~shapely.intersects_xy(self.interior, x, y)
        result = covered.astype(np.float32)
        distance = self._distance(points[fringe])
        result[fringe] = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
        return result

    def grid_weights(self, x, y):
        """Measure distances only in the border strip of the root plan."""
        fringe = np.zeros((len(y), len(x)), dtype=bool)
        paint_cells(fringe, x, y, self.coverage, True)
        result = fringe.astype(np.float32)
        paint_cells(fringe, x, y, self.interior, False)
        # Keep distance queries local so only nearby segments contribute.
        block = 128
        for row in range(0, len(y), block):
            strip = fringe[row:row + block]
            if not strip.any():
                continue
            for col in range(0, len(x), block):
                tile = strip[:, col:col + block]
                if not tile.any():
                    continue
                iy, ix = np.nonzero(tile)
                points = np.column_stack((x[col + ix], y[row + iy]))
                distance = self._distance(points)
                result[row + iy, col + ix] = smoothstep(np.clip(distance / STAND_LIGHT_BLEND_M, 0, 1))
        return result


@dataclass(frozen=True)
class RootedCrownCover:
    plan: CrownPlan
    support: CrownSupport

    def weighted(self, fraction):
        include = fraction > 0
        return RootedCrownCover(
            CrownPlan(self.plan.xy[include], self.plan.area[include] * fraction[include]), self.support,
        )

    def samples(self, xy):
        """Read optical depth and the weight of the available root plan."""
        shape = xy.shape[:-1]
        points = xy.reshape(-1, 2)
        weight = self.support.weights(points)
        valid = weight > 0
        depth = np.zeros(len(points))
        depth[valid], _ = self.plan.moments(points[valid], CROWN_FOOTPRINT_RADIUS_M)
        return depth.reshape(shape), weight.reshape(shape)

    def subpixels(self, rows, cols, lower, pitch, *, mask=None):
        # Entire horizon strips can lie beyond the stand, even where the
        # coarse habitat still carries woodland of the same species.
        west, south, east, north = self.support.coverage.bounds
        if len(rows) and pitch[1] > 0 and (
            (rows.min() + 0.25) * pitch[1] + lower[1] > north
            or (rows.max() + 0.75) * pitch[1] + lower[1] < south
        ):
            shape = (len(rows), 2, 2)
            return np.zeros(shape), np.zeros(shape, dtype=np.float32)
        offsets = np.array((0.25, 0.75))
        x = (cols[:, None, None] + offsets[None, None, :]) * pitch[0] + lower[0]
        y = (rows[:, None, None] + offsets[None, :, None]) * pitch[1] + lower[1]
        # Species share a texel, but each quarter belongs to just one species.
        # Ignore quarters outside the root plan before querying its polygons.
        active = ((x >= west) & (x <= east)) & ((y >= south) & (y <= north))
        if mask is not None:
            active &= mask
        if active.all():
            return self.samples(np.stack(np.broadcast_arrays(x, y), axis=-1))
        depth = np.zeros(active.shape)
        support = np.zeros(active.shape, dtype=np.float32)
        if active.any():
            x, y = np.broadcast_arrays(x, y)
            depth[active], support[active] = self.samples(np.column_stack((x[active], y[active])))
        return depth, support


@dataclass(frozen=True)
class CrownEnvelope:
    plan: CrownPlan
    crown_height: np.ndarray
    support: CrownSupport
    shape: tuple[int, int]
    transform: tuple[float, float, float, float]
    floor: "CrownFloor | None" = None

    def _axes(self, rows, cols, subdivisions):
        """Texel-centred metric points, including offsets into the halo."""
        pitch = CROWN_ENVELOPE_TEXEL_M / subdivisions
        x = self.transform[0] + (np.arange(cols.start * subdivisions, cols.stop * subdivisions) + 0.5) * pitch
        y = self.transform[1] + (np.arange(rows.start * subdivisions, rows.stop * subdivisions) + 0.5) * pitch
        return x, y

    def points(self, rows, cols, subdivisions):
        return np.stack(np.meshgrid(*self._axes(rows, cols, subdivisions)), axis=-1)

    def grid_weights(self, rows, cols, subdivisions, *, source=None):
        """Resolve whole tiles before testing individual support samples."""
        x, y = self._axes(rows, cols, subdivisions)
        bounds = shapely.box(x[0], y[0], x[-1], y[-1])
        if self.support.coverage.disjoint(bounds):
            return np.zeros((len(y), len(x)), dtype=np.float32)
        if self.support.interior.covers(bounds):
            return np.ones((len(y), len(x)), dtype=np.float32)

        def build():
            return self.support.grid_weights(x, y)

        if getattr(source, "cover_cache", None) is None:
            return build()
        return cached_cover(
            source, ("crown-support-v1", STAND_LIGHT_BLEND_M),
            (x, y, np.frombuffer(self.support.coverage.wkb, dtype=np.uint8)),
            (len(y), len(x)), np.float32, build,
        )

    def height_grid(self, rows, cols, subdivisions):
        """Distribute each nearby crown to the grid samples inside its support."""
        pitch = CROWN_ENVELOPE_TEXEL_M / subdivisions
        first = np.array([cols.start, rows.start]) * subdivisions
        size = np.array([cols.stop - cols.start, rows.stop - rows.start]) * subdivisions
        return self.plan._grid(
            np.asarray(self.transform[:2]), first, size, pitch, CROWN_ENVELOPE_RADIUS_M,
            self.crown_height, None, resolve=True,
        ).reshape(size[::-1])

    def weights(self, points):
        return self.support.weights(points.reshape(-1, 2)).reshape(points.shape[:-1])


@dataclass(frozen=True)
class CrownFloor:
    """Optical area left to the material and the grade at each crown root."""

    unresolved_area: np.ndarray
    grade: np.ndarray


def omitted_crown_roots(xy, crown_sites):
    """Match the float32 root coordinates used by regional crown placements."""
    if not crown_sites:
        return np.ones(len(xy), dtype=bool)

    def keys(positions):
        return np.ascontiguousarray(positions[:, :2], dtype=np.float32).view(np.uint64).ravel()

    drawn = np.concatenate([keys(placements) for _, placements in crown_sites])
    return ~np.isin(keys(xy), drawn)
