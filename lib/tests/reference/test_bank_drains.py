import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_cycleways import BankCycleway
from outshine.architecture.transport.bank_drains import drain_bank_bore
from outshine.architecture.transport.bank_head_passages import _floor
from outshine.architecture.transport.passage_pavement import PavementProfile
from outshine.architecture.transport.road_tunnels import CoverOverlay, TunnelSection
from outshine.geometry.mesh_buffers import MeshBuffers

from lib.tests.fixtures.infrastructure.drain_review import bank_drainage


class BankDrainTest(unittest.TestCase):
    def scene(self, *, water=-2, foundation=False):
        meshes = MeshBuffers()
        x = [-10, -5, 0, 5, 10]
        z = [0, -1, -0.6, -0.8, 0]
        p = np.array(
            [[(a, y, h) for y in (-0.9, 0, 0.9)] for a, h in zip(x, z, strict=True)]
        )
        first = np.arange(15).reshape(5, 3)[:-1, :-1].ravel()
        faces = (first[:, None] + [0, 3, 4, 0, 4, 1]).reshape(-1, 3)
        bore = SimpleNamespace(
            points=p, faces=faces[:, ::-1], footprint=shapely.box(-10, -0.9, 10, 0.9)
        )
        meshes.add("sidewalk", p.reshape(-1, 3), faces)
        panels = [[0, 1, 2], [2, 1, 3]]
        meshes.add("ground", [(a, 5, h) for a in (-18, 18) for h in (water, 1)], panels)
        meshes.add("water", [(a, y, water) for a in (-18, 18) for y in (5, 12)], panels)
        if foundation:
            meshes.add(
                "foundation", [(a, 3, h) for a in (-6, -4) for h in (-3, 3)], panels
            )
        meshes.pack()
        line = shapely.LineString([(-10, 0), (10, 0)])
        ride = BankCycleway(
            None,
            None,
            line,
            line,
            line,
            "sidewalk",
            1.8,
            None,
            bore=bore,
            bore_faces=slice(0, len(faces)),
        )
        return meshes, ride

    def test_remove_small_reversal_without_moving_the_approach_lows(self):
        prior = np.array([0, -0.12, -0.05, -0.08, -0.078, -0.12, 0])
        x = np.arange(len(prior)) * 8.0
        spans = np.arange(len(x) - 1)
        xy = np.array([[(a, -0.9), (a, 0.9)] for a in x])
        faces = (2 * spans[:, None] + [0, 1, 2, 2, 1, 3]).reshape(-1, 3)
        pavement = PavementProfile(
            xy.reshape(-1, 2),
            faces,
            np.repeat(np.arange(len(x)), 2),
            np.zeros(xy.size // 2),
            prior,
        )
        cover = CoverOverlay(
            spans[:, None] + [0, 1],
            np.tile([0.5, 0.5], (len(spans), 1)),
            np.full(len(spans), 4.0),
            None,
            None,
        )
        cells = shapely.box(x[:-1], -0.9, x[1:], 0.9)
        section = TunnelSection(
            x,
            pavement,
            cover,
            cells,
            shapely.union_all(cells),
            np.ones(len(spans), bool),
            xy,
        )
        bore = _floor(section, None, np.full(len(x), -1.0))
        z = bore.points[:, 0, 2]
        np.testing.assert_allclose(z[[0, 1, 5, 6]], prior[[0, 1, 5, 6]])
        self.assertTrue((np.diff(z[2:6]) <= 1e-8).all())
        # Reversing a 2 mm rise needs at least 2 mm total displacement.
        self.assertAlmostEqual(abs(z - prior).sum(), 0.002)

    def test_detour_preserves_foundation_and_both_openings(self):
        meshes, ride = self.scene(foundation=True)
        before = bank_drainage(meshes, ride)
        self.assertEqual(before["closed_minima"], 2)
        self.assertEqual(before["max_static_depth_to_rim_or_seam_m"], 1)
        old = {k: tuple(a.copy() for a in meshes[k]) for k in ("foundation", "water")}
        result = drain_bank_bore(meshes, ride)
        self.assertEqual([len(d.bed) for d in result.drains], [3, 2])
        for name, mesh in old.items():
            for part, expected in zip(meshes[name], mesh, strict=True):
                np.testing.assert_array_equal(part, expected)
        after = bank_drainage(meshes, result)
        self.assertEqual(after["max_static_depth_to_rim_or_seam_m"], 0)
        self.assertEqual(after["closed_minima"], 0)
        for d, review in zip(result.drains, after["drains"], strict=True):
            self.assertGreater(d.opening.distance(ride.through), 0.5)
            self.assertTrue((np.diff(d.bed[:, :, 2], axis=0) < 0).all())
            self.assertFalse(review["obstructions"])
            self.assertTrue(review["descending"])
            self.assertEqual(review["missing_bed_faces"], 0)
            self.assertGreater(review["above_water_m"], 0)
            self.assertGreater(review["open_inlet_m2"], 0.01)
        self.assertIs(drain_bank_bore(meshes, result), result)

    def test_report_detects_deleted_invert_and_sealed_mouth(self):
        meshes, ride = self.scene()
        result = drain_bank_bore(meshes, ride)
        drain = result.drains[0]
        v, f = meshes["retaining wall"]
        match = (v[f] == drain.floor[0, ::-1]).all(axis=(1, 2))
        meshes["retaining wall"] = v, f[~match]
        end = drain.bed[-1]
        meshes.add(
            "ground", np.vstack((end, end + [0, 0, 0.14])), [[0, 1, 2], [2, 1, 3]]
        )
        report = bank_drainage(meshes, result)["drains"][0]
        self.assertEqual(report["obstructions"], ["ground"])
        self.assertEqual(report["missing_bed_faces"], 1)

    def test_insufficient_drop_leaves_all_meshes_intact(self):
        meshes, ride = self.scene(water=-1.2)
        old = {k: tuple(a.copy() for a in meshes[k]) for k in meshes}
        self.assertIs(drain_bank_bore(meshes, ride), ride)
        self.assertEqual(old.keys(), meshes.keys())
        for name, mesh in old.items():
            for part, expected in zip(meshes[name], mesh, strict=True):
                np.testing.assert_array_equal(part, expected)
