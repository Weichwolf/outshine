import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def scene(reverse=False, gap=0.12, obstacle=False, rise=0.0):
    def path(xy, kind="footway", **tags):
        return (
            "transportation",
            shapely.LineString(xy[::-1] if reverse else xy),
            {"class": "path", "subclass": kind, **tags},
        )

    features = [
        (
            "transportation",
            shapely.LineString([(-48, 0), (48, 0)]),
            {"class": "rail", "subclass": "rail"},
        ),
        (
            "transportation",
            shapely.box(-36, 1.72, 36, 10),
            {"class": "path", "subclass": "platform"},
        ),
        path([(-2, 8), (-2, 6), (0, 6)]),
        path([(0, 6), (12, 6)], "steps"),
        path([(12, 6), (19 - gap, 6)], level=-1),
        path([(19, 2), (19, 17)], level=-1, brunnel="tunnel", indoor=1),
        path([(14, 12), (24, 12)], level=-1),
    ]
    if obstacle:
        features.append(path([(11, 11), (23, 11)]))

    def height(xy):
        x, y = xy.T
        return 0.012 * x + 1.7 * np.clip(5 - y, 0, 2) + rise * np.clip(y - 10, 0, 2)

    return assemble(SimpleNamespace(datum=0.0, height=height, features=features), 48)


class PlatformPassageTest(unittest.TestCase):
    def test_stair_turn_and_outdoor_mouth_share_a_walk(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                world = scene(reverse)
                (plan,) = world.architecture.platform_passages
                (stair,) = world.architecture.platform_descents
                self.assertEqual(len(plan.luminaires), 4)
                np.testing.assert_allclose(
                    plan.axis.coords, [[12, 6], [19, 6], [19, 12]]
                )
                station = shapely.get_coordinates(
                    shapely.line_interpolate_point(
                        plan.axis, np.linspace(0.001, 12.999, 301)
                    )
                )
                floor = indexed_surface_elevations(world["station terrazzo"])(station)
                self.assertTrue(np.isfinite(floor).all())
                self.assertAlmostEqual(floor[0], stair.ports[0].elevation, places=4)
                self.assertLess(np.max(abs(np.diff(floor))), 0.004)
                mouth = np.column_stack(
                    (np.linspace(18.25, 19.75, 11), np.full(11, 12.0))
                )
                outside = indexed_surface_elevations(world["ground"])(
                    mouth + [0, 0.001]
                )
                inside = indexed_surface_elevations(world["station terrazzo"])(
                    mouth - [0, 0.001]
                )
                np.testing.assert_allclose(outside, inside, atol=0.001)
                roof = indexed_surface_elevations(world["paving"])(np.array([[19, 9]]))
                self.assertGreater(roof[0], plan.ceiling)
                # Sweep the inner walk around the bend, including the platform rim.
                area = plan.axis.buffer(0.6, cap_style="flat").buffer(-0.001)
                triangles = shapely.get_coordinates(
                    shapely.constrained_delaunay_triangles(area)
                ).reshape(-1, 4, 2)[:, :3]
                base = np.dstack(
                    (triangles, np.full(triangles.shape[:2], floor.max() + 0.02))
                )
                clearance = ClearanceCut(base, 2.10)
                for material, (vertices, faces) in world.items():
                    self.assertFalse(
                        clearance.intersects_surface(vertices, faces), material
                    )

    def test_rejects_a_missing_connection_blocked_exit_or_excessive_rise(self):
        for options in ({"gap": 0.8}, {"obstacle": True}, {"rise": 1.0}):
            with self.subTest(options=options):
                world = scene(**options)
                self.assertEqual(len(world.architecture.platform_descents), 1)
                self.assertFalse(world.architecture.platform_passages)
                self.assertNotIn("station terrazzo", world)
