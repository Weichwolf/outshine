import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.facade_coverage import FacadeRepeat
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.facade_site import FacadeSite, solar_exposure
from outshine.architecture.buildings.sliding_shutters import (
    draw_shutters,
    shutter_parts,
    shutter_plates,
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
        site = FacadeSite(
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
                FacadeView((7.5, -9)),
            )
            return mesh

        mesh = draw(0.42)
        vertices = np.asarray(mesh["timber louvre"][0])
        self.assertGreater(vertices[:, 0].min(), 6)
        self.assertLess(vertices[:, 0].max(), 9)
        self.assertNotIn("timber louvre", draw(0.58))

    def test_plate_preserves_gap_and_oblique_timber_coverage(self):
        def area(parts, tangent):
            profiles = []
            for material, vertices, faces in parts:
                if material == "timber louvre":
                    projected = vertices[:, :2].copy()
                    projected[:, 0] -= tangent * vertices[:, 2]
                    profiles.extend(shapely.polygons(projected[faces]))
            return shapely.union_all([p for p in profiles if p.area > 0]).area

        width, height = 1.4, 1.8
        for opening in (0.25, 0.5, 0.75, 1):
            detailed = shutter_parts(width, height, opening)
            for angle in (-75, -30, 0, 30, 75):
                with self.subTest(opening=opening, angle=angle):
                    tangent = np.tan(np.radians(angle))
                    points, faces = shutter_plates(
                        width, height, np.array([opening]), np.zeros(1), tangent
                    )
                    self.assertEqual(len(faces), 4)
                    self.assertAlmostEqual(abs(points[:, 0]).min(), width * opening / 2)
                    self.assertAlmostEqual(
                        area([("timber louvre", points, faces)], tangent),
                        area(detailed, tangent),
                    )

    def test_detail_tracks_projected_width_on_each_storey(self):
        site = FacadeSite(shapely.STRtree([]), 1, latitude=45)

        def screens(distance, rows):
            mesh = MeshBuffers()
            draw_shutters(
                mesh,
                site,
                FacadeRepeat(3, 3 * rows, 1, rows, 0.42, 0.6),
                np.zeros(2),
                np.array([1.0, 0]),
                np.array([0.0, -1]),
                0.0,
                [0],
                {},
                FacadeView((1.5, -distance)),
            )
            mesh.pack()
            return mesh

        close = screens(10, 1)
        self.assertIn("painted iron", close)
        middle = screens(90, 1)
        self.assertNotIn("painted iron", middle)
        self.assertEqual(len(middle["timber louvre"][1]), 4)
        self.assertNotIn("timber louvre", screens(500, 1))
        tower = screens(10, 30)
        self.assertGreater(tower["painted iron"][0][:, 2].max(), 30)
        self.assertLess(tower["painted iron"][0][:, 2].max(), 40)
        self.assertGreater(tower["timber louvre"][0][:, 2].max(), 89)
