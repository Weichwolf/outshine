import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.stair_continuations import stair_continuations
from outshine.architecture.transport.stairs import fit_stairway
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.geometry import LineString, box

from lib.tests.fixtures.infrastructure.stair_review import stair_profile


def grade(xy):
    return np.minimum(xy[:, 0], 13) * 0.28


def walk(points, **tags):
    return (
        "transportation",
        LineString(points),
        {"class": "path", "subclass": "footway", **tags},
    )


class StairContinuationTests(unittest.TestCase):
    def test_landing_opens_onto_the_side_walk_in_both_directions(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                axis = [(-6, 0), (0, 0)]
                approach = [(0, 0), (13, 0), (21, 0)]
                features = [
                    walk(axis[::-1] if reverse else axis, subclass="steps"),
                    walk(approach[::-1] if reverse else approach),
                    walk([(13, 6), (13, 0)]),
                ]
                source = SimpleNamespace(
                    lon=0.0,
                    lat=0.0,
                    metres=np.full(2, 111000.0),
                    datum=0.0,
                    height=grade,
                    features=features,
                )
                scene = assemble(source, 26, water_plan=(), viaducts=())
                (extension,) = scene.architecture.stair_extensions
                self.assertGreater(extension.length, 13)
                profile = stair_profile(scene, features[0][1], ("sidewalk", "paving"))
                full = profile["extended_axis"]
                self.assertEqual(full["status"], "treads and risers verified")
                self.assertGreater(full["risers"], profile["risers"] + 16)
                self.assertFalse(full["obstructions"])
                self.assertLessEqual(max(full["flights"]), 16)
                # Side guards must leave the opening usable in both directions.
                floor = np.array(
                    [
                        [12.6, 0, 3.64],
                        [13.4, 0, 3.64],
                        [13.4, 3.6, 3.64],
                        [12.6, 3.6, 3.64],
                    ]
                )
                sweep = ClearanceCut(floor[[[0, 1, 2], [0, 2, 3]]], 2.1)
                iron, triangles = scene["painted iron"]
                self.assertFalse(
                    sweep.intersects_surface(np.asarray(iron), np.asarray(triangles))
                )
                for x in np.linspace(12.6, 13.4, 5):
                    levels = []
                    for y in np.linspace(0, 4, 81):
                        z = support_height(scene["sidewalk"], (x, y))
                        self.assertTrue(len(z))
                        levels.append(z.max())
                    np.testing.assert_allclose(levels[:18], 3.64, atol=1e-5)
                    self.assertLess(np.max(np.abs(np.diff(levels))) / 0.05, 0.12)

    def test_skew_landing_preserves_the_incoming_stride(self):
        stair = fit_stairway(LineString([(-6, 0), (0, 0)]), 1.2, grade)
        for y in (-12, 12):
            [(flight, _, _)] = stair_continuations(
                [walk([(0, 0), (20, y)])],
                [stair],
                box(-8, -20, 24, 20),
                [stair.footprint],
                LineString(),
                (),
                grade,
            )
            landing = shapely.union_all(
                flight.treads[flight.heights == flight.heights[0]]
            )
            self.assertTrue(landing.covers(box(0, -0.4, 0.8, 0.4)))
            self.assertAlmostEqual(flight.heights[0], stair.heights[-1])

    def test_keep_reserved_and_ineligible_walks_unchanged(self):
        stair = fit_stairway(LineString([(-6, 0), (0, 0)]), 1.8, grade)
        route = walk([(0, 0), (21, 0)])

        unjoined = LineString()

        def plan(features, *, blocked=(), joined=unjoined, replaced=(), height=grade):
            return list(
                stair_continuations(
                    features,
                    [stair],
                    box(-9, -8, 24, 8),
                    [stair.footprint, *blocked],
                    joined,
                    replaced,
                    height,
                )
            )

        self.assertEqual(len(plan([route])), 1)
        self.assertFalse(plan([route], blocked=[box(7, -1, 9, 1)]))
        self.assertFalse(plan([route], joined=LineString(stair.ports[1].edge)))
        self.assertFalse(plan([route], replaced={shapely.normalize(route[1])}))
        self.assertFalse(plan([route], height=lambda xy: 0.05 * xy[:, 0]))
        self.assertFalse(plan([route], height=lambda xy: 0.28 * xy[:, 0]))
        self.assertFalse(plan([route, walk([(0, 0), (0, 6)])]))
        self.assertFalse(plan([route, walk([(6, -6), (6, 6)])]))
        self.assertFalse(
            plan([walk([(0, 0), (13, 0), (21, 0)]), walk([(13, 0), (13, 1)])])
        )
        for props in (
            {"wheelchair": "yes"},
            {"bicycle": "designated"},
            {"access": "private"},
            {"brunnel": "bridge"},
        ):
            self.assertFalse(plan([walk(route[1].coords, **props)]))
