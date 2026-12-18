import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    GroundRoadArm,
)
from outshine.architecture.transport.bridge_junctions import bridge_junctions
from outshine.architecture.transport.bridges import WaterCrossing, pier_positions
from outshine.architecture.transport.road_grade_contacts import (
    APPROACH_SLOPE_SAMPLE_M,
    GRADE_CHANGE_PER_M,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import route_bridge_joints
from outshine.architecture.transport.route_tiles import grid_point
from outshine.architecture.transport.water_bridge_forks import fit_water_bridge_forks
from outshine.architecture.transport.water_span import WaterSpan
from outshine.terrain.ground_surface import (
    at_grade_routes,
    indexed_surface_elevations,
    route_area,
)
from outshine.terrain.lattice import lattice


class WaterBridgeForkTest(unittest.TestCase):
    def test_mapped_water_deck_also_bounds_grade_change_into_both_bank_roads(self):
        road = {"class": "primary", "oneway": 1}
        left, right = (-70, 0), (70, 0)
        axis = shapely.LineString([right, left])
        branches = tuple(shapely.LineString([left, (-150, end)]) for end in (-22, 22))
        east = shapely.LineString([(150, 0), right])
        roads = [(east, road), *((line, road) for line in branches)]
        features = (
            ("transportation", axis, road | {"brunnel": "bridge", "layer": 1}),
            *(("transportation", line, tags) for line, tags in roads),
        )
        footprint = shapely.box(-70, -8, 70, 8)
        span = WaterSpan(np.array(left), np.array([1.0, 0.0]), 140, 0.0, 0.0)
        crossing = WaterCrossing(footprint, span, route_area(axis, 7), 1, outline_id=2)
        domain = shapely.box(-175, -70, 175, 70)
        water = shapely.box(-70, -70, 70, 70)

        def height(points):
            return 4 * np.clip((-70 - points[:, 0]) / 14, 0, 1)

        vertices, _ = lattice(np.arange(-180, 181, 3), np.arange(-75, 76, 3), height)
        fields = at_grade_routes(roads, domain)
        patches, joined = bridge_junctions(
            features, (crossing,), domain, water, fields, vertices, height
        )
        self.assertIs(joined[0], span)
        (bank,) = [patch for patch in patches if patch.footprint.centroid.x < 0]
        elevation = indexed_surface_elevations(
            (bank.mesh.vertices, bank.mesh.triangles)
        )
        step = APPROACH_SLOPE_SAMPLE_M
        for branch in branches:
            points = shapely.get_coordinates(
                shapely.line_interpolate_point(branch, [0, step])
            )
            land = elevation(points)
            self.assertTrue(np.isfinite(land).all())
            self.assertAlmostEqual(land[0], 0.0, places=6)
            self.assertLessEqual(
                abs(land[1] - 2 * land[0]) / step**2, GRADE_CHANGE_PER_M + 1e-7
            )

    def test_mapped_fork_replaces_the_bank_end_and_keeps_the_lower_road(self):
        grid_origin = 1 << 31
        bridge = {"class": "primary", "brunnel": "bridge"}
        road = {"class": "primary"}

        def path(identifier, coordinates, level, directions):
            domain = ("land", level, "bridge", "", False)
            tags = bridge | {"layer": level}
            if directions == (1,):
                tags["oneway"] = 1
            return RoutePath(
                ((14, 0, 0), identifier),
                RouteAttributes(
                    "primary",
                    domain,
                    directions,
                    frozenset({"motor"}),
                    tuple(tags.items()),
                ),
                tuple(
                    RouteNode((grid_origin + x, grid_origin - y), domain)
                    for x, y in coordinates
                ),
            )

        def metric(longitudes, latitudes):
            xy = np.array(
                [
                    grid_point(lon, lat)
                    for lon, lat in zip(
                        np.atleast_1d(longitudes), np.atleast_1d(latitudes), strict=True
                    )
                ]
            )
            return (xy - grid_origin) * [1, -1]

        parent = path(1, [(0, -195), (0, -8)], 2, (1, -1))
        west = path(2, [(0, -8), (-4, 18)], 1, (1,))
        east = path(3, [(4, 18), (0, -8)], 1, (1,))
        paths = (parent, west, east)
        graph = RouteGraph(
            paths, (), (), (), (), bridge_joints=route_bridge_joints(paths)
        )
        tips = (
            shapely.LineString([(-4, 18), (-4, 42)]),
            shapely.LineString([(4, 18), (4, 42)]),
        )
        branches = tuple(
            shapely.LineString([tip.coords[-1], (x, 105)])
            for tip, x in zip(tips, (-27, 27), strict=True)
        )
        lower = shapely.LineString([(-30, 3), (30, 3)])

        def height(points):
            return np.clip((np.asarray(points)[:, 1] - 8) / 9, 0.0, 4.0)

        approaches = {
            (1, tuple(tip.coords[0])): BridgeApproach(
                np.asarray(tip.coords),
                True,
                True,
                road=GroundRoadArm(tip, 3.5, 0.10),
            )
            for tip in tips
        }
        source = SimpleNamespace(
            height=height,
            metric=metric,
            road_bridge_graph=graph,
            road_bridge_context=(approaches, ()),
            viaduct_context=tuple(
                ("transportation", axis, road | {"oneway": 1})
                for axis in (*tips, *branches)
            )
            + (("transportation", lower, {"class": "trunk"}),),
            features=(),
        )
        outline = shapely.box(-10, -195, 10, 18)
        crossing = WaterCrossing(
            outline,
            WaterSpan(np.array([0.0, -195.0]), np.array([0.0, 1.0]), 213, 1.0, 0.0),
            route_area(shapely.LineString([(0, -195), (0, -8)]), 7),
            2,
            outline_id=1,
        )
        water = shapely.box(-60, -205, 60, -32)
        vertices, quads = lattice(
            np.arange(-65, 66, 5), np.arange(-185, 121, 5), height
        )
        (kept,), (feeder,), banks = fit_water_bridge_forks(
            source, (crossing,), vertices, quads, (water,), shapely.Polygon()
        )
        self.assertLess(kept.footprint.area, crossing.footprint.area)
        self.assertTrue(banks)
        self.assertEqual([level for level, _ in feeder.owned_axes[:3]], [2, 1, 1])
        self.assertAlmostEqual(
            feeder.heights(np.array([[0, feeder.joins[-1].centroid.y]]))[0], 1.0
        )
        points = np.array([[x, 3.0] for x in np.linspace(-9.9, 9.9, 31)])
        self.assertGreaterEqual(feeder.soffit(points).min(), 4.8)
        before = tuple(pier_positions(crossing))
        after = tuple(pier_positions(kept))
        self.assertEqual(len(before), len(after))
        for (xy, width, _), (kept_xy, kept_width, _) in zip(before, after, strict=True):
            np.testing.assert_array_equal(kept_xy, xy)
            self.assertEqual(kept_width, width)


if __name__ == "__main__":
    unittest.main()
