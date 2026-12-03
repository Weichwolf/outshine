"""Root small, creeping fern fronds in the moss carried by exposed rock faces."""

from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely

from outshine.geometry.triangle_contacts import TriangleContacts
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.frond_pattern import PinnatePattern
from outshine.vegetation.frond_surface import FrondGuide
from outshine.water.shore_grade import smoothstep

ROCK_FERN = "rock fern fronds"
ROCK_FERN_REACH_M = 22.0


@dataclass(frozen=True)
class AttachedFrond:
    identifier: tuple[int, int, int]
    anchor: np.ndarray
    normal: np.ndarray
    vertices: np.ndarray
    faces: np.ndarray


@cache
def rock_frond(variant, detailed):
    rng = np.random.default_rng(0xA613 + variant)
    length = rng.uniform(0.095, 0.205)
    bend = rng.uniform(0.46, 0.89)
    pattern = PinnatePattern(
        seed=variant, length=length, pairs=int(rng.integers(6, 11)),
        leaflet_length=length * rng.uniform(0.19, 0.30),
        aspect=rng.uniform(0.31, 0.48), first=0.24, variance=0.14,
    )
    lamina = FrondGuide(length=length, bend=bend, fold_per_m=0.74).deform(
        pattern.mesh(4 if detailed else 2, 1)
    )
    stalk = axis_mesh(length, bend, 0.0015, 0.0004, 6 if detailed else 3, 4)
    return (
        np.vstack((stalk["vertices"], lamina["vertices"])),
        np.vstack((stalk["faces"], lamina["faces"] + len(stalk["vertices"]))),
    )


def moss_at(moss, faces, barycentric):
    return np.einsum("ij,ij->i", moss[faces], barycentric)


def fern_contacts(field, stone_moss, ground_at, woodland, protected, eye, seed):
    """Yield fronds on the same rock IDs and triangles used for the stone draws."""
    vertices, faces = field.mesh
    for block, first, last in zip(
        field.blocks, field.face_offsets[:-1], field.face_offsets[1:], strict=True,
    ):
        centre = np.asarray(block.centre)
        radii = np.asarray(block.radii)
        distance = np.linalg.norm(centre[:2] - eye)
        if distance >= ROCK_FERN_REACH_M or radii[0] < 0.34:
            continue
        indices = faces[first:last]
        moss = stone_moss[indices]
        if moss.max() < 0.42:
            continue
        rng = np.random.default_rng(int(block.identifier) ^ seed ^ 0xC5BE)
        count = min(36, 5 + int(18 * np.prod(radii[:2])))
        azimuth = rng.uniform(0, 2 * np.pi, count)
        rise = rng.uniform(0.18, 0.97, count)
        horizontal = np.sqrt(1 - rise**2)
        rays = np.column_stack((horizontal * np.cos(azimuth), horizontal * np.sin(azimuth), rise))
        offsets = rng.uniform([-0.54, -0.54, -0.16], [0.54, 0.54, 0.67], (count, 3))
        span = 2.8 * np.linalg.norm(radii)
        support = TriangleContacts(vertices[indices])
        rows, face, anchors, weights = support.first_hits(
            centre + radii * offsets + span * rays, -rays, reach=span * 1.6,
        )
        if not len(face):
            continue
        cover = moss_at(stone_moss, indices[face], weights)
        damp = cover > rng.uniform(0.42, 0.76, count)[rows]
        open_air = anchors[:, 2] - ground_at(anchors[:, :2]) > 0.045
        shade = shapely.intersects_xy(woodland, *anchors[:, :2].T)
        eligible = damp & open_air & shade & (support.normals[face, 2] > -0.15)
        if not eligible.any():
            continue
        outline = shapely.MultiPoint(vertices[indices.ravel(), :2]).convex_hull
        neighbours = field.footprints.intersection(outline.buffer(0.28)).difference(outline)
        reserved = shapely.union(protected, neighbours)
        established = []
        fade = smoothstep(np.clip((ROCK_FERN_REACH_M - distance) / 5.0, 0, 1))
        for row, anchor, face_index in zip(rows[eligible], anchors[eligible], face[eligible], strict=True):
            if any(np.linalg.norm(anchor - other) < 0.19 for other in established):
                continue
            colony_rng = np.random.default_rng(
                np.random.SeedSequence((int(block.identifier), seed, int(row), 0xFC39))
            )
            fronds = tuple(fit_colony(
                (int(block.identifier), int(row)), anchor, support.normals[face_index],
                support, indices, stone_moss, ground_at, reserved, span, fade, colony_rng,
                detailed=distance < 12.0,
            ))
            if fronds:
                established.append(anchor)
                yield from fronds


def fit_colony(
    colony_id, anchor, normal, support, indices, moss, ground_at, protected,
    span, fade, rng, *, detailed,
):
    if normal[2] > 0.94:
        angle = rng.uniform(0, 2 * np.pi)
        downhill = np.array([np.cos(angle), np.sin(angle), 0.0])
        downhill -= normal * (downhill @ normal)
    else:
        downhill = normal * normal[2] - [0, 0, 1]
    downhill /= np.linalg.norm(downhill)
    lateral = np.cross(downhill, normal)
    count = int(rng.integers(3, 7))
    stations = np.linspace(-0.034, 0.034, count)
    starts = anchor + stations[:, None] * lateral + rng.uniform(-0.018, 0.018, (count, 1)) * downhill
    rows, face, roots, weights = support.first_hits(starts + normal * 0.071, -normal, reach=0.13)
    outward = support.normals[face]
    accepted = (outward @ normal >= 0.72) & (moss_at(moss, indices[face], weights) >= 0.37)
    bearings = np.linspace(-1.16, 1.16, count) + rng.uniform(-0.19, 0.19, count)
    size = rng.uniform(0.64, 1.18, count)
    variants = rng.integers(0, 8, count)
    for row, root, up in zip(rows[accepted], roots[accepted], outward[accepted], strict=True):
        facing = np.cos(bearings[row]) * downhill + np.sin(bearings[row]) * lateral
        facing -= up * (facing @ up)
        facing /= np.linalg.norm(facing)
        frame = np.stack((np.cross(facing, up), facing, up))
        variant = int(variants[row])
        shape, faces = rock_frond(variant, True)
        base = root - up * 0.0018
        points = base + (shape @ frame) * size[row]
        # Reserve the grown frond before choosing its camera-dependent representation.
        ray_rows, _, rock, _ = support.first_hits(points + span * up, -up, reach=span + 0.21)
        if np.any((rock - points[ray_rows]) @ up > 0.004):
            continue
        if np.any(points[:, 2] < ground_at(points[:, :2]) - 0.004):
            continue
        if not protected.is_empty and protected.intersects(
            shapely.MultiPoint(points[:, :2]).convex_hull
        ):
            continue
        if not detailed:
            shape, faces = rock_frond(variant, False)
            points = base + (shape @ frame) * size[row]
        points = base + (points - base) * fade
        yield AttachedFrond((*colony_id, int(row)), root, up, points, faces)
