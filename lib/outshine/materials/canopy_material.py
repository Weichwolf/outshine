"""Filtered forest crown, opening and stand structure for distant terrain."""

import numpy as np
from scipy.ndimage import gaussian_filter, shift

CANOPY_DETAIL = "regional canopy"
CANOPY_TILE_M = 768.0
CANOPY_MACRO_M = 1937.0
CANOPY_HEIGHT_M = 1.4
CANOPY_WARP_STRETCH = 192.0
# Convert the packed height channel into the relief of a crown envelope.
CANOPY_LIGHT_HEIGHT_M = 19.0
WOODLAND_LUMA_SCALE = 4.0
CANOPY_SHARED_PATH_COS = 0.96
CANOPY_VIEW_MIN_COSINE = 0.12
CANOPY_RAY_STEPS = (1, 2, 3, 4, 6, 8, 12, 16, 24, 32)
ROOTED_SHADOW_SUBDIVISIONS = 2
ROOTED_SHADOW_TILE = 256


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
    for (y, x), r, a, c, s, h in zip(
        centres, radius, aspect, np.cos(angle), np.sin(angle), height, strict=True,
    ):
        rows = np.arange(int(np.floor(y - r)), int(np.ceil(y + r)))
        cols = np.arange(int(np.floor(x - r)), int(np.ceil(x + r)))
        dy, dx = (rows + 0.5 - y)[:, None], (cols + 0.5 - x)[None, :]
        across = (c * dx + s * dy) / r
        along = (c * dy - s * dx) / (r * a)
        support = np.maximum(1 - across**2 - along**2, 0)
        lobe = h * support**2 * (3 - 2 * support)
        cell = np.ix_(rows % size, cols % size)
        crown[cell] = np.maximum(crown[cell], lobe)

    filtered = gaussian_filter(crown, 0.60, mode="wrap")
    closure = np.clip(2.8 * filtered, 0, 1)
    tint = 0.96 + 0.29 * (closure - closure.mean()) + 0.065 * stands + 0.022 * noise(2.4)
    roughness = 0.92 - 0.060 * closure
    relief = 0.46 * (filtered - filtered.mean())
    macro = 0.5 + 0.18 * np.tanh(0.78 * noise(8) + 0.22 * noise(22))
    return tint, roughness, relief, macro


def crown_horizon(height, direction, pitch, step_m, *, wrap):
    """Maximum horizon slope along a ray on the canopy grid."""
    horizon = np.zeros_like(height)
    direction = np.asarray(direction)
    raised = np.empty_like(height)
    for step in CANOPY_RAY_STEPS:
        distance = step * step_m
        offset = distance / pitch * direction
        if wrap:
            col, row = np.rint(offset).astype(int)
            distance = pitch * np.hypot(col, row)
            if not distance:
                continue
            raised = np.roll(height, (-row, -col), axis=(0, 1))
        else:
            shift(height, -offset[::-1], output=raised, order=1, mode="constant", prefilter=False)
        np.maximum(horizon, (raised - height) / distance, out=horizon)
    return horizon


def canopy_visibility(height, beam, pitch, step_m, *, wrap):
    sky = np.zeros_like(height)
    for angle in np.arange(8) * (np.pi / 4):
        slope = crown_horizon(height, (np.cos(angle), np.sin(angle)), pitch, step_m, wrap=wrap)
        # Integral of cosine-weighted sky above the local horizon angle.
        sky += 1 / (1 + slope**2)
    sky /= 8
    sun = np.ones_like(height)
    horizontal = np.linalg.norm(beam[:2])
    if horizontal > 1e-6 and beam[2] > 0:
        slope = crown_horizon(height, np.asarray(beam[:2]) / horizontal, pitch, step_m, wrap=wrap)
        edge = np.clip(0.5 + 5 * (beam[2] / horizontal - slope), 0, 1)
        # Leave some transmission through the foliage represented by the envelope.
        sun = 0.16 + 0.84 * edge**2 * (3 - 2 * edge)
    return sun, sky


def canopy_lighting_tile(packed_height, beam):
    """Encode beam visibility, diffuse sky visibility and crown relief."""
    height = CANOPY_LIGHT_HEIGHT_M * (packed_height - 0.5)
    # The periodic material tile has axes -north and east.
    oriented = (-beam[1], beam[0], beam[2])
    pitch = CANOPY_TILE_M / len(height)
    sun, sky = canopy_visibility(height, oriented, pitch, pitch, wrap=True)
    return np.stack((sun, sky, packed_height, np.ones_like(height)), axis=-1, dtype=np.float32)


def rooted_canopy_lighting(envelope, beam):
    """Integrate directional crown lighting over each output texel."""
    rows, cols = envelope.shape
    pitch = 1 / (cols * envelope.transform[2])
    subdivisions = ROOTED_SHADOW_SUBDIVISIONS
    # Include the full ray reach and the neighbour needed for interpolation.
    halo = CANOPY_RAY_STEPS[-1] + 1
    pad = halo * subdivisions
    result = np.zeros((rows, cols, 4), dtype=np.float32)
    for row in range(0, rows, ROOTED_SHADOW_TILE):
        bottom = min(row + ROOTED_SHADOW_TILE, rows)
        for col in range(0, cols, ROOTED_SHADOW_TILE):
            right = min(col + ROOTED_SHADOW_TILE, cols)
            support_points = envelope.points(slice(row, bottom), slice(col, right), subdivisions)
            weight = envelope.weights(support_points)
            if not weight.any():
                continue
            points = envelope.points(slice(row - halo, bottom + halo), slice(col - halo, right + halo), subdivisions)
            height = envelope.height(points)
            sun, sky = canopy_visibility(height, beam, pitch / subdivisions, pitch, wrap=False)
            centre = np.s_[pad:-pad, pad:-pad]
            subpixels = np.stack(
                (sun[centre] * weight, sky[centre] * weight, height[centre] * (weight / CANOPY_LIGHT_HEIGHT_M), weight),
                axis=-1,
            )
            result[row:bottom, col:right] = subpixels.reshape(
                bottom - row, subdivisions, right - col, subdivisions, 4,
            ).mean(axis=(1, 3))
    return result


def canopy_ray_path(cosine, side_ratio, minimum_cosine, *, ground_projection=None):
    """Relative interception of an ellipsoidal crown above a ground footprint."""
    cosine = np.clip(cosine, 0, 1)
    projected_area = np.sqrt(cosine**2 + side_ratio**2 * (1 - cosine**2))
    if ground_projection is None:
        ground_projection = cosine
    return projected_area / np.maximum(ground_projection, minimum_cosine)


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
