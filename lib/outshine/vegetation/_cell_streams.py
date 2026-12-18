"""Replay independent ground-cover-plan-1 cell streams in NumPy batches.

Each column is one cell. Preserve NumPy SeedSequence, PCG64 XSL-RR and
the small-mean Poisson product sampler, including their draw order.
The scalar Generator path remains the replay oracle in test_ground_cover.
"""

import hashlib
import math

import numpy as np


def cell_digest(prefix, cell, purpose):
    return hashlib.blake2b(prefix + cell.tobytes() + purpose, digest_size=16).digest()


def _seed_words(entropy):
    # Four little-endian entropy words per digest, mixed in SeedSequence order.
    key = 0x43B0D7E5

    def mix(value, factor):
        nonlocal key
        x = value ^ key
        key = (key * factor) & 0xFFFFFFFF
        x = x * key
        return x ^ (x >> 16)

    pool = [mix(word, 0x931E8875) for word in entropy]
    for i in range(4):
        for j in range(4):
            if i != j:
                x = 0xCA01F9DD * pool[j] - 0x4973F715 * mix(pool[i], 0x931E8875)
                pool[j] = x ^ (x >> 16)
    key = 0x8B51F9DD
    words = [mix(word, 0x58F38DED) for word in pool * 2]
    return [
        lo.astype(np.uint64) | (hi.astype(np.uint64) << 32)
        for lo, hi in zip(words[::2], words[1::2], strict=True)
    ]


def _advance(high, low, inc_high, inc_low):
    # Multiply the low limb in halves to retain its carry into the high limb.
    mult = 0x4385DF649FCCF645
    a, b = low >> 32, low & 0xFFFFFFFF
    c, d = mult >> 32, mult & 0xFFFFFFFF
    middle = a * d + ((b * d) >> 32)
    upper = a * c + (middle >> 32) + (((middle & 0xFFFFFFFF) + b * c) >> 32)
    high = high * mult + low * 0x2360ED051FC65DA4 + upper + inc_high
    low = low * mult + inc_low
    high += low < inc_low
    return high, low


def _states(prefix, cells, purpose):
    data = b"".join(
        cell_digest(prefix, cell, purpose) for cell in np.asarray(cells, dtype="<i8")
    )
    high, low, seq_high, seq_low = _seed_words(
        np.frombuffer(data, dtype="<u4").reshape(-1, 4).T
    )
    inc_high, inc_low = (seq_high << 1) | (seq_low >> 63), (seq_low << 1) | 1
    low += inc_low
    high += inc_high + (low < inc_low)
    high, low = _advance(high, low, inc_high, inc_low)
    return high, low, inc_high, inc_low


def _streams(prefix, cells, purpose):
    high, low, inc_high, inc_low = _states(prefix, cells, purpose)
    # PCG64 steps before output. Rotate the high/low xor by the top six bits.
    while True:
        high, low = _advance(high, low, inc_high, inc_low)
        shift = high >> 58
        bits = high ^ low
        yield (((bits >> shift) | (bits << ((64 - shift) & 63))) >> 11) * 2.0**-53


def counts(prefix, cells, mean):
    stream = _streams(prefix, cells, b"count")
    product = next(stream)
    result = np.zeros(len(cells), np.int64)
    limit = math.exp(-mean)
    while np.any(active := product > limit):
        result += active
        product *= next(stream)
    return result


def site_draws(prefix, cells, n):
    # Scatter each draw to its original cell-major position, skipping empty cells.
    active = n > 0
    stream = _streams(prefix, cells[active], b"sites")
    n = n[active]
    start = n.cumsum() - n
    out = np.empty((n.sum(), 5))
    for j in range(n.max()):
        rows = n > j
        ix = start[rows] + j
        for k in range(5):
            out[ix, k] = next(stream)[rows]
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
