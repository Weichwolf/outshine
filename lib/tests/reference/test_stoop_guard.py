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
from outshine.architecture.buildings.street_facade import (
    _draw_entrance_floor,
    _stair_finishes,
)
from outshine.architecture.transport.guard_walls import site_wall_probes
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

    def test_short_public_stair_has_one_rail_outside_the_walking_width(self):
        for count, use, expected in [
            (1, "shop", False),
            (2, None, False),
            (2, "shop", True),
        ]:
            with self.subTest(count=count, use=use):
                front = Frontage(
                    0,
                    0,
                    0,
                    shapely.box(-1, -4, 1, 0),
                    False,
                    risers=count,
                    public_use=use,
                )
                mesh = MeshBuffers()
                lights = []
                draw_stoop_guard(
                    mesh,
                    front,
                    np.zeros(2),
                    np.array([1, 0]),
                    np.array([0, -1]),
                    0.16 * count,
                    lights,
                )
                mesh.pack()
                self.assertEqual("painted iron" in mesh, expected)
                self.assertEqual(len(lights), int(expected))
                if expected:
                    rail = mesh["painted iron"][0]
                    self.assertGreaterEqual(rail[:, 0].min(), WALK_WIDTH_M / 2)

    def test_late_side_wall_moves_the_public_rail_and_its_light(self):
        def build(count, walls):
            mesh, lights, stoops = MeshBuffers(), [], []
            front = Frontage(
                0,
                0,
                0,
                shapely.box(-1.1, -3, 1.1, 0),
                False,
                risers=count,
                public_use="shop",
            )
            _draw_entrance_floor(
                mesh,
                front,
                np.zeros(2),
                np.array([1, 0]),
                np.array([0, -1]),
                0.16 * count,
                lights,
                stoops,
            )
            self.assertNotIn("painted iron", mesh)
            for x, end, top in walls:
                mesh.add(
                    "wall",
                    [(x, 0, 0), (x, -end, 0), (x, -end, top), (x, 0, top)],
                    [(0, 1, 2), (0, 2, 3)],
                )
            stoops[0].draw(mesh, lights, site_wall_probes(mesh, stoops))
            mesh.pack()
            return mesh, lights

        right = (1.08, 3, 2)
        for count in (2, 5):
            mesh, lights = build(count, [right])
            self.assertLess(mesh["painted iron"][0][:, 0].max(), 0)
            self.assertEqual(len(lights), 1)
            self.assertLess(lights[0].position[0], 0)
            self.assertGreater(
                lights[0].position[0], mesh["painted iron"][0][:, 0].mean()
            )
            enclosed, lights = build(count, [right, (-1.08, 3, 2)])
            self.assertNotIn("painted iron", enclosed)
            self.assertFalse(lights)
        for wall in [(1.08, 1, 2), (1.08, 3, 1.1), (1.6, 3, 2)]:
            mesh, lights = build(5, [wall])
            self.assertGreater(mesh["painted iron"][0][:, 0].max(), 0)
            self.assertGreater(lights[0].position[0], 0)

    def test_public_stair_inlays_share_the_tread_and_riser_edges(self):
        for count in (1, 2, 5, 15):
            front = Frontage(
                0, 0, 0, shapely.Polygon(), False, risers=count, public_use="shop"
            )
            surfaces = dict(_stair_finishes(front, 0.16 * count))
            tread = surfaces["foundation"][::4]
            edging = surfaces["balustrade limestone"]
            lip = surfaces["portal stone"][2::3]
            np.testing.assert_array_equal(tread[:, [1, 2]], edging[:, [0, 3]])
            np.testing.assert_array_equal(edging[:, [1, 2]], lip[:, [0, 3]])
            for strip in (tread, edging):
                normals = np.cross(strip[:, 1] - strip[:, 0], strip[:, 2] - strip[:, 0])
                self.assertTrue(np.all(normals[:, 1] > 0))
