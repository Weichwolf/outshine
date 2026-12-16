"""Exercise the stair, guard and upper facade as one connection."""

import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.facade_layout import STANDARD, FacadeView
from outshine.architecture.buildings.stair_entries import connect_stair_entries
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


class StairEntries(unittest.TestCase):
    def setUp(self):
        self.form = SimpleNamespace(
            polygon=shapely.Polygon([(1.8, -5), (10, -5), (10, 5), (2, 5)]),
            minimum_height=0,
            passages=(),
            station=None,
            windows=STANDARD,
            foundation=True,
            bottom=0,
            top=8,
            group=None,
        )
        self.panel = SimpleNamespace(
            footprint=shapely.box(0, -0.9, 1.5, 0.9),
            edge=shapely.LineString([(0, -0.9), (0, 0.9)]),
            elevation=4.5,
        )
        self.guard = shapely.LineString([(1.5, -0.9, 4.5), (1.5, 0.9, 4.5)])

    def fit(self, *, roof=8, terrain=3, fronts=None, excluded=()):
        ground = WallGround.from_triangles(
            np.array([[[0.0, -6, terrain], [8, 0, terrain], [0, 6, terrain]]])
        )
        meshes = MeshBuffers()
        if fronts is None:
            fronts = {}
        connect_stair_entries(
            meshes,
            [(self.panel, [self.guard])],
            [self.form],
            [roof],
            [()],
            [{}],
            fronts,
            excluded,
            ground,
        )
        return meshes, fronts

    def test_skew_wall_has_one_door_and_a_level_slab(self):
        meshes, fronts = self.fit()
        entry = fronts[0]
        self.assertFalse(entry.needs_paving)
        self.assertGreater(abs(np.array(meshes["bridge metal"][0])[:, 1]).min(), 0.7)
        building_walls(
            meshes,
            self.form.polygon,
            0,
            8,
            FacadeView(),
            (),
            grounded=True,
            wall="wall",
            front=entry,
            street=True,
        )
        door = np.array(meshes["entrance door"][0])
        self.assertGreaterEqual(door[:, 2].min(), 4.5 - 1e-6)
        paving = np.array(meshes["paving"][0])
        np.testing.assert_allclose(paving[:, 2], 4.5)
        self.assertAlmostEqual(paving[:, 0].min(), 1.5)
        self.assertGreater(paving[:, 0].max(), 3.5)

        # Only the closed leaf, its infill and hardware may intersect the sweep.
        points = np.array(
            [[0.01, -0.5, 4.51], [3, -0.5, 4.51], [3, 0.5, 4.51], [0.01, 0.5, 4.51]]
        )
        cut = ClearanceCut(points[[[0, 1, 2], [0, 2, 3]]], 2.05)
        for material, (vertices, triangles) in meshes.items():
            self.assertEqual(
                cut.intersects_surface(np.asarray(vertices), np.asarray(triangles)),
                material in {"entrance door", "stainless steel", "timber louvre"},
                material,
            )

    def test_reversed_stair_edge_keeps_both_sides_guarded(self):
        self.panel.edge = self.panel.edge.reverse()
        meshes, fronts = self.fit()
        self.assertIn(0, fronts)
        y = np.array(meshes["bridge metal"][0])[:, 1]
        self.assertGreater(abs(y).min(), 0.7)
        self.assertLess(y.min(), -0.89)
        self.assertGreater(y.max(), 0.89)

    def test_unsafe_connections_keep_the_end_guard(self):
        for kw in (
            {"roof": 6},
            {"terrain": 5},
            {"excluded": {self.form.polygon}},
            {"fronts": {0: "existing"}},
        ):
            with self.subTest(kw=kw):
                expected = kw.get("fronts", {}).copy()
                meshes, fronts = self.fit(**kw)
                self.assertEqual(fronts, expected)
                self.assertLess(
                    abs(np.array(meshes["bridge metal"][0])[:, 1]).min(), 0.2
                )
