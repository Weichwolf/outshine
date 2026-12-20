"""Replay independent NumPy SeedSequence and PCG64 streams in columns."""

import numpy as np


def _seed_words(entropy):
    # Four little-endian entropy words per stream, mixed in SeedSequence order.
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


def initial_state(entropy):
    high, low, seq_high, seq_low = _seed_words(entropy)
    inc_high, inc_low = (seq_high << 1) | (seq_low >> 63), (seq_low << 1) | 1
    low += inc_low
    high += inc_high + (low < inc_low)
    high, low = _advance(high, low, inc_high, inc_low)
    return high, low, inc_high, inc_low


def draw(high, low, inc_high, inc_low):
    # PCG64 steps before output. Rotate the high/low xor by the top six bits.
    high, low = _advance(high, low, inc_high, inc_low)
    shift = high >> 58
    bits = high ^ low
    values = (((bits >> shift) | (bits << ((64 - shift) & 63))) >> 11) * 2.0**-53
    return (high, low, inc_high, inc_low), values


def plant_draws(ids, count, *, seed=None):
    """Match default_rng(id) or default_rng((seed, id)) for uint64 inputs."""
    ids = np.asarray(ids, dtype=np.uint64)
    words = np.zeros((4, len(ids)), dtype=np.uint32)
    # SeedSequence concatenates the minimal little-endian word sequences
    # of tuple members before padding the entropy pool with zeros.
    offset = 0
    if seed is not None:
        words[0] = seed & 0xffffffff
        offset = 1
        if seed >> 32:
            words[1] = seed >> 32
            offset = 2
    words[offset] = ids
    words[offset + 1] = ids >> 32
    state = initial_state(words)
    values = np.empty((count, len(ids)))
    for row in values:
        state, row[:] = draw(*state)
    return values
