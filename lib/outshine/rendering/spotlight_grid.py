"""Camera-independent light lists for the shared surface and probe shader."""

from math import floor, log2, prod

import numpy as np


def spotlight_grid(table, max_rows):
    """Append cell ranges and light IDs to the existing RGBA32F light texture."""
    count = len(table)
    direct = table, (0, 0, 0, 0), (0, 0, 0)
    if count < 2 or max_rows <= count:
        return direct

    # The shader bins the same float32 positions by a power of two. Enclose
    # roundoff from its subtraction and squared distance test at the boundary.
    centres = table[:, 0, :3].astype(float)
    radii = table[:, 3, :1].astype(float)
    if not (
        np.isfinite(centres).all() and np.isfinite(radii).all() and radii.min() > 0
    ):
        return direct
    step = 2.0 ** floor(log2(radii.max()))
    radii *= 1 + 8 * float(np.finfo("f4").eps)
    words = 8 * 4
    # One extra row per light for cell headers, one for IDs. Increase cell
    # size for sparse regions. Offsets must remain exact in the float texture.
    budget = min(2 * count * words, (max_rows - count) * words, 2**24)
    while True:
        lo, hi = np.floor(np.stack((centres - radii, centres + radii)) / step)
        origin = lo.min(axis=0)
        size = hi.max(axis=0) - origin + 1
        if prod(size) * 2 <= budget // 2 and np.max(np.abs(origin)) < 2**23:
            break
        step *= 2

    # Each light visits only the cells touched by its bounding box. Refine
    # with a sphere/box test and retain the original accumulation order.
    shape = (hi - lo + 1).astype(int)
    volumes = shape.prod(axis=1)
    ids = np.repeat(np.arange(count), volumes)
    local = np.arange(len(ids)) - (volumes.cumsum() - volumes)[ids]
    strides = np.column_stack((np.ones(count, int), shape[:, :2].cumprod(axis=1)))
    cells = (lo - origin).astype(int)[ids] + local[:, None] // strides[ids] % shape[ids]
    delta = np.abs((cells + origin + 0.5) * step - centres[ids]) - 0.5 * step
    keep = (np.maximum(delta, 0) ** 2).sum(axis=1) <= radii[ids, 0] ** 2
    nx, ny, nz = map(int, size)
    keys = cells[keep] @ (1, nx, nx * ny)
    header = 2 * nx * ny * nz
    used = header + len(keys)
    if used > budget:
        return direct

    data = np.zeros((count + (used + words - 1) // words, 8, 4), "f4")
    data[:count] = table
    index = data[count:].ravel()
    lengths = np.bincount(keys, minlength=header // 2)
    ends = header + lengths.cumsum()
    index[:header:2] = ends - lengths
    index[1:header:2] = ends
    index[header:used] = ids[keep][np.argsort(keys, kind="stable")]
    return data, (*origin, 1 / step), (nx, ny, nz)
