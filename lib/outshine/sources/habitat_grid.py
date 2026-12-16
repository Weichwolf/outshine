"""Angular grid shared by local surface recipes and offline habitat data."""

import numpy as np

TILE_CELLS = 240
CELLS_PER_DEGREE = 12_000
TILES_PER_DEGREE = CELLS_PER_DEGREE // TILE_CELLS


def tile_bounds(key):
    x, y = key
    return (
        x / TILES_PER_DEGREE - 180,
        90 - (y + 1) / TILES_PER_DEGREE,
        (x + 1) / TILES_PER_DEGREE - 180,
        90 - y / TILES_PER_DEGREE,
    )


def window_tile_keys(bounds):
    west, south, east, north = bounds
    first, _ = grid_cell(min(90, north), (west + 180) % 360 - 180)
    last, _ = grid_cell(max(-90, south), (east + 180) % 360 - 180)
    columns = 360 * TILES_PER_DEGREE
    count = columns if east - west >= 360 else (last[0] - first[0]) % columns + 1
    for offset in range(count):
        x = (first[0] + offset) % columns
        for y in range(first[1], last[1] + 1):
            yield x, y


def grid_indices(latitude, longitude):
    latitude, longitude = np.broadcast_arrays(
        np.asarray(latitude, dtype=float), np.asarray(longitude, dtype=float)
    )
    if not (
        np.isfinite(latitude).all()
        and np.isfinite(longitude).all()
        and (np.abs(latitude) <= 90).all()
        and (np.abs(longitude) <= 180).all()
    ):
        raise ValueError("latitude and longitude outside the atlas grid")
    x = np.floor((longitude + 180) * CELLS_PER_DEGREE + 1e-8).astype(np.int32)
    y = np.minimum(
        np.floor((90 - latitude) * CELLS_PER_DEGREE + 1e-8).astype(np.int32),
        180 * CELLS_PER_DEGREE - 1,
    )
    return x % (360 * CELLS_PER_DEGREE), y


def grid_cell(latitude, longitude):
    x, y = map(int, grid_indices(latitude, longitude))
    return (x // TILE_CELLS, y // TILE_CELLS), (y % TILE_CELLS, x % TILE_CELLS)


def tile_name(key):
    return f"{key[0]}-{key[1]}"
