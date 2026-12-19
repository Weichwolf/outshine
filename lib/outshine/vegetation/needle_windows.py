"""Statistical physical windows with complete source ranges and deferred needles."""

from types import MappingProxyType

import numpy as np

from .plan_arrays import detail_budget, immutable_array
from .plant_levels import GOLDEN_ANGLE
from .plant_plan import sample_axes


def capacities(plant, nominal_span_m, max_groups):
    span = np.asarray(nominal_span_m)
    if (
        span.shape != ()
        or span.dtype.kind not in "fiu"
        or not np.isfinite(span)
        or not 0 < span <= 1000
    ):
        raise ValueError(
            "finite positive nominal window span up to 1000 metres required"
        )
    if type(max_groups) is not int or not 1 <= max_groups <= 4096:
        raise ValueError("one to 4096 needle groups per window required")
    return tuple(
        0 if p is None else max(1, min(max_groups, int(float(span) / p.spacing)))
        for p in plant.patterns
    )


def window_summary(plant, nominal_span_m=0.08, max_groups=64):
    groups = capacities(plant, nominal_span_m, max_groups)
    total = 0
    for axes, level, slots, pattern, capacity in zip(
        plant.wood.axis_counts,
        plant.wood.levels,
        plant.slot_counts,
        plant.patterns,
        groups,
    ):
        if pattern is not None:
            needles = capacity * pattern.group_size
            total += (
                axes
                // level.branches
                * sum((n + needles - 1) // needles for n in slots)
            )
    return {
        "identity": plant.identity,
        "axes": sum(plant.wood.axis_counts),
        "windows": total,
        "needles": sum(plant.needle_counts),
        "groups_per_window": groups,
    }


def _order_windows(plant, depth, capacity):
    """Sample each window once, in canonical axis and needle order."""
    pattern = plant.patterns[depth]
    slots = plant.slot_counts[depth]
    count = plant.wood.axis_counts[depth]
    sizes = np.tile(np.asarray(slots, dtype=np.int64), count // len(slots))
    widths = (sizes + capacity - 1) // capacity
    axes = plant.wood._order_axes(depth)
    offsets = sizes.cumsum() - sizes
    first = sum(plant.needle_counts[:depth])
    owner = np.repeat(np.arange(count), widths)
    groups = widths.cumsum() - widths
    starts = (np.arange(len(owner)) - groups[owner]) * capacity
    counts = np.minimum(capacity, sizes[owner] - starts)
    nodes, node_counts = starts / pattern.group_size, counts / pattern.group_size
    lengths = np.asarray([axis.length for axis in axes])
    t = pattern.first + (nodes + (node_counts - 1) / 2) * pattern.spacing / lengths[owner]
    origins = np.array([axis.origin for axis in axes])
    frames = np.array([axis.frame for axis in axes])
    positions = np.empty((len(owner), 3))
    directions = np.empty((len(owner), 3, 3))
    # Equal window counts share a rectangular transform, including the
    # original per-axis matrix multiplication and its rounding.
    for width in np.unique(widths):
        batch = np.flatnonzero(widths == width)
        indices = groups[batch, None] + np.arange(width)
        centre, tangent, lateral, normal = sample_axes([axes[i] for i in batch], t[indices])
        local = np.stack((lateral, tangent, normal), axis=-1)
        positions[indices] = centre @ frames[batch].transpose(0, 2, 1) + origins[batch, None]
        directions[indices] = np.einsum("bij,bnjk->bnik", frames[batch], local)
    # The axis phase is the first draw from the same per-axis seed.
    return {
        "origins": positions,
        "frames": directions,
        "phases": np.asarray([axis.phase for axis in axes])[owner] + nodes * GOLDEN_ANGLE,
        "axis_ids": np.asarray([axis.id for axis in axes], dtype=np.uint64)[owner],
        "orders": np.full(len(owner), depth, np.uint8),
        "parent_parameters": t,
        "first_needle_ids": (offsets[owner] + starts).astype(np.uint64) + np.uint64(first),
        "needle_counts": counts.astype(np.uint32),
        "capacities": np.full(len(owner), capacity, np.uint32),
    }


def window_tables(
    plant, max_axes, max_windows, nominal_span_m=0.08, max_groups=64, *, order=None
):
    detail_budget(max_axes)
    detail_budget(max_windows)
    summary = window_summary(plant, nominal_span_m, max_groups)
    if summary["axes"] > max_axes or summary["windows"] > max_windows:
        return None
    if order is not None and (
        type(order) is not int
        or not 0 <= order < len(plant.patterns)
        or not plant.needle_counts[order]
    ):
        raise ValueError("a needle-bearing branch order is required")
    columns = {}
    for depth, pattern in enumerate(plant.patterns):
        if pattern is None or (order is not None and depth != order):
            continue
        capacity = summary["groups_per_window"][depth] * pattern.group_size
        for key, value in _order_windows(plant, depth, capacity).items():
            columns.setdefault(key, []).append(value)
    return MappingProxyType({
        key: immutable_array(np.concatenate(parts)) for key, parts in columns.items()
    })
