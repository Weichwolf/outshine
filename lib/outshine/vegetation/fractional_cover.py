"""Sample georeferenced fractional cover without painting source imagery."""

import hashlib
import io
from dataclasses import dataclass

import numpy as np
import shapely
from affine import Affine
from pyproj import Transformer
from scipy.ndimage import map_coordinates


@dataclass(frozen=True, slots=True)
class CoverFractions:
    """A raster with green and bare fractions premultiplied by confidence."""

    project: Transformer
    grid: Affine
    values: np.ndarray

    @classmethod
    def from_atlas(cls, atlas, source, reach):
        origin = np.array([source.lon, source.lat])
        delta = reach / source.metres
        extent = shapely.box(*(origin - delta), *(origin + delta))
        windows = []
        for row in atlas.manifest.get("fractional_cover", ()):
            if not extent.intersects(shapely.box(*row["bounds"])):
                continue
            digest = row["sha256"]
            data = (atlas.root / f"fractional-cover-{digest}.npz").read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("changed fractional cover atlas window")
            with np.load(io.BytesIO(data), allow_pickle=False) as archive:
                values = archive["cover"]
            if (
                values.ndim != 3 or values.shape[0] != 3 or values.dtype != np.uint8
                or np.any(values[0].astype("u2") + values[1] > values[2].astype("u2") + 1)
            ):
                raise ValueError("invalid fractional cover atlas window")
            project = Transformer.from_crs(4326, row["crs"], always_xy=True)
            windows.append(cls(project, ~Affine(*row["transform"]), values))
        return tuple(windows)

    def sample(self, lon, lat):
        east, north = self.project.transform(lon, lat)
        column, row = self.grid @ (east, north)
        pixels = np.array([row, column]) - 0.5
        return np.array([
            map_coordinates(band, pixels, output=np.float32, order=1, mode="grid-constant")
            for band in self.values
        ]) / 255


def sample_cover_fractions(source, xy, windows):
    """Return green cover, bare ground and confidence, with invalid windows at zero."""
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    accumulated = np.sum([window.sample(lon, lat) for window in windows], axis=0)
    green, bare, total = accumulated
    green, bare = np.divide(
        (green, bare), total, out=np.zeros_like(accumulated[:2]), where=total > 0
    )
    return green, bare, np.clip(total, 0, 1)
