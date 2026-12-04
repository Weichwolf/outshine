import unittest

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import BridgeJunction, patch_mesh
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.pavement_earthworks import fit_pavement_earthworks
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler


def rectangle(width, height, grade):
    xy = np.asarray(
        [[-width, -width], [width, -width], [width, width], [-width, width]]
    )
    return Mesh(
        np.c_[xy, height + grade * abs(xy[:, 0] - xy[:, 1])], [[0, 1, 2], [0, 2, 3]]
    )


class PavementEarthworksTest(unittest.TestCase):
    def test_fits_enclosed_soil_and_preserves_disconnected_ground(self):
        island = shapely.box(-2, -2, 2, 2)
        pavement = shapely.box(-5, -5, 5, 5).difference(island)
        mesh = patch_mesh(pavement, lambda xy: np.full(len(xy), 0.4), np.zeros(2), 1.0)
        disconnected = shapely.box(7, 7, 8, 8)
        result = fit_pavement_earthworks(
            BridgeJunction(pavement, mesh),
            rectangle(12.0, 0.0, 0.0),
            island.union(disconnected),
            maximum_grade=0.55,
        )
        self.assertIsNotNone(result)
        self.assertTrue(result.footprint.equals(island))
        self.assertAlmostEqual(
            SurfaceSampler(result.mesh).partition_heights([[0, 2]])[0], 0.4
        )

    def test_shared_precision_does_not_pin_a_pavement_edge_to_native_ground(self):
        edge = 2.1234564
        road = BridgeJunction(
            shapely.box(-edge, -edge, edge, edge), rectangle(edge, 1.0, 0.0)
        )
        result = fit_pavement_earthworks(
            road,
            rectangle(12.0, 0.0, 0.0),
            shapely.box(-6, -6, 6, 6),
            maximum_grade=0.55,
        )
        self.assertIsNotNone(result)
        seam = np.c_[np.full(11, edge), np.linspace(-edge, edge, 11)]
        sampler = SurfaceSampler(result.mesh, xy_tolerance_m=2e-6)
        np.testing.assert_allclose(sampler.partition_heights(seam), 1.0, atol=2e-6)

    def test_fit_contacts_keep_both_piecewise_linear_boundaries(self):
        terrain = rectangle(12.0, 0.0, 0.015)
        road = BridgeJunction(shapely.box(-2, -2, 2, 2), rectangle(2.0, 1.0, 0.03))
        allowed = shapely.box(-6, -5.5, 6, 5.5)
        result = fit_pavement_earthworks(road, terrain, allowed, maximum_grade=0.45)
        self.assertIsNotNone(result)
        patch = result.mesh
        self.assertFalse(result.footprint.intersects(shapely.Point(0, 0)))
        self.assertAlmostEqual(
            result.footprint.area, allowed.area - road.footprint.area
        )
        occupied = SurfaceSampler(patch, xy_tolerance_m=2e-6)
        for seam, source in (
            (road.footprint.boundary, road.mesh),
            (allowed.boundary, terrain),
        ):
            xy = shapely.get_coordinates(
                seam.interpolate(np.linspace(0.0, seam.length, 227))
            )
            target = SurfaceSampler(source).partition_heights(xy)
            self.assertTrue(np.isfinite(target).all())
            np.testing.assert_allclose(
                occupied.partition_heights(xy), target, atol=2e-6
            )
        gradient = _face_gradients(
            patch.vertices[:, :2], patch.triangles, patch.vertices[:, 2]
        )
        self.assertLessEqual(np.linalg.norm(gradient, axis=1).max(), 0.45 + 1e-7)

    def test_shoulder_rejects_steep_fill_and_missing_native_cover(self):
        road = BridgeJunction(shapely.box(-2, -2, 2, 2), rectangle(2.0, 3.0, 0.0))
        allowed = shapely.box(-4, -4, 4, 4)
        self.assertIsNone(
            fit_pavement_earthworks(
                road, rectangle(12.0, 0.0, 0.0), allowed, maximum_grade=0.5
            )
        )
        self.assertIsNone(
            fit_pavement_earthworks(
                road, rectangle(3.0, 0.0, 0.0), allowed, maximum_grade=2.0
            )
        )

    def test_keeps_reserved_ground_outside_a_cut_and_fill(self):
        terrain = rectangle(12.0, 0.0, 0.0)
        flat = rectangle(2.0, 0.0, 0.0)
        vertices = flat.vertices.copy()
        vertices[:, 2] = vertices[:, 0] / 4.0
        road = BridgeJunction(shapely.box(-2, -2, 2, 2), Mesh(vertices, flat.triangles))
        reserve = shapely.box(3.5, -1.0, 7.0, 1.0)
        work = shapely.box(-6, -6, 6, 6).difference(reserve)
        result = fit_pavement_earthworks(road, terrain, work, maximum_grade=0.55)
        self.assertIsNotNone(result)
        self.assertEqual(result.footprint.intersection(reserve).area, 0.0)
        heights = SurfaceSampler(result.mesh).partition_heights(
            [[-2.5, 0.0], [2.5, 0.0], [3.5, 0.0]]
        )
        self.assertLess(heights[0], 0.0)
        self.assertGreater(heights[1], 0.0)
        self.assertAlmostEqual(heights[2], 0.0, places=6)
