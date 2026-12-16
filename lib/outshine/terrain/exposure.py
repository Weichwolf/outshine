"""Sample rasterized substrate weights at fitted terrain vertices."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.ndimage import map_coordinates

from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.water.shore_grade import smoothstep


def land_cell_window(atlas, source, centre, reach):
    origin = np.array([source.lon, source.lat])
    extent = origin + (centre + np.array([-reach, reach])[:, None]) / source.metres
    first, last = np.floor(extent * CELLS_PER_DEGREE).astype(int) + [[-1], [2]]
    longitude = (np.arange(first[0], last[0]) + 0.5) / CELLS_PER_DEGREE
    latitude = (np.arange(first[1], last[1]) + 0.5) / CELLS_PER_DEGREE
    cover, regions = atlas.land_cells(
        np.clip(latitude, -90, 90)[:, None], ((longitude + 180) % 360 - 180)[None, :]
    )
    anchor = (np.array([longitude[0], latitude[0]]) - origin) * source.metres
    return cover, regions, anchor, source.metres / CELLS_PER_DEGREE


@dataclass(frozen=True, slots=True)
class TerrainExposure:
    weights: np.ndarray
    centre: np.ndarray
    pitch: np.ndarray

    def sample(self, xy):
        col, row = ((xy - self.centre) / self.pitch).T
        return map_coordinates(self.weights, (row, col), order=1, mode="grid-constant")


@dataclass(frozen=True, slots=True)
class PolygonExposure:
    footprint: shapely.Geometry
    boundary: shapely.Geometry
    feather_m: float

    def sample(self, xy):
        weights = np.zeros(len(xy), dtype="f4")
        inside = shapely.contains_xy(self.footprint, *xy.T)
        if inside.any():
            distance = shapely.distance(shapely.points(xy[inside]), self.boundary)
            weights[inside] = smoothstep(np.clip(distance / self.feather_m, 0, 1))
        return weights
