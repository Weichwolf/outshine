import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.crossing_turnouts import mapped_layouts
from outshine.architecture.transport.level_crossings import (
    PREFERRED_HALF_BED_M,
    CrossingRequest,
    _light_rail_beds,
    _track_approaches,
    plan_level_crossings,
)
from outshine.architecture.transport.rail_crossing_surface import TRACK_LIFT_M
from outshine.architecture.transport.rail_hardware import RailRecipe
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.rail_turnouts import ALIGNMENT_ALLOWANCE_M
from outshine.architecture.transport.rail_vehicle import passenger_clearance
from outshine.architecture.transport.road_tunnels import LINING_DEPTH, TerrainTunnel
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    RAIL_HEAD_SPACING_M,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import at_grade_width, indexed_surface_elevations
from outshine.terrain.lattice import terrain_grid
from outshine.world.mesh import assemble
from outshine.world.view import support_height

from lib.tests.fixtures.infrastructure.grade_certificates import audit_ties
from lib.tests.fixtures.infrastructure.rail_vehicle import crossing_vehicle_floor
from lib.tests.reference.test_route_graph import WEST, layer, way


def crossing_source(
    shared_vertex,
    tracks=(64,),
    *,
    light_rail=False,
    road_class="secondary",
    road_tags=None,
    road_nodes=None,
    approach_offset=0,
    rail_offset=0,
    walk_x=None,
    walk_links=None,
    second_walk=None,
    height=None,
    journey=None,
    siding=False,
    second_road=None,
    spur=False,
    fork=False,
    yard=False,
    split_approach=False,
):
    road = {"class": road_class, "surface": "paved"} | (road_tags or {})
    rail = {"class": "rail", "subclass": "rail"}
    if light_rail:
        rail = {"class": "transit", "subclass": "light_rail"}
    joins = ((64, y) for y in tracks) if shared_vertex else ()
    road_points = [(64 - approach_offset, 6), *joins, (64 + approach_offset, 122)]
    ways = [
        way(1, road_nodes or road_points, road),
        *(
            way(i, [(6, y), (64, y), (122, y + rail_offset)], rail)
            for i, y in enumerate(tracks, 2)
        ),
    ]
    if walk_links:
        ways[:1] = [
            way(20 + i, [(64, start), (64, end)], road | tags)
            for i, (start, end, tags) in enumerate(walk_links)
        ]
    if walk_x is not None:
        ways.append(
            way(
                9,
                [(walk_x, 6), (walk_x, 122)],
                {"class": "path", "subclass": "footway"},
            )
        )
    if siding:
        ways[1:] = [
            way(2, [(12, 64), (38, 64), (64, 64), (122, 64)], rail),
            way(3, [(38, 64), (12, 72)], rail | {"service": "siding"}),
        ]
    if second_road:
        ways[1:] = [
            way(2, [(39, 64), (64, 64), (122, 64)], rail),
            way(3, [(0, 72), (55, 60)] if spur else [(0, 68), (78, 59)], rail),
            way(4, [(20, 6), (20, 122)], road | {"class": second_road}),
        ]
    if fork:
        ways[1] = way(2, [(39, 64), (64, 64), (84, 64), (122, 64)], rail)
        ways.append(way(5, [(84, 64), (128, 51)], rail))
    if second_walk is not None:
        ways.extend(
            way(30 + i, [(second_walk, a), (second_walk, b)], road)
            for i, (a, b) in enumerate(((6, 62), (66, 62), (66, 122)))
        )
    if yard:
        ways = [
            way(1, [(64, 6), (64, 68), (96, 73)], road),
            way(2, [(35, 64), (122, 64)], rail),
            way(3, [(0, 72), (55, 60)], rail),
        ]
    if split_approach:
        ways = [
            way(1, [(64, 6), (64, 59), (64, 64), (64, 122)], road),
            way(2, [(10, 78), (19, 64), (64, 64), (122, 64)], rail),
            way(3, [(19, 64), (64, 59), (122, 52)], rail),
        ]
    tile_size = WORLD_CELLS >> WEST[0]
    origin = (np.array(WEST[1:]) + 0.5) * tile_size

    def project(longitude, latitude):
        grid = np.array(
            [grid_point(lon, lat) for lon, lat in zip(longitude, latitude, strict=True)]
        )
        return (grid - origin) * (128 / tile_size) * [1, -1]

    graph = route_graph({WEST: layer(*ways, extent=128)})
    courses = tuple(surface_rail_courses(graph, project, kind=rail["class"]))
    source = SimpleNamespace(
        height=height or (lambda xy: np.zeros(len(xy))),
        metric=project,
        rail_route=journey,
        transport_graph=graph,
        surface_rail_courses=courses,
        surface_rail_lines=tuple(line for _, line in courses),
        features=[
            (
                "transportation",
                shapely.LineString(
                    (np.asarray(item["geometry"]["coordinates"]) - 64) * [1, -1]
                ),
                item["properties"],
            )
            for item in ways
        ],
    )
    return source


def crossing_world(*args, **kwargs):
    return assemble(crossing_source(*args, **kwargs), 60)


def second_crossing_head():
    slope = 9 / 78
    offset = RAIL_HEAD_SPACING_M / 2 * np.hypot(1, slope)
    return (-44, -4 + 20 * slope + offset)


class LevelCrossingTest(unittest.TestCase):
    def test_linked_crossings_keep_the_bed_above_a_buried_road(self):
        self.check_buried_road(32, (64,))

    def test_only_crossing_on_parallel_tracks_above_a_buried_road(self):
        self.check_buried_road(0, (60, 68))

    def test_blocked_crossing_leaves_terrain_untouched(self):
        self.check_buried_road(0, (64,), portal=True, feasible=False)
        self.check_buried_road(0, (64,), floor=-1.0, feasible=False)

    def check_buried_road(self, x, tracks, *, floor=-4.4, portal=False, feasible=True):
        source = crossing_source(True, tracks=tracks, walk_x=64 + x if x else None)
        roads = {
            "road": shapely.box(-3, -60, 3, 60),
            "sidewalk": shapely.box(31, -60, 33, 60) if x else shapely.Polygon(),
            "paving": shapely.Polygon(),
        }
        points = np.array([[(x - 4, y, floor), (x + 4, y, floor)] for y in (-22, 22)])
        tunnel = TerrainTunnel(
            shapely.box(x - 4, -22, x + 4, 22),
            shapely.box(x - 4, -22, x + 4, 4) if portal else shapely.Polygon(),
            points,
            np.array([[0, 1, 2], [1, 3, 2]]),
            (0, 1),
            4.0,
        )
        vertices, quads = terrain_grid(source, 60)
        before = vertices.copy()
        gaps = {}
        crossings = plan_level_crossings(
            source.transport_graph,
            source.metric,
            source.surface_rail_courses,
            shapely.box(-60, -60, 60, 60),
            roads,
            [],
            vertices,
            quads,
            tunnels=(tunnel,),
            gaps=gaps,
        )
        if not feasible:
            self.assertEqual(gaps, {(0, 0): "unfitted_approach"})
            self.assertFalse(crossings)
            np.testing.assert_array_equal(before, vertices)
            return
        self.assertFalse(gaps)
        (crossing,) = crossings
        self.assertEqual(len(crossing.axes), len(tracks))
        self.assertTrue(all(axis.length > 110 for axis in crossing.axes))
        rail = indexed_surface_elevations(
            (crossing.surface.vertices, crossing.surface.triangles)
        )
        z = rail(
            np.array(
                [[u, 64 - y] for u in np.linspace(x - 4, x + 4, 41) for y in tracks]
            )
        )
        self.assertGreaterEqual(
            z.min() - TRACK_LIFT_M, floor + tunnel.clearance + LINING_DEPTH - 1e-7
        )

    def test_crossing_banks_meet_rolling_ground_along_both_approaches(self):
        world = crossing_world(
            True,
            height=lambda xy: (
                0.02 * xy[:, 0] + 0.035 * xy[:, 1] + 0.2 * np.sin(xy[:, 0] / 6)
            ),
        )
        ground = indexed_surface_elevations(world["ground"])
        ballast = indexed_surface_elevations(world["rail ballast"])
        x = np.r_[-48:-10:0.1, 10:48:0.1]
        for side in (-1, 1):
            rim = np.column_stack((x, np.full_like(x, side * PREFERRED_HALF_BED_M)))
            offset = np.array([0, side * 0.0001])
            outer, inner = ground(rim + offset), ballast(rim - offset)
            self.assertTrue(np.isfinite(outer).all() and np.isfinite(inner).all())
            np.testing.assert_allclose(outer, inner, atol=0.0001)

    def test_train_crosses_a_street_then_a_walk_on_the_same_grade(self):
        self.check_street_and_walk(True, "minor", 32)

    def test_close_walk_and_street_share_the_crossing_approach(self):
        self.check_street_and_walk(False, "secondary", 12)
        self.check_street_and_walk(False, "secondary", -12)

    def test_walk_can_turn_parallel_after_clearing_the_track(self):
        world = crossing_world(
            False,
            road_class="path",
            road_tags={"subclass": "footway"},
            road_nodes=[(64, 6), (64, 68), (88, 68)],
        )
        self.assertFalse(world.architecture.level_crossing_gaps)
        self.assertIn("tram flangeway", world)
        self.assertTrue(len(support_height(world["sidewalk"], (8, -4))))

    def test_through_track_rounds_the_shared_road_node_between_fixed_ends(self):
        for offset in (-6, 6):
            source = crossing_source(True, rail_offset=offset)
            vertices, quads = terrain_grid(source, 60)
            (panel,) = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.box(-4, -60, 4, 60),
                    "sidewalk": shapely.Polygon(),
                    "paving": shapely.Polygon(),
                },
                [],
                vertices,
                quads,
            )
            (axis,) = panel.axes
            xy = np.asarray(axis.coords)
            self.assertLess(xy[0, 0], -57)
            self.assertGreater(xy[-1, 0], 57)
            np.testing.assert_allclose(xy[:2, 1], 0, atol=1e-5)
            np.testing.assert_allclose(xy[-2:, 1], -offset * xy[-2:, 0] / 58, atol=1e-5)
            headings = np.unwrap(np.arctan2(*np.diff(xy, axis=0).T[::-1]))
            self.assertLess(np.max(abs(np.diff(headings))), np.deg2rad(1))
            self.assertLessEqual(
                axis.distance(shapely.Point(0, 0)), ALIGNMENT_ALLOWANCE_M + 1e-5
            )

    def test_two_walk_crossings_keep_one_route_past_a_narrow_midpoint(self):
        walks = shapely.union_all(
            [shapely.box(x - 1, -60, x + 1, 60) for x in (-24, 24)]
        )
        for offset in (-24, 24):
            source = crossing_source(
                False,
                road_class="path",
                road_tags={"subclass": "footway"},
                road_nodes=[(64 - offset, 6), (64 - offset, 122)],
                walk_x=64 + offset,
            )
            vertices, quads = terrain_grid(source, 60)
            obstacle = shapely.box(-2, 2, 2, 6)
            (panel,) = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.Polygon(),
                    "sidewalk": walks,
                    "paving": shapely.Polygon(),
                },
                [obstacle],
                vertices,
                quads,
            )
            self.assertTrue(panel.footprint.disjoint(obstacle))
            self.assertGreater(panel.axes[0].length, 110)

    def test_road_beside_a_crossing_exit_can_trim_ballast_only(self):
        source = crossing_source(True)
        for side in (-1, 1):
            for distance, through in ((1.56, True), (1.32, False)):
                start, end = sorted((side * 30, side * 54))
                lane = shapely.box(start, distance, end, distance + 5)
                (panel,) = plan_level_crossings(
                    source.transport_graph,
                    source.metric,
                    source.surface_rail_courses,
                    shapely.box(-54, -54, 54, 54),
                    {
                        "road": shapely.box(-2, -54, 2, 54).union(lane),
                        "sidewalk": shapely.Polygon(),
                        "paving": shapely.Polygon(),
                    },
                    [],
                    *terrain_grid(source, 60),
                )
                self.assertTrue(panel.footprint.disjoint(lane))
                self.assertEqual(
                    panel.axes[0].dwithin(shapely.Point(side * 52, 0), 1e-6), through
                )

    def test_crossing_exit_follows_a_converging_walk_if_the_car_clears(self):
        source = crossing_source(True)
        for side in (-1, 1):
            for limit, through in ((1.32, True), (0.45, False)):
                walk = shapely.Polygon(
                    [
                        (side * 25, 1.85),
                        (side * 54, limit),
                        (side * 54, 4),
                        (side * 25, 4),
                    ]
                )
                (panel,) = plan_level_crossings(
                    source.transport_graph,
                    source.metric,
                    source.surface_rail_courses,
                    shapely.box(-54, -54, 54, 54),
                    {
                        "road": shapely.box(-2, -54, 2, 54),
                        "sidewalk": walk,
                        "paving": shapely.Polygon(),
                    },
                    [],
                    *terrain_grid(source, 60),
                )
                (axis,) = panel.axes
                self.assertTrue(axis.dwithin(shapely.Point(0, 0), 1e-6))
                self.assertEqual(max(side * x for x, _ in axis.coords) > 52, through)
                self.assertTrue(panel.footprint.disjoint(walk))
                self.assertTrue(
                    passenger_clearance(
                        walk, (axis, axis.reverse()), step=0.025
                    ).is_empty
                )

    def test_fork_shares_the_clear_approach_past_a_wall_before_the_road(self):
        source = crossing_source(True, split_approach=True)
        wall = shapely.box(-30, 2.45, -25, 10)
        gaps = {}
        (panel,) = plan_level_crossings(
            source.transport_graph,
            source.metric,
            source.surface_rail_courses,
            shapely.box(-60, -60, 60, 60),
            {
                "road": shapely.box(-2, -60, 2, 60),
                "sidewalk": shapely.Polygon(),
                "paving": shapely.Polygon(),
            },
            [wall],
            *terrain_grid(source, 60),
            gaps=gaps,
        )
        self.assertFalse(gaps)
        self.assertTrue(panel.footprint.disjoint(wall))
        main, branch = panel.switch[0].layout.axes
        for line, y in ((main, 0), (branch, 5)):
            self.assertEqual(line.coords[0], (-45, 0))
            self.assertTrue(line.dwithin(shapely.Point(0, y), 1e-6))
            self.assertTrue(
                passenger_clearance(wall, (line, line.reverse()), step=0.025).is_empty
            )

    def test_paired_crossing_keeps_a_clear_track_beside_a_structure(self):
        source = crossing_source(False, road_class="secondary", walk_x=80)
        for clearance, feasible in ((2, True), (1, False)):
            vertices, quads = terrain_grid(source, 60)
            building = shapely.box(2.1, clearance, 4, 9)
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.box(-2, -60, 2, 60),
                    "sidewalk": shapely.box(15, -60, 17, 60),
                    "paving": shapely.Polygon(),
                },
                [building],
                vertices,
                quads,
            )
            self.assertEqual(bool(crossings), feasible)
            if feasible:
                (panel,) = crossings
                self.assertTrue(panel.footprint.disjoint(building))
                self.assertGreater(panel.axes[0].length, 110)

    def check_street_and_walk(self, shared, street, offset):
        world = crossing_world(
            shared,
            road_class=street,
            walk_x=64 + offset,
            journey=((-58, 0), (58, 0)),
        )
        x = np.arange(-57, 57, 0.025)
        for side in (-1, 1):
            points = np.column_stack(
                (x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2))
            )
            heads = indexed_surface_elevations(world["rail head"])(points)
            self.assertTrue(np.isfinite(heads).all())
        for x_pos, material in ((0, "road"), (offset, "sidewalk")):
            y = np.arange(-10, 10, 0.01) + 0.001
            points = np.column_stack((np.full_like(y, x_pos), y))
            floor = np.fmax.reduce(
                [
                    indexed_surface_elevations(world[name])(points)
                    for name in (material, "rail head", "tram flangeway")
                ]
            )
            self.assertTrue(np.isfinite(floor).all())
            self.assertLess(np.max(abs(np.diff(floor))), FLANGEWAY_DEPTH_M + 0.001)

    def test_railside_footway_crosses_the_road_only_outside_train_clearance(self):
        for y, clear in ((3.5, True), (2.8, False)):
            with self.subTest(offset=y):
                source = crossing_source(True, road_class="service")
                source.features.append(
                    (
                        "transportation",
                        shapely.LineString([(-18, y), (18, y)]),
                        {"class": "path", "subclass": "footway", "id": 17},
                    )
                )
                world = assemble(source, 60)
                self.assertFalse(world.architecture.level_crossing_gaps)
                self.assertEqual(bool(world.architecture.ground_crosswalks), clear)
                for start in (-14, 14):
                    path = world.paved_walk_route(
                        (start, y),
                        (-start, y),
                        shapely.box(-17, y - 1.2, 17, y + 1.2),
                        width=0.8,
                        maximum_grade=0.12,
                        maximum_crossfall=0.10,
                        maximum_traces=20,
                    )
                    self.assertEqual(path is not None, clear)

    def test_bent_footway_remains_routable_across_two_grooved_tracks(self):
        world = crossing_world(
            True,
            tracks=(60, 68),
            road_class="path",
            road_tags={"subclass": "footway"},
            road_nodes=[(52, 6), (64, 48), (64, 60), (64, 68), (64, 80), (76, 122)],
        )
        window = shapely.box(-12, -50, 12, 50)
        start, finish = (-8, 44), (8, -44)

        def walk(a, b, width):
            return world.paved_walk_route(
                a,
                b,
                window,
                width=width,
                maximum_grade=0.10,
                maximum_crossfall=0.08,
                maximum_traces=20,
            )

        forward = walk(start, finish, 0.8)
        self.assertIsNotNone(forward)
        self.assertTrue(forward.equals_exact(walk(finish, start, 0.8).reverse(), 1e-5))
        self.assertIsNone(walk(start, finish, 2.4))
        self.assertIsNone(walk((-8, 4), (8, 4), 0.8))
        self.assertIn("tram flangeway", world)

    def test_public_paths_cross_both_tracks_with_continuous_footing(self):
        for joined, offset, track, subclass, light_rail in (
            (True, 0, -4, "footway", False),
            (False, 17, 4, "footway", False),
            (False, 17, 4, "footway", True),
            (False, -17, -4, "cycleway", False),
        ):
            world = crossing_world(
                joined,
                tracks=(60, 68),
                road_class="path",
                light_rail=light_rail,
                approach_offset=offset,
                road_tags={"subclass": subclass},
                journey=((-57.35, track), (57.35, track)),
            )
            y = np.arange(-10, 10, 0.005) + 0.001
            points = np.column_stack((-offset * y / 58, y))
            floor = np.fmax.reduce(
                [
                    indexed_surface_elevations(world[name])(points)
                    for name in ("sidewalk", "rail head", "tram flangeway")
                ]
            )
            self.assertTrue(np.isfinite(floor).all())
            self.assertLess(np.max(abs(np.diff(floor))), FLANGEWAY_DEPTH_M + 0.001)
            for axis in (-4, 4):
                for side in (-1, 1):
                    x = np.arange(-55, 55, 0.05)
                    rail = np.column_stack(
                        (x, np.full_like(x, axis + side * RAIL_HEAD_SPACING_M / 2))
                    )
                    self.assertTrue(
                        np.isfinite(
                            indexed_surface_elevations(world["rail head"])(rail)
                        ).all()
                    )

    def test_light_rail_keeps_line_and_area_reservations_in_a_mixed_layer(self):
        course = shapely.LineString([(-18, 0), (18, 0)])
        stop = CrossingRequest(
            course=course,
            street=False,
            linked_walk=False,
            contact=shapely.Point(0, 0),
            road_direction=np.array([0, 1]),
        )
        barrier = shapely.LineString([(-9, -5), (-9, 5)])
        building = shapely.box(8, -5, 10, 5)
        beds = tuple(
            _light_rail_beds(
                [stop],
                shapely.box(-24, -24, 24, 24),
                shapely.Polygon(),
                shapely.GeometryCollection([barrier, building]),
                lambda axis, length: axis,
                {},
                shapely.Polygon(),
            )
        )
        self.assertEqual(len(beds), 3)
        (middle,) = (bed for bed in beds if bed.crossings)
        self.assertGreaterEqual(middle.axis.distance(barrier), middle.half_width)
        self.assertGreaterEqual(middle.axis.distance(building), middle.half_width)
        self.assertGreater(middle.half_width, 1.0)

    def test_one_shared_light_rail_node_carries_a_street_across_both_tracks(self):
        world = crossing_world(
            False,
            light_rail=True,
            tracks=(64, 69),
            road_class="minor",
            road_nodes=[(64, 6), (64, 69), (64, 122)],
            road_tags={"oneway": 1},
        )
        self.assertFalse(world.architecture.level_crossing_gaps)
        heads = indexed_surface_elevations(world["rail head"])
        x = np.arange(-55, 55, 0.05)
        for axis in (0, -5):
            for side in (-1, 1):
                y = np.full_like(x, axis + side * RAIL_HEAD_SPACING_M / 2)
                self.assertTrue(np.isfinite(heads(np.column_stack((x, y)))).all())
        y = np.arange(-12, 7, 0.01)
        points = np.column_stack((np.zeros_like(y), y))
        floor = np.maximum.reduce(
            [
                indexed_surface_elevations(world[name])(points)
                for name in ("road", "rail head", "tram flangeway")
            ]
        )
        self.assertTrue(np.isfinite(floor).all())
        self.assertLess(np.max(abs(np.diff(floor))), FLANGEWAY_DEPTH_M + 0.001)

    def test_paired_tram_beds_carry_a_walk_across_a_hillside(self):
        source = crossing_source(
            False,
            light_rail=True,
            tracks=(64, 68),
            road_class="path",
            road_tags={"subclass": "footway"},
            height=lambda xy: 0.06 * xy[:, 0],
        )
        with audit_ties() as attempts:
            world = assemble(source, 30)
        fits = [a for a in attempts if "rail_ends" in a]
        self.assertEqual([sum(map(sum, a["rail_ends"])) for a in fits], [2, 3, 3, 4])
        self.assertEqual(fits[-1]["status"], "fitted mesh")
        for fit in fits[:-1]:
            self.assertTrue(fit["trials"])
            for trial in fit["trials"]:
                self.assertIn("margin", trial)
        self.assertFalse(world.architecture.level_crossing_gaps)
        self.assertEqual(len(world.support.rail_walk_contacts), 1)
        heads = indexed_surface_elevations(world["rail head"])
        for axis in (0, -4):
            for side in (-1, 1):
                y = axis + side * RAIL_HEAD_SPACING_M / 2
                heights = heads(np.array([[-0.4, y], [0.4, y]]))
                self.assertTrue(np.isfinite(heights).all())
                self.assertLessEqual(abs(heights[1] - heights[0]), 0.8 * 0.02)
        for start, end in [((0, 1), (0, -5)), ((0, -5), (0, 1))]:
            route = world.paved_walk_route(
                start,
                end,
                shapely.box(-1, -6, 1, 2),
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
                headroom=2.1,
                maximum_traces=1,
            )
            self.assertIsNotNone(route)
            self.assertAlmostEqual(route.length, 6)

    def test_walk_from_a_sloping_verge_across_both_tram_tracks(self):
        source = crossing_source(
            False,
            light_rail=True,
            tracks=(64, 68),
            road_class="path",
            road_nodes=[(64, 59), (64, 80)],
            road_tags={"subclass": "footway"},
            height=lambda xy: 0.06 * xy[:, 1] + 0.01 * xy[:, 0],
        )
        world = assemble(source, 30)
        self.assertEqual(len(world.support.rail_walk_contacts), 1)
        approach = BALLAST_WIDTH / 2 + 0.8
        ends = ((0, approach), (0, -5))
        for start, end in (ends, ends[::-1]):
            route = world.paved_walk_route(
                start,
                end,
                shapely.box(-1, -6, 1, approach + 1),
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
                headroom=2.1,
                maximum_traces=1,
            )
            self.assertIsNotNone(route)
            self.assertAlmostEqual(route.length, approach + 5)

    def test_paired_walk_reserves_the_short_approach_in_either_direction(self):
        ends = [(64, 59), (64, 80)]
        for grade, points in [(0.06, ends), (0.07, ends), (0.07, ends[::-1])]:
            with self.subTest(grade=grade, points=points):
                source = crossing_source(
                    False,
                    light_rail=True,
                    tracks=(64, 68),
                    road_class="path",
                    road_nodes=points,
                    road_tags={"subclass": "footway"},
                    height=lambda xy, grade=grade: grade * xy[:, 1],
                )
                with audit_ties() as records:
                    world = assemble(source, 30)
                self.assertFalse(world.architecture.level_crossing_gaps)
                trials = next(r["trials"] for r in records if "rail_ends" in r)
                # At 7% the pair of approach bounds is infeasible.
                if grade == 0.07:
                    self.assertIn("margin", trials[1])
                self.assertEqual(trials[-1]["status"], 0)
                edge = BALLAST_WIDTH / 2
                points_on_edge = np.array([[-0.8, edge], [0, edge], [0.8, edge]])
                z = indexed_surface_elevations(world["sidewalk"])(points_on_edge)
                allowance = (5 - edge - 0.9) * 0.0798
                self.assertLessEqual(abs(z - 5 * grade).max(), allowance + 1e-6)

    def test_light_rail_without_a_shared_node_keeps_the_street_reserved(self):
        world = crossing_world(False, light_rail=True, road_class="minor")
        self.assertEqual(
            world.architecture.level_crossing_gaps, {(0, 0): "unconfirmed_intersection"}
        )
        self.assertNotIn("tram flangeway", world)

    def test_through_track_crosses_a_split_walk_beyond_a_fork(self):
        source = crossing_source(
            False,
            light_rail=True,
            road_class="path",
            road_tags={"subclass": "footway"},
            fork=True,
            second_walk=96,
        )
        walks = shapely.union_all(
            [shapely.box(x - 0.9, -60, x + 0.9, 60) for x in (0, 32)]
        )
        route = shapely.LineString([(-24, 0), (57, 0)])
        empty = shapely.Polygon()
        edge = shapely.box(-16, 0.61, -8, 4)
        across = shapely.box(-16, -0.1, -8, 4)
        for shoulder, road, connected in (
            (empty, empty, True),
            (edge, empty, True),
            (across, empty, False),
            (empty, edge, False),
        ):
            vertices, quads = terrain_grid(source, 60)
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {"road": road, "paving": empty, "sidewalk": walks.union(shoulder)},
                [],
                vertices,
                quads,
            )
            self.assertEqual(
                any(
                    axis.covers(route)
                    for crossing in crossings
                    for axis in crossing.axes
                ),
                connected,
            )

    def test_bordering_walk_can_share_the_shoulder_but_not_the_running_head(self):
        source = crossing_source(
            False,
            light_rail=True,
            road_class="path",
            road_tags={"subclass": "footway"},
            second_walk=96,
            walk_links=[(6, 62, {}), (66, 62, {}), (66, 122, {})],
        )
        for edge, connected in ((1.3, True), (0.5, False)):
            walks = shapely.union_all(
                [
                    shapely.box(-0.9, -60, 0.9, 60),
                    shapely.box(31.1, -60, 32.9, 60),
                    shapely.box(-3, edge, 49, 5),
                ]
            )
            vertices, quads = terrain_grid(source, 60)
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.Polygon(),
                    "paving": shapely.Polygon(),
                    "sidewalk": walks,
                },
                [],
                vertices,
                quads,
            )
            route = shapely.LineString([(-57, 0), (57, 0)])
            self.assertEqual(
                any(
                    axis.covers(route)
                    for crossing in crossings
                    for axis in crossing.axes
                ),
                connected,
            )

    def test_walk_crossing_uses_only_connected_public_approaches(self):
        for start, tags, expected in (
            (66, {}, True),
            (67, {}, False),
            (66, {"access": "private"}, False),
        ):
            source = crossing_source(
                False,
                light_rail=True,
                road_class="path",
                road_tags={"subclass": "footway"},
                walk_links=[(6, 62, {}), (66, 62, {}), (start, 122, tags)],
            )
            vertices, quads = terrain_grid(source, 60)
            walk = shapely.box(-0.9, -60, 0.9, 60)
            platform = shapely.box(10, 1.65, 42, 5)
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.Polygon(),
                    "paving": shapely.Polygon(),
                    "sidewalk": walk.union(shapely.box(10, 1, 42, 5)),
                },
                [],
                vertices,
                quads,
                station_surfaces=(platform, walk),
            )
            self.assertEqual(bool(crossings), expected, (start, tags))

            if expected:
                (crossing,) = crossings
                self.assertGreater(crossing.axes[0].length, 110)
                self.assertLess(crossing.footprint.intersection(platform).area, 1e-6)

    def test_car_stays_on_the_selected_track_under_an_overpass(self):
        source = crossing_source(
            False, light_rail=True, road_class="path", road_tags={"subclass": "footway"}
        )
        vertices, quads = terrain_grid(source, 60)
        (crossing,) = plan_level_crossings(
            source.transport_graph,
            source.metric,
            source.surface_rail_courses,
            shapely.box(-60, -60, 60, 60),
            {
                "road": shapely.Polygon(),
                "paving": shapely.Polygon(),
                "sidewalk": shapely.box(-0.9, -60, 0.9, 60),
            },
            [],
            vertices,
            quads,
        )

        def floor(world):
            return crossing_vehicle_floor(
                world,
                crossing.surface,
                crossing.axes[0],
                length=8,
                width=2.4,
                wheelbase=5,
                step=0.5,
                base_height=0.15,
            )

        world = MeshBuffers()
        for name, points, faces in crossing.products:
            if name == "rail head":
                world.add(name, points, faces)
        world.pack()
        expected = floor(world)
        points, faces = world["rail head"]
        other = MeshBuffers()
        for dz in (-5, 7):
            other.add("rail head", points + [0, 0, dz], faces)
        other.pack()
        world.add("rail head", *other["rail head"])
        np.testing.assert_allclose(floor(world), expected)
        with self.assertRaisesRegex(ValueError, "missing running head"):
            floor(other)

    def test_shallow_crest_can_be_cut_without_lifting_a_constrained_street(self):
        source = crossing_source(
            True,
            road_class="minor",
            height=lambda xy: 1.05 * np.exp(-((xy[:, 0] - 20) ** 2) / 100),
        )
        vertices, quads = terrain_grid(source, 60)
        before = vertices.copy()
        (panel,) = plan_level_crossings(
            source.transport_graph,
            source.metric,
            source.surface_rail_courses,
            shapely.box(-60, -60, 60, 60),
            {"road": shapely.box(-3, -60, 3, 60), "paving": shapely.Polygon()},
            [shapely.box(-5, 3, 5, 6), shapely.box(-5, -6, 5, -3)],
            vertices,
            quads,
        )
        np.testing.assert_array_equal(vertices, before)
        self.assertGreater(panel.axes[0].length, 110)

    def test_deep_hillside_cut_needs_a_low_bank_on_the_same_cross_section(self):
        for hillside in (True, False):

            def height(xy, hillside=hillside):
                relief = np.maximum(xy[:, 1] + 1.5, 0) if hillside else 4.0
                return relief * np.exp(-((xy[:, 0] - 30) ** 2) / 100)

            source = crossing_source(True, road_class="minor", height=height)
            vertices, quads = terrain_grid(source, 60)
            before = vertices.copy()
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {"road": shapely.box(-3, -60, 3, 60), "paving": shapely.Polygon()},
                [],
                vertices,
                quads,
            )
            np.testing.assert_array_equal(vertices, before)
            self.assertEqual(bool(crossings), hillside)
            if hillside:
                (panel,) = crossings
                self.assertGreater(panel.axes[0].length, 110)
                heads = [
                    indexed_surface_elevations((v, f))
                    for name, v, f in panel.products
                    if name == "rail head"
                ]
                x = np.arange(-55, 55, 0.05)
                for side in (-1, 1):
                    y = np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)
                    xy = np.column_stack((x, y))
                    z = np.maximum.reduce([sample(xy) for sample in heads])
                    self.assertTrue(np.isfinite(z).all())

    def test_crossing_regrades_a_landing_only_when_both_routes_fit(self):
        for light_rail in (False, True):
            with self.subTest(light_rail=light_rail):
                self.check_landing_grade(light_rail)

    def check_landing_grade(self, light_rail):
        for lift, feasible in ((0.6, True), (2.0, False)):
            source = crossing_source(
                not light_rail,
                light_rail=light_rail,
                road_class="path" if light_rail else "minor",
                road_tags={"subclass": "footway"} if light_rail else {},
                height=lambda xy, lift=lift: (
                    lift * np.exp(-((xy[:, 0] - 2) ** 2 + (xy[:, 1] - 3) ** 2) / 9)
                ),
            )
            vertices, quads = terrain_grid(source, 60)
            before = vertices.copy()
            gaps = {}
            crossings = plan_level_crossings(
                source.transport_graph,
                source.metric,
                source.surface_rail_courses,
                shapely.box(-60, -60, 60, 60),
                {
                    "road": shapely.Polygon()
                    if light_rail
                    else shapely.box(-3, -60, 3, 60),
                    "paving": shapely.Polygon(),
                    "sidewalk": shapely.box(-0.9, -60, 0.9, 60)
                    if light_rail
                    else shapely.Polygon(),
                },
                [],
                vertices,
                quads,
                gaps=gaps,
            )
            self.assertEqual(bool(crossings), feasible)
            self.assertEqual(gaps, {} if feasible else {(0, 0): "unfitted_surface"})
            if not feasible:
                np.testing.assert_array_equal(vertices, before)
                continue
            changes = abs(vertices[:, 2] - before[:, 2])
            self.assertGreater(changes.max(), 0)
            self.assertLessEqual(changes.max(), TRACK_LIFT_M)
            self.assertTrue(np.all(changes[np.abs(vertices[:, 0]) > 5] == 0))

    def test_platform_and_private_walk_do_not_imply_public_crossings(self):
        for tags in (
            {"subclass": "platform"},
            {"subclass": "footway", "access": "private"},
            {"subclass": "cycleway", "bicycle": "no"},
        ):
            world = crossing_world(False, road_class="path", road_tags=tags)
            self.assertFalse(world.architecture.level_crossing_gaps)
            self.assertNotIn("tram flangeway", world)

    def test_restricted_path_stops_before_the_track_without_cutting_the_rails(self):
        world = crossing_world(
            False,
            road_class="path",
            road_tags={"subclass": "footway", "access": "no"},
            journey=((-58, 0), (58, 0)),
        )
        for side in (-1, 1):
            self.assertTrue(len(support_height(world["sidewalk"], (0, side * 20))))
            self.assertTrue(
                len(
                    support_height(
                        world["rail head"], (0, side * RAIL_HEAD_SPACING_M / 2)
                    )
                )
            )
        self.assertFalse(len(support_height(world["sidewalk"], (0, 0))))

    def test_unfinished_walk_does_not_split_operating_tracks(self):
        for y in (-4, 4):
            world = crossing_world(
                False,
                tracks=(60, 68),
                road_class="path_construction",
                journey=((-58, y), (58, y)),
            )
            for side in (-1, 1):
                self.assertTrue(
                    len(
                        support_height(
                            world["rail head"], (0, y + side * RAIL_HEAD_SPACING_M / 2)
                        )
                    )
                )
            self.assertFalse(len(support_height(world["sidewalk"], (0, y))))
            self.assertTrue(len(support_height(world["sidewalk"], (0, 20))))

    def test_mapped_exit_fits_the_car_around_a_building(self):
        pivot = (20, 0)
        main = shapely.LineString([(-42, 0), pivot, (58, 0)])
        legs = (
            shapely.LineString([pivot, (-42, 0)]),
            shapely.LineString([pivot, (64, 0)]),
            shapely.LineString([pivot, (41, 6), (64, 6)]),
        )
        fork = shapely.Point(pivot), (0, 1, 2), legs

        def exits(obstacle):
            return list(
                mapped_layouts(
                    main,
                    None,
                    (fork,),
                    shapely.box(-58, -58, 58, 58),
                    RailRecipe(),
                    None,
                    obstacle,
                )
            )

        wall = shapely.box(37.9, 7.35, 38.1, 12)
        ((_, raw),) = exits(shapely.Polygon())
        self.assertFalse(
            passenger_clearance(wall, (raw, raw.reverse()), step=0.025).is_empty
        )
        ((layout, fitted),) = exits(wall)
        self.assertEqual(layout.turnouts[0].main, main)
        self.assertEqual(fitted.coords[-1], raw.coords[-1])
        self.assertTrue(
            passenger_clearance(wall, (fitted, fitted.reverse()), step=0.025).is_empty
        )
        self.assertFalse(exits(shapely.box(37.9, 7.05, 38.1, 12)))

    def test_crossing_bed_narrows_only_to_fit_the_reserved_clearance(self):
        axis = shapely.LineString([(-45, 0), (45, 0)])
        extent = shapely.box(-50, -20, 50, 20)
        contact = shapely.Point(0, 0)
        building = shapely.box(-4, 2.1, 7, 8)

        path, bed, half_width = _track_approaches(axis, contact, extent, building)

        self.assertEqual(path, axis)
        self.assertAlmostEqual(half_width, 2.05, delta=2e-6)
        self.assertAlmostEqual(bed.distance(building), 0.05, delta=2e-6)
        self.assertIsNone(
            _track_approaches(axis, contact, extent, shapely.box(-4, 1.68, 7, 8))
        )

    def test_a_corner_beyond_the_crossing_does_not_cut_off_the_junction(self):
        axis = shapely.LineString([(-45, 0), (45, 0)])
        extent = shapely.box(-50, -20, 50, 20)
        building = shapely.box(-36, 2.2, -28, 8)
        path, bed, half_width = _track_approaches(
            axis, shapely.Point(0, 0), extent, building
        )
        self.assertEqual(path, axis)
        self.assertAlmostEqual(half_width, 2.15, delta=2e-6)
        self.assertGreaterEqual(bed.distance(building), 0.05)

    def test_crossing_approach_keeps_its_full_width_past_a_house(self):
        source = crossing_source(True, road_class="minor", journey=((-45, 0), (45, 0)))
        source.features.append(
            (
                "building",
                shapely.box(0.7, 8, 12, 23),
                {"id": 71, "render_height": 10, "render_min_height": 0},
            )
        )
        world = assemble(source, 60)
        self.assertIn("tram flangeway", world)
        (lot,) = world.architecture.building_footprints
        self.assertTrue(lot.covers(shapely.Point(10, 12)))
        half_width = at_grade_width(source.features[0][2]) / 2
        self.assertAlmostEqual(lot.bounds[0], half_width, places=5)
        for x in (-0.8, 0.8):
            self.assertGreater(len(support_height(world["road"], (x, 12))), 0)

    def test_running_heads_meet_road_at_a_shared_source_vertex(self):
        world = crossing_world(True)
        for side in (-1, 1):
            for x in (-45.0, -4.0, 0.0, 4.0, 45.0):
                rail = support_height(world["rail head"], (x, side * 0.7535)).max()
                self.assertTrue(np.isfinite(rail))
            rim = support_height(world["rail head"], (0, side * 0.7885)).max()
            pavement = support_height(world["road"], (0, side * 0.7905)).max()
            self.assertAlmostEqual(rim, pavement, delta=0.0003)
            rail = support_height(world["rail head"], (0, side * 0.7185)).max()
            slot = support_height(world["tram flangeway"], (0, side * 0.7165)).max()
            self.assertAlmostEqual(rail - slot, 0.029, delta=0.0003)
            self.assertFalse(len(support_height(world["road"], (0, side * 0.6945))))

    def test_a_train_can_traverse_the_fitted_level_crossing_in_either_direction(self):
        ends = ((-57.35, 0), (57.35, 0))
        for journey in (ends, ends[::-1]):
            world = crossing_world(False, road_class="minor", journey=journey)
            self.assertIn("tram flangeway", world)

    def test_crossing_keeps_the_through_route_past_a_siding(self):
        world = crossing_world(
            False, road_class="service", siding=True, journey=((-52, 0), (57.35, 0))
        )
        self.assertIn("tram flangeway", world)

    def test_turning_yard_road_keeps_both_exits_of_an_overshooting_siding(self):
        west = (-57.35, -8 + (64 - 57.35) * 12 / 55)
        for end in ((57.35, 0), (-9, 4)):
            world = crossing_world(
                False, road_class="service", yard=True, journey=(west, end)
            )
            self.assertIn("tram flangeway", world)
            self.assertTrue(len(support_height(world["road"], (0, 0))))

    def test_inferred_stem_across_a_second_road(self):
        west = (-57.35, -4 + (64 - 57.35) * 9 / 78)
        for route in ((west, (57.35, 0)), ((57.35, 0), west)):
            world = crossing_world(
                False, road_class="service", second_road="tertiary", journey=route
            )
            self.assertTrue(
                len(support_height(world["rail head"], second_crossing_head()))
            )

    def test_train_can_take_either_switch_on_opposite_sides_of_a_road(self):
        west = (-57.35, -8 + (64 - 57.35) * 12 / 55)
        east = 60 - 1.65 - 0.05 - 1e-6
        for end in ((57.35, 0), (-9, 4), (east, (east - 20) * 13 / 44)):
            for route in ((west, end), (end, west)):
                world = crossing_world(
                    False,
                    road_class="service",
                    second_road="tertiary",
                    spur=True,
                    fork=True,
                    journey=route,
                )
                self.assertTrue(len(support_height(world["road"], (0, 0))))
                self.assertTrue(
                    len(
                        support_height(world["rail head"], (0, RAIL_HEAD_SPACING_M / 2))
                    )
                )

    def test_turnout_after_a_crossing_carries_both_journeys(self):
        west = (-57.35, -8 + (64 - 57.35) * 12 / 55)
        branch = (-9, 4)
        rail = shapely.LineString([west, branch]).offset_curve(-RAIL_HEAD_SPACING_M / 2)
        points = shapely.get_coordinates(
            rail.interpolate(np.arange(0.1, rail.length - 0.1, 0.01))
        )
        for end in ((57.35, 0), branch):
            for route in ((west, end), (end, west)):
                world = crossing_world(
                    False,
                    road_class="service",
                    second_road="tertiary",
                    spur=True,
                    journey=route,
                )
                levels = indexed_surface_elevations(world["rail head"])(points)
                self.assertTrue(np.isfinite(levels).all())
                # The open groove interrupts the inactive tread only.
                gap = np.max(np.abs(np.diff(levels)))
                if end == branch:
                    self.assertLess(gap, 0.001)
                else:
                    self.assertGreater(gap, 0.01)

    def test_unverified_major_crossing_keeps_the_original_approach(self):
        world = crossing_world(
            False,
            road_class="service",
            second_road="primary",
            journey=((-25, 0), (57.35, 0)),
        )
        self.assertIn("tram flangeway", world)
        self.assertFalse(
            len(support_height(world["rail head"], second_crossing_head()))
        )

    def test_local_road_crosses_at_rail_knot_with_level_ends_on_a_side_slope(self):
        def terrain(xy):
            return 0.1 * xy[:, 1] * np.clip((-xy[:, 0] - 30) / 20, 0, 1)

        world = crossing_world(False, road_class="minor", height=terrain)
        rail_x = world["rail head"][0][:, 0]
        for x in (rail_x.min() + 0.001, rail_x.max() - 0.001):
            levels = [
                support_height(world["rail head"], (x, y)).max()
                for y in (-0.7535, 0.7535)
            ]
            self.assertAlmostEqual(*levels, delta=0.0001)
        for side in (-1, 1):
            head = support_height(world["rail head"], (0, side * 0.7885)).max()
            road = support_height(world["road"], (0, side * 0.7905)).max()
            self.assertAlmostEqual(head, road, delta=0.0003)

    def test_a_planar_intersection_alone_preserves_the_road_reservation(self):
        world = crossing_world(False)
        self.assertEqual(
            world.architecture.level_crossing_gaps, {(0, 0): "unconfirmed_intersection"}
        )
        self.assertNotIn("tram flangeway", world)
        self.assertFalse(len(support_height(world["rail head"], (0, 0.7535))))

    def test_interior_crossing_carries_the_same_track_over_a_walk_near_the_crop(self):
        source = crossing_source(True, walk_x=44, journey=((-25, 0), (25, 0)))
        for radius in (31, 60):
            with self.subTest(radius=radius):
                world = assemble(source, radius)
                self.assertFalse(world.architecture.level_crossing_gaps)
                heads = indexed_surface_elevations(world["rail head"])
                for side in (-1, 1):
                    x = np.arange(-25, 25, 0.05)
                    xy = np.column_stack(
                        (x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2))
                    )
                    self.assertTrue(np.isfinite(heads(xy)).all())
                y = np.arange(-5, 5, 0.01)
                walk = np.column_stack((np.full_like(y, -20), y))
                z = np.maximum.reduce(
                    [
                        indexed_surface_elevations(world[name])(walk)
                        for name in ("sidewalk", "rail head", "tram flangeway")
                    ]
                )
                self.assertTrue(np.isfinite(z).all())
                self.assertLess(np.max(abs(np.diff(z))), FLANGEWAY_DEPTH_M + 0.001)

    def test_short_crop_reports_the_missing_approach_separately(self):
        source = crossing_source(True)
        cropped = assemble(source, 12)
        self.assertEqual(
            cropped.architecture.level_crossing_gaps,
            {(0, 0): "near_crop_unfitted_approach"},
        )
        self.assertFalse(assemble(source, 60).architecture.level_crossing_gaps)

    def test_adjacent_tracks_share_one_road_crossing(self):
        world = crossing_world(True, tracks=(64, 68))
        self.assertFalse(world.architecture.level_crossing_gaps)
        for axis in (0.0, -4.0):
            for offset in (-0.7535, 0.7535):
                head = support_height(world["rail head"], (0, axis + offset))
                self.assertTrue(len(head))
                self.assertTrue(
                    len(support_height(world["rail head"], (45, axis + offset)))
                )
        self.assertTrue(len(support_height(world["road"], (0, -2))))
