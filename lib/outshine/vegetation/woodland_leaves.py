"""Representative leaf sheets fitted to the geometry of each shoot group."""

from dataclasses import replace
from functools import cache, lru_cache

import numpy as np
from scipy.spatial import ConvexHull

from outshine.vegetation.blade_surface import Blade

KITE_FACES = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)


def crown_sector_hulls(leaves, sectors, directions):
    """Keep coarse crown lobes inside the detailed foliage's directional envelope."""
    for sector in np.unique(sectors):
        patch = leaves[sectors == sector]
        if len(patch) < 12:
            continue
        tips = np.unique(patch[np.argmax(patch @ directions.T, axis=0)], axis=0)
        hull = ConvexHull(tips)
        faces = hull.simplices.copy()
        a, b, c = tips[faces].transpose(1, 0, 2)
        reverse = np.sum(np.cross(b - a, c - a) * hull.equations[:, :3], axis=1) < 0
        faces[reverse] = faces[reverse, ::-1]
        yield tips, faces


def chestnut_blades():
    return tuple(
        Blade(
            length=0.145 + 0.005 * variant,
            width=0.060 + 0.003 * (variant % 4),
            widest=0.64,
            lobes=10,
            lobe_depth=0.08,
            base_fill=0,
            bend=0.16 + 0.035 * variant,
            fold=0.08 + 0.015 * (variant % 4),
            twist=0.025 * (variant - 3.5),
            petiole=0.11,
        )
        for variant in range(8)
    )


@cache
def chestnut_leaf(blade, variant, segments):
    vertices, faces = [], []
    offset = 0
    if petiole := blade.petiole:
        vertices.append(
            np.array(
                [
                    [-0.002, -petiole, 0],
                    [0.002, -petiole, 0],
                    [0.001, 0, 0],
                    [-0.001, 0, 0],
                ]
            )
        )
        faces.append(KITE_FACES)
        offset = 4
    spread = 0.94 + 0.045 * (variant % 4)
    leaflets = ((0, 1.0), (35, 0.91), (-35, 0.91), (71, 0.72), (-71, 0.72))
    if variant % 3 != 0:
        leaflets += ((109, 0.49), (-109, 0.49))
    for direction, size in leaflets:
        leaflet = replace(
            blade, length=blade.length * size, width=blade.width * size, petiole=0
        )
        part = leaflet.mesh(segments)
        sine = np.sin(np.deg2rad(spread * direction))
        cosine = np.cos(np.deg2rad(spread * direction))
        rotation = np.array([[cosine, sine, 0], [-sine, cosine, 0], [0, 0, 1]])
        vertices.append(part["vertices"] @ rotation.T)
        faces.append(part["faces"] + offset)
        offset += len(vertices[-1])
    return {"vertices": np.concatenate(vertices), "faces": np.concatenate(faces)}


def leaf_area_centre(vertices, faces):
    corners = vertices[faces]
    area = 0.5 * np.linalg.norm(
        np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]), axis=1
    )
    return area.sum(), area @ corners.mean(axis=1) / area.sum()


def leaf_group_ranges(rows, step, *, parent_levels=0):
    axes = rows["leaf_axis_ids"].astype(np.intp, copy=False)
    order = np.arange(len(axes))
    for _ in range(parent_levels):
        parents = rows["axis_parent_ids"][axes]
        axes = np.where(parents >= 0, parents, axes)
    if parent_levels:
        order = np.argsort(axes, kind="stable")
    # Canonical leaves are already contiguous by axis. After climbing
    # parents the stable sort above restores that same run structure.
    grouped = axes[order]
    starts = np.r_[0, np.flatnonzero(grouped[1:] != grouped[:-1]) + 1]
    ends = np.r_[starts[1:], len(axes)]
    counts = (ends - starts + step - 1) // step
    offsets = np.cumsum(counts) - counts
    first = np.repeat(starts - step * offsets, counts) + step * np.arange(counts.sum())
    stop = np.minimum(first + step, np.repeat(ends, counts))
    return order, first, stop


def blade_kite(blade):
    blade = replace(blade, petiole=0, base_fill=0)
    length = np.array([0.0, 0.5, 1.0, 0.5])
    width = np.array([0.0, 1.0, 0.0, -1.0])
    vertices = blade.evaluate(length, width, np.where(width < 0, -1, 1))[0]
    area, centre = leaf_area_centre(vertices, KITE_FACES)
    return vertices - centre, area, centre


@lru_cache(maxsize=16)
def _kite_shapes(blades):
    return tuple(map(np.asarray, zip(*(blade_kite(b) for b in blades))))


def _orientation_scores(directions, group, mass, total):
    """Accumulate six independent tensor entries in original leaf order."""
    fraction = mass / total[group]
    tensor = np.empty((len(total), 3, 3))
    for i in range(3):
        for j in range(i, 3):
            product = directions[:, i] * directions[:, j] * fraction
            tensor[:, i, j] = tensor[:, j, i] = np.bincount(group, product)
    return np.einsum("ki,kij,kj->k", directions, tensor[group], directions)


def cluster_leaves(points, areas, normals, indices, valid, *, split_normals=False):
    indexed = points[indices]
    weights = areas[indices] * valid
    mean = np.einsum("gki,gk->gi", indexed, weights) / weights.sum(axis=1)[:, None]
    centred = indexed - mean[:, None, :]
    # Split where the leaf centres spread most, even when a group spans several shoots.
    covariance = np.einsum("gki,gkj,gk->gij", centred, centred, weights)
    major = np.linalg.eigh(covariance)[1][:, :, -1]
    positive = np.einsum("gki,gi->gk", centred, major) > 0
    partitions = (positive, ~positive)
    if split_normals:
        dominant_axis = np.argmax(np.abs(normals[indices]), axis=2)
        partitions = tuple(
            half & (dominant_axis == axis) for half in partitions for axis in range(3)
        )
    for partition in partitions:
        side = valid & partition
        present = side.any(axis=1)
        if present.all():
            present = slice(None)
        positions = indexed[present]
        members = indices[present]
        side = side[present]
        mass = weights[present] * side
        total = mass.sum(axis=1)
        centre = np.einsum("gki,gk->gi", positions, mass) / total[:, None]
        # The distance scale spans the entire shoot, including the opposite half.
        x, y, z = (positions - centre[:, None, :]).transpose(2, 0, 1)
        distance = np.sqrt(x * x + y * y + z * z)
        distance /= np.maximum(distance.max(axis=1, keepdims=True), 1e-8)
        # Each leaf competes in just one partition. Keep its original slot for ties.
        group, slot = np.nonzero(side)
        directions = normals[members[group, slot]]
        coherence = _orientation_scores(directions, group, mass[group, slot], total)
        score = np.full(mass.shape, -np.inf)
        score[group, slot] = coherence - 0.65 * distance[group, slot]
        choice = np.argmax(score, axis=1)
        yield members[np.arange(len(choice)), choice], total, centre


def grouped_blades(
    rows,
    blades,
    frames,
    areas,
    step,
    *,
    parent_levels,
    centres=None,
    split_normals=False,
):
    if not len(frames):
        return np.empty((0, 3)), np.empty((0, 3), dtype=np.int32)
    kites, kite_areas, kite_centres = _kite_shapes(tuple(blades))
    variants = rows["leaf_variants"]
    base_offsets = kite_centres if centres is None else centres
    leaf_centres = rows["leaf_origins"] + np.einsum(
        "nij,nj->ni", frames, base_offsets[variants]
    )
    order, first, stop = leaf_group_ranges(rows, step, parent_levels=parent_levels)
    offsets = first[:, None] + np.arange(step)
    valid = offsets < stop[:, None]
    indices = order[np.where(valid, offsets, first[:, None])]
    groups = cluster_leaves(
        leaf_centres,
        areas[variants],
        frames[:, :, 2],
        indices,
        valid,
        split_normals=split_normals,
    )
    selected, total, centres = map(np.concatenate, zip(*groups))
    variant = variants[selected]
    scale = np.sqrt(total / kite_areas[variant])
    vertices = (
        np.einsum("nkj,nij->nki", kites[variant], frames[selected])
        * scale[:, None, None]
    )
    vertices += centres[:, None, :]
    faces = KITE_FACES + (4 * np.arange(len(vertices), dtype=np.int32))[:, None, None]
    return vertices.reshape(-1, 3), faces.reshape(-1, 3)
