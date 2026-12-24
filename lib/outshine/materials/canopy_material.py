"""Filtered forest crown, opening and stand structure for distant terrain."""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial

import numpy as np
from scipy.ndimage import gaussian_filter

from outshine.terrain.cover_cache import cached_cover, cover_key
from outshine.vegetation.canopy_footprint import (
    CROWN_ENVELOPE_RADIUS_M,
    CROWN_ENVELOPE_TEXEL_M,
    CrownPlan,
)
from outshine.water.shore_grade import smoothstep

CANOPY_DETAIL = "regional canopy"
CANOPY_TILE_M = 768.0
CANOPY_MACRO_M = 1937.0
CANOPY_HEIGHT_M = 1.4
CANOPY_WARP_STRETCH = 192.0
# Convert the packed height channel into the relief of a crown envelope.
CANOPY_LIGHT_HEIGHT_M = 19.0
CANOPY_TRANSMISSION = 0.16
WOODLAND_LUMA_SCALE = 4.0
CANOPY_SHARED_PATH_COS = 0.96
CANOPY_VIEW_MIN_COSINE = 0.12
CANOPY_RAY_STEPS = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)
ROOTED_SHADOW_SUBDIVISIONS = 2
ROOTED_SHADOW_TILE = 256
crown_sky_kernel = ContextVar("crown_sky_kernel", default=None)


def toksvig_alpha_squared(alpha_squared, mean_normal_length):
    """Filter the GGX lobe over unresolved normal variation."""
    # Same mapping as toksvigA2 in the reference BRDF.
    variance = 2 * (1 - alpha_squared) * (1 - mean_normal_length)
    total = mean_normal_length + variance
    return (mean_normal_length * alpha_squared + variance) / total if total > 0 else 1.0


def bake_canopy(rng, size, noise):
    """Stamp overlapping crowns with patch-dependent density and size."""
    pitch = CANOPY_TILE_M / size
    stands = np.tanh(0.80 * noise(25) + 0.35 * noise(9))
    candidates = rng.uniform(0, size, (int(0.031 * CANOPY_TILE_M**2), 2))
    stand = stands[tuple(candidates.astype(int).T)]
    retained = rng.random(len(stand)) < (0.63 + 0.30 * stand)
    stand = stand[retained]
    centres = candidates[retained]
    radius = np.clip(rng.lognormal(np.log(4.0), 0.31, len(stand)), 1.9, 8.0)
    radius *= (1 + 0.15 * stand) / pitch
    aspect = rng.uniform(0.71, 1.0, len(stand))
    angle = rng.uniform(0, 2 * np.pi, len(stand))
    height = rng.uniform(0.64, 1.03, len(stand)) + 0.12 * stand
    crown = np.zeros((size, size), dtype=np.float32)
    # Group by the pixel radius so each batch visits a tight square. Outside
    # the original floor/ceil window the elliptical support is exactly zero.
    extent = np.ceil(radius).astype(int)
    for reach in np.unique(extent):
        selected = extent == reach
        y, x = centres[selected].T[:, :, None, None]
        r = radius[selected, None, None]
        a = aspect[selected, None, None]
        yaw = angle[selected, None, None]
        c, s = np.cos(yaw), np.sin(yaw)
        offsets = np.arange(-reach, reach + 1)
        rows = y.astype(int) + offsets[:, None]
        cols = x.astype(int) + offsets
        dy, dx = rows + 0.5 - y, cols + 0.5 - x
        across = (c * dx + s * dy) / r
        along = (c * dy - s * dx) / (r * a)
        support = np.maximum(1 - across**2 - along**2, 0)
        lobe = height[selected, None, None] * support**2 * (3 - 2 * support)
        np.maximum.at(crown, (rows % size, cols % size), lobe)

    filtered = gaussian_filter(crown, 0.60, mode="wrap")
    closure = np.clip(2.8 * filtered, 0, 1)
    tint = 0.96 + 0.29 * (closure - closure.mean()) + 0.065 * stands + 0.022 * noise(2.4)
    roughness = 0.92 - 0.060 * closure
    relief = 0.46 * (filtered - filtered.mean())
    macro = 0.5 + 0.18 * np.tanh(0.78 * noise(8) + 0.22 * noise(22))
    return tint, roughness, relief, macro


def periodic_crown_horizon(height, pitch, direction):
    """Maximum horizon slope along a ray on the periodic material tile."""
    horizon = np.zeros_like(height)
    direction = np.asarray(direction)
    for step in CANOPY_RAY_STEPS:
        col, row = np.rint(step * direction).astype(int)
        distance = pitch * np.hypot(col, row)
        if not distance:
            continue
        raised = np.roll(height, (-row, -col), axis=(0, 1))
        np.maximum(horizon, (raised - height) / distance, out=horizon)
    return horizon


def rooted_crown_horizon(height, centre, pitch, direction):
    """Trace only the receivers in the tile interior, sampling its height halo."""
    rows, cols = centre
    receiver = height[centre]
    horizon = np.zeros_like(receiver)
    direction = np.asarray(direction) * ROOTED_SHADOW_SUBDIVISIONS

    def window(span, offset):
        return height[span, cols.start + offset:cols.stop + offset]

    samples = []
    for step in CANOPY_RAY_STEPS:
        col_sample, row_sample = step * direction
        col, row = np.floor((col_sample, row_sample)).astype(int)
        x, y = float(col_sample - col), float(row_sample - row)
        # Neighbouring receivers share the horizontal interpolation of one
        # row. Include the extra row only for a fractional vertical offset.
        if y == 1:
            row, y = row + 1, 0.
        samples.append((col, row, x, y, step * pitch))

    # Keep the receiver and its interpolation planes in cache across ray
    # steps. All reads still address the original halo, including strip edges.
    strip = 256
    for first in range(0, len(receiver), strip):
        base = receiver[first:first + strip]
        block = horizon[first:first + strip]
        start = rows.start + first
        stop = start + len(base)
        for col, row, x, y, distance in samples:
            span = slice(start + row, stop + row + (y != 0))
            if x == 0 or x == 1:
                raised = window(span, col + int(x))
            else:
                raised = (1 - x) * window(span, col) + x * window(span, col + 1)
            if y:
                raised = (1 - y) * raised[:-1] + y * raised[1:]
            slope = raised - base
            slope /= distance
            np.maximum(block, slope, out=block)
    return horizon


def _sky_visibility(receiver, horizon):
    sky = np.zeros_like(receiver)
    for angle in np.arange(8) * (np.pi / 4):
        slope = horizon((np.cos(angle), np.sin(angle)))
        # Integral of cosine-weighted sky above the local horizon angle.
        sky += 1 / (1 + slope**2)
    sky /= 8
    return sky


def _sun_visibility(receiver, beam, horizon):
    sun = np.ones_like(receiver)
    horizontal = np.linalg.norm(beam[:2])
    if horizontal > 1e-6 and beam[2] > 0:
        slope = horizon(np.asarray(beam[:2]) / horizontal)
        edge = np.clip(0.5 + 5 * (beam[2] / horizontal - slope), 0, 1)
        # Leave some transmission through the foliage represented by the envelope.
        sun = CANOPY_TRANSMISSION + (1 - CANOPY_TRANSMISSION) * edge**2 * (3 - 2 * edge)
    return sun


def canopy_lighting_tile(packed_height, beam):
    """Encode beam visibility, diffuse sky visibility and crown relief."""
    height = CANOPY_LIGHT_HEIGHT_M * (packed_height - 0.5)
    # The periodic material tile has axes -north and east.
    oriented = (-beam[1], beam[0], beam[2])
    horizon = partial(periodic_crown_horizon, height, CANOPY_TILE_M / len(height))
    sky = _sky_visibility(height, horizon)
    sun = _sun_visibility(height, oriented, horizon)
    return np.stack((sun, sky, packed_height, np.ones_like(height)), axis=-1, dtype=np.float32)


def _receiver_tiles(envelope, subdivisions, source, receiver_radius):
    # Crop at whole texel boundaries. Each receiver still gets the full
    # height halo so crowns outside the tile can cast shadows.
    rows, cols = envelope.shape

    def starts(origin, size):
        for start in range(0, size, ROOTED_SHADOW_TILE):
            if receiver_radius is not None:
                lo = origin + start * CROWN_ENVELOPE_TEXEL_M
                hi = lo + ROOTED_SHADOW_TILE * CROWN_ENVELOPE_TEXEL_M
                if lo > receiver_radius or hi < -receiver_radius:
                    continue
            yield start

    for top in starts(envelope.transform[1], rows):
        for left in starts(envelope.transform[0], cols):
            weight = envelope.grid_weights(
                slice(top, min(top + ROOTED_SHADOW_TILE, rows)),
                slice(left, min(left + ROOTED_SHADOW_TILE, cols)),
                subdivisions, source=source,
            )
            if not weight.any():
                continue
            ys, xs = (np.flatnonzero(weight.any(axis=i)) for i in (1, 0))
            y0, y1 = ys[0] // subdivisions, ys[-1] // subdivisions + 1
            x0, x1 = xs[0] // subdivisions, xs[-1] // subdivisions + 1
            weight = weight[y0 * subdivisions:y1 * subdivisions, x0 * subdivisions:x1 * subdivisions]
            yield np.s_[top + y0:top + y1, left + x0:left + x1], weight


def _paired_receivers(tiles):
    """Share a height halo across touching tiles without expanding the receiver mask."""
    pending = None
    for (rows, cols), weight in tiles:
        if pending is not None:
            (previous, left), first = pending
            if previous == rows and left.stop == cols.start:
                yield (rows, slice(left.start, cols.stop)), np.concatenate((first, weight), axis=1)
                pending = None
                continue
            yield pending
        pending = (rows, cols), weight
    if pending is not None:
        yield pending


def _crown_sky(envelope, tile, pitch, source, key, lighting):
    """Store the height halo for direct rays and diffuse visibility for receivers only."""
    subdivisions = ROOTED_SHADOW_SUBDIVISIONS
    halo = CANOPY_RAY_STEPS[-1] + 1
    pad = halo * subdivisions
    rows, cols = tile
    shape = ((rows.stop - rows.start) * subdivisions, (cols.stop - cols.start) * subdivisions)
    padded = tuple(n + 2 * pad for n in shape)
    centre = np.s_[pad:padded[0] - pad, pad:padded[1] - pad]

    light = None

    def build():
        nonlocal light
        height = envelope.height_grid(
            slice(rows.start - halo, rows.stop + halo),
            slice(cols.start - halo, cols.stop + halo),
            subdivisions,
        )
        kernel = crown_sky_kernel.get()
        sky = None
        if lighting is not None:
            # Only the sky enters the cache. The direct result belongs to this beam.
            direction, weight, slope = lighting
            fields = kernel(height, pad, pitch, direction, receivers=(None, weight, slope))
            if fields is not None:
                sky, light = fields
        if sky is None and kernel is not None:
            sky = kernel(height, pad, pitch)
        if sky is None:
            horizon = partial(rooted_crown_horizon, height, centre, pitch)
            sky = _sky_visibility(height[centre], horizon)
        return np.concatenate((height.ravel(), sky.ravel()))

    split = padded[0] * padded[1]
    field = cached_cover(source, (key, tile), (), (split + shape[0] * shape[1],), np.float32, build)
    return field[:split].reshape(padded), centre, field[split:].reshape(shape), light


def _receiver_mean(values, *, rgba_dtype=None):
    """Average four receivers in the same order as the original NumPy reduction."""
    if values.shape[1] != 2 or values.shape[3] != 2 or values.shape[2] == 1:
        return values.mean(axis=(1, 3), dtype=rgba_dtype)
    # Single-channel rows are contiguous and reduced in pairs. Interleaved
    # crown channels accumulate the four corners in sequence instead.
    total = np.add(values[:, 0, :, 0], values[:, 0, :, 1], dtype=rgba_dtype)
    if rgba_dtype is None:
        total += values[:, 1, :, 0] + values[:, 1, :, 1]
    else:
        total += values[:, 1, :, 0]
        total += values[:, 1, :, 1]
    total *= 0.25
    return total


def _solar_horizon(height, centre, pitch, direction):
    kernel = crown_sky_kernel.get()
    if kernel is not None:
        slope = kernel(height, centre[0].start, pitch, direction)
        if slope is not None:
            return slope
    return rooted_crown_horizon(height, centre, pitch, direction)


def rooted_lighting(envelope, beam, side_ratio, *, source=None, receiver_radius=None):
    """Reuse the diffuse sky while projecting the current beam and omitted trees afresh."""
    shadows = _floor_shadows(envelope, beam, side_ratio)
    rows, cols = envelope.shape
    pitch = 1 / (cols * envelope.transform[2])
    subdivisions = ROOTED_SHADOW_SUBDIVISIONS
    kernel = crown_sky_kernel.get()
    key = None
    if getattr(source, "cover_cache", None) is not None:
        recipe = (
            "crown-sky-v1" if kernel is None else getattr(kernel, "revision", "crown-sky-compute-v2"),
            envelope.transform, pitch, CROWN_ENVELOPE_TEXEL_M,
            CROWN_ENVELOPE_RADIUS_M, subdivisions, CANOPY_RAY_STEPS,
        )
        key = cover_key(source, recipe, (envelope.plan.xy, envelope.plan.area, envelope.crown_height))
    result = np.zeros((rows, cols, 4), dtype=np.float32)
    floor = np.zeros_like(result) if shadows is not None else None
    horizontal = np.linalg.norm(beam[:2])
    direction = slope = None
    if kernel is not None and horizontal > 1e-6 and beam[2] > 0:
        slope = beam[2] / horizontal
        # The fused shader accumulates channels at the promoted solar precision.
        if isinstance(slope, np.float64):
            direction = np.asarray(beam[:2]) / horizontal
    tiles = _receiver_tiles(envelope, subdivisions, source, receiver_radius)
    # Bound temporary grids to two tiles and keep the CPU fallback small.
    for tile, weight in _paired_receivers(tiles) if kernel is not None else tiles:
        row, bottom = tile[0].start, tile[0].stop
        col, right = tile[1].start, tile[1].stop
        if shadows is not None:
            shadows.write(floor[tile], weight, envelope.transform[:2], col, row)
        lighting = None if direction is None else (direction, weight, slope)
        height, centre, sky, light = _crown_sky(envelope, tile, pitch, source, key, lighting)
        if lighting is not None and light is None:
            light = kernel(height, centre[0].start, pitch, direction, receivers=(sky, weight, slope))
        if light is not None:
            result[tile] = light
            continue
        horizon = partial(_solar_horizon, height, centre, pitch)
        sun = _sun_visibility(height[centre], beam, horizon)
        channels = sun * weight, sky * weight, height[centre] * (weight / CANOPY_LIGHT_HEIGHT_M), weight
        shape = bottom - row, subdivisions, right - col, subdivisions
        # Match the promoted precision and row-major accumulation of stacked RGBA.
        dtype = np.result_type(*channels)
        for channel, values in enumerate(channels):
            result[tile][..., channel] = _receiver_mean(values.reshape(shape), rgba_dtype=dtype)
    return result, floor


def canopy_ray_path(cosine, side_ratio, minimum_cosine, *, ground_projection=None):
    """Relative interception of an ellipsoidal crown above a ground footprint."""
    cosine = np.clip(cosine, 0, 1)
    projected_area = np.sqrt(cosine**2 + side_ratio**2 * (1 - cosine**2))
    if ground_projection is None:
        ground_projection = cosine
    return projected_area / np.maximum(ground_projection, minimum_cosine)


@dataclass(frozen=True)
class _FloorShadows:
    plan: CrownPlan
    metric: np.ndarray
    radius: float
    support: float

    def write(self, tile, weight, origin, col, row):
        rows, cols = tile.shape[:2]
        subdivisions = ROOTED_SHADOW_SUBDIVISIONS
        depth, _ = self.plan.grid_moments(
            np.asarray(origin), np.array([col, row]) * subdivisions,
            np.array([cols, rows]) * subdivisions,
            CROWN_ENVELOPE_TEXEL_M / subdivisions, self.radius, metric=self.metric,
        )
        weight = weight * self.support
        loss = (-np.expm1(-depth.reshape(weight.shape)) * weight).astype(weight.dtype)
        shape = rows, subdivisions, cols, subdivisions
        tile[..., 0] = _receiver_mean(loss.reshape(shape))
        tile[..., 3] = _receiver_mean(weight.reshape(shape))


def _floor_shadows(envelope, beam, side_ratio):
    """Bake the beam loss from unresolved crowns onto their sloping ground."""
    beam = np.asarray(beam)
    floor = envelope.floor
    cosine = beam[2]
    if floor is None or cosine <= 0.04 or not floor.unresolved_area.any():
        return None
    horizontal = np.linalg.norm(beam[:2])
    direction = beam[:2] / max(horizontal, 1.e-6)
    stretch = canopy_ray_path(cosine, side_ratio, 0.10)
    metric = np.eye(2) + (1 / stretch - 1) * np.outer(direction, direction)
    incidence = cosine - floor.grade @ beam[:2]
    effective = np.maximum(incidence, 0.10)
    # Use the middle of the crown as the occluder and intersect its ray
    # with the local plane. Blend grazing cases before the plane degenerates.
    cast = envelope.plan.xy - np.outer(0.60 * envelope.crown_height / effective, beam[:2])
    area = floor.unresolved_area * (max(cosine, 0.10) / effective)
    area *= smoothstep(np.clip((incidence - 0.04) / 0.08, 0, 1))
    used = area > 0
    shadows = CrownPlan(cast[used], area[used])
    radius = np.sqrt(4 * envelope.plan.area.mean() / np.pi)
    support = smoothstep(np.clip((cosine - 0.04) / 0.06, 0, 1))
    return _FloorShadows(shadows, metric, radius, support)


def canopy_transfer_texture(beam_cosine, size=128, *, side_ratio=1.0):
    """Single scattering of the first visible leaf and transmission to the floor.

    The axes are projected closure and the cosine of the viewing angle. The
    first two channels are crown and ground response to the incident beam.
    The third is the forest floor's transmission from an isotropic sky.
    """
    # Texel centres match normalized texture coordinates in both renderers.
    axis = (np.arange(size) + 0.5) / size
    tau = -np.log1p(-axis[None, :])
    view_path = canopy_ray_path(axis[:, None], side_ratio, CANOPY_VIEW_MIN_COSINE)
    visible = -np.expm1(-view_path * tau)

    light_path = canopy_ray_path(beam_cosine, side_ratio, 0.04)
    combined = view_path + light_path
    crown = view_path * -np.expm1(-combined * tau) / (combined * visible)
    ground = np.broadcast_to(np.exp(-light_path * tau), crown.shape)
    sky_path = canopy_ray_path(axis[:, None], side_ratio, 0.04)
    sky = np.mean(2 * axis[:, None] * np.exp(-sky_path * tau), axis=0)
    return np.stack((
        crown, ground, np.broadcast_to(sky, crown.shape), np.ones_like(crown),
    ), axis=-1, dtype=np.float32)
