"""Side guards follow both the landing and the individual stair surfaces."""

import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import (
    WALK_WIDTH_M,
    Frontage,
    entrance_treads,
)
from outshine.architecture.buildings.guards import MAX_SPACING_M, POST_M
from outshine.architecture.buildings.stoop_guard import draw_stoop_guard
from outshine.geometry.mesh_buffers import MeshBuffers


class StoopGuardTests(unittest.TestCase):
    def test_guard_follows_each_tread_without_blocking_the_walk(self):
        for count in (3, 4, 8, 11, 12, 20, 27):
            with self.subTest(risers=count):
                mesh = MeshBuffers()
                rise = 0.16 * count
                front = Frontage(0, 0, 0, shapely.Polygon(), False, risers=count)
                draw_stoop_guard(
                    mesh,
                    front,
                    np.zeros(2),
                    np.array([1, 0]),
                    np.array([0, -1]),
                    rise,
                    None,
                )
                mesh.pack()
                rail = mesh["painted iron"][0]
                self.assertGreaterEqual(np.min(abs(rail[:, 0])) * 2, WALK_WIDTH_M)
                treads = list(entrance_treads(rise, count))
                for sign in (-1, 1):
                    side = rail[rail[:, 0] * sign > 0]
                    run = -side[:, 1]
                    self.assertAlmostEqual(run.min(), 0)
                    seats = []
                    for start, stop, drop in treads:
                        on_tread = (run > start) & (run < stop)
                        feet = run[on_tread & np.isclose(side[:, 2], rise - drop)]
                        self.assertGreater(len(feet), 0)
                        seats.extend(np.unique(feet))
                    self.assertLessEqual(
                        np.diff([0, *seats]).max(), MAX_SPACING_M - POST_M + 1e-8
                    )
