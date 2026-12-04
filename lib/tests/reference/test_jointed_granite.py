import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.jointed_granite import (
    granite_grus_apron,
    granite_grus_on_rock,
    jointed_granite,
)
from outshine.terrain.mineral_surfaces import (
    MINERAL_BLENDS,
    MINERAL_SURFACES,
    WEATHERED_GRANITE,
)
from outshine.terrain.substrates.sediment.gravel import GRANITIC_GRUS_SURFACE


class JointedGraniteTest(unittest.TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=0,
            lat=0,
            metres=np.full(2, 1e5),
            metric=lambda lon, lat: np.column_stack((lon, lat)) * 1e5,
            features=[],
        )
        ground = np.array([[-25., -25.], [25., -25.], [25., 25.], [-25., 25.]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        self.ground = {"ground": (np.column_stack((ground, self.height(ground))), faces)}
        self.exposure = SimpleNamespace(
            footprint=shapely.box(-22, -23, 23, 22), sample=lambda xy: np.ones(len(xy))
        )
        trunk = SimpleNamespace(longitude=0., latitude=0., dbh_m=2.0, girth_m=None)
        self.atlas = SimpleNamespace(recorded_trees=lambda bounds: (trunk,))

    @staticmethod
    def height(xy):
        return 0.11 * xy[:, 0] - 0.035 * xy[:, 1]

    def candidates(self):
        points = np.array([[0., 0.], [4., 0.], [9., -5.], [14., 8.], [-10., 8.], [-12., -9.]])
        marks = np.array([[0.24, 0.7, 0.0], [0.33, 0.8, 0.0], [0.41, 0.83, 0.0],
                          [0.6, 0.7, 0.0], [0.8, 0.54, 0.0], [0.92, 0.8, 0.0]])
        return patch("outshine.terrain.jointed_granite.tile_sites", return_value=[(points, marks)])

    def test_slabs_fit_below_the_support_and_avoid_stems_and_water(self):
        excluded = shapely.box(7.0, -8.0, 12.0, -2.0)
        with self.candidates():
            field = jointed_granite(
                self.atlas, self.exposure, self.source, self.ground,
                np.zeros(2), 1000, 480, exclusion=excluded,
            )
        self.assertIsNotNone(field)
        self.assertFalse(field.footprints.intersects(excluded))
        self.assertFalse(field.footprints.intersects(shapely.Point(0, 0).buffer(1.52)))
        self.assertTrue(self.exposure.footprint.covers(field.footprints))
        self.assertTrue(any(block.identifier & 7 for block in field.blocks))
        self.assertTrue(any(not block.identifier & 7 for block in field.blocks))
        vertices, faces = field.mesh
        for start, end in zip(field.face_offsets[:-1], field.face_offsets[1:], strict=True):
            points = vertices[np.unique(faces[start:end])]
            relative = points[:, 2] - self.height(points[:, :2])
            self.assertLess(relative.min(), -0.01)
            self.assertGreater(relative.max(), 0.01)
        self.assertEqual(field.blend.shape, (len(vertices),))
        self.assertEqual(field.blend[vertices[:, 2] - self.height(vertices[:, :2]) > 0.15].max(), 0)

    def test_grus_remains_at_weathered_soil_and_detached_rock_contacts(self):
        self.assertEqual(
            MINERAL_BLENDS[MINERAL_SURFACES["ground", WEATHERED_GRANITE]], GRANITIC_GRUS_SURFACE
        )
        self.assertEqual(
            MINERAL_BLENDS[MINERAL_SURFACES["bare rock", WEATHERED_GRANITE]], WEATHERED_GRANITE
        )
        self.assertNotIn(("unpaved road", WEATHERED_GRANITE), MINERAL_SURFACES)
        outline = shapely.box(-4, -2, 4, 2)
        apron = granite_grus_apron(outline, self.source, np.zeros(2), 778)
        points = np.array([[4, 0], [4.13, 0], [6, 0]])
        near, shoulder, clear = apron(points)
        self.assertGreater(near, shoulder)
        self.assertGreater(shoulder, 0)
        self.assertEqual(clear, 0)
        distant = granite_grus_apron(outline, self.source, np.array([160, 0]), 778)
        np.testing.assert_array_equal(distant(points), 0)
        xy = np.repeat(points[:1], 4, axis=0)
        z = self.height(xy) + [-0.04, 0, 0.015, 0.15]
        on_rock = granite_grus_on_rock(self.source, np.column_stack((xy, z)), self.height, 778)
        self.assertEqual(on_rock[0], on_rock[1])
        self.assertGreater(on_rock[1], on_rock[2])
        self.assertGreater(on_rock[2], on_rock[3])
        self.assertEqual(on_rock[3], 0)

    def test_changing_projected_detail_preserves_shared_fragment_dimensions(self):
        eye = np.array([0., -4.])
        fields = []
        for focal in (44, 1000):
            with self.candidates():
                fields.append(jointed_granite(
                    self.atlas, self.exposure, self.source, self.ground, eye, focal, 480,
                    exclusion=None,
                ))
        small, large = (
            {block.identifier: block for block in field.blocks} for field in fields
        )
        common = small.keys() & large.keys()
        self.assertGreater(len(large), len(small))
        self.assertTrue(any(identifier & 7 for identifier in common))
        for identifier in common:
            self.assertEqual(small[identifier], large[identifier])

    def test_fitted_slope_changes_burial_but_preserves_shared_centres(self):
        vertices, triangles = self.ground["ground"]
        variant = vertices.copy()
        variant[:, 2] += 0.03 * vertices[:, 1]
        fields = []
        for ground in (self.ground, {"ground": (variant, triangles)}):
            with self.candidates():
                fields.append(jointed_granite(
                    self.atlas, self.exposure, self.source, ground,
                    np.zeros(2), 1000, 480, exclusion=None,
                ))
        first, second = (
            {block.identifier: block for block in field.blocks} for field in fields
        )
        common = first.keys() & second.keys()
        self.assertTrue(any(identifier & 7 for identifier in common))
        for identifier in common:
            self.assertEqual(first[identifier].centre[:2], second[identifier].centre[:2])
            self.assertEqual(first[identifier].radii, second[identifier].radii)


if __name__ == "__main__":
    unittest.main()
