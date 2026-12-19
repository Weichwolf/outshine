import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np
from outshine.vegetation import (
    AxisLevel,
    Needle,
    NeedledPlant,
    NeedlePattern,
    PlantPlan,
)
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.pinus._needles import plan_needles


def plant(seed=29):
    return NeedledPlant(
        PlantPlan(
            seed,
            (
                AxisLevel(1, 0.21, 0.01, 0.004, bend=0.2),
                AxisLevel(3, 0.12, 0.001, 0.0005, tip_scale=0.5, bend=0.3),
            ),
            (),
        ),
        (None, NeedlePattern(spacing=0.007, group_size=2)),
        (Needle(length=0.03),),
    )


class NeedleWindowTests(unittest.TestCase):
    def test_batched_windows_match_sparse_axes_with_curved_limbs_and_cached_gaps(self):
        base = plant(2**64 - 1)
        root, limb = base.wood.levels
        limb = replace(limb, tip_bend=-0.4, attachment_jitter=0.22, upward_bias=0.12)
        tip = AxisLevel(
            4, 0.04, 0.0003, 0.0001, branch_arrangement="distichous", upward_bias=0.25,
        )
        tree = NeedledPlant(
            PlantPlan(base.wood.seed, (root, limb, tip), ()),
            (*base.patterns, NeedlePattern(spacing=0.003, group_size=3)), base.needles,
        )
        sparse = replace(tree.wood)
        retained = tree.wood.axis((1, 2))
        windows = tree.windows(100, 1000, nominal_span_m=0.01)
        self.assertIs(tree.wood.axis((1, 2)), retained)
        for path in sparse.paths():
            axis = sparse.axis(path)
            actual = tree.wood.axis(path)
            np.testing.assert_array_equal(actual.frame, axis.frame)
            np.testing.assert_array_equal(actual.origin, axis.origin)
            if not path:
                continue
            rows = windows["axis_ids"] == axis.id
            t = windows["parent_parameters"][rows]
            centre, tangent, lateral, normal = axis.sample(t)
            frames = np.einsum("ij,njk->nik", axis.frame, np.stack((lateral, tangent, normal), axis=-1))
            np.testing.assert_array_equal(windows["frames"][rows], frames)
            np.testing.assert_array_equal(windows["origins"][rows], centre @ axis.frame.T + axis.origin)
            first = np.random.default_rng(np.random.SeedSequence((tree.wood.seed, axis.id))).uniform(-np.pi, np.pi)
            self.assertEqual(windows["phases"][rows][0], first)

    def test_spruce_places_single_spiral_needles_with_four_sided_section(self):
        spruce = abies.spruce_plan(1)
        for path in ((0,), (0, 0), (0, 0, 0)):
            leaves = spruce.foliage(path, 4096)
            self.assertGreater(len(leaves["ids"]), 4)
            np.testing.assert_array_equal(np.diff(leaves["group_ids"]), 1)
            change = np.sum(
                leaves["parent_radials"][:-1] * leaves["parent_radials"][1:], axis=1,
            )
            self.assertTrue(np.all(change < -0.4))
        needle = spruce.needles[0]
        self.assertTrue(0.01 <= needle.length <= 0.025)
        self.assertEqual(needle.section, "rhombus")
        self.assertGreater(sum(spruce.needle_counts), 100000)
        with patch.object(NeedledPlant, "tables", side_effect=AssertionError("whole tree")):
            vertices, faces = abies.foliage_mesh(spruce, 1)
        self.assertTrue(np.isfinite(vertices).all())
        self.assertLess(faces.max(), len(vertices))

    def test_rendered_scots_pine_needles_keep_their_pair_and_physical_width(self):
        pine = sylvestris.pine_plan(0)
        vertices, faces = plan_needles(pine, 5)
        pairs = vertices.reshape(-1, 2, 5, 3)
        roots = pairs[:, :, :2].mean(axis=2)
        np.testing.assert_allclose(roots[:, 0], roots[:, 1], atol=1e-12)
        self.assertTrue(np.all(np.linalg.norm(pairs[:, 0, 4] - pairs[:, 1, 4], axis=1) > 0.005))
        widths = np.linalg.norm(pairs[:, :, 2] - pairs[:, :, 3], axis=-1)
        self.assertTrue(np.all((widths > 0.0011) & (widths < 0.0015)))
        self.assertEqual(len(faces), 6 * len(pairs))
        self.assertLess(len(pairs), sum(pine.needle_counts) / 2)

    def test_branch_order_preserves_window_ids_frames_and_full_budget(self):
        tree = abies.spruce_plan(0)
        span = 0.12 * np.sqrt(32)
        summary = tree.window_summary(nominal_span_m=span)
        axes, windows = summary["axes"], summary["windows"]
        self.assertIsNone(tree.windows(axes, windows - 1, nominal_span_m=span, order=2))
        self.assertFalse(tree.wood._axes)
        partial = tree.windows(axes, windows, nominal_span_m=span, order=2)
        self.assertEqual(max(map(len, tree.wood._axes)), 2)
        full = tree.windows(axes, windows, nominal_span_m=span)
        for key, values in full.items():
            np.testing.assert_array_equal(partial[key], values[full["orders"] == 2], strict=True)
        for order in (0, -1, 4, True):
            with self.assertRaises(ValueError):
                tree.windows(axes, windows, nominal_span_m=span, order=order)

    def test_regional_spruce_groups_one_source_into_six_crowns(self):
        abies.regional_crown.cache_clear()
        abies._regional_sprays.cache_clear()
        with patch.object(abies, "needle_sprays", wraps=abies.needle_sprays) as sprays:
            for variant in range(3):
                for compact in (False, True):
                    abies.regional_crown(variant, compact)
        sprays.assert_called_once()

    def test_budget_and_summary_never_expand_axes_or_needles(self):
        p = plant()
        with (
            patch.object(PlantPlan, "axis", side_effect=AssertionError("axes")),
            patch.object(
                NeedlePattern, "detail", side_effect=AssertionError("needles")
            ),
        ):
            summary = p.window_summary(nominal_span_m=0.02, max_groups=3)
            self.assertEqual(summary["axes"], 4)
            self.assertEqual(summary["groups_per_window"], (0, 2))
            self.assertIsNone(p.windows(3, 100000, nominal_span_m=0.02, max_groups=3))
            self.assertIsNone(
                p.windows(4, summary["windows"] - 1, nominal_span_m=0.02, max_groups=3)
            )
        self.assertFalse(p.wood._axes)
        self.assertFalse(p._groups)

    def test_complete_ranges_match_independent_near_queries(self):
        p = plant()
        with (
            patch.object(
                NeedledPlant, "foliage", side_effect=AssertionError("foliage")
            ),
            patch.object(
                NeedlePattern, "detail", side_effect=AssertionError("pattern")
            ),
            patch.object(Needle, "mesh", side_effect=AssertionError("mesh")),
        ):
            windows = p.windows(4, 100000, nominal_span_m=0.02, max_groups=3)
        self.assertFalse(p._groups)
        ids, counts = windows["first_needle_ids"], windows["needle_counts"]
        self.assertEqual(int(ids[0]), 0)
        np.testing.assert_array_equal(ids[1:], ids[:-1] + counts[:-1])
        self.assertEqual(int(ids[-1]) + int(counts[-1]), sum(p.needle_counts))
        for path in ((0,), (1,), (2,)):
            near = plant()
            detail = near.foliage(path, 100000)
            axis = near.wood.axis(path)
            selected = np.flatnonzero(windows["axis_ids"] == axis.id)
            self.assertEqual(int(ids[selected[0]]), int(detail["ids"][0]))
            self.assertEqual(int(counts[selected].sum()), len(detail["ids"]))
            first_group = (ids[selected] - detail["ids"][0]) // 2
            last_group = first_group + counts[selected] // 2 - 1
            expected = (
                detail["parent_parameters"][first_group]
                + detail["parent_parameters"][last_group]
            ) / 2
            np.testing.assert_allclose(
                windows["parent_parameters"][selected], expected, atol=1e-15
            )
            centre, *_ = arc_frame(
                axis.length, axis.bend, 0, expected
            )
            np.testing.assert_allclose(
                windows["origins"][selected],
                centre @ axis.frame.T + axis.origin,
                atol=1e-15,
            )

    def test_owned_readonly_buffers_survive_later_queries_and_recipe_replay(self):
        p = plant()
        identity = p.identity
        recipe = p.recipe()
        a = p.windows(4, 100000)
        p.foliage((0,), 100000)
        p.windows(4, 100000, nominal_span_m=0.01)
        b = NeedledPlant.from_recipe(recipe).windows(4, 100000)
        self.assertEqual(p.identity, identity)
        self.assertEqual(p.recipe(), recipe)
        for key in a:
            np.testing.assert_array_equal(a[key], b[key])
            with self.assertRaises(ValueError):
                a[key].setflags(write=True)
        np.testing.assert_allclose(
            np.einsum("nji,njk->nik", a["frames"], a["frames"]),
            np.broadcast_to(np.eye(3), a["frames"].shape),
            atol=2e-14,
        )
        self.assertEqual(a["first_needle_ids"].dtype, np.uint64)
        self.assertEqual(a["needle_counts"].dtype, np.uint32)
        with self.assertRaises(TypeError):
            a["new"] = np.zeros(1)

    def test_invalid_window_parameters_reject(self):
        p = plant()
        for span in (0, -1, np.nan, np.inf, True, [0.1], 1j, "0.1"):
            with self.assertRaises(ValueError):
                p.window_summary(nominal_span_m=span)
        for groups in (0, 4097, True, 1.5):
            with self.assertRaises(ValueError):
                p.window_summary(max_groups=groups)
        for budget in (-1, 100001, True, 1.5):
            with self.assertRaises(ValueError):
                p.windows(budget, 100)
            with self.assertRaises(ValueError):
                p.windows(4, budget)
