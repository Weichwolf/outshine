"""Short filament bundles rooted on the triangles that carry the algal film."""

from functools import cache

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.axis_surface import axis_mesh
from outshine.water.shore_grade import smoothstep

ALGAL_FILAMENTS = "freshwater algal filaments"
FILAMENT_REACH_M = 8.0
FILAMENTS_PER_M2 = 1250
BENDS = (0.42, 0.89, 1.38)


@cache
def filament_shape(variant):
    # Each visible tube represents several closely associated fine filaments.
    mesh = axis_mesh(1.0, BENDS[variant], 0.054, 0.017, segments=3, sides=3)
    return mesh["vertices"], mesh["faces"]


def filament_contacts(triangles, cover, rng):
    a, b, c = triangles.transpose(1, 0, 2)
    area = np.cross(b - a, c - a)
    magnitude = np.linalg.norm(area, axis=1)
    normals = area / np.maximum(magnitude[:, None], 1e-12)
    density = 0.5 * FILAMENTS_PER_M2 * magnitude
    counts = np.floor(density + rng.random(len(area))).astype(int)
    counts[(normals[:, 2] < -0.28) | (cover.max(axis=1) < 0.48)] = 0
    panels = np.repeat(np.arange(len(counts)), counts)
    marks = rng.random((len(panels), 6))
    radius = np.sqrt(marks[:, 0])
    barycentric = np.column_stack((1 - radius, radius * (1 - marks[:, 1]), radius * marks[:, 1]))
    weight = np.einsum("ij,ij->i", cover[panels], barycentric)
    growth = smoothstep(np.clip((weight - 0.48) / 0.40, 0, 1))
    keep = marks[:, 2] < growth
    roots = np.einsum("ijk,ij->ik", triangles[panels[keep]], barycentric[keep])
    return roots, normals[panels[keep]], marks[keep]


def append_filaments(meshes, roots, normals, marks, length):
    guide = np.eye(3)[np.abs(normals).argmin(axis=1)]
    first = np.cross(normals, guide)
    first /= np.linalg.norm(first, axis=1, keepdims=True)
    second = np.cross(normals, first)
    azimuth = (2 * np.pi * marks[:, 3])[:, None]
    lean = np.cos(azimuth) * first + np.sin(azimuth) * second
    frame = np.stack((np.cross(normals, lean), normals, lean), axis=1)
    base = roots - normals * (0.05 * length[:, None])
    variants = (len(BENDS) * marks[:, 5]).astype(int)
    for variant in np.unique(variants):
        use = variants == variant
        shape, faces = filament_shape(int(variant))
        points = base[use, None, :] + length[use, None, None] * (shape @ frame[use])
        indices = faces + (len(shape) * np.arange(use.sum()))[:, None, None]
        meshes.add(ALGAL_FILAMENTS, points.reshape(-1, 3), indices.reshape(-1, 3))


def lake_rock_filaments(source, body, field, beds, eye_xy, maximum_length, seed):
    """Keep the represented growth on exposed, submerged parts of each block."""
    if field.blend is None or not beds:
        return None
    vertices, faces = field.mesh
    bed_surfaces = tuple(map(indexed_surface_elevations, beds))
    water = body.footprint.buffer(-maximum_length)
    meshes = MeshBuffers()
    for block, first, last in zip(
        field.blocks, field.face_offsets[:-1], field.face_offsets[1:], strict=True,
    ):
        panels = faces[first:last]
        corners = vertices[panels]
        lower, upper = corners[..., :2].min(axis=(0, 1)), corners[..., :2].max(axis=(0, 1))
        if np.linalg.norm(eye_xy - eye_xy.clip(lower, upper)) >= FILAMENT_REACH_M:
            continue
        rng = np.random.default_rng(np.random.SeedSequence((int(block.identifier), seed, 0xDC7E)))
        roots, normals, marks = filament_contacts(corners, field.blend[panels], rng)
        if not len(roots):
            continue
        xy = roots[:, :2]
        depth = body.heights(source, xy) - roots[:, 2]
        fade = smoothstep(np.clip((FILAMENT_REACH_M - np.linalg.norm(xy - eye_xy, axis=1)) / 3, 0, 1))
        length = maximum_length * (0.38 + 0.62 * marks[:, 4]) * fade
        bed_clearance = roots[:, 2] - np.maximum.reduce([sample(xy) for sample in bed_surfaces])
        keep = shapely.intersects_xy(water, *xy.T) & (length >= 0.001)
        keep &= np.isfinite(bed_clearance) & (bed_clearance > 1.1 * length + 0.003)
        keep &= depth > 1.1 * length + 0.003
        if keep.any():
            append_filaments(meshes, roots[keep], normals[keep], marks[keep], length[keep])
    if ALGAL_FILAMENTS in meshes:
        points, panels = meshes[ALGAL_FILAMENTS]
        return np.asarray(points), np.asarray(panels, dtype="i4")
    return None
