"""Screen-scale conifer foliage on physical shoot windows and needle anchors."""

import numpy as np

from outshine.vegetation.plant_plan import sample_axes
from outshine.vegetation.woodland_stem import lean_tree


def twig_sprays(plant, span, planes, teeth, reach, *, end_span_m=0.070):
    budget = plant.window_summary(nominal_span_m=span)
    windows = plant.windows(budget["axes"], budget["windows"], nominal_span_m=span)
    frames = windows["frames"]
    rng = np.random.default_rng(plant.wood.seed ^ 0x7D3A)
    shape = (len(frames), planes, teeth)
    phase = windows["phases"][:, None, None] + np.arange(planes)[None, :, None] * (
        2 * np.pi / planes
    )
    phase = phase + rng.uniform(-0.42, 0.42, shape)
    radial = (
        np.cos(phase)[..., None] * frames[:, None, None, :, 0]
        + np.sin(phase)[..., None] * frames[:, None, None, :, 2]
    )
    orders = windows["orders"]
    spacing = np.array([p.spacing if p else 0 for p in plant.patterns])
    counts = np.array([p.group_size if p else 0 for p in plant.patterns])
    groups = windows["needle_counts"] / counts[orders]
    stem_span = (groups - 1) * spacing[orders] + end_span_m
    stations = np.linspace(-0.43, 0.43, teeth)
    stagger = 0.10 * np.cos(phase) + rng.uniform(-0.26, 0.26, shape) / teeth
    centres = (stations + stagger) * stem_span[:, None, None]
    width = 0.82 * stem_span / teeth
    along = centres[..., None] + width[:, None, None, None] * [-0.50, -0.34, 0.88, 0.44]
    sweep = 0.41 + 0.59 * np.cos(0.8 * stations)
    projection = reach * rng.uniform(0.61, 1.13, shape) * sweep
    out = projection[..., None] * [0.015, 0.46, 1.0, 0.29]
    points = (
        windows["origins"][:, None, None, None, :]
        + along[..., None] * frames[:, None, None, None, :, 1]
        + out[..., None] * radial[..., None, :]
    )
    offsets = np.arange(len(points) * planes * teeth, dtype=np.int32) * 4
    faces = np.array([[0, 1, 3], [1, 2, 3]], dtype=np.int32)
    return points.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)


def _sample_order(plant, depth, pattern, stride):
    """Keep the original per-axis random stream and global group numbering."""
    axes, groups, angles, scales = [], [], [], []
    first = sum(plant.group_counts[:depth])
    size = pattern.group_size
    for axis in plant.wood._order_axes(depth):
        slot = axis.path[-1] if depth else 0
        count = plant.slot_counts[depth][slot] // size
        start = (-(first + axis.id * 0x9E3779B1)) % stride
        first += count
        if start >= count:
            continue
        index = np.arange(start, count, stride)
        phi, pitch, scale = pattern.group_draws(plant.wood.seed, axis.id, count, index)
        axes.extend([axis] * len(index))
        groups.append(index)
        angles.append((phi, pitch))
        scales.append(scale)
    if not axes:
        return
    lengths = np.array([axis.length for axis in axes])
    t = pattern.first + np.concatenate(groups) * (pattern.spacing / lengths)
    t = np.minimum(t, pattern.last)
    radii = np.array([plant.wood.radii(axis.path) for axis in axes]).T
    frames = np.array([axis.frame for axis in axes])
    origins = np.array([axis.origin for axis in axes])

    def transform(nodes):
        # Match the matrix product used for complete twigs, including rounding.
        rows = np.broadcast_to(nodes[:, None], (len(nodes), 2, 3))
        world = (rows @ frames.swapaxes(1, 2))[:, 0]
        single = np.array([plant.slot_counts[depth][a.path[-1] if depth else 0] == size for a in axes])
        if single.any():
            world[single] = (frames[single] @ nodes[single, :, None])[:, :, 0]
        return world

    phi, pitch = np.concatenate(angles, axis=1)
    _, _, tips, local, _ = pattern.group_poses(
        t, sample_axes(axes, t), radii, phi, pitch, frames, origins, transform,
    )
    world = np.einsum("nij,njk->nik", np.repeat(frames, size, axis=0), local)
    return np.repeat(tips, size, axis=0), world, np.concatenate(scales).ravel()


def sample_needles(plant, stride, vertices, faces):
    """Place a shared mesh at deterministic, whole needle groups."""
    parts = []
    for depth, pattern in enumerate(plant.patterns):
        if pattern is None:
            continue
        sample = _sample_order(plant, depth, pattern, stride)
        if sample is None:
            continue
        origins, frames, scales = sample
        points = np.einsum("mj,nij->nmi", vertices, frames)
        parts.append(points * scales[:, None, None] + origins[:, None, :])
    panels = np.concatenate(parts) if parts else np.empty((0, len(vertices), 3))
    offsets = np.arange(len(panels), dtype=np.int32) * len(vertices)
    return panels.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)


def coastal_crown_sprays(sprays, fill, *, sectors=6, bands=10, closed=False):
    # Fit crossed planes to nearby sprays. Whole crown hulls fill the open
    # space between branch tiers, especially when seen from above.
    sprays = sprays.reshape(-1, 8, 3)
    centres = sprays.mean(axis=1)
    azimuth = np.arctan2(centres[:, 1], centres[:, 0])
    column = (sectors * (azimuth + np.pi) / (2 * np.pi)).astype(int) % sectors
    height = centres[:, 2]
    row = np.minimum(bands - 1, (bands * (height - height.min()) / np.ptp(height)).astype(int))
    labels = column + sectors * row
    directions = np.concatenate((np.eye(3), -np.eye(3)))
    triangles = np.array(
        [[2, 0, 1], [2, 1, 3], [2, 3, 4], [2, 4, 0],
         [5, 1, 0], [5, 3, 1], [5, 4, 3], [5, 0, 4]]
        if closed else [[2, 1, 5], [2, 5, 4], [2, 0, 5], [2, 5, 3]]
    )
    vertices, faces = [], []
    for label in np.unique(labels):
        points = sprays[labels == label].reshape(-1, 3)
        if len(points) < 16:
            continue
        origin = points.mean(axis=0)
        _, axes = np.linalg.eigh(np.cov(points.T))
        if closed and np.linalg.det(axes) < 0:
            axes[:, 0] *= -1
        lo, hi = np.quantile((points - origin) @ axes, [0.03, 0.97], axis=0)
        planes = ((lo + hi) / 2 + fill * directions * (hi - lo) / 2) @ axes.T
        faces.append(triangles + 6 * len(vertices))
        vertices.append(planes + origin)
    return np.concatenate(vertices), np.concatenate(faces)


def tiered_conifer_crown(recipe, plant, *, compact=False):
    sprays, _ = recipe.foliage_mesh(plant, 32)
    return coastal_crown_sprays(
        lean_tree(plant.wood, sprays, oak=False), recipe.CROWN_SPRAY_FILL,
        sectors=recipe.CROWN_SPRAY_SECTORS, bands=5 if compact else recipe.CROWN_SPRAY_BANDS,
        closed=True,
    )
