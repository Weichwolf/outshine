import unittest

import numpy as np
from outshine.terrain.mesh_drainage import floor_drainage


class FloorDrainageTest(unittest.TestCase):
    def test_diagonal_decides_whether_a_corner_is_trapped(self):
        v = np.array([[0, 0, 1], [1, 0, 2], [1, 1, 0], [0, 1, 3]])
        blocked = floor_drainage(v, [(0, 1, 3), (3, 1, 2)], [2])
        np.testing.assert_array_equal(blocked.depth, [1, 0, 0, 0])
        self.assertEqual(blocked.sinks, ((0,),))
        open_corner = floor_drainage(v, [(0, 1, 2), (2, 3, 0)], [2])
        self.assertFalse(open_corner.sinks)
        self.assertFalse(open_corner.depth.any())

    def test_each_closed_flat_needs_one_exit_even_with_a_shared_spill(self):
        v = np.array(
            [(x, y, z) for x, z in enumerate((3, 0, 0, 2, 1, 3)) for y in (0, 1)]
        )
        faces = (2 * np.arange(5)[:, None] + [0, 1, 2, 2, 1, 3]).reshape(-1, 3)
        wet = floor_drainage(v, faces, [0, 1])
        self.assertEqual(wet.sinks, ((2, 3, 4, 5), (8, 9)))
        np.testing.assert_array_equal(wet.depth[::2], [0, 3, 3, 1, 2, 0])
        partial = floor_drainage(v, faces, [0, 1, 2])
        self.assertEqual(partial.sinks, ((8, 9),))
        self.assertEqual(partial.depth.max(), 1)
        dry = floor_drainage(v, faces, [0, 1, 4, 9])
        self.assertFalse(dry.depth.any())

    def test_disconnected_component_has_no_finite_spill(self):
        v = np.array([(x, x % 2, 0) for x in range(6)])
        result = floor_drainage(v, [(0, 1, 2), (3, 4, 5)], [1])
        self.assertTrue(np.isinf(result.depth[3:]).all())
        self.assertEqual(result.sinks, ((3, 4, 5),))
