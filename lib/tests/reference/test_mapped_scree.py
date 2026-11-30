import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.mapped_scree import SCREE_EDGE_M, mapped_scree, scree_field
from outshine.terrain.rock_support import rock_support


def plane(west, south, east, north):
    xy = np.array(((west, south), (east, south), (east, north), (west, north)))
    return np.column_stack((xy, xy @ (0.08, -0.04))), [[0, 1, 2], [0, 2, 3]]


class MappedScreeTests(unittest.TestCase):
    def test_rock_support_closes_rounding_seams_without_relaxing_clearance(self):
        west, west_faces = plane(-4, -4, 0.2e-6, 4)
        east, east_faces = plane(0.8e-6, -4, 4, 4)
        island, island_faces = plane(4.05, -4, 8, 4)
        vertices = np.concatenate((west, east, island))
        faces = np.concatenate(
            (west_faces, np.asarray(east_faces) + 4, np.asarray(island_faces) + 8)
        )
        surfaces = {
            "ground": (vertices, faces),
            "unpaved path": plane(-4, 1.5, 4, 2),
        }
        exclusion = shapely.box(1, 0, 2, 1)
        _, clearance = rock_support(surfaces, np.zeros(2), 8, exclusion)

        self.assertTrue(clearance.covers(shapely.box(-0.2, -0.2, 0.2, 0.2)))
        self.assertFalse(clearance.covers(shapely.box(3.9, -0.2, 4.15, 0.2)))
        self.assertFalse(clearance.covers(shapely.Point(0, 1.22 + 1e-6)))
        self.assertFalse(clearance.covers(shapely.Point(1 + 1e-6, 0.5)))

    def test_material_weight_uses_mapped_scree_and_respects_other_surfaces(self):
        barren = ("landcover", shapely.box(-20, -20, 20, 20), {"class": "rock"})
        self.assertIsNone(mapped_scree([barren]))
        scree = (
            "landcover",
            shapely.box(-8, -8, 8, 8),
            {"class": "rock", "subclass": "scree"},
        )
        ice = ("landcover", shapely.box(4, -4, 7, 4), {"class": "ice"})
        deposit = mapped_scree([barren, scree, ice], shapely.box(-3, -3, -1, 3))
        samples = np.array(
            [(-9, 0), (-8, 0), (-8 + SCREE_EDGE_M / 2, 0), (1, 5.1), (5, 0), (-2, 0)]
        )
        np.testing.assert_allclose(deposit.sample(samples), [0, 0, 0.5, 1, 0, 0])

    def test_fractured_clasts_use_solved_support_and_keep_the_route_clear(self):
        footprint = shapely.box(-20, -20, 20, 20)
        deposit = mapped_scree(
            [("landcover", footprint, {"class": "rock", "subclass": "scree"})]
        )
        surfaces = {
            "ground": plane(-20, -20, 20, 20),
            "unpaved path": plane(-1, -20, 1, 20),
        }

        def candidates(*args, fine):
            if fine:
                return iter(((np.array((-5.0, 5.0)), np.array((0.5, 0.5, 0.0))),))
            xy = np.array(((0.0, 0.0), (5.0, 0.0), (8.0, -4.0)))
            marks = np.array(((0.12, 0.3, 0), (0.24, 0.4, 0), (0.35, 0.5, 0)))
            return zip(xy, marks, strict=True)

        exclusion = shapely.box(7, -5, 9, -3)
        with patch("outshine.terrain.mapped_scree.scree_sites", side_effect=candidates):
            first = scree_field(
                deposit,
                SimpleNamespace(),
                surfaces,
                np.zeros(2),
                83,
                exclusion=exclusion,
            )
            second = scree_field(
                deposit,
                SimpleNamespace(),
                surfaces,
                np.array((6.0, 3.0)),
                83,
                exclusion=exclusion,
            )
        self.assertEqual(len(first.blocks), 2)
        self.assertEqual(first.blocks, second.blocks)
        self.assertTrue(first.field.footprints.disjoint(exclusion))
        self.assertTrue(
            first.field.footprints.disjoint(shapely.box(-1.28, -20, 1.28, 20))
        )
        vertices, _ = first.field.mesh
        for block in vertices.reshape(2, 26, 3):
            ground = block[:, :2] @ (0.08, -0.04)
            self.assertTrue(np.all(block[:8, 2] < ground[:8]))
            self.assertGreater(np.max(block[:, 2] - ground), 0.0)
