"""Sample rasterized substrate weights at fitted terrain vertices."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import map_coordinates


@dataclass(frozen=True, slots=True)
class TerrainExposure:
    weights: np.ndarray
    centre: np.ndarray
    pitch: np.ndarray

    def sample(self, xy):
        col, row = ((xy - self.centre) / self.pitch).T
        return map_coordinates(self.weights, (row, col), order=1, mode="grid-constant")
