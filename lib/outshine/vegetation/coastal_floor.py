"""Forest-floor deposition and understory pockets in mapped coastal conifer stands."""

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.plant_sites import patch_density


class CoastalFloor:
    def __init__(self, source, domain, stems, seed):
        self.source = source
        self.domain = domain
        self.edge = domain.boundary
        self.stems = cKDTree(stems)
        self.seed = seed
        shapely.prepare(self.domain)
        shapely.prepare(self.edge)

    def weight(self, xy):
        inside = shapely.contains_xy(self.domain, *xy.T)
        weights = np.zeros(len(xy))
        points = shapely.points(xy[inside])
        at_edge = shapely.dwithin(self.edge, points, 5.0)
        weights[inside] = 1
        weights[np.flatnonzero(inside)[at_edge]] = smooth_ramp(
            shapely.distance(self.edge, points[at_edge]), 0, 5.0
        )
        return weights

    def shelter(self, xy):
        distance, _ = self.stems.query(xy, distance_upper_bound=8.0)
        root = np.exp(-0.5 * (distance / 1.8) ** 2)
        broad = patch_density(self.source, xy, self.seed ^ 0xE730, scale=3.3)
        fine = patch_density(self.source, xy, self.seed ^ 0x3D04, scale=0.76)
        return 0.52 * broad + 0.21 * fine + 0.27 * root

    def understory_weight(self, xy):
        influence = self.weight(xy)
        inside = influence > 0
        pockets = smooth_ramp(self.shelter(xy[inside]), 0.36, 0.70)
        influence[inside] *= 0.91 * (1 - pockets)
        return 1 - influence

    def generic_exclusion(self, xy, fallback=None):
        weight = self.weight(xy)
        candidates = weight > 0
        rank = patch_density(
            self.source, xy[candidates], self.seed ^ 0xC2D4, scale=0.19
        )
        exclude = np.zeros(len(xy), dtype=bool) if fallback is None else fallback(xy)
        exclude[candidates] |= rank < 0.96 * weight[candidates]
        return exclude

    def moss_suitability(self, xy, fallback):
        weight = self.weight(xy)
        active = weight > 0
        suitability = fallback(xy)
        moss = 0.08 + 0.88 * smooth_ramp(self.shelter(xy[active]), 0.37, 0.71)
        suitability[active] += weight[active] * (moss - suitability[active])
        return suitability
