"""A retained crossing must match the current ground, traffic and access."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport import heights
from outshine.world import crossing_contacts
from outshine.world.mesh import assemble


class CrossingCacheTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        self.grade = 0.05
        self.road = {"class": "minor", "surface": "paved", "id": 11}
        self.source = SimpleNamespace(
            partition_cache=self.cache,
            height=lambda xy: self.grade * xy[:, 0] - 0.01 * xy[:, 1],
            features=[
                ("transportation", shapely.LineString([(-30, 0), (30, 0)]), self.road),
                (
                    "transportation",
                    shapely.LineString([(0, -12), (0, 12)]),
                    {"class": "path", "subclass": "footway", "footway": "crossing"},
                ),
            ],
        )

    def draw(self):
        return assemble(self.source, 25)

    def compare(self, first, second):
        self.assertEqual(first.architecture.ground_crosswalks, second.architecture.ground_crosswalks)
        self.assertEqual(first.support.ground_pavement_faces, second.support.ground_pavement_faces)
        self.assertEqual(list(first), list(second))
        for name in first:
            for a, b in zip(first[name], second[name], strict=True):
                np.testing.assert_array_equal(a, b, strict=True)

    def test_reuse_and_invalidation(self):
        with patch.object(crossing_contacts, "store_crossings", wraps=crossing_contacts.store_crossings) as save:
            first = self.draw()
        path = save.call_args.args[0]
        self.assertTrue(path.is_file())
        self.assertGreater(first.architecture.ground_crosswalks[0].profile_change_m, 0)
        with patch.object(crossing_contacts, "_fit_crossings", side_effect=AssertionError):
            self.compare(first, self.draw())
        path.write_bytes(b"truncated")
        with patch.object(crossing_contacts, "_fit_crossings", wraps=crossing_contacts._fit_crossings) as fit:
            self.compare(first, self.draw())
            self.assertEqual(fit.call_count, 1)
            self.road["maxspeed"] = "20"
            self.draw()
            self.assertEqual(fit.call_count, 2)
            self.grade = 0.047
            changed = self.draw()
            self.assertEqual(fit.call_count, 3)
        self.source.partition_cache = None
        self.compare(changed, self.draw())

    def test_interrupted_search_is_not_retained(self):
        original = crossing_contacts._fit_crossings

        def interrupted(*args):
            with patch("scipy.optimize.linprog", return_value=SimpleNamespace(status=1)):
                heights.grade_linprog(np.zeros(1))
            return original(*args)

        with (
            patch.object(crossing_contacts, "_fit_crossings", side_effect=interrupted),
            patch.object(crossing_contacts, "store_crossings", side_effect=AssertionError),
        ):
            first = self.draw()
        self.assertIsNone(heights.fit_timeout.get())
        with patch.object(crossing_contacts, "_fit_crossings", wraps=original) as fit:
            self.compare(first, self.draw())
            fit.assert_called_once()

    def test_crossing_key_tracks_water_access_reservations_and_rail_heights(self):
        with patch.object(crossing_contacts, "crossing_key", wraps=crossing_contacts.crossing_key) as key:
            self.draw()
        args = list(key.call_args.args)
        crossings, _, _, _, meshes, _, _, reserved, _, plinths = args
        initial = crossing_contacts.crossing_key(*args)
        self.assertIsNotNone(initial)
        args[7] = reserved.union(shapely.box(1, 2, 3, 4))
        self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        args[7] = reserved
        args[8] = {crossings[0].source}
        self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        args[8] = set()
        with patch.object(plinths, "water", shapely.box(-5, -5, -3, 5)):
            self.assertNotEqual(initial, crossing_contacts.crossing_key(*args))
        rail = np.array([[0., 0., 0.], [0., 1., 0.], [1., 0., 0.]])
        meshes["tram slab"] = rail, np.array([[0, 1, 2]])
        prior = crossing_contacts.crossing_key(*args)
        rail[1, 2] = 0.01
        self.assertNotEqual(prior, crossing_contacts.crossing_key(*args))
