import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.buried_rail import plan_buried_rails
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def track(axis, bed, *, way=1, split=False):
    tags = {
        "railway": "subway",
        "tunnel": "yes",
        "layer": "-2",
        "gauge": "1435",
        "oneway": "yes",
    }
    return {
        "ways": (
            [
                {"id": way, "nodes": [0, 1], "tags": tags},
                {"id": way + 1, "nodes": [1, 2], "tags": tags},
            ]
            if split
            else [{"id": way, "nodes": list(range(len(axis))), "tags": tags}]
        ),
        "nodes": {str(i): [y, x] for i, (x, y) in enumerate(axis)},
        "bed_elevation_m": bed,
        "width_m": 4.4,
        "side_m": 2.55,
        "arch_rise_m": 1.8,
        "lining": "cast iron",
    }


def metric(lon, lat):
    return np.column_stack((lon, lat))


def _platform(side):
    return {
        "stop": {
            "id": 1,
            "tags": {
                "public_transport": "stop_position",
                "railway": "stop",
                "level": "-2",
            },
        },
        "side": side,
        "length_m": 20,
        "width_m": 5,
        "edge_from_running_m": 0.705,
        "above_rail_m": 0.725,
        "headroom_m": 2.6,
        "transition_m": 4,
        "tactile": True,
    }


def _concourse():
    return {
        "former_edge": {
            "id": 45,
            "nodes": [71, 72],
            "tags": {"railway": "platform_edge", "layer": "-2"},
        },
        "nodes": {"71": [-21, -18], "72": [-21, 18]},
        "level": "-2",
        "width_m": 4.0,
        "mouth_width_m": 3.0,
        "headroom_m": 2.55,
        "mouth_fractions": [0.25, 0.75],
    }


class BuriedRailTest(unittest.TestCase):
    def test_join_and_gauge_survive_world_crop_beneath_intact_terrain(self):
        record = track([(-32, 0), (0, 0), (32, 0)], 9, split=True)
        for way in record["ways"]:
            way["tags"]["electrified"] = "4th_rail"
        record["conductors"] = {
            "side": "left",
            "outer_offset_m": 0.406,
            "center_top_m": 0.038,
            "outer_top_m": 0.075,
        }
        source = SimpleNamespace(
            features=(),
            height=lambda xy: np.zeros(len(xy)),
            metric=metric,
            datum=20.0,
            buried_rails=(record,),
        )
        world = assemble(source, 25)
        [bore] = world.architecture.buried_rails
        self.assertEqual((bore.ways, bore.direction), ((1, 2), 1))
        x = np.linspace(-24.99, 24.99, 122)
        centre = np.c_[x, np.zeros_like(x)]
        support = indexed_surface_elevations(world["rail ballast"])
        np.testing.assert_allclose(support(centre), -11)
        rail_elevation = indexed_surface_elevations(world["rail head"])
        for side in (-1, 1):
            inner_head = side * (bore.gauge_m / 2 + 0.001)
            inside_gauge = side * (bore.gauge_m / 2 - 0.001)
            np.testing.assert_allclose(
                rail_elevation(np.c_[x, np.full_like(x, inner_head)]),
                -11 + RAIL_TOP_ABOVE_BED,
            )
            feet = rail_elevation(np.c_[x, np.full_like(x, inside_gauge)])
            self.assertLess(feet.max(), -11 + RAIL_TOP_ABOVE_BED - 0.05)
        lining = indexed_surface_elevations(world["tunnel cast iron"])
        np.testing.assert_allclose(lining(centre), bore.crown)
        conductors = indexed_surface_elevations(world["conductor rail"])
        np.testing.assert_allclose(conductors(centre), -11 + RAIL_TOP_ABOVE_BED + 0.038)
        np.testing.assert_allclose(
            conductors(np.c_[x, np.full_like(x, bore.gauge_m / 2 + 0.406)]),
            -11 + RAIL_TOP_ABOVE_BED + 0.075,
        )
        terrain = indexed_surface_elevations(world["ground"])
        np.testing.assert_allclose(terrain(centre), 0)
        for _, vertices, _ in bore.products:
            self.assertLessEqual(abs(vertices[:, :2]).max(), 25)

    def test_rejects_false_joint_and_clashing_crossing(self):
        straight = [(-32, 0), (0, 0), (32, 0)]
        disconnected = track(straight, -12, split=True)
        disconnected["nodes"]["3"] = [0, 0]
        disconnected["ways"][1]["nodes"][0] = 3
        east_west = track(straight, -12)
        north_south = track([(0, -32), (0, 32)], -13, way=3)
        extent = shapely.box(-25, -25, 25, 25)
        flat = SimpleNamespace(minimum=lambda _area: 0)
        self.assertFalse(plan_buried_rails((disconnected,), metric, 0, extent, flat))
        self.assertFalse(
            plan_buried_rails((east_west, north_south), metric, 0, extent, flat)
        )
        north_south["bed_elevation_m"] = -19
        self.assertEqual(
            len(plan_buried_rails((east_west, north_south), metric, 0, extent, flat)),
            2,
        )
        shallow = SimpleNamespace(minimum=lambda _area: -7)
        self.assertFalse(plan_buried_rails((east_west,), metric, 0, extent, shallow))

    def test_side_platform_joins_its_enlargement_without_changing_the_tracks(self):
        record = track([(-45, 0), (0, 0), (45, 0)], -10)
        profile, concourse = _platform("right"), _concourse()
        source = SimpleNamespace(
            features=(),
            height=lambda xy: np.zeros(len(xy)),
            metric=metric,
            datum=0,
            buried_rails=(record | {"platform": profile, "concourse": concourse},),
        )
        world = assemble(source, 25)
        [bore] = world.architecture.buried_rails
        platform = bore.platform
        self.assertEqual((platform.start, platform.end), (35.0, 55.0))
        self.assertAlmostEqual(platform.edge - bore.gauge_m / 2, 0.705)
        edge_y = -platform.edge
        x = np.linspace(-9.99, 9.99, 117)
        nosing = indexed_surface_elevations(world["platform nosing"])
        np.testing.assert_allclose(
            nosing(np.c_[x, np.full_like(x, edge_y - 0.05)]), platform.top
        )
        self.assertTrue(np.isneginf(nosing([[10.01, edge_y - 0.05]])).all())
        walkway = indexed_surface_elevations(world["station terrazzo"])
        sidewall = np.c_[x, np.full_like(x, edge_y - 4.99)]
        np.testing.assert_allclose(walkway(sidewall), platform.top)
        lining = indexed_surface_elevations(world["station wall panel"])
        self.assertGreaterEqual(
            lining(sidewall).min() - platform.top, platform.headroom - 1e-6
        )
        rail_height = indexed_surface_elevations(world["rail head"])
        x = np.linspace(-24.9, 24.9, 125)
        np.testing.assert_allclose(
            rail_height(np.c_[x, np.full_like(x, bore.gauge_m / 2 + 0.036)]),
            bore.bed + RAIL_TOP_ABOVE_BED,
        )
        self.assertEqual(len(bore.concourse.links), 2)
        for start, end, _ in bore.concourse.links:
            a, b = start.mean(axis=0), end.mean(axis=0)
            route = np.linspace(a + [0, 0.5], b - [0, 0.5], 101)
            np.testing.assert_allclose(walkway(route), platform.top)
            ceiling = indexed_surface_elevations(world["station passage ceiling"])
            np.testing.assert_allclose(ceiling(route[15:]), platform.top + 2.55)
        vertices, faces = [
            (xyz, indices)
            for name, xyz, indices in bore.products
            if name == "station wall panel"
        ][-1]
        walls = vertices[faces]
        normals = np.cross(walls[:, 1] - walls[:, 0], walls[:, 2] - walls[:, 0])
        size = np.linalg.norm(normals, axis=1)
        self.assertGreater(np.count_nonzero(size > 1e-8), 10)
        step = normals[size > 1e-8, :2] / size[size > 1e-8, None]
        inside = walls[size > 1e-8, :, :2].mean(axis=1) + step * 1e-5
        self.assertTrue(shapely.contains_xy(bore.concourse.footprint, *inside.T).all())
        wall_plan = shapely.convex_hull(shapely.multipoints(walls[:, :, :2]))
        for start, end, _ in bore.concourse.links:
            a, b = start.mean(axis=0), end.mean(axis=0)
            mid = (a + b) / 2
            cross = np.array([3.0, 0.0])
            section = shapely.LineString([mid - cross, mid + cross])
            hits = shapely.get_coordinates(
                shapely.intersection(section, shapely.union_all(wall_plan))
            )
            np.testing.assert_allclose(np.sort(hits[:, 0]), mid[0] + [-1.5, 1.5])
        self.assertTrue(np.isneginf(walkway([[0, -11]])).all())
        concourse["level"] = "-3"
        [no_gallery] = assemble(source, 25).architecture.buried_rails
        self.assertIsNone(no_gallery.concourse)
        self.assertEqual(no_gallery.platform, platform)
        profile["stop"]["id"] = 8
        [unmarked] = assemble(source, 25).architecture.buried_rails
        self.assertIsNone(unmarked.platform)
        self.assertEqual(unmarked.axis, bore.axis)

    def test_mapped_transfer_joins_two_rail_spaces_and_respects_a_conflict(self):
        south = track([(-45, 0), (0, 0), (45, 0)], -10)
        south.update(platform=_platform("right"), concourse=_concourse())
        north = track([(-45, -33), (0, -33), (45, -33)], -10, way=21)
        north["nodes"].update({"61": [-31.25, -11], "62": [-31.25, 11]})
        north["platform"] = _platform("left") | {
            "width_m": 2.8,
            "edge": {
                "nodes": [61, 62],
                "tags": {"railway": "platform_edge", "layer": "-2"},
            },
        }
        north["transfer"] = {
            "concourse_edge": 45,
            "level": "-2",
            "mouth_width_m": 2.6,
            "headroom_m": 2.5,
            "nodes": {"81": [-30, 0], "82": [-21, 0]},
            "ways": [
                {
                    "id": 48,
                    "nodes": [81, 82],
                    "tags": {"highway": "footway", "level": "-2", "indoor": "yes"},
                }
            ],
        }
        source = SimpleNamespace(
            features=(),
            height=lambda xy: np.zeros(len(xy)),
            metric=metric,
            datum=0,
            buried_rails=(north, south),
        )
        world = assemble(source, 40)
        a, b = world.architecture.buried_rails
        self.assertEqual(a.platform.end - a.platform.start, 22)
        self.assertEqual(a.platform.top, b.concourse.floor)
        [passage] = a.passages
        self.assertEqual(passage.way, 48)
        floor = indexed_surface_elevations(world["station terrazzo"])
        y = np.linspace(-29.1, -20.1, 161)
        np.testing.assert_allclose(floor(np.c_[0 * y, y]), a.platform.top)
        flat = SimpleNamespace(minimum=lambda _area: 0)
        conflict = [(shapely.box(-0.4, -26, 0.4, -25), -9.0, -5.0)]
        fitted = plan_buried_rails(
            source.buried_rails,
            metric,
            0,
            shapely.box(-40, -40, 40, 40),
            flat,
            occupied=conflict,
        )
        self.assertEqual(len(fitted), 2)
        self.assertFalse(fitted[0].passages)
        self.assertIsNotNone(fitted[1].concourse)
