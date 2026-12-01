import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.road_bridge_networks import (
    face_height,
    surface_overlay,
)
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_cut import fit_road_cut
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.lattice import lattice


class RoadCutTest(unittest.TestCase):
    def test_soil_stays_below_the_whole_upper_pavement_between_ground_vertices(self):
        def height(xy):
            return np.full(len(xy), 4.0)

        grid = np.arange(-30.0, 31.0, 2.5)
        ground = BridgeGround(
            SimpleNamespace(height=height), *lattice(grid, grid, height)
        )
        lower = patch_mesh(
            shapely.box(-13, -2, 13, 2), lambda xy: height(xy) - 5, np.zeros(2), 2.5
        )
        upper_area = shapely.box(1.3, -9, 3.7, 9)
        upper = patch_mesh(upper_area, lambda xy: height(xy) - 1, np.zeros(2), 3.0)
        cut = fit_road_cut(ground, (lower,), reach_m=15, max_grade=0.55, overhead=upper)
        self.assertIsNotNone(cut)
        xy, soil_face, deck_face = surface_overlay(cut.soil, upper, upper_area)
        self.assertGreater(len(xy), 0)
        gap = face_height(upper, deck_face, xy) - face_height(cut.soil, soil_face, xy)
        self.assertGreaterEqual(gap.min(), -1e-7)
        self.assertTrue(cut.footprint.covers(upper_area))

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
