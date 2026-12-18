"""Sample pinned Esri elevation tiles whose 257 nodes include both tile edges."""

import numpy as np

from .elevation import Elevation
from .tiles import receipt_bytes


def decode_elevation_nodes(data):
    try:
        from imagecodecs import lerc_decode
    except ImportError as error:
        raise ImportError(
            "Esri elevation tiles require the 'elevation' extra"
        ) from error

    heights, valid = lerc_decode(data, masks=True)
    if heights.shape != (257, 257) or heights.dtype != np.float32:
        raise ValueError("expected single-band 257×257 float32 elevation nodes")
    if valid is not None:
        heights = np.where(valid, heights, np.nan)
    if np.any(np.isinf(heights) | (heights < -11500) | (heights > 9500)):
        raise ValueError("elevation nodes outside the declared Earth domain")
    return heights


def edge_slice(direction):
    if direction < 0:
        return slice(0, 1)
    if direction > 0:
        return slice(-1, None)
    return slice(None)


def reconcile_elevation_nodes(tiles):
    """Give neighboring tiles the same valid values at independently decoded nodes."""
    reconciled = {}
    for (zoom, x, y), heights in tiles.items():
        values = np.where(np.isfinite(heights), heights, 0).astype(np.float64)
        counts = np.isfinite(heights).astype(np.uint8)
        for dy, dx in np.ndindex(3, 3):
            dx, dy = dx - 1, dy - 1
            if dx == dy == 0:
                continue
            neighbor = tiles.get((zoom, (x + dx) % (1 << zoom), y + dy))
            if neighbor is None:
                continue
            shared = neighbor[edge_slice(-dy), edge_slice(-dx)]
            target = edge_slice(dy), edge_slice(dx)
            valid = np.isfinite(shared)
            values[target] += np.where(valid, shared, 0)
            counts[target] += valid
        resolved = np.divide(
            values, counts, out=np.full_like(values, np.nan), where=counts > 0
        )
        resolved.setflags(write=False)
        reconciled[zoom, x, y] = resolved
    return reconciled


class EsriElevation(Elevation):
    def __init__(self, receipts):
        super().__init__(receipts)
        nodes = {
            tile: decode_elevation_nodes(receipt_bytes(receipt))
            for tile, receipt in self.receipts.items()
        }
        self._rasters = reconcile_elevation_nodes(nodes)

    def _tile_heights(self, tile, east, south):
        heights = self.raster(tile)
        intervals = len(heights) - 1
        pixels = np.clip(intervals * np.column_stack((east, south)), 0, intervals)
        base = np.minimum(np.floor(pixels).astype(int), intervals - 1)
        x, y = base.T
        u, v = (pixels - base).T
        values = np.column_stack(
            (heights[y, x], heights[y, x + 1], heights[y + 1, x], heights[y + 1, x + 1])
        )
        weights = np.column_stack(((1 - u) * (1 - v), u * (1 - v), (1 - u) * v, u * v))
        valid = np.isfinite(values)
        resolved = (weights * np.where(valid, values, 0)).sum(axis=1)
        resolved[((weights > 0) & ~valid).any(axis=1)] = np.nan
        return resolved
