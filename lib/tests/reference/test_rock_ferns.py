"""Contacts and reservations for moss-rooted fern fronds on stone."""

import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.geometry.triangle_contacts import TriangleContacts
from outshine.terrain.granodiorite import rounded_block
from outshine.terrain.rock_support import block_footprints, rock_field_mesh
from outshine.terrain.sandstone_talus import TalusBlock
from outshine.vegetation.rock_ferns import fern_contacts, rock_frond


class RockFernTest(unittest.TestCase):
    def test_all_frond_variants_fit_their_guide_at_both_detail_levels(self):
        for variant in range(8):
            for detailed in (False, True):
                with self.subTest(variant=variant, detailed=detailed):
                    points, faces = rock_frond(variant, detailed)
                    self.assertTrue(np.isfinite(points).all())
                    self.assertGreater(len(faces), 0)

    def test_directional_contacts_resolve_vertical_and_stacked_faces(self):
        triangles = np.array([
            [[0, 0, 0], [0, 2, 0], [0, 0, 2]],
            [[0, 0, 0], [2, 0, 0], [0, 2, 0]],
            [[0, 0, 1], [2, 0, 1], [0, 2, 1]],
        ])
        sampler = TriangleContacts(triangles)
        origins = [[3, 0.6, 0.6], [0.5, 0.5, 4], [0.5, 0.5, 0.6], [-1, 0.4, 0.4]]
        directions = [[-1, 0, 0], [0, 0, -1], [0, 0, -1], [1, 0, 0]]
        rows, faces, contacts, weights = sampler.first_hits(origins, directions, reach=4)
        np.testing.assert_array_equal(rows, [0, 1, 2])
        np.testing.assert_array_equal(faces, [0, 2, 1])
        np.testing.assert_allclose(contacts, [[0, .6, .6], [.5, .5, 1], [.5, .5, 0]])
        np.testing.assert_allclose(contacts, (triangles[faces] * weights[:, :, None]).sum(axis=1))
        split_at = triangles[0].mean(axis=0)
        divided_wall = np.array([
            [p, q, split_at] for p, q in zip(triangles[0], np.roll(triangles[0], -1, axis=0), strict=True)
        ])
        divided = TriangleContacts(np.vstack((divided_wall, triangles[1:])))
        np.testing.assert_allclose(divided.first_hits(origins, directions, reach=4)[2], contacts)

    def test_fronds_use_the_same_rock_support_after_recentring(self):
        radius = np.array([1.1, 0.82, 0.68])
        elevation = 0.18
        centre = np.array([0, 0, elevation])
        record = TalusBlock(38176, tuple(centre), tuple(radius))
        mesh = rounded_block(centre, radius, 0.41, np.random.default_rng(17), divisions=7)
        field = replace(rock_field_mesh([mesh], block_footprints([mesh])), blocks=(record,))
        woodland = shapely.box(-5, -5, 5, 5)
        clear = shapely.Polygon()
        moist = np.ones(len(mesh[0]))
        support = TriangleContacts(mesh[0][mesh[1]])
        def ground(xy):
            return np.zeros(len(xy))

        leaves = list(fern_contacts(field, moist, ground, woodland, clear, np.zeros(2), 1123))
        self.assertGreater(len(leaves), 8)
        self.assertTrue(any(leaf.normal[2] < 0.55 for leaf in leaves))
        for leaf in leaves:
            self.assertEqual(leaf.identifier[0], record.identifier)
            self.assertGreater(leaf.anchor[2], 0.025)
            _, _, surface, _ = support.first_hits(
                leaf.anchor[None, :] + 0.06 * leaf.normal, -leaf.normal, reach=0.12,
            )
            np.testing.assert_allclose(surface, leaf.anchor[None, :], atol=1e-8)

        shift = np.array([-1.4, 3.2, 0.24])
        translated_mesh = mesh[0] + shift, mesh[1]
        translated_field = replace(
            rock_field_mesh([translated_mesh], block_footprints([translated_mesh])),
            blocks=(replace(record, centre=tuple(centre + shift)),),
        )
        moved = list(fern_contacts(
            translated_field, moist, lambda xy: ground(xy) + shift[2],
            woodland, clear, shift[:2], 1123,
        ))
        for old, new in zip(leaves, moved, strict=True):
            self.assertEqual(old.identifier, new.identifier)
            np.testing.assert_allclose(old.anchor, new.anchor - shift, atol=1e-8)
            np.testing.assert_allclose(old.vertices, new.vertices - shift, atol=1e-8)
        farther = list(fern_contacts(
            field, moist, ground, woodland, clear, np.array([18.0, 0.0]), 1123,
        ))
        for near, far in zip(leaves, farther, strict=True):
            self.assertEqual(near.identifier, far.identifier)
            np.testing.assert_array_equal(near.anchor, far.anchor)
            self.assertLess(len(far.faces), len(near.faces))
        self.assertEqual(list(fern_contacts(
            field, np.zeros_like(moist), ground, woodland, clear, np.zeros(2), 1123,
        )), [])
        self.assertEqual(list(fern_contacts(
            field, moist, ground, woodland, field.footprints.buffer(1.0), np.zeros(2), 1123,
        )), [])


if __name__ == "__main__":
    unittest.main()
