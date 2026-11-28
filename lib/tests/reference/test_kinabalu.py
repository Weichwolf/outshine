import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.vegetation.kinabalu import (
    KINABALU_ECOREGION,
    SUMMIT_GRANITE,
    sheltered_sites,
    summit_shrubs,
    summit_surfaces,
)


def source():
    return SimpleNamespace(
        lat=6.06,
        lon=116.56,
        metres=np.array([110000.0, 111000.0]),
        datum=3700,
        height=lambda xy: 0.10 * xy[:, 0],
    )


def land_cells(lat, lon):
    return np.full(len(lat), 30), np.where(lon < 116.56007, KINABALU_ECOREGION, 0)


def slope(left, right):
    xy = np.array([[left, -4], [right, -4], [right, 4], [left, 4]])
    return np.column_stack((xy, 0.07 * xy[:, 0])), np.array([[0, 1, 2], [0, 2, 3]])


class KinabaluTest(unittest.TestCase):
    atlas = SimpleNamespace(land_cells=land_cells)

    def test_summit_material_preserves_tread_vertices_and_faces(self):
        vertices = np.concatenate([slope(-6, -2)[0], slope(2, 6)[0], slope(10, 12)[0]])
        faces = np.concatenate([slope(0, 1)[1] + offset for offset in (0, 4, 8)])
        (material, bedrock, granite_faces), (tread, path, path_faces) = summit_surfaces(
            self.atlas, source(), "unpaved path", vertices, faces
        )
        self.assertEqual((material, tread), (SUMMIT_GRANITE, "unpaved path"))
        self.assertIs(bedrock, vertices)
        self.assertIs(path, vertices)
        np.testing.assert_array_equal(granite_faces, faces[2:4])
        np.testing.assert_array_equal(path_faces, faces[[0, 1, 4, 5]])

    def test_dwarf_shrubs_root_on_solved_ground_outside_tread(self):
        cover = SimpleNamespace(source=source(), atlas=self.atlas, exclusion=None)
        points = np.array([[-4.0, 0], [0.5, 0], [4.0, 0], [10.0, 0]])
        marks = np.tile([0.41, 0.125, 0.0], (len(points), 1))
        with (
            patch(
                "outshine.vegetation.kinabalu.tile_sites",
                return_value=[(points, marks)],
            ),
            patch(
                "outshine.vegetation.kinabalu.patch_density",
                return_value=np.ones(len(points)),
            ),
        ):
            accepted = sheltered_sites(
                cover,
                {"grass": slope(-12, 12), "unpaved path": slope(-1, 1)},
                np.zeros(3),
                2083,
            )
        [(species, _, _, poses)] = summit_shrubs(accepted)
        self.assertEqual(species, "summit heath")
        np.testing.assert_allclose(poses[:, :3], [[4, 0, 0.28 - 0.016]])
