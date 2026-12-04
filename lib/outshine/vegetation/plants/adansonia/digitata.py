"""Swollen boles and open, seasonally deciduous crowns of African baobabs."""

from functools import cache

import numpy as np
from scipy.interpolate import PchipInterpolator

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.blade_surface import Blade
from outshine.vegetation.woodland_stem import stem_shell
from outshine.vegetation.woody_axis import woody_axis

TAXON_ID = "outshine:taxon:wcvp:2621135"
PROFILE = "Adansonia digitata"
BARK = "African baobab bark"
LEAFLETS = "African baobab leaflets"


def _bake_bark(noise, fine, grain, patches):
    seams = noise((25, 2.4))
    folds = noise((30, 8))
    fissures = np.maximum(-0.76 * seams - 0.31 * folds - 0.40, 0)
    warmth = 0.92 + 0.19 * patches + 0.15 * folds - 0.44 * fissures
    return (
        warmth + 0.04 * grain,
        0.87 + 0.07 * fissures + 0.038 * patches,
        0.005 * seams - 0.008 * fissures + 0.0013 * fine,
        0.54 + 0.19 * patches,
    )


MATERIALS = {
    BARK: PlantMaterial(
        (0.216, 0.166, 0.128), 0.86,
        detail=BARK, detail_scale=(5.5, 9.0, 0.022), bake_detail=_bake_bark, detail_seed=0xBA084B,
    ),
    LEAFLETS: PlantMaterial(
        (0.066, 0.153, 0.039), 0.62, transmission=0.24, detail="leaf",
    ),
}


def leaf_fraction(month, latitude):
    """Broad austral dry-season prior for inventoried trees in southern Africa."""
    phase = (month - 1 + (6 if latitude > 0 else 0)) % 12
    return (1.0, 1.0, 0.92, 0.45, 0.0, 0.0, 0.0, 0.0, 0.0, 0.09, 0.54, 0.89)[phase]


def bole(girth, fork_height, grade, rng, detailed):
    # A closed, swollen profile rises into an asymmetric shoulder at the fork.
    reference_z = min(1.3, 0.55 * fork_height)
    z = np.unique(np.r_[np.linspace(0, fork_height, 36 if detailed else 19), reference_z])
    t = z / fork_height
    centre = np.column_stack((
        np.sin(t * 2.6) * t * rng.uniform(-0.12, 0.12) * fork_height,
        t**1.45 * rng.uniform(-0.09, 0.09) * fork_height,
        z,
    ))
    taper = PchipInterpolator(
        [0, 0.14, 0.34, 0.53, 0.73, 0.89, 1],
        [1.14, 1.02, 0.97, rng.uniform(0.90, 1.06), 0.76, 0.47, 0.18],
    )(t)
    azimuth = -np.linspace(0, 2 * np.pi, 72 if detailed else 32, endpoint=False)
    radial = np.column_stack((np.cos(azimuth), np.sin(azimuth), np.zeros(len(azimuth))))
    a = azimuth[None, :]
    lean = 1.8 * t[:, None]
    phases = rng.uniform(0, 2 * np.pi, 5)
    lobes = (
        0.12 * np.cos(3 * a + phases[0] + 0.45 * lean)
        + 0.081 * np.cos(5 * a + phases[1] - 0.37 * lean)
        + 0.023 * np.sin(7 * a + phases[2] + lean)
    )
    root = np.exp(5 * (np.cos(azimuth[:, None] - phases[None, :]) - 1))
    flare = np.exp(-z[:, None] / (0.17 * fork_height)) * (root @ rng.uniform(0.12, 0.30, len(phases)))
    outline = (1 + lobes) * taper[:, None] + flare
    reference = outline[np.searchsorted(z, reference_z), :, None] * radial
    perimeter = np.linalg.norm(np.roll(reference, 1, axis=0) - reference, axis=1).sum()
    widths = outline * (girth / perimeter)
    surface = centre[:, None, :] + widths[..., None] * radial
    contact = grade(surface[0, :, :2])
    foot = np.where(np.isfinite(contact), contact - 0.06, -0.09)
    raised = np.clip(1 - z / max(0.46, 2.5 * np.abs(foot).max()), 0, 1)
    surface[:, :, 2] += (raised**2 * (3 - 2 * raised))[:, None] * foot
    tangent = np.gradient(centre, z, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    return stem_shell(surface, z, centre, tangent), z, centre


def branch(meshes, origin, bearing, reach, rise, radius, rng, detailed):
    outward = np.array([np.cos(bearing), np.sin(bearing), 0.0]) * reach
    side = np.array([-outward[1], outward[0], 0.0]) * rng.uniform(-0.16, 0.16)
    up = np.array([0.0, 0.0, 1.0])
    shoulder = 0.086 * reach + 0.29 * rise
    controls = (
        origin,
        origin + 0.27 * outward + shoulder * up,
        origin + 0.70 * outward + side + (0.77 * rise + 0.29 * reach) * up,
        origin + outward + rise * up,
    )
    radius = min(radius, 0.16 * np.hypot(reach, rise))
    return woody_axis(
        meshes, controls, radius, min(0.033, 0.18 * radius), rng,
        stations=13 if detailed else 7,
        sides=14 if detailed and radius >= 0.08 else 8,
        wander=0.019 * reach, material=BARK,
    )


@cache
def leaflet(length):
    return Blade(
        length=length, width=0.39 * length, widest=0.48, lobes=0, base_fill=0.1,
        bend=0.26, fold=0.18, twist=0.27, petiole=0,
    ).mesh(4)


def palmate_leaf(meshes, tip, bearing, scale, rng):
    # A single leaf has five to seven individual blades from one petiole.
    forward = np.array([np.cos(bearing), np.sin(bearing), 0.0])
    sideways = np.array([-forward[1], forward[0], 0.0])
    up = np.array((0.0, 0.0, 1.0))
    centre = tip + (0.105 * forward - 0.05 * up) * scale
    woody_axis(
        meshes, (tip, 0.5 * (tip + centre) - 0.014 * scale * up, centre),
        0.0018 * scale, 0.0007 * scale, rng,
        stations=4, sides=4, wander=0.003 * scale, material=LEAFLETS,
    )
    count = 5 if rng.random() < 0.65 else 7
    mesh = leaflet(0.108)
    for opening in np.linspace(-1.23, 1.23, count):
        longitudinal = np.cos(opening) * forward + np.sin(opening) * sideways - 0.37 * up
        longitudinal /= np.linalg.norm(longitudinal)
        lateral = np.cross(longitudinal, up)
        lateral /= np.linalg.norm(lateral)
        frame = np.column_stack((lateral, longitudinal, np.cross(lateral, longitudinal)))
        length = scale * (1 - 0.38 * abs(opening))
        meshes.add(LEAFLETS, centre + length * mesh["vertices"] @ frame.T, mesh["faces"])


def crown(meshes, height, fork_height, z, centre, radius, rng, detailed, foliage):
    phase = rng.uniform(0, 2 * np.pi)
    tips = []
    for i in range(int(rng.integers(5, 8))):
        level = fork_height * rng.uniform(0.72, 0.98)
        origin = np.array([np.interp(level, z, coord) for coord in centre.T])
        bearing = phase + 2.39996 * i + rng.uniform(-0.52, 0.52)
        reach = height * (rng.uniform(0.23, 0.34) if i == 0 else rng.uniform(0.33, 0.52))
        terminal = height * (0.96 if i == 0 else rng.uniform(0.57, 0.80))
        stem = radius * rng.uniform(0.33, 0.53) * (1.08 if i == 0 else 1.0)
        limb = branch(meshes, origin, bearing, reach, terminal - level, stem, rng, detailed)
        for j, station in enumerate(np.linspace(0.33, 0.99, int(rng.integers(4, 6)))):
            base = limb(station)
            heading = bearing + (-1)**j * rng.uniform(0.31, 1.29)
            extent = reach * rng.uniform(0.34, 0.53) * (1.15 - 0.38 * station)
            lift = extent * rng.uniform(-0.62, 0.56)
            lift = min(lift, height - 0.10 * extent - base[2])
            fork = branch(
                meshes, base, heading, extent, lift,
                stem * (0.08 + (1 - station) ** 0.9) * rng.uniform(0.30, 0.52), rng, detailed,
            )
            for k, step in enumerate(np.linspace(0.36, 1.0, int(rng.integers(4, 6)))):
                root = fork(step)
                yaw = heading + (-1)**k * rng.uniform(0.35, 1.41)
                length = min(1.0, extent * rng.uniform(0.28, 0.55)) * (1.2 - 0.31 * step)
                height_gain = min(length * rng.uniform(-0.75, 0.62), height - 0.12 - root[2])
                twig = branch(
                    meshes, root, yaw, length, height_gain,
                    max(0.005, 0.017 * np.sqrt(extent) * (1 - 0.52 * step)), rng, detailed,
                )
                tips.append((twig(1), yaw))
                for v in (0.59, 0.86):
                    fine_base = twig(v)
                    fine_yaw = yaw + rng.uniform(-1.8, 1.8)
                    span = length * rng.uniform(0.21, 0.50)
                    fine_lift = min(span * rng.uniform(-0.65, 0.35), height - 0.08 - fine_base[2])
                    fine = branch(
                        meshes, fine_base, fine_yaw, span, fine_lift,
                        0.0045, rng, detailed,
                    )
                    tips.append((fine(1), fine_yaw))
    if foliage == 0:
        return
    for tip, heading in tips:
        for _ in range(2):
            if rng.random() < foliage:
                palmate_leaf(
                    meshes, tip + rng.uniform(-0.11, 0.11, 3), heading + rng.uniform(-1.4, 1.4),
                    rng.uniform(0.76, 1.28), rng,
                )


def rooted_geometry(height, girth, grade, clearance, distance, seed, *, foliage=0.0):
    """Fit the recorded scale and the planted collar to the solved terrain."""
    radius = girth / (2 * np.pi)
    if clearance < 1.20 * radius:
        return None
    detailed = distance < 55
    rng = np.random.default_rng(seed)
    # Taller narrow individuals branch higher than the stockiest mature trees.
    shoulder = np.clip(0.70 - 0.44 * girth / height + rng.uniform(-0.055, 0.055), 0.43, 0.70)
    stem, heights, centre = bole(girth, height * shoulder, grade, rng, detailed)
    footprint = float(np.linalg.norm(stem["vertices"][:, :2], axis=1).max())
    if footprint + 0.08 >= clearance:
        return None
    meshes = MeshBuffers()
    meshes.add(BARK, stem["vertices"], stem["faces"])
    crown(meshes, height, height * shoulder, heights, centre, radius, rng, detailed, foliage)
    meshes.recorded_clearance_m = footprint + 0.12
    return meshes
