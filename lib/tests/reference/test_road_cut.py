import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.lattice import lattice
from outshine.transport.bridge_junctions import patch_mesh
from outshine.transport.heights import _face_gradients
from outshine.transport.road_bridges import BridgeGround
from outshine.transport.road_cut import fit_road_cut


class RoadCutTest(unittest.TestCase):
    def test_shared_cut_preserves_road_edges_and_adjacent_route(self):
        def height(xy):
            return np.zeros(len(xy))

        grid = np.arange(-35.0, 36.0, 2.5)
        ground = BridgeGround(
            SimpleNamespace(height=height), *lattice(grid, grid, height)
        )
        areas = [shapely.box(-20, y, 20, y + 4) for y in (-5.5, 1.5)]
        pavements = tuple(
            patch_mesh(area, lambda xy, z=z: height(xy) + z, np.zeros(2), 2.5)
            for area, z in zip(areas, (-2.0, -1.0), strict=True)
        )
        adjacent = shapely.box(-30, 12.3, 30, 14.6)
        cut = fit_road_cut(
            ground, pavements, reach_m=10, max_grade=0.55, protected=adjacent
        )
        self.assertIsNotNone(cut)
        soil = cut.soil
        x = np.linspace(-19, 19, 41)
        sampler = SurfaceSampler(soil, xy_tolerance_m=2e-6)
        for y, z in ((-1.5, -2), (1.5, -1), (13.5, 0)):
            samples = sampler.sample(np.c_[x, np.full(len(x), y)])
            np.testing.assert_allclose(samples.points_enu_m[:, 2], z, rtol=0, atol=1e-7)
        road_area = shapely.union_all(areas)
        faces = shapely.polygons(soil.vertices[soil.triangles, :2])
        self.assertLess(
            shapely.area(shapely.intersection(faces, road_area)).sum(), 1e-6
        )
        grades = _face_gradients(
            soil.vertices[:, :2], soil.triangles, soil.vertices[:, 2]
        )
        self.assertLessEqual(np.linalg.norm(grades, axis=1).max(), 0.5500001)
        self.assertIsNone(fit_road_cut(ground, pavements, reach_m=1, max_grade=0.55))
