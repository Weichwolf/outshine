import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.balcony_bays import BalconySite
from outshine.architecture.buildings.facades import FacadeRepeat
from outshine.architecture.buildings.sliding_shutters import (
    draw_shutters,
    shutter_parts,
    solar_exposure,
)
from outshine.geometry.mesh_buffers import MeshBuffers


class SlidingShuttersTest(unittest.TestCase):
    def test_pairs_park_beside_the_glass_and_slide_above_the_sill(self):
        width, height = 1.4, 1.8
        for opening in (0.25, 0.5, 0.75, 1):
            (_, track, _), (_, rails, _), (_, slats, _) = shutter_parts(
                width, height, opening
            )
            self.assertEqual(track[:, 1].min(), 0)
            self.assertEqual(rails[:, 1].max(), height)
            self.assertAlmostEqual(abs(rails[:, 0]).min(), opening * width / 2)
            self.assertLessEqual(abs(rails[:, 0]).max(), width)
            self.assertLess(abs(slats[:, 0]).max(), abs(rails[:, 0]).max())
            self.assertGreater(abs(slats[:, 0]).min(), abs(rails[:, 0]).min())

    def test_exposure_mirrors_between_hemispheres(self):
        for lat in (0, 24, 45, 70):
            self.assertAlmostEqual(
                solar_exposure(lat, [0, 1]), solar_exposure(-lat, [0, -1])
            )
        self.assertGreater(solar_exposure(48, [0, -1]), solar_exposure(48, [0, 1]))

    def test_clearance_keeps_tracks_off_balconies_and_return_walls(self):
        site = BalconySite(
            shapely.STRtree([shapely.box(0, -2, 3, -0.1)]), 1, latitude=45
        )

        def draw(width):
            mesh = MeshBuffers()
            draw_shutters(
                mesh,
                site,
                FacadeRepeat(12, 6, 4, 2, width, 0.6),
                np.zeros(2),
                np.array([1.0, 0]),
                np.array([0.0, -1]),
                3.0,
                range(3),
                {1},
            )
            return mesh

        mesh = draw(0.42)
        vertices = np.asarray(mesh["timber louvre"][0])
        self.assertGreater(vertices[:, 0].min(), 6)
        self.assertLess(vertices[:, 0].max(), 9)
        self.assertNotIn("timber louvre", draw(0.58))
