import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation.bank_graminoids import (
    REED_FORMS,
    bank_form,
    reed,
    sedge,
)
from outshine.vegetation.bank_vegetation import bank_plants
from outshine.water.shore_grade import shore_grade
from outshine.water.water_surface import WaterBody


class BankVegetationTest(unittest.TestCase):
    def setUp(self):
        self.body = WaterBody(shapely.box(-8, -5, 0, 5), 0, water_class="pond")
        self.extent = shapely.box(-8, -5, 8, 5)
        self.path = shapely.box(2, -1, 4, 1)
        self.source = SimpleNamespace(
            lon=0,
            lat=0,
            metres=np.array([111319, 111132]),
            datum=0,
            features=[],
            receipts=[
                {"kind": "vector", "tile": (14, x, y)}
                for x in (8191, 8192)
                for y in (8191, 8192)
            ],
        )
        xy = np.array([[0, -5], [8, -5], [8, 5], [0, 5]])
        ground = np.column_stack((xy, 0.2 * xy[:, 0]))
        self.soil = {"grass": (ground, [(0, 1, 2), (0, 2, 3)])}

    def plants(self, grass=0.88, eye=(2, 0, 1.7), **options):
        shore = shore_grade((self.body,), self.extent, self.path)
        batches = {}
        for name, vertices, _ in bank_plants(
            self.soil, self.source, shore, np.array(eye), 18, grass=grass, **options
        ):
            batches.setdefault(name, []).append(vertices)
        return {name: np.concatenate(parts) for name, parts in batches.items()}

    def test_solved_bank_sites_ignore_cover_tags_and_stay_fixed_across_views(self):
        plants = self.plants()
        self.assertIn("bank sedge", plants)
        self.source.features = [("landcover", self.extent, {"class": "sand"})]
        shifted = self.plants(eye=(4, 1, 2))
        self.assertEqual(plants.keys(), shifted.keys())
        for name, vertices in plants.items():
            np.testing.assert_array_equal(vertices, shifted[name])
        self.assertLess(
            len(self.plants(grass=0.14).get("bank sedge", [])),
            len(plants["bank sedge"]),
        )
        self.assertFalse(self.plants(exclusion=self.extent))
        self.soil["sidewalk"] = self.soil["grass"]
        self.assertFalse(self.plants())
        self.soil.clear()
        self.assertFalse(self.plants())

    def test_skip_marine_temporary_and_controlled_water(self):
        pond = self.body
        for options in (
            {"water_class": "ocean"},
            {"intermittent": True},
            {"control": object()},
        ):
            with self.subTest(**options):
                self.body = replace(pond, **options)
                self.assertFalse(self.plants())

    def test_wet_bank_plants_follow_the_slope_and_leave_the_path_and_water_clear(self):
        candidates = np.array(
            [
                [-1, -2],
                [1.5, -2],
                [2.5, 0],
                [1, 2.5],
                [5.2, 2.5],
                [0.05, -2.5],
                [2, 3.5],
            ]
        )
        marks = np.tile([0.22, 0.35, 0.0], (len(candidates), 1))
        module = "outshine.vegetation.bank_vegetation"
        with (
            patch(module + ".tile_sites", return_value=[(candidates, marks)]),
            patch(
                module + ".patch_density",
                side_effect=lambda source, xy, seed: (xy[:, 1] < 0).astype(float),
            ),
        ):
            plants = self.plants(exclusion=shapely.box(1.6, 3, 5, 5))
            self.body = replace(self.body, water_class="river")
            self.assertEqual(set(self.plants()), {"bank sedge"})
        self.assertEqual(len(plants["reed culms"]), len(reed()["reed culms"][0]))
        self.assertEqual(len(plants["bank sedge"]), len(sedge()["bank sedge"][0]))
        # The centre of each lower cap is the root. A tilted rim sits slightly lower.
        roots = plants["reed culms"].reshape(3, -1, 3)[:, -2]
        np.testing.assert_allclose(roots, np.tile([1.5, -2, 0.286], (3, 1)))
        for vertices in plants.values():
            self.assertTrue((vertices[:, 0] > 0).all())
            self.assertFalse(shapely.intersects_xy(self.path, *vertices[:, :2].T).any())

    def test_reed_detail_preserves_roots_tips_and_clearances(self):
        tips = []
        flowered = []
        for form in range(REED_FORMS):
            (near, far), radius = bank_form(form)
            self.assertEqual(near.keys(), far.keys())
            flowered.append("reed seed heads" in near)
            for name in near:
                self.assertLess(len(far[name][1]), len(near[name][1]))
                for vertices, faces in (near[name], far[name]):
                    self.assertTrue(np.isfinite(vertices).all())
                    self.assertLessEqual(
                        np.linalg.norm(vertices[:, :2], axis=1).max(), radius
                    )
                    a, b, c = vertices[faces].transpose(1, 0, 2)
                    self.assertTrue(
                        (np.linalg.norm(np.cross(b - a, c - a), axis=1) > 0).all()
                    )
                if name != "reed culms":
                    width = 16 if name == "reed leaves" else 10
                    np.testing.assert_allclose(
                        near[name][0].reshape(-1, width, 3)[:, [1, -1]],
                        far[name][0].reshape(-1, 7, 3)[:, [1, -1]],
                        atol=1e-12,
                    )
            caps = near["reed culms"][0].reshape(3, -1, 3)[:, -2:]
            np.testing.assert_allclose(caps[:, 0], 0)
            np.testing.assert_allclose(
                caps, far["reed culms"][0].reshape(3, -1, 3)[:, -2:]
            )
            tips.append(caps[:, 1])
        self.assertTrue(any(flowered) and not all(flowered))
        self.assertEqual(len(np.unique(tips, axis=0)), REED_FORMS)

    def test_blades_and_plumes_attach_to_the_emitted_culms(self):
        for form in range(REED_FORMS):
            levels, _ = bank_form(form)
            for meshes, sides, leaf, plume in zip(
                levels, (5, 3), (16, 7), (10, 7), strict=True
            ):
                stems = meshes["reed culms"][0].reshape(3, -1, 3)[:, :-2]
                centres = stems.reshape(3, -1, sides, 3).mean(axis=2)
                start = centres[:, :-1].reshape(-1, 3)
                axis = np.diff(centres, axis=1).reshape(-1, 3)
                for name, width in (("reed leaves", leaf), ("reed seed heads", plume)):
                    if name not in meshes:
                        continue
                    bases = meshes[name][0].reshape(-1, width, 3)[:, 1]
                    delta = bases[:, None] - start
                    t = (delta * axis).sum(axis=2) / (axis * axis).sum(axis=1)
                    errors = delta - np.clip(t, 0, 1)[:, :, None] * axis
                    distances = np.linalg.norm(errors, axis=2)
                    self.assertLess(distances.min(axis=1).max(), 1e-12)

    def test_distant_reeds_keep_the_near_stand_across_a_camera_move(self):
        with patch(
            "outshine.vegetation.bank_vegetation.patch_density",
            side_effect=lambda source, xy, seed: np.ones(len(xy)),
        ):
            near = self.plants()
            far = self.plants(eye=(95, 0, 1.7))
        self.assertIn("reed culms", near)
        self.assertEqual(far.keys(), near.keys())
        for plants, detail in ((near, True), (far, False)):
            count = len(reed(0, detail)["reed culms"][0]) // 3
            plants["caps"] = plants["reed culms"].reshape(-1, count, 3)[:, -2:]
        np.testing.assert_allclose(near["caps"], far["caps"])
        self.assertLess(len(far["reed leaves"]), len(near["reed leaves"]))
