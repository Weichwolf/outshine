"""A broad, weathered Fitzroya bole with discontinuous living sprays."""

import numpy as np
import shapely
from scipy.ndimage import map_coordinates

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.bole_epiphytes import hanging_colonies
from outshine.vegetation.bryophytes import BARK_MOSS, bole_moss
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.plants.hymenophyllum import umbratile
from outshine.vegetation.plants.sequoia.sempervirens import foliage_spray
from outshine.vegetation.woodland_stem import stem_shell

TAXON_ID = "outshine:taxon:wcvp:385383"
PROFILE = "Fitzroya cupressoides"
BARK = "Fitzroya bark"
FOLIAGE = "Fitzroya foliage"
BREAST_HEIGHT_M = 1.3


def _bake_bark(noise, fine, grain, patches):
    y, x = np.indices(fine.shape, dtype=np.float32)
    fibres = noise((28, 1.25))
    curl = 1.08 * noise((42, 9)) + 0.42 * noise((16, 5))
    strands = map_coordinates(fibres, [y, x + curl], order=1, mode="grid-wrap")
    plates = np.tanh(0.72 * noise((47, 5)) + 0.19 * strands)
    splits = np.clip(-0.76 * strands - 0.28 * plates - 0.56, 0, 1)
    torn = np.clip(0.68 * strands + 0.38 * noise((22, 3.4)) - 0.60, 0, 1)
    tint = 0.87 + 0.20 * plates + 0.69 * torn - 0.52 * splits + 0.07 * grain
    roughness = 0.89 + 0.051 * splits - 0.036 * torn + 0.03 * plates
    height = 0.0058 * plates + 0.0056 * torn - 0.0103 * splits + 0.0008 * fine
    macro = 0.49 + 0.24 * patches
    return tint, roughness, height, macro


MATERIALS = {
    BARK: PlantMaterial(
        (0.204, 0.093, 0.046), 0.91,
        detail=BARK,
        detail_scale=(8.5, 37.0, 0.04),
        bake_detail=_bake_bark,
    ),
    FOLIAGE: PlantMaterial((0.061, 0.128, 0.045), 0.72, transmission=0.17),
}


def stem_centre(z, height):
    t = z / height
    return np.stack((0.052 * z * t, 0.031 * z * t * np.sin(4.6 * t), z), axis=-1)


def bark_relief(angle, z, radius, taper, detailed, seed):
    """Build split, overlapping bark ridges on the standing bole."""
    rng = np.random.default_rng(seed ^ 0xBA41)
    circumference = 2 * np.pi * radius
    count = max(8, round(circumference / 0.33))
    spacing = rng.uniform(0.62, 1.49, count)
    bearings = 2 * np.pi * np.r_[0, np.cumsum(spacing[:-1])] / spacing.sum()
    bearings += rng.uniform(-np.pi, np.pi)
    phase = rng.uniform(-np.pi, np.pi, (4, count))
    lift = np.minimum(rng.uniform(0.037, 0.105, count), 0.067 * radius)
    width = np.minimum(rng.uniform(0.057, 0.112, count), 0.22 * radius)
    wander = 0.065 * np.sin(1.15 * z + phase[0])
    wander += 0.13 * np.sin(0.34 * z + phase[1])
    delta = angle[None, :, None] - bearings - wander[:, None, :] / radius
    arc = ((delta + np.pi) % (2 * np.pi) - np.pi) * radius
    split = np.tanh(2.1 * np.sin(rng.uniform(2.7, 5.4, count) * z + phase[2]))
    raised = (0.58 + 0.42 * np.sin(0.83 * z + phase[3])) * (0.76 + 0.24 * split)

    # Filter the ridges at the coarse mesh spacing.
    sample = 0.42 * circumference / len(angle)
    filtered = np.hypot(width, sample)
    crest = np.exp(-0.5 * (arc / filtered) ** 2)
    furrow = np.exp(-0.5 * ((arc - 1.05 * width) / (0.68 * filtered)) ** 2)
    depth = 0.72 if detailed else 0.46
    profile = (crest - depth * furrow) * (lift * width / filtered)
    return taper[:, None] * np.sum(profile * raised[:, None, :], axis=-1)


def bole(height, dbh, radius_limit, grade, detailed, seed=0):
    """Keep the nominal DBH and meet the slope with a buried root collar."""
    radius = 0.5 * dbh
    angle = -np.linspace(0, 2 * np.pi, 224 if detailed else 64, endpoint=False)
    radial = np.column_stack((np.cos(angle), np.sin(angle), np.zeros(len(angle))))
    z = np.unique(
        np.r_[
            0,
            0.10,
            0.27,
            0.52,
            0.82,
            1.10,
            BREAST_HEIGHT_M,
            np.arange(1.45, min(height, 12), 0.16) if detailed else [],
            np.linspace(1.6, height, 79 if detailed else 26),
        ]
    )
    height_band = z[:, None]
    taper = np.interp(
        z / height,
        (0, 0.31, 0.56, 0.76, 0.91, 1),
        (1.025, 0.91, 0.75, 0.51, 0.24, 0.028),
    )
    wave = 0.34 * np.sin(0.48 * height_band) + 0.047 * height_band
    flutes = 0.125 * np.sin(5 * angle + wave) + 0.077 * np.sin(9 * angle - 1.6 * wave)
    flutes += 0.035 * np.cos(17 * angle + 0.7 * np.cos(1.22 * height_band))
    lobes = np.exp(18 * (np.cos(angle[:, None] - [-0.42, 0.87, 2.35, 3.68, 5.18]) - 1))
    roots = lobes @ [0.43, 0.33, 0.21, 0.46, 0.34]
    collar = np.exp(-((height_band / 0.78) ** 1.4)) * (0.24 + roots)
    sections = (1 + flutes) * taper[:, None] + collar
    sections += bark_relief(angle, height_band, radius, taper, detailed, seed) / radius
    ring = sections[np.searchsorted(z, BREAST_HEIGHT_M)]
    polygon_scale = np.sqrt(np.mean(ring * np.roll(ring, 1)) * np.sinc(2 / len(angle)))
    widths = radius * sections / polygon_scale
    widths = np.minimum(widths, radius_limit)
    centre = stem_centre(z, height)
    surface = centre[:, None, :] + widths[..., None] * radial
    bottom = grade(surface[0, :, :2])
    buried = np.where(np.isfinite(bottom), np.minimum(bottom - 0.09, 0.87), -0.09)
    collar_zone = np.clip(1 - height_band / BREAST_HEIGHT_M, 0, 1)
    surface[..., 2] += buried * collar_zone**2 * (3 - 2 * collar_zone)
    tangent = np.gradient(centre, z, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    return stem_shell(surface, z, centre, tangent)


def crown(meshes, height, dbh, width, detailed, seed):
    rng = np.random.default_rng(seed ^ 0xF176)
    stations = np.linspace(0.33, 0.91, 21)
    for index, station in enumerate(stations):
        azimuth = 2.39996 * index + rng.uniform(-0.30, 0.30)
        side = np.array([-np.sin(azimuth), np.cos(azimuth), 0])
        forward = np.array([np.cos(azimuth), np.sin(azimuth), rng.uniform(0.14, 0.47)])
        forward /= np.linalg.norm(forward)
        frame = np.column_stack((side, forward, np.cross(side, forward)))
        base = stem_centre(station * height, height)
        alive = (index % 5 not in (1, 3)) and station > 0.43
        length = 0.56 * width * (1.12 - station) * rng.uniform(0.79, 1.42)
        major = 0.115 * dbh * (1.15 - station)
        if not alive:
            length *= 0.41
        bend = rng.uniform(0.11, 0.47)
        arm = axis_mesh(length, bend, major, 0.12 * major, 7 if detailed else 4, 8)
        meshes.add(BARK, arm["vertices"] @ frame.T + base, arm["faces"])
        if not alive:
            continue
        t = np.linspace(0.35, 1, 10)
        shoots = arc_frame(length, bend, 0, t)[0] @ frame.T + base
        for i, (fraction, shoot) in enumerate(zip(t, shoots, strict=True)):
            hand = -1 if i % 2 else 1
            # Adult scale leaves project below a pixel from the path.
            # Model their branching, slightly drooping sprays.
            reach = (0.31 + 0.53 * (1 - fraction)) * rng.uniform(0.68, 1.25)
            if not detailed and i % 2:
                continue
            tip = 0.44 * forward + 0.69 * hand * side
            tip[2] -= 0.38
            tip /= np.linalg.norm(tip)
            cross = np.cross(tip, [0, 0, 1])
            for group in np.linspace(0.25, 1, 5 if detailed else 3):
                meshes.add(
                    FOLIAGE,
                    *foliage_spray(
                        shoot + reach * tip * group,
                        cross,
                        tip,
                        0.24 + 0.26 * (1 - group),
                        0.09 + 0.18 * (1 - group),
                        0.045,
                    ),
                )


def rooted_geometry(
    height, dbh, canopy_width, grade, clearance, distance, seed, *, epiphyte_grade=None
):
    radius_limit = min(0.84 * dbh, clearance - 0.09)
    if radius_limit <= 0.63 * dbh:
        return None
    detailed = distance < 48
    stem = bole(height, dbh, radius_limit, grade, detailed, seed)
    meshes = MeshBuffers()
    meshes.add(BARK, stem["vertices"], stem["faces"])
    crown(meshes, height, dbh, canopy_width or (0.29 * height), detailed, seed)
    if detailed:
        domain = shapely.Point(0, 0).buffer(radius_limit + 0.06)
        for colony in bole_moss(stem["rings"], domain, grade, distance, seed):
            meshes.add(BARK_MOSS, *colony)
        if epiphyte_grade is not None:
            shapes = tuple(
                umbratile.frond(index) for index in range(umbratile.VARIANTS)
            )
            for frond in hanging_colonies(
                stem["rings"],
                domain,
                grade,
                epiphyte_grade,
                dbh * 0.5,
                BREAST_HEIGHT_M,
                shapes,
                seed,
            ):
                meshes.add(umbratile.LAMINA, *frond)
    meshes.recorded_clearance_m = radius_limit + 0.30
    return meshes
