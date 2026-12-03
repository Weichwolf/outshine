"""Prostrate, sand-rooting shoots with retuse blades and axillary flowers."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.plant import PlantMaterial
from outshine.vegetation.waterline_plants import tube, tube_indices

TAXON_ID = "outshine:taxon:wcvp:481903"
PROFILE = "ipomoea-pes-caprae-1"
RUNNER = "ipomoea pes-caprae stem"
LEAF = "ipomoea pes-caprae leaf"
YOUNG = "ipomoea pes-caprae young leaf"
VEIN = "ipomoea pes-caprae leaf veins"
PETAL = "ipomoea pes-caprae corolla"
THROAT = "ipomoea pes-caprae throat"
MATERIALS = {
    RUNNER: PlantMaterial((0.125, 0.103, 0.038), 0.73),
    LEAF: PlantMaterial((0.074, 0.143, 0.023), 0.49, transmission=0.24, smooth=True),
    YOUNG: PlantMaterial((0.116, 0.180, 0.032), 0.47, transmission=0.25, smooth=True),
    VEIN: PlantMaterial((0.163, 0.219, 0.054), 0.59),
    PETAL: PlantMaterial((0.57, 0.138, 0.303), 0.67, transmission=0.18, smooth=True),
    THROAT: PlantMaterial((0.263, 0.026, 0.112), 0.69, transmission=0.12, smooth=True),
}


def blade(meshes, tip, angle, length, width, tilt, twist, detailed, material):
    # The distal notch interrupts the whole outline, including the lower LOD.
    a = np.linspace(0, 2 * np.pi, 18 if detailed else 10, endpoint=False)
    lengthwise = 0.51 * (1 + np.cos(a)) - 0.19 * np.clip(np.cos(a), 0, 1) ** 16
    across = 0.5 * np.sin(a) * (1 + 0.21 * np.cos(a))

    def profile(station, cross):
        return tilt * station + twist * cross + 0.26 * np.abs(cross) - 0.33 * station**3

    edge = np.column_stack(
        (
            length * lengthwise,
            width * across,
            length * profile(lengthwise, across),
        )
    )
    vertices = np.vstack(((0.44 * length, 0, length * profile(0.44, 0)), edge))
    rows = np.arange(len(edge), dtype=np.int32)
    faces = np.column_stack(
        (np.zeros(len(edge), dtype=np.int32), rows + 1, 1 + (rows + 1) % len(edge))
    )
    s, c = np.sin(angle), np.cos(angle)
    rotation = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
    meshes.add(material, vertices @ rotation + tip, faces)
    if detailed:
        centre, apex, base = vertices[0], vertices[1], vertices[1 + len(edge) // 2]
        for left, right in ((base, centre), (centre, apex)):
            strip = np.array([left, right, right, left])
            strip += [
                [0, -0.00040, 0.00022],
                [0, -0.00028, 0.00022],
                [0, 0.00028, 0.00022],
                [0, 0.00040, 0.00022],
            ]
            meshes.add(VEIN, strip @ rotation + tip, [[0, 1, 2], [0, 2, 3]])


def flower(meshes, node, angle, diameter, stem_height, detailed):
    lean = np.array((np.cos(angle), np.sin(angle), 0))
    up = np.array((0, 0, 1)) + 0.43 * lean
    up /= np.linalg.norm(up)
    lateral = np.array((-lean[1], lean[0], 0))
    start = node + stem_height * up
    tube(
        meshes,
        RUNNER,
        np.vstack((node, start)),
        np.array((0.0015, 0.001)),
        sides=4,
        lateral=np.tile(lateral, (2, 1)),
    )
    sides = 20 if detailed else 10
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    radial = np.cos(a)[:, None] * lateral + np.sin(a)[:, None] * np.cross(up, lateral)
    rim = 1 + 0.072 * np.cos(5 * a) + 0.024 * np.sin(10 * a)
    height = np.array([0, 0.25, 0.58, 0.83, 1.0]) * diameter * 0.71
    radius = diameter * np.array([0.048, 0.082, 0.19, 0.43, 0.50])
    points = start + height[:, None, None] * up + radius[:, None, None] * radial
    lip = height[-1] + diameter * (0.035 * np.cos(5 * a) + 0.027 * np.cos(2 * a))
    points[-1] = start + lip[:, None] * up + (radius[-1] * rim)[:, None] * radial
    vertices = points.reshape(-1, 3)
    faces = tube_indices(len(height), sides)
    split = 4 * sides
    meshes.add(THROAT, vertices[: 3 * sides], faces[:split, ::-1])
    meshes.add(PETAL, vertices[2 * sides :], faces[split:, ::-1] - 2 * sides)


@cache
def creeper(variant, detailed):
    rng = np.random.default_rng(481903 + variant)
    meshes = MeshBuffers()
    bearing = rng.uniform(0, 2 * np.pi)
    blossoms = 0
    for arm in range(2 + variant % 2):
        bearing += rng.uniform(1.6, 2.8)
        along = np.array((np.cos(bearing), np.sin(bearing), 0))
        across = np.array((-along[1], along[0], 0))
        t = np.linspace(0, 1, int(rng.integers(6, 10)))
        bend = rng.uniform(-0.11, 0.11) * np.sin(4 * t) * t
        nodes = t[:, None] * along * rng.uniform(0.22, 0.53) + bend[:, None] * across
        nodes[:, 2] = 0.004 + 0.021 * np.sin(7.8 * t) ** 2
        nodes[0, 2] = 0
        laterals = np.cross((0, 0, 1), np.gradient(nodes, axis=0))
        laterals /= np.linalg.norm(laterals, axis=1, keepdims=True)
        tube(
            meshes,
            RUNNER,
            nodes,
            np.linspace(0.0028, 0.0011, len(nodes)),
            sides=5 if detailed else 3,
            lateral=laterals,
        )
        for index, node in enumerate(nodes[1:]):
            angle = bearing + (-1) ** (index + arm) * rng.uniform(0.80, 2.2)
            side = np.array((np.cos(angle), np.sin(angle), 0))
            size = rng.uniform(0.048, 0.108)
            width = size * rng.uniform(0.88, 1.37)
            lift = rng.uniform(0.022, 0.065)
            tip = node + side * rng.uniform(0.017, 0.049) + (0, 0, lift)
            tilt = rng.uniform(0.08, 0.90)
            twist = rng.uniform(-0.35, 0.35)
            flowering = rng.random() < 0.10 and variant % 4 != 0 and blossoms < 2
            diameter = rng.uniform(0.048, 0.068)
            stem_height = rng.uniform(0.058, 0.115)
            if detailed or index % 2 or index == len(nodes) - 2:
                tube(
                    meshes,
                    RUNNER,
                    np.vstack((node, tip)),
                    np.array((0.0016, 0.0010)),
                    sides=4,
                    lateral=np.tile(np.cross((0, 0, 1), side), (2, 1)),
                )
                blade(
                    meshes,
                    tip,
                    angle,
                    size,
                    width,
                    tilt,
                    twist,
                    detailed,
                    YOUNG if index == len(nodes) - 2 else LEAF,
                )
            if flowering:
                flower(meshes, node, angle, diameter, stem_height, detailed)
                blossoms += 1
    return meshes
