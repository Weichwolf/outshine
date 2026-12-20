"""Complete canonical plant IDs, independent anchors and immutable demand products."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import numpy as np
from outshine.vegetation import AxisLevel, Blade, PlantPlan, Shoot
from outshine.vegetation._pcg64 import plant_draws
from outshine.vegetation.axis_surface import axis_mesh, axis_mesh_batch
from outshine.vegetation.shoot_plan import normal_frame


def plant(seed=17):
    return PlantPlan(
        seed,
        (
            AxisLevel(1, 2, 0.04, 0.03, tip_scale=1, bend=0, bend_variation=0),
            AxisLevel(
                2,
                0.5,
                0.01,
                0.005,
                bend=0.2,
                leaf_internode=0.1,
                first=0.25,
                last=0.75,
                attachment_jitter=0,
            ),
        ),
        (Blade(), replace(Blade(), width=0.05)),
    )


class PlantTests(unittest.TestCase):
    def test_batched_streams_preserve_seed_word_boundaries_and_sparse_ids(self):
        rng = np.random.default_rng(934)
        edges = [0, 1, 2**32 - 1, 2**32, 2**32 + 1, 2**63, 2**64 - 1]
        ids = edges + rng.integers(0, 2**64, 256, dtype=np.uint64).tolist() + edges[::-1]
        for seed in [None, *edges]:
            with self.subTest(seed=seed):
                actual = plant_draws(ids, 5, seed=seed)
                expected = [
                    np.random.default_rng(i if seed is None else (seed, i)).random(5) for i in ids
                ]
                np.testing.assert_array_equal(actual.T, expected)
        seeds = [np.random.default_rng(i).uniform(-np.pi, np.pi) for i in ids]
        np.testing.assert_array_equal(plant_draws(ids, 1)[0] * (2 * np.pi) - np.pi, seeds)

    def test_order_validation_rejects_a_reflected_frame_before_caching_any_limbs(self):
        plan = plant()
        plan.axis(())

        def reflected(direction, hint):
            frames = normal_frame(direction, hint)
            frames[-1, :, 0] *= -1
            return frames

        with (
            patch("outshine.vegetation.plant_plan.normal_frame", reflected),
            self.assertRaisesRegex(ValueError, "right-handed"),
        ):
            plan._order_axes(1)
        self.assertEqual(list(plan._axes), [()])

    def test_order_preserves_independent_draws_in_a_single_whorl(self):
        stem, branch = plant().levels
        limb = replace(branch, branches=5, whorl_size=5, attachment_jitter=.2, angle_tip=.8)
        plan = PlantPlan(2**64 - 1, (stem, limb), plant().blades)
        sparse = replace(plan)
        for state in plan._order_axes(1):
            expected = sparse.axis(state.path)
            np.testing.assert_array_equal(state.origin, expected.origin)
            np.testing.assert_array_equal(state.frame, expected.frame)
            for array in (state.origin, state.frame):
                with self.assertRaises(ValueError):
                    array.setflags(write=True)
            rng = np.random.default_rng(np.random.SeedSequence((plan.seed, state.id)))
            self.assertEqual(state.phase, rng.uniform(-np.pi, np.pi))
            self.assertEqual(state.bend, limb.bend + rng.uniform(-limb.bend_variation, limb.bend_variation))
            self.assertEqual(state.parent_parameter, limb.attachment(state.path[-1], rng.uniform(-1, 1)))

    def test_order_batches_preserve_cached_axes_across_the_split(self):
        stem, branch = plant().levels
        primary = replace(branch, branches=64, leaf_internode=None)
        tips = replace(primary, branches=65, radius_parent_ratio=0.5, upward_bias=0.2)
        plan = PlantPlan(29, (stem, primary, tips), ())
        sparse = replace(plan)
        cached = plan.axis((1, 0))
        tables = plan.tables(sum(plan.axis_counts), 0)
        self.assertIs(plan.axis(cached.path), cached)
        for row in (0, 4095, 4096, 4097, 4159):
            axis = sparse.axis(divmod(row, tips.branches))
            np.testing.assert_array_equal(tables["axis_origins"][axis.id], axis.origin)
            np.testing.assert_array_equal(tables["axis_frames"][axis.id], axis.frame)
            self.assertEqual(tables["axis_parent_ids"][axis.id], sparse.axis(axis.path[:-1]).id)

    def test_tubes_share_indices_but_preserve_each_surface_and_cap_normal(self):
        dimensions = [
            (1.3, -0.8, 0.05, 0.02),
            (0.6, 0, 0.01, 0.01),
            (2.2, 1.1, 0.02, 0.03),
        ]
        batch = axis_mesh_batch(dimensions, 4, 6)
        for i, axis in enumerate(dimensions):
            single = axis_mesh(*axis, 4, 6)
            np.testing.assert_array_equal(batch["faces"], single["faces"])
            for name in ("vertices", "normals"):
                np.testing.assert_array_equal(batch[name][i], single[name])

    def test_invalid_tube_cannot_hide_in_a_batch(self):
        valid = (1.0, 0.2, 0.05, 0.01)
        for invalid in ((1, 0, 0, 0.01), (1, np.nan, 0.1, 0.1), (1, 2, 0.5, 0.1)):
            with self.subTest(axis=invalid), self.assertRaises(ValueError):
                axis_mesh_batch([valid, invalid], 4, 6)

    def test_four_leaf_whorls_survive_the_plant_recipe_round_trip(self):
        baseline = plant()
        root, tips = baseline.levels
        clustered = replace(tips, arrangement="whorled", leaf_whorl=4)
        prepared = PlantPlan(baseline.seed, (root, clustered), baseline.blades)
        replay = PlantPlan.from_recipe(json.loads(json.dumps(prepared.recipe())))
        self.assertEqual(prepared.identity, replay.identity)
        self.assertNotIn("leaf_whorl", baseline.recipe()["levels"][-1])
        nodes = replay.leaves((0,), 100)["nodes"]
        np.testing.assert_array_equal(np.repeat(nodes[::4], 4, axis=0), nodes)

    def test_complete_tables_have_parent_links_owners_and_cached_immutable_rows(self):
        plan = plant()
        summary = plan.summary()
        self.assertIsNone(plan.tables(0, 100))
        self.assertFalse(plan._axes or plan._leaves)
        tables = plan.tables(summary["axes"], summary["leaves"])
        self.assertIs(tables, plan.tables(100, 100))
        np.testing.assert_array_equal(tables["axis_parent_ids"], [-1, 0, 0])
        np.testing.assert_array_equal(tables["axis_paths"][:, 0], [-1, 0, 1])
        for axis in plan.expand(100, 100)["axes"]:
            np.testing.assert_array_equal(tables["axis_origins"][axis.id], axis.origin)
            group = plan.leaves(axis.path, 100)
            if group is not None:
                mask = tables["leaf_axis_ids"] == axis.id
                for name in group:
                    np.testing.assert_array_equal(
                        tables["leaf_" + name][mask], group[name]
                    )
        for values in tables.values():
            with self.assertRaises(ValueError):
                values.setflags(write=True)
        empty = PlantPlan(0, (plan.levels[0],), plan.blades).tables(1, 0)
        self.assertEqual(empty["leaf_frames"].shape, (0, 3, 3))
        self.assertEqual(empty["leaf_ids"].dtype, np.uint64)

    def test_full_table_serves_sparse_queries_without_retaining_duplicate_groups(self):
        plan = plant()
        expected = plant().leaves((1,), 100)
        tables = plan.tables(100, 100)
        self.assertFalse(plan._leaves)
        with patch.object(Shoot, "detail", side_effect=AssertionError("repeated shoot")):
            self.assertIsNone(plan.leaves((1,), 0))
            actual = plan.leaves((1,), 100)
        self.assertEqual(set(actual), set(expected))
        for name, values in actual.items():
            np.testing.assert_array_equal(values, expected[name], strict=True)
            self.assertTrue(np.shares_memory(values, tables["leaf_" + name]))
            with self.assertRaises(ValueError):
                values.setflags(write=True)
        self.assertFalse(plan._leaves)

    def test_batched_shoots_match_sparse_placements_across_orders_and_slots(self):
        base = plant(2**64 - 1)
        stem, branch = base.levels
        stem = replace(stem, leaf_internode=0.45)
        branch = replace(branch, branches=5, attachment_jitter=0.3, leaf_internode=None)
        for arrangement in ("spiral", "distichous", "opposite", "decussate", "whorled"):
            with self.subTest(arrangement=arrangement):
                tip = replace(
                    branch, branches=3, base_radius=0.004, tip_radius=0.002,
                    leaf_internode=0.06, length_scales=(1., 0.8, 0.4),
                    arrangement=arrangement, leaf_whorl=4, length_shape="rounded",
                    leaf_sky_alignment=0 if arrangement == "opposite" else 0.65,
                )
                plan = replace(base, levels=(stem, branch, tip))
                # Request a middle shoot first to leave a gap in the batch.
                plan.leaves((2, 1), 1000)
                self.check_placements(plan)
                self.assertEqual(set(plan._leaves), {(2, 1)})

    def test_leaf_batches_split_long_runs_of_the_same_slot(self):
        base = plant()
        stem, branch = base.levels
        parents = replace(branch, branches=42, leaf_internode=None)
        tips = replace(branch, branches=1, base_radius=0.004, tip_radius=0.002, leaf_internode=0.002)
        plan = replace(base, levels=(stem, parents, tips))
        self.assertGreater(sum(plan.leaf_counts), 8192)
        self.check_placements(plan)

    def check_placements(self, plan):
        separate = replace(plan)
        count = sum(plan.leaf_counts)
        tables = plan.tables(sum(plan.axis_counts), count)
        first = 0
        for path in separate.paths():
            group = separate.leaves(path, count)
            if group is None:
                continue
            rows = slice(first, first + len(group["ids"]))
            np.testing.assert_array_equal(tables["leaf_axis_ids"][rows], separate.axis(path).id)
            for key, expected in group.items():
                np.testing.assert_array_equal(tables["leaf_" + key][rows], expected, strict=True)
            first = rows.stop
        self.assertEqual(first, count)

    def test_complete_ids_variants_and_independent_trunk_anchors(self):
        plan = plant()
        summary = plan.summary()
        self.assertFalse(plan._axes or plan._leaves)
        detail = plan.expand(summary["axes"], summary["leaves"])
        self.assertEqual(len(detail["axes"]), 3)
        np.testing.assert_array_equal([axis.id for axis in detail["axes"]], [0, 1, 2])
        ids = np.concatenate([g["ids"] for g in detail["groups"]])
        np.testing.assert_array_equal(
            ids, np.arange(summary["leaves"], dtype=np.uint64)
        )
        variants = np.concatenate([g["variants"] for g in detail["groups"]])
        np.testing.assert_array_equal(
            np.bincount(variants, minlength=2), summary["variant_counts"]
        )
        for slot, z in enumerate((0.5, 1.5)):
            axis = plan.axis((slot,))
            np.testing.assert_allclose(axis.origin, [0, 0, z], atol=1e-15)
            np.testing.assert_allclose(axis.frame.T @ axis.frame, np.eye(3), atol=1e-15)
            self.assertAlmostEqual(np.linalg.det(axis.frame), 1)
        for group in detail["groups"]:
            roots = group["origins"] - plan.blades[0].petiole * group["frames"][:, :, 1]
            np.testing.assert_allclose(roots, group["nodes"], atol=5e-16)

    def test_recipe_and_reversed_partial_requests_preserve_all_records(self):
        plan = plant(2**64 - 1)
        restored = PlantPlan.from_recipe(json.loads(json.dumps(plan.recipe())))
        self.assertEqual(plan.identity, restored.identity)
        summary = plan.summary()
        full = plan.expand(summary["axes"], summary["leaves"])
        for path in reversed(tuple(restored.paths())):
            left, right = plan.axis(path), restored.axis(path)
            self.assertEqual(left.id, right.id)
            np.testing.assert_array_equal(left.origin, right.origin)
            np.testing.assert_array_equal(left.frame, right.frame)
            a, b = (
                plan.leaves(path, summary["leaves"]),
                restored.leaves(path, summary["leaves"]),
            )
            if a is not None:
                for name in a:
                    np.testing.assert_array_equal(a[name], b[name])
        self.assertEqual(len(full["axes"]), restored.summary()["axes"])

    def test_different_lengths_in_one_whorl_survive_recipe_replay(self):
        original = plant()
        stem, limb = original.levels
        limb = replace(limb, whorl_size=2, length_scales=(0.48, 0.94))
        plan = replace(original, levels=(stem, limb))
        self.assertEqual(
            plan.axis((0,)).parent_parameter, plan.axis((1,)).parent_parameter
        )
        self.assertEqual(plan.recipe()["version"], "branching-plant-5")
        replay = PlantPlan.from_recipe(json.loads(json.dumps(plan.recipe())))
        self.assertEqual(replay.identity, plan.identity)
        np.testing.assert_allclose(
            [replay.axis((slot,)).length for slot in range(limb.branches)], [0.24, 0.47]
        )
        self.assertLess(replay.slot_leaf_counts[1][0], replay.slot_leaf_counts[1][1])
        for scales in ((0.4,), (0.0, 1.0), (1.1, 1.0), (True, 1.0), (0.001, 0.9)):
            with self.subTest(scales=scales), self.assertRaises(ValueError):
                replace(limb, length_scales=scales)

    def test_shared_states_and_shoot_tables_cannot_be_poisoned(self):
        plan = plant()
        state = plan.axis((0,))
        group = plan.leaves((0,), 100)
        shoot = Shoot().detail(100)
        for array in [state.origin, state.frame, *group.values(), *shoot.values()]:
            with self.assertRaises(ValueError):
                array.setflags(write=True)
        for mapping in (group, shoot):
            with self.assertRaises(TypeError):
                mapping["ids"] = np.zeros(1)
        origin, frame = state.origin.copy(), state.frame.copy()
        owned = replace(state, origin=origin, frame=frame)
        origin[:] = 123
        frame[:] = 0
        np.testing.assert_array_equal(owned.origin, state.origin)
        np.testing.assert_array_equal(owned.frame, state.frame)
        with self.assertRaises(ValueError):
            replace(state, frame=np.diag([1, 1, -1]))

    def test_insufficient_budget_does_no_placement_work(self):
        plan = plant()
        summary = plan.summary()
        with patch.object(PlantPlan, "axis", side_effect=AssertionError("placement")):
            self.assertIsNone(plan.expand(summary["axes"] - 1, summary["leaves"]))
            self.assertIsNone(plan.expand(summary["axes"], summary["leaves"] - 1))
            self.assertIsNone(plan.leaves((0,), 0))
        self.assertFalse(plan._axes or plan._leaves)
        for budget in (True, -1, 100001, 1.5):
            with self.assertRaises(ValueError):
                plan.expand(budget, 100)
            with self.assertRaises(ValueError):
                Shoot().detail(budget)
        large = replace(Shoot(), internode=1e-6)
        self.assertIsNone(large.detail(100000))
        self.assertNotIn("_placements", large.__dict__)

    def test_frames_and_tubes_reject_bad_inputs_and_keep_closed_volume(self):
        for direction, hint in (([0, 0, 0], [0, 0, 1]), ([1, np.nan, 0], [0, 0, 1])):
            with self.assertRaises(ValueError):
                normal_frame(direction, hint)
        np.testing.assert_allclose(
            normal_frame([0, 0, 1], [0, 0, 1]).T @ normal_frame([0, 0, 1], [0, 0, 1]),
            np.eye(3),
        )
        mesh = axis_mesh(2, 0, 0.1, 0.1, 8, 16)
        p = mesh["vertices"][mesh["faces"]]
        volume = np.einsum("ij,ij->i", p[:, 0], np.cross(p[:, 1], p[:, 2])).sum() / 6
        expected = 2 * 16 / 2 * np.sin(2 * np.pi / 16) * 0.1**2
        self.assertAlmostEqual(volume, expected, places=14)
        bark = axis_mesh(2, 0, 0.1, 0.1, 8, 16, bark=True)
        for name, values in mesh.items():
            np.testing.assert_array_equal(values, bark[name])
        self.assertEqual(bark["bark_coordinates"].shape, mesh["vertices"].shape)
        np.testing.assert_allclose(
            np.linalg.norm(bark["bark_coordinates"][:-2, :2], axis=1), 0.1, atol=1e-15
        )
        np.testing.assert_array_equal(bark["bark_radius"], 0.1)
        with self.assertRaises(ValueError):
            axis_mesh(2, 0, 0.1, 0.1, True, 16)
        with self.assertRaises(ValueError):
            PlantPlan.from_recipe(plant().recipe() | {"version": "unknown"})


if __name__ == "__main__":
    unittest.main()
