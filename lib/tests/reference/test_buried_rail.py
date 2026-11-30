import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.buried_rail import plan_buried_rails
from outshine.transport.rail_hardware import RAIL_TOP_ABOVE_BED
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
        [bore] = world.buried_rails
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
