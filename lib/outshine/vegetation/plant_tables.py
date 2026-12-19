"""Complete immutable canonical rows for requested plant assets and cache replay."""

from types import MappingProxyType

import numpy as np

from .plan_arrays import detail_budget, immutable_array


def _write_leaves(plan, axes, leaves, owners):
    # The same slot on every parent has the same shoot dimensions. Keep
    # canonical row offsets even when individual shoots are already cached.
    pending = {}
    offset = 0
    for axis in axes:
        depth = len(axis.path)
        slot = axis.path[-1] if axis.path else 0
        size = plan.slot_leaf_counts[depth][slot]
        if not size:
            continue
        rows = slice(offset, offset + size)
        owners[rows] = axis.id
        if axis.path in plan._leaves:
            cached = plan._leaves[axis.path]
            for name, column in leaves.items():
                column[rows] = cached[name]
        else:
            pending.setdefault((depth, slot), []).append((axis, offset))
        offset += size

    for (depth, slot), group in pending.items():
        size = plan.slot_leaf_counts[depth][slot]
        shoot = plan.shoot(group[0][0])
        batch = max(1, 8192 // size)
        for start in range(0, len(group), batch):
            branches, offsets = zip(*group[start:start + batch], strict=True)
            frames = np.array([axis.frame for axis in branches])
            origins = np.array([axis.origin for axis in branches])
            bends = np.array([axis.bend for axis in branches])
            seeds = [plan.shoot_seed(axis) for axis in branches]
            # Local sky is the world Z component of each frame column.
            nodes, tips, local, t = shoot._place_batch(bends, seeds, frames[:, 2])
            rows = np.asarray(offsets)[:, None] + np.arange(size)
            ids = rows.astype(np.uint64)
            variants = len(plan.blades)
            leaves["ids"][rows] = ids
            leaves["variants"][rows] = (ids % variants + plan.seed % variants) % variants
            leaves["stem_parameter"][rows] = t
            leaves["nodes"][rows] = nodes @ frames.transpose(0, 2, 1) + origins[:, None, :]
            leaves["origins"][rows] = tips @ frames.transpose(0, 2, 1) + origins[:, None, :]
            leaves["frames"][rows] = np.einsum("bij,bnjk->bnik", frames, local)


def canonical_tables(plan):
    detail_budget(sum(plan.axis_counts))
    count = detail_budget(sum(plan.leaf_counts))
    axes = [axis for depth in range(len(plan.levels)) for axis in plan._order_axes(depth)]
    paths = np.full((len(axes), 7), -1, dtype=np.int16)
    parents = np.full(len(axes), -1, dtype=np.int64)
    leaves = {
        "ids": np.empty(count, dtype=np.uint64),
        "variants": np.empty(count, dtype=np.uint8),
        "origins": np.empty((count, 3)),
        "nodes": np.empty((count, 3)),
        "frames": np.empty((count, 3, 3)),
        "stem_parameter": np.empty(count),
    }
    owners = np.empty(count, dtype=np.uint64)
    for row, axis in enumerate(axes):
        paths[row, : len(axis.path)] = axis.path
        if axis.path:
            parents[row] = plan.axis(axis.path[:-1]).id
    if count:
        _write_leaves(plan, axes, leaves, owners)
    result = {
        "axis_ids": np.array([axis.id for axis in axes], dtype=np.uint64),
        "axis_parent_ids": parents,
        "axis_paths": paths,
        "axis_origins": np.stack([axis.origin for axis in axes]),
        "axis_frames": np.stack([axis.frame for axis in axes]),
        "axis_lengths": np.array([axis.length for axis in axes]),
        "axis_bends": np.array([axis.bend for axis in axes]),
        "axis_parent_parameters": np.array([axis.parent_parameter for axis in axes]),
        "axis_radii": np.array([plan.radii(axis.path) for axis in axes]),
        "leaf_axis_ids": owners,
    }
    if any(axis.tip_bend is not None for axis in axes):
        result["axis_tip_bends"] = np.array(
            [axis.bend if axis.tip_bend is None else axis.tip_bend for axis in axes]
        )
    result.update({"leaf_" + name: values for name, values in leaves.items()})
    return MappingProxyType(
        {key: immutable_array(value) for key, value in result.items()}
    )
