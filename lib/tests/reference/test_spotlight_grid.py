import unittest

import numpy as np
from outshine.rendering.spotlight_grid import spotlight_grid


def lights(positions, reaches):
    table = np.zeros((len(positions), 8, 4), "f4")
    table[:, 0, :3] = positions
    table[:, 3, 0] = reaches
    return table


class SpotlightGridTest(unittest.TestCase):
    def check_receivers(self, table, points):
        count = len(table)
        data, grid, size = spotlight_grid(table, 16384)
        self.assertGreater(grid[3], 0)
        self.assertLessEqual(len(data), 3 * count)
        np.testing.assert_array_equal(data[:count], table)
        words = data[count:].ravel().astype(int)
        cells = np.floor(np.asarray(points, "f4") * grid[3]).astype(int) - np.array(
            grid[:3], int
        )
        for point, cell in zip(points, cells, strict=True):
            actual = []
            if (cell >= 0).all() and (cell < size).all():
                key = np.ravel_multi_index(tuple(cell), size, order="F")
                start, stop = words[2 * key : 2 * key + 2]
                actual = words[start:stop].tolist()
            self.assertEqual(actual, sorted(set(actual)))
            delta = table[:, 0, :3] - np.asarray(point, "f4")
            hit = (delta**2).sum(axis=1) < table[:, 3, 0] ** 2
            self.assertTrue(set(np.flatnonzero(hit)).issubset(actual))
            yield actual

    def test_edges_floors_and_overlapping_lights_keep_shadow_indices(self):
        rng = np.random.default_rng(125)
        positions = rng.uniform(-100, 100, (384, 3))
        positions[:100] = [-8, -8, -8]
        table = lights(positions, rng.uniform(1, 12, len(positions)))
        points = np.vstack(
            (
                [-8, -8, -8],
                positions,
                np.nextafter(positions.astype("f4"), 0),
                [0, 0, 4096],
            )
        )
        candidates = list(self.check_receivers(table, points))
        self.assertEqual(candidates[0][:100], list(range(100)))
        self.assertEqual(candidates[-1], [])

    def test_separated_floors_and_sparse_regions(self):
        for spacing in (4, 2048):
            z = spacing * np.arange(-128, 128)
            positions = np.column_stack((np.zeros((len(z), 2)), z))
            table = lights(positions, 6)
            for candidates in self.check_receivers(table, positions):
                self.assertLess(len(candidates), 8)

    def test_tight_texture_capacity_keeps_the_direct_path(self):
        table = lights([(0, 0, 2), (0, 0, -2)], 8)
        data, grid, _ = spotlight_grid(table, len(table))
        self.assertIs(data, table)
        self.assertEqual(grid[3], 0)
