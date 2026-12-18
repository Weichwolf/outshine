"""Bake the meadow's lower canopy into a repeatable terrain material."""

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

from outshine.vegetation.meadow import MEADOW_CANDIDATES_M2, coarse_tuft, meadow_tuft
from outshine.vegetation.observed_low import forb_clump
from outshine.vegetation.open_ground import OPEN_ROOTS_M2, SHORT_TUFT_FRACTION
from outshine.vegetation.plant_sites import scatter_mesh

MEADOW_TILE_M = 5.12
SWARD_RELIEF_FADE_M = (110.0, 240.0)
SWARD_TINT_FADE_M = (260.0, 520.0)


def sward_shadow_tile(sun, size=512):
    """Sunward silhouette coverage for the grass and forb meshes at unit density."""
    if sun[2] <= 0:
        return np.zeros((size, size, 4), dtype=np.float32)
    # The rural grass blades can be narrower than a texel. Average area at
    # a finer resolution before the renderer builds the view-dependent mips.
    raster_size = size * 4
    rng = np.random.default_rng(0x2FC1)
    count = round(MEADOW_TILE_M**2 * OPEN_ROOTS_M2)
    roots = rng.uniform(0, MEADOW_TILE_M, (count, 2))
    anchors = np.column_stack((roots, np.zeros(count)))
    angles = rng.uniform(0, 2 * np.pi, count)
    scales = rng.uniform(0.62, 1.30, count)
    slope = np.asarray(sun[:2]) / max(sun[2], 0.12)
    channels = []
    short = rng.random(count) < SHORT_TUFT_FRACTION
    variants = rng.integers(3, size=count)
    herbs = [
        (forb_clump(stature, variant), (short == stature) & (variants == variant))
        for stature in (True, False) for variant in range(3)
    ]
    for forms in ([(coarse_tuft(), slice(None))], herbs):
        projected = []
        for shape, roots_in_form in forms:
            vertices, faces = scatter_mesh(
                shape, anchors[roots_in_form], angles[roots_in_form], scales[roots_in_form],
            )
            points = vertices[:, :2] - vertices[:, 2, None] * slope
            projected.append(points[faces])
        # Keep the projected triangles in the same planar coordinates as the
        # sward material and wrap shadows that cross the texture boundary.
        triangles = np.concatenate(projected)[..., [1, 0]] * [-1, 1] * (raster_size / MEADOW_TILE_M)
        triangles -= raster_size * np.floor(triangles.mean(axis=1, keepdims=True) / raster_size)
        lower, upper = triangles.min(axis=1), triangles.max(axis=1)
        canvas = Image.new("L", (raster_size, raster_size))
        paint = ImageDraw.Draw(canvas)
        for x in (-raster_size, 0, raster_size):
            for y in (-raster_size, 0, raster_size):
                shift = np.array((x, y))
                active = ((upper + shift >= 0) & (lower + shift < raster_size)).all(axis=1)
                for triangle in (triangles[active] + shift).reshape(-1, 6):
                    paint.polygon(triangle.tolist(), fill=255)
        filtered = canvas.resize((size, size), Image.Resampling.BOX)
        channels.append(np.asarray(filtered, dtype=np.float32) / 255)
    return np.stack((*channels, np.zeros_like(channels[0]), np.ones_like(channels[0])), axis=-1)


def canopy_tile(rng, size):
    cells = int(MEADOW_TILE_M * np.sqrt(MEADOW_CANDIDATES_M2))
    grid = np.indices((cells, cells)).reshape(2, -1).T
    sites = (grid + rng.random(grid.shape)) * (MEADOW_TILE_M / cells)
    anchors = np.column_stack((sites, np.zeros(len(sites))))
    tall = rng.random(len(sites)) < 0.28
    angle = rng.uniform(0, 2 * np.pi, len(sites))
    scale = rng.uniform(0.85, 1.55, len(sites))
    surface = []
    for stature in (False, True):
        group = tall == stature
        _, canopy, _ = meadow_tuft(stature)
        vertices, faces = scatter_mesh(
            canopy, anchors[group], angle[group], scale[group]
        )
        surface.append(vertices[faces])
    triangles = np.concatenate(surface)
    height = triangles[:, :, 2].mean(axis=1)
    texels = triangles[:, :, :2] * (size / MEADOW_TILE_M)
    wrapped, depths = [], []
    lower, upper = texels.min(axis=1), texels.max(axis=1)
    for east in (-size, 0, size):
        for north in (-size, 0, size):
            shift = np.array((east, north))
            visible = ((upper + shift >= 0) & (lower + shift < size)).all(axis=1)
            wrapped.append(texels[visible] + shift)
            depths.append(height[visible])
    texels, height = np.concatenate(wrapped), np.concatenate(depths)
    canvas = Image.new("L", (size, size))
    paint = ImageDraw.Draw(canvas)
    order = np.argsort(height, kind="stable")
    shade = np.clip(1 + height * 253 / 0.65, 1, 254).astype(np.uint8)
    texels = texels.reshape(-1, 6)
    for i in order:
        paint.polygon(texels[i].tolist(), fill=int(shade[i]))
    pixels = np.asarray(canvas, dtype=np.float32)
    return gaussian_filter(
        pixels > 0, 0.65, mode="wrap", output=np.float32
    ), pixels / 254


def bake_meadow(rng, size, fine, patches):
    coverage, height = canopy_tile(rng, size)
    shelter = gaussian_filter(coverage, 5, mode="wrap")
    tint = 0.73 + 0.27 * coverage - 0.15 * shelter + 0.035 * fine
    roughness = 0.93 - 0.065 * coverage + 0.015 * patches
    relief = 0.0050 * gaussian_filter(height, 0.8, mode="wrap") + 0.00028 * fine
    macro = np.clip(0.5 + 0.17 * patches, 0, 1)
    return tint, roughness, relief, macro
