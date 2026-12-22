"""Replay independent ground-cover-plan-1 cell streams in NumPy batches.

Each column is one cell. Preserve NumPy SeedSequence, PCG64 XSL-RR and
the small-mean Poisson product sampler, including their draw order.
The scalar Generator path remains the replay oracle in test_ground_cover.
"""

import hashlib
import math
from contextvars import ContextVar

import numpy as np

from ._pcg64 import draw, initial_state

site_draw_kernel = ContextVar("site_draw_kernel", default=None)
cell_seed_kernel = ContextVar("cell_seed_kernel", default=None)


def cell_digest(prefix, cell, purpose):
    return hashlib.blake2b(prefix + cell.tobytes() + purpose, digest_size=16).digest()


def _states(prefix, cells, purpose):
    cells = np.ascontiguousarray(cells, dtype="<i8")
    kernel = cell_seed_kernel.get()
    data = kernel(prefix, cells, purpose) if kernel is not None else None
    if data is None:
        data = b"".join(cell_digest(prefix, cell, purpose) for cell in cells)
    return initial_state(np.frombuffer(data, dtype="<u4").reshape(-1, 4).T)


def counts(prefix, cells, mean):
    state = _states(prefix, cells, b"count")
    limit = math.exp(-mean)
    kernel = site_draw_kernel.get()
    if kernel is not None and len(cells) >= 1024:
        values = kernel(state, threshold=limit)
        if values is not None:
            return values
    state, product = draw(*state)
    result = np.zeros(len(cells), np.int64)
    rows = np.arange(len(cells))
    # Retire each cell as soon as its Poisson product crosses the threshold.
    while len(active := np.flatnonzero(product > limit)):
        rows = rows[active]
        result[rows] += 1
        state, values = draw(*(word[active] for word in state))
        product = product[active] * values
    return result


def site_draws(prefix, cells, n):
    # Keep original output offsets while retiring completed cell streams.
    active = n > 0
    state = _states(prefix, cells[active], b"sites")
    n = n[active]
    kernel = site_draw_kernel.get()
    if kernel is not None and len(n) >= 1024:
        values = kernel(state, counts=n)
        if values is not None:
            return values
    start = n.cumsum() - n
    out = np.empty((n.sum(), 5))
    for j in range(n.max(initial=0)):
        if j:
            rows = np.flatnonzero(n > j)
            state = tuple(word[rows] for word in state)
            start, n = start[rows], n[rows]
        ix = start + j
        for k in range(5):
            state, out[ix, k] = draw(*state)
    return out


def _dense_streams(prefix, cells, purpose):
    """Reseed one local generator for each cell. Consume it before advancing."""
    rng = np.random.Generator(np.random.PCG64(0))
    state = rng.bit_generator.state
    words = state["state"]
    columns = _states(prefix, cells, purpose)
    for high, low, inc_high, inc_low in zip(*columns, strict=True):
        words["state"] = (int(high) << 64) | int(low)
        words["inc"] = (int(inc_high) << 64) | int(inc_low)
        rng.bit_generator.state = state
        yield rng


def dense_counts(prefix, cells, mean):
    # NumPy switches Poisson algorithms at ten. Keep its rejection sampler.
    streams = _dense_streams(prefix, cells, b"count")
    return np.fromiter((rng.poisson(mean) for rng in streams), np.int64, len(cells))


def dense_site_draws(prefix, cells, counts):
    draws = np.empty((counts.sum(), 5))
    streams = _dense_streams(prefix, cells, b"sites")
    begin = 0
    for rng, end in zip(streams, counts.cumsum(), strict=True):
        rng.random(out=draws[begin:end])
        begin = end
    return draws
