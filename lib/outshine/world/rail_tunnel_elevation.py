"""Load the base DEM along a requested rail corridor and its interpolation edges."""

import numpy as np

from outshine.sources.elevation import mercator_samples

DEM_ZOOM = 12
SIDE = 1 << DEM_ZOOM
CORNERS = np.array(((0, 0), (1, 0), (0, 1), (1, 1)))


def load_elevation_samples(elevation, latitude, longitude, read):
    world = mercator_samples(latitude, longitude) * SIDE
    world[:, 0] %= SIDE
    world[:, 1] = np.clip(world[:, 1], 0, np.nextafter(float(SIDE), 0))
    cells = np.floor(world).astype(int)
    unique, group = np.unique(cells, axis=0, return_inverse=True)

    def load(x, y):
        tile = DEM_ZOOM, int(x) % SIDE, int(y)
        if 0 <= y < SIDE and tile not in elevation.receipts:
            receipt = read(tile)
            if receipt is not None:
                elevation.receipts[tile] = receipt
        return tile

    for i, (x, y) in enumerate(unique):
        tile = load(x, y)
        if tile not in elevation.receipts:
            continue
        shape = np.array(elevation.raster(tile).shape[::-1])
        pixels = (world[group == i] - (x, y)) * shape - 0.5
        base = np.floor(pixels).astype(int)
        edge = np.any((base < 0) | (base + 1 >= shape), axis=1)
        neighbours = (base[edge, None, :] + CORNERS) // shape
        for east, south in np.unique(neighbours.reshape(-1, 2), axis=0):
            if east or south:
                load(x + east, y + south)
