from datetime import UTC, datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.vegetation.plants.carpobrotus import acinaciformis
from outshine.vegetation.plants.dimorphotheca import pluvialis
from outshine.vegetation.saldanha_strandveld import COMMUNITIES, Strandveld


class StrandveldTest(TestCase):
    def test_flower_heads_keep_their_positions_across_detail_levels(self):
        for recipe, centre in ((acinaciformis, acinaciformis.CENTRE), (pluvialis, pluvialis.DISC)):
            for variant in range(3):
                with self.subTest(recipe=recipe.__name__, variant=variant):
                    simplified, detailed = (recipe.template(variant, detail) for detail in (False, True))
                    np.testing.assert_array_equal(simplified[1][centre][0], detailed[1][centre][0])
                    full = np.concatenate([v for v, _ in detailed[0].values()])
                    dense = np.concatenate([v for v, _ in detailed[1].values()])
                    self.assertGreater(dense[:, 2].max(), full[:, 2].max())
                    self.assertLess(dense[:, 2].max(), 0.40)

    def test_mapped_open_ground_and_cape_native_range_gate_cover(self):
        source = SimpleNamespace(lat=-33.1, lon=18.0, metres=np.array([93_000, 111_000]))
        points = np.array(((0.0, 0.0), (4.0, 0.0), (8.0, 0.0), (12.0, 0.0)))
        lon = source.lon + points[:, 0] / source.metres[0]
        atlas = SimpleNamespace(
            community_indices={COMMUNITIES[0]: 1},
            contains_communities=lambda bounds, codes: codes == COMMUNITIES,
            community_mask=lambda latitude, longitude, communities: longitude < lon[3],
            native_mask=lambda latitude, longitude, taxon, **kwargs: longitude < lon[1],
        )
        cover = SimpleNamespace(
            atlas=atlas,
            source=source,
            coordinates=lambda xy: (np.array([source.lon, source.lat]) + xy / source.metres).T,
            land_cells=lambda xy, **kwargs: (np.where(xy[:, 0] == 8, 90, 30), np.full(len(xy), 89)),
        )
        spring = Strandveld.from_scene(cover, points[0], datetime(2015, 9, 3, tzinfo=UTC))
        summer = Strandveld.from_scene(cover, points[0], datetime(2016, 1, 15, tzinfo=UTC))
        patches = spring.patches(points, 2226)
        self.assertGreater(patches[0, 1], 0)
        np.testing.assert_array_equal(patches[1:], 0)
        np.testing.assert_array_equal(summer.patches(points, 2226)[:, 0], patches[:, 0])
        np.testing.assert_array_equal(summer.patches(points, 2226)[:, 1], 0)
        np.testing.assert_array_equal(spring.flowering(0), 0)
        np.testing.assert_array_equal(spring.flowering(0.76), 1)
        np.testing.assert_array_equal(summer.flowering(0.76), 0)

    def test_rooted_mats_leave_the_solved_road_and_its_clearance_free(self):
        def mesh(left, right, height):
            vertices = [(x, y, height) for x in (left, right) for y in (-3, 3)]
            return vertices, ((0, 2, 1), (1, 2, 3))

        surface = {"ground": mesh(-4, 4, 2), "road": mesh(0, 1, 2.03)}
        points = np.array(((-2.0, 0.0), (0.5, 0.0), (1.06, 0.0)))
        marks = np.tile((0.05, 0.27, 0.10), (len(points), 1))
        cover = SimpleNamespace(source=None, exclusion=None)
        plot = Strandveld(cover, 9.1)
        with (
            patch("outshine.vegetation.saldanha_strandveld.tile_sites", return_value=[(points, marks)]),
            patch.object(Strandveld, "patches", return_value=np.tile((0.60, 0), (len(points), 1))),
        ):
            batches = list(plot.batches(surface, np.array([0, 0, 3.5]), 2226, 0.8))
        self.assertIn(acinaciformis.RAY, {name for name, _, _ in batches})
        for _, vertices, _ in batches:
            self.assertTrue(np.all(vertices[:, 0] < -1.0))
            self.assertGreater(vertices[:, 2].min(), 1.98)
