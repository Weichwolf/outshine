import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.rail_station import StationHall
from outshine.architecture.transport.rail_approaches import (
    ballast_shoulders,
    plan_rail_approaches,
)
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_diamond_geometry import ballast_area
from outshine.architecture.transport.rail_itineraries import route_train
from outshine.architecture.transport.rail_network import deck_tracks
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.rail_tunnels import _matching_formation
from outshine.architecture.transport.rail_turnout_seats import connect_turnout_routes
from outshine.architecture.transport.rail_turnouts import (
    ALIGNMENT_ALLOWANCE_M,
    TrackLayout,
    Turnout,
    join_track_axes,
    round_exit_bends,
)
from outshine.architecture.transport.rail_vehicle import (
    car_footprints,
    passenger_clearance,
    stopped_floor,
)
from outshine.architecture.transport.road_tunnels import (
    PREFERRED_CLEARANCE,
    TerrainTunnel,
)
from outshine.architecture.transport.route_graph import RouteNode
from outshine.architecture.transport.shared_rail import fit_rail_bed, rail_tunnel_leads
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import (
    RAIL_HEAD_SPACING_M,
    track_offsets,
)
from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import indexed_surface_elevations


def passenger_car(axis):
    return car_footprints(axis, length=20, width=2.8, pivot_spacing=14, step=0.1)


class RailVehicleTest(unittest.TestCase):
    def test_resampled_diagonal_track_keeps_both_wheel_paths_continuous(self):
        axis = shapely.LineString(np.round(np.linspace([0, 0], [20, 9.84], 12), 6))
        for line in (axis, axis.reverse()):
            for head in track_offsets([line], RAIL_HEAD_SPACING_M / 2):
                self.assertEqual(head.geom_type, "LineString")
                self.assertAlmostEqual(head.length, line.length, places=5)
                for end in (0, -1):
                    self.assertAlmostEqual(
                        shapely.Point(head.coords[end]).distance(
                            shapely.Point(line.coords[end])
                        ),
                        RAIL_HEAD_SPACING_M / 2,
                    )

    def test_missing_rail_section_keeps_wheel_paths_separate(self):
        broken = shapely.MultiLineString([[(0, 0), (10, 0)], [(10.01, 0), (20, 0)]])
        for head in track_offsets([broken], RAIL_HEAD_SPACING_M / 2):
            first, second = shapely.get_parts(head)
            self.assertAlmostEqual(first.distance(second), 0.01)

    def test_cutting_keeps_retaining_walls_outside_both_car_ends(self):
        angle = np.linspace(-0.5, 0.5, 51)
        axis = shapely.LineString(np.c_[np.sin(angle), 1 - np.cos(angle)] * 85)
        extent = shapely.box(-60, -40, 60, 40)
        [(bed, _)] = plan_surface_rail(
            (), extent, lambda xy: np.zeros(len(xy)), blocked=(), routes=(axis,)
        )
        shoulder = ballast_shoulders([(bed, ())], [(bed, "rail ballast")], extent)[
            id(bed)
        ]
        for direction in (axis, axis.reverse()):
            cars = passenger_car(direction)
            self.assertFalse(shapely.covers(bed.footprint, cars).all())
            self.assertTrue(shapely.covers(shoulder.footprint, cars).all())
        rim = shapely.get_coordinates(shoulder.retaining_edge)
        np.testing.assert_allclose(shoulder.heights(rim), BALLAST_DEPTH)

    def test_car_stopped_at_an_interior_track_end_clears_the_cutting(self):
        axis = shapely.LineString([(0, 0), (4, 60)])
        extent = shapely.box(-20, -20, 20, 80)
        [(bed, _)] = plan_surface_rail(
            (), extent, lambda xy: np.zeros(len(xy)), blocked=(), routes=(axis,)
        )
        shoulder = ballast_shoulders([(bed, ())], [(bed, "rail ballast")], extent)[
            id(bed)
        ]
        cars = passenger_car(axis)
        self.assertTrue(shapely.contains(shoulder.footprint, cars).all())
        self.assertTrue(shapely.disjoint(shoulder.retaining_edge, cars).all())

    def test_short_terminal_clears_a_car_across_two_fitted_joints(self):
        extent = shapely.box(-2, -5, 45, 5)
        beds = []
        for a, b in [(0, 14), (17, 14.0000001), (17, 40)]:
            axis = shapely.LineString([(a, 0), (b, 0)])
            layout = TrackLayout((axis,), ())
            bed = fit_rail_bed(
                ballast_area(layout.axes),
                layout,
                layout.axes,
                lambda xy: np.zeros(len(xy)),
                (),
                (),
            ).formation
            seams = tuple(
                shapely.LineString([(x, -BALLAST_WIDTH / 2), (x, BALLAST_WIDTH / 2)])
                for x in (a, b)
                if 0 < x < 40
            )
            beds.append((replace(bed, open_ends=seams), ()))
        first = beds[0][0]
        axis, _ = route_train(beds, (0, 0), (40, 0))
        shoulder = ballast_shoulders(beds, beds, extent)[id(first)]
        self.assertTrue(
            shapely.disjoint(shoulder.retaining_edge, passenger_car(axis)).all()
        )
        last = replace(beds[-1][0], gauge_m=1.0)
        mismatched = [*beds[:-1], (last, ())]
        self.assertNotIn(id(first), ballast_shoulders(mismatched, mismatched, extent))

    def test_bridge_opening_preserves_the_shoulder_along_the_bend(self):
        angle = np.linspace(0, 1, 51)
        axis = shapely.LineString(np.c_[np.sin(angle), 1 - np.cos(angle)] * 85)
        extent = shapely.box(-10, -10, 90, 60)
        [(bed, _)] = plan_surface_rail(
            (), extent, lambda xy: np.zeros(len(xy)), blocked=(), routes=(axis,)
        )
        seam = shapely.LineString([(0, -3), (0, 3)])
        bed = replace(bed, open_ends=(seam,))
        shoulder = ballast_shoulders([(bed, ())], [(bed, "rail ballast")], extent)[
            id(bed)
        ]
        self.assertTrue(seam.intersects(shoulder.footprint))
        self.assertTrue(seam.disjoint(shoulder.retaining_edge))
        cars = passenger_car(axis)
        away = cars[shapely.distance(cars, seam) > BALLAST_WIDTH]
        self.assertFalse(shapely.covers(bed.footprint, away).all())
        self.assertTrue(shapely.covers(shoulder.footprint, away).all())

    def test_car_swing_across_a_joint_clears_the_inside_retaining_wall(self):
        left = shapely.LineString([(-45, 0), (-2, 0), (0, 0.16)])
        right = shapely.LineString([(0, 0.16), (45, 3.76)])
        layout = TrackLayout((left, right), ())
        bed = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
        ).formation
        axis = shapely.LineString([*left.coords, right.coords[-1]])
        cars = passenger_car(axis)
        self.assertFalse(shapely.covers(bed.footprint, cars).all())
        shoulders = ballast_shoulders(
            [(bed, ())], [(bed, "rail ballast")], shapely.box(-55, -10, 55, 10)
        )
        self.assertTrue(shapely.covers(shoulders[id(bed)].footprint, cars).all())

    def test_turnout_crosses_sloping_ground_without_moving_fixed_approaches(self):
        main = shapely.LineString([(-50, 0), (50, 0)])
        branch = shapely.LineString([(-50, 0), (20, 0), (50, 4)])
        layout = TrackLayout((), (Turnout((), main, branch),))
        area = ballast_area(layout.axes)

        def hillside(xy):
            return 0.028 * xy[:, 0] + 0.1 * xy[:, 1]

        args = area, layout, layout.axes, hillside, (), ()
        bed = fit_rail_bed(*args)
        self.assertIsNotNone(bed)
        for axis in layout.axes:
            path, _ = route_train([bed.product()], axis.coords[0], axis.coords[-1])
            self.assertAlmostEqual(path.length, axis.length)
        exits = [axis.coords[-1] for axis in layout.axes]
        ends = dict(
            zip(exits, hillside(np.asarray(exits)) + BALLAST_DEPTH, strict=True)
        )
        self.assertIsNone(fit_rail_bed(*args, end_heights=ends))

    def test_cutting_clears_the_inactive_turnout_exit_at_the_crop(self):
        main = shapely.LineString([(-50, 0), (50, 0)])
        branch = shapely.LineString([(-50, 0), (-20, 0), (50, 14)])
        layout = TrackLayout((), (Turnout((), main, branch),))
        bed = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
        ).formation
        self.assertEqual(bed.running_axes, (main,))
        extent = shapely.box(-51.65, -25, 51.65, 25)
        shoulder = ballast_shoulders([(bed, ())], [(bed, "rail ballast")], extent)[
            id(bed)
        ]
        for axis in (main, branch):
            for direction in (axis, axis.reverse()):
                cars = passenger_car(direction)
                self.assertTrue(shapely.covers(shoulder.footprint, cars).all())

    def test_shared_ballast_trims_only_the_shoulder_beside_an_existing_track(self):
        routes = tuple(shapely.LineString([(0, y), (80, y)]) for y in (0, 2.75))
        neighbor = shapely.box(15, -5, 65, -1.55)
        beds = plan_surface_rail(
            (),
            shapely.box(-5, -10, 85, 10),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=routes,
            reserved_beds=(neighbor,),
        )
        for axis in routes:
            path, _ = route_train(beds, axis.coords[0], axis.coords[-1])
            self.assertAlmostEqual(path.length, axis.length)
        for bed, _ in beds:
            self.assertTrue(bed.footprint.disjoint(neighbor))

    def test_crop_before_turnout_keeps_both_arms_on_shared_sleepers(self):
        domain = ("rail", 0, "", "", False)
        pivot = (0, 0)
        courses = tuple(
            (
                (RouteNode(pivot, domain), RouteNode(point, domain)),
                shapely.LineString([pivot, point]),
            )
            for point in ((-60, 0), (100, 0), (100, 10))
        )
        graph = SimpleNamespace(rail_paths=(), rail_geometry=None, portals=())
        extent = shapely.box(20 - BALLAST_WIDTH / 2, -15, 110, 25)
        routes = tuple(line for _, line in courses)
        beds = plan_surface_rail(
            (),
            extent,
            lambda xy: 0.3 * xy[:, 1] * np.clip((65 - xy[:, 0]) / 45, 0, 1),
            blocked=(),
            routes=routes,
            courses=courses,
            graph=graph,
        )
        for y in (0, 10):
            start, stop = (20, y / 5), (100, y)
            forward, _ = route_train(beds, start, stop)
            reverse, _ = route_train(beds, stop, start)
            self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

        independent = plan_surface_rail(
            (), extent, lambda xy: np.zeros(len(xy)), blocked=(), routes=routes
        )
        self.assertFalse(any(len(bed.running_axes) > 1 for bed, _ in independent))

    def test_parallel_passage_survives_a_crop_between_the_switches(self):
        direct = shapely.LineString([(0, 0), (160, 0)])
        detour = shapely.LineString([(0, 0), (20, 1.4), (140, 1.4), (160, 0)])
        adjacent = shapely.LineString([(10, 3.8), (155, 3.8)])
        for limit, routes in (
            (90, (detour, direct, adjacent)),
            (170, (adjacent, direct.reverse(), detour)),
        ):
            with self.subTest(limit=limit):
                beds = plan_surface_rail(
                    (),
                    shapely.box(-10, -15, limit, 15),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    routes=routes,
                )
                for line in (direct, adjacent):
                    start, end = line.coords
                    stop = (min(end[0], limit - BALLAST_WIDTH / 2), end[1])
                    path, _ = route_train(beds, start, stop)
                    self.assertAlmostEqual(path.length, stop[0] - start[0])

    def test_switch_keeps_both_exits_when_the_straight_track_starts_late(self):
        domain = ("rail", 0, "", "", False)
        start, pivot, main, branch = (-60, 0), (0, 0), (120, 0), (120, 18)
        courses = tuple(
            (
                (RouteNode(pivot, domain), RouteNode(point, domain)),
                shapely.LineString([pivot, point]),
            )
            for point in (start, main, branch)
        )
        for offset in (18, 22, 24):
            with self.subTest(offset=offset):
                beds = plan_surface_rail(
                    (),
                    shapely.box(-65, -10, 130, 30),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    routes=(
                        shapely.LineString([start, (-2, 0)]),
                        shapely.LineString([(offset, 0), main]),
                        shapely.LineString([pivot, branch]),
                    ),
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                for end in (main, branch):
                    forward, _ = route_train(beds, start, end)
                    reverse, _ = route_train(beds, end, start)
                    self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

    def test_curved_turnout_exit_reconnects_beyond_the_first_sleeper(self):
        domain = ("rail", 0, "", "", False)
        start, pivot, end = (-110, 0), (0, 0), (120, 30)
        courses = tuple(
            (
                (RouteNode(pivot, domain), RouteNode(point, domain)),
                shapely.LineString([pivot, point]),
            )
            for point in (start, (120, 0), end)
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-130, -30, 130, 40),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=(
                shapely.LineString([start, pivot]),
                shapely.LineString([(2, 0.5), end]),
            ),
            courses=courses,
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        route, _ = route_train(beds, start, end)
        reverse, _ = route_train(beds, end, start)
        self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))
        stops = [route.interpolate(distance).coords[0] for distance in (24, -30)]
        partial, selected = route_train(beds, *stops)
        back, _ = route_train(beds, *reversed(stops))
        self.assertAlmostEqual(partial.length, route.length - 54)
        self.assertTrue(partial.equals_exact(back.reverse(), 1e-6))
        self.assertEqual(route_train(selected, start, end)[0], route)
        offset = route.distance(shapely.Point(pivot))
        self.assertGreater(offset, 0)
        self.assertLessEqual(offset, ALIGNMENT_ALLOWANCE_M)

    def test_reprojected_stop_serves_both_exits_only_on_the_shared_lead(self):
        main = shapely.LineString([(-50, 0), (50, 0)])
        branch = shapely.LineString([(-50, 0), (20, 0), (50, 4)])
        layout = TrackLayout((), (Turnout((), main, branch),))
        bed = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
        )
        beds = [bed.product()]
        for exit_point in ((50, 0), (50, 4)):
            reference, _ = route_train(beds, (-15, 0), exit_point)
            shifted = (-15, 0.0001)
            forward, _ = route_train(beds, shifted, exit_point)
            reverse, _ = route_train(beds, exit_point, shifted)
            self.assertTrue(forward.equals_exact(reference, 1e-6))
            self.assertTrue(reverse.equals_exact(reference.reverse(), 1e-6))
            with self.assertRaisesRegex(ValueError, "no continuous rail path"):
                route_train(beds, (20.1, 0.006), exit_point)

    def test_stops_follow_the_fitted_axis_without_bridging_gaps(self):
        from outshine.architecture.transport.rail_itineraries import FixedRailTrack
        from outshine.architecture.transport.tram_rails import RAIL_HEAD_WIDTH_M

        def track(a, b):
            return FixedRailTrack(
                shapely.LineString([a, b]), 1.435, lambda xy: np.zeros(len(xy))
            ), ()

        offset = RAIL_HEAD_WIDTH_M / 4
        line = track((0, 0), (60, 0))
        start, stop = (10, offset), (50, -offset)
        path, _ = route_train([line], start, stop)
        self.assertEqual(list(path.coords), [(10, 0), (50, 0)])
        self.assertEqual(route_train([line], stop, start)[0], path.reverse())
        crossing = track((10, -5), (10, 5))
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            route_train([line, crossing], (10 + offset, offset), stop)
        for outside in ((-offset, 0), (10, RAIL_HEAD_WIDTH_M)):
            with self.assertRaisesRegex(ValueError, "no continuous rail path"):
                route_train([line], outside, stop)
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            route_train([line, track((60 + offset, 0), (100, 0))], start, (90, 0))

    def test_overlapping_branch_uses_the_free_track_after_a_switch(self):
        domain = ("rail", 0, "", "", False)
        start = (-50, 0)
        main, right, left = (150, 0), (150, -18.75), (150, 12.2)
        fork = (28, -3.5)
        lines = [[(0, 0), end] for end in (start, main, fork)]
        lines.append([(32, 0.4), left])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        routes = tuple(
            shapely.LineString(line)
            for line in (
                [(-1, 0), start],
                [(1, 0), main],
                [fork, right],
                [(62, 3.4), left],
            )
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-55, -25, 160, 20),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=routes,
            courses=courses,
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        for end in (main, right, left):
            forward, _ = route_train(beds, start, end)
            reverse, _ = route_train(beds, end, start)
            self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))
        for bed, _ in beds:
            for section in bed.open_ends:
                self.assertLess(bed.footprint.distance(section.centroid), 1e-5)

    def test_inferred_merge_feeds_both_exits_of_the_next_switch(self):
        domain = ("rail", 0, "", "", False)
        west, north = (-70, 0), (-70, 8.4)
        joint, east, branch = (0, 0), (120, 0), (120, 18)
        siding = ((-70, 11.5), (-60, 10))
        bore = TerrainTunnel(
            shapely.box(-57, -20, -53, 20),
            shapely.Polygon(),
            np.array(
                [[(-57, -20, -6), (-53, -20, -6)], [(-57, 20, -6), (-53, 20, -6)]]
            ),
            profile_triangles(2, 2),
            (0, 1),
            PREFERRED_CLEARANCE,
        )
        lines = ((west, joint), (joint, east), (joint, branch), (north, (-16, 0.3)))
        for tunnels, tracks in (((), lines), ((bore,), (*lines, siding))):
            with self.subTest(over_tunnel=bool(tunnels)):
                courses = tuple(
                    (
                        tuple(RouteNode(p, domain) for p in line),
                        shapely.LineString(line),
                    )
                    for line in tracks
                )
                beds = plan_surface_rail(
                    (),
                    shapely.box(-80, -10, 130, 30),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    tunnels=tunnels,
                    routes=tuple(line for _, line in courses),
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                for inlet in (west, north):
                    for outlet in (east, branch):
                        forward, _ = route_train(beds, inlet, outlet)
                        reverse, _ = route_train(beds, outlet, inlet)
                        self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

                if tunnels:
                    route, _ = route_train(beds, *siding)
                    self.assertAlmostEqual(
                        route.length, shapely.LineString(siding).length
                    )

    def test_approach_stopping_inside_the_gauge_joins_only_its_own_level(self):
        start, end, siding = (-60, 0), (150, 0), (150, 15)
        main = shapely.LineString([start, end])
        arm = shapely.LineString([(4, 0.4), siding])
        routes = (main, shapely.LineString([(34, 3.4), siding]))

        def course(line, level):
            domain = ("rail", level, "", "", False)
            return tuple(RouteNode(p, domain) for p in line.coords), line

        def plan(branch, level):
            return plan_surface_rail(
                (),
                shapely.box(-70, -10, 160, 28),
                lambda xy: np.where(xy[:, 1] > 1.65, 0.0, 2.0),
                blocked=(),
                routes=routes,
                courses=(course(main, 0), course(branch, level)),
                graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
            )

        for branch in (arm, arm.reverse()):
            beds = plan(branch, 0)
            for target in (end, siding):
                forward, _ = route_train(beds, start, target)
                reverse, _ = route_train(beds, target, start)
                self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            route_train(plan(arm, 1), start, siding)

    def test_four_arm_crossing_keeps_the_only_clear_through_track(self):
        domain = ("rail", 0, "", "", False)
        node = (0, 0)
        start, end = (-40, 0), (40, 0)
        courses = tuple(
            (
                (RouteNode(node, domain), RouteNode(tip, domain)),
                shapely.LineString([node, tip]),
            )
            for tip in (start, end, (-40, 6), (40, -6))
        )
        routes = (
            shapely.LineString([start, node]),
            shapely.LineString([(1.65, 0), end]),
        )

        def plan(blocked):
            return plan_surface_rail(
                (),
                shapely.box(-50, -9, 50, 9),
                lambda xy: np.zeros(len(xy)),
                blocked=blocked,
                routes=routes,
                courses=courses,
                graph=SimpleNamespace(
                    contacts=(),
                    rail_cut_links=(),
                    rail_paths=(),
                    rail_geometry=None,
                    portals=(),
                ),
            )

        beds = plan(())
        forward, _ = route_train(beds, start, end)
        reverse, _ = route_train(beds, end, start)
        self.assertAlmostEqual(forward.length, 80)
        self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            route_train(plan((shapely.box(0.6, -2, 1, 2),)), start, end)

    def test_station_crossing_keeps_an_unrelated_track_and_the_other_portal(self):
        node = (0, 0)
        start, stop = (-40, 0), (65, 0)
        domain = ("rail", 0, "", "", False)
        courses = [
            (
                (RouteNode(node, domain), RouteNode(tip, domain)),
                shapely.LineString([node, tip]),
            )
            for tip in (start, (40, 0), (-40, 6), (40, -6))
        ]
        portals = [
            SimpleNamespace(
                ground=nodes[-1],
                structure=RouteNode(line.coords[-1], ("rail", -1, "tunnel", "", False)),
                enter_modes={"rail"},
            )
            for nodes, line in courses
            if line.coords[-1][0] > 0
        ]
        graph = SimpleNamespace(rail_paths=(), rail_geometry=None, portals=portals)
        neighbor = shapely.LineString([(-40, -5), (0, -5)])
        roof = shapely.box(40, -3, 70, 3)
        hall = StationHall(
            roof, roof, 0, 8, roof=roof, surface_joints=frozenset([(40, 0)])
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-50, -10, 75, 10),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            courses=courses,
            graph=graph,
            overpasses=(hall,),
            routes=(
                shapely.LineString([start, node]),
                shapely.LineString([(1.65, 0), stop]),
                neighbor,
            ),
        )
        for a, b in [(start, stop), (stop, start), tuple(neighbor.coords)]:
            axis, _ = route_train(beds, a, b)
            self.assertAlmostEqual(
                axis.length, shapely.Point(a).distance(shapely.Point(b))
            )
        self.assertFalse(
            any(bed.footprint.covers(shapely.Point(40, -6)) for bed, _ in beds)
        )

    def test_branch_reaches_trimmed_track_between_two_switches(self):
        domain = ("rail", 0, "", "", False)
        lines = [[(0, 0), end] for end in ((-50, 0), (80, 0), (80, 10))]
        lines.extend([[(80, 10), end] for end in ((120, 15), (120, 24))])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        stock = (
            shapely.LineString([(-1, 0), (-50, 0)]),
            shapely.LineString([(1, 0), (80, 0)]),
        )
        for offset in (0.0, 0.5):
            with self.subTest(offset=offset):
                end = (76, 9.5 + offset)
                exit_axis = shapely.LineString([(48, 6 + offset), end])
                beds = plan_surface_rail(
                    (),
                    shapely.box(-55, -15, 90, 15),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    routes=(*stock, exit_axis),
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                main, _ = route_train(beds, (-50, 0), (80, 0))
                self.assertAlmostEqual(main.length, 130)
                if offset:
                    with self.assertRaises(ValueError):
                        route_train(beds, (-50, 0), end)
                else:
                    branch, _ = route_train(beds, (-50, 0), end)
                    self.assertAlmostEqual(
                        branch.length, 50 + np.hypot(*end), delta=0.1
                    )

    def test_trimmed_straight_exit_leaves_the_shared_toe_to_the_branch(self):
        domain = ("rail", 0, "", "", False)
        inlet, straight, fork = (-50, 0), (100, 0), (100, 8)
        courses = tuple(
            (
                (RouteNode((0, 0), domain), RouteNode(end, domain)),
                shapely.LineString([(0, 0), end]),
            )
            for end in (inlet, straight, fork)
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-55, -10, 105, 25),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=(
                shapely.LineString([(-1, 0), inlet]),
                shapely.LineString([(42, 0), straight]),
                shapely.LineString([(0, 0), fork]),
            ),
            courses=courses,
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        for exit_point in (straight, fork):
            forward, _ = route_train(beds, inlet, exit_point)
            reverse, _ = route_train(beds, exit_point, inlet)
            self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

    def test_train_can_take_both_exits_after_a_short_shared_stem(self):
        domain = ("rail", 0, "", "", False)
        lines = [[(0, 0), end] for end in ((-50, 0), (80, 0), (80, 10))]
        lines.extend([[(80, 10), end] for end in ((160, 20), (160, 36))])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        routes = tuple(
            shapely.LineString(line)
            for line in (
                [(-1, 0), (-50, 0)],
                [(1, 0), (80, 0)],
                [(68, 8.5), (78, 9.75)],
                [(80, 10), (160, 20)],
                [(100, 16.5), (160, 36)],
            )
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-55, -15, 170, 45),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=routes,
            courses=courses,
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        for target in ((80, 0), (160, 20), (160, 36)):
            with self.subTest(target=target):
                route, _ = route_train(beds, (-50, 0), target)
                reverse, _ = route_train(beds, target, (-50, 0))
                self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))

    def test_linked_switch_spreads_a_level_change_over_the_retained_tracks(self):
        domain = ("rail", 0, "", "", False)
        inlet, straight, fork, exit_point = (-50, 0), (80, 0), (80, 10), (160, 20)
        lines = [[(0, 0), end] for end in (inlet, straight, fork)]
        lines.extend([[fork, end] for end in (exit_point, (160, 30))])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        routes = tuple(
            shapely.LineString(line)
            for line in (
                [(-1, 0), inlet],
                [(1, 0), straight],
                [(54, 6.75), (78, 9.75)],
                [fork, exit_point],
            )
        )

        def height(xy):
            return np.where((xy[:, 0] >= 79) & (xy[:, 1] > 5), 0.10, 0.0)

        beds = plan_surface_rail(
            (),
            shapely.box(-55, -10, 170, 35),
            height,
            blocked=(),
            routes=routes,
            courses=courses,
            graph=SimpleNamespace(rail_paths=(), rail_geometry=None, portals=()),
        )
        route, _ = route_train(beds, inlet, exit_point)
        reverse, _ = route_train(beds, exit_point, inlet)
        self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))
        main, _ = route_train(beds, inlet, straight)
        self.assertAlmostEqual(main.length, 130)

    def test_short_stem_continues_on_the_only_built_exit(self):
        domain = ("rail", 0, "", "", False)
        inlet, straight, fork = (-16, 0), (80, 0), (36, 4.5)
        exits = ((84, 10.5), (84, 14))
        lines = [[(0, 0), end] for end in (inlet, straight, fork)]
        lines.extend([[fork, end] for end in exits])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        for end in exits:
            with self.subTest(exit=end):
                routes = tuple(
                    shapely.LineString(line)
                    for line in (
                        [(-2, 0), inlet],
                        [(1, 0), straight],
                        [(28, 3.5), (34, 4.25)],
                        [fork, end],
                    )
                )
                beds = plan_surface_rail(
                    (),
                    shapely.box(-20, -8, 90, 20),
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    routes=routes,
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                for target in (straight, end):
                    route, _ = route_train(beds, inlet, target)
                    reverse, _ = route_train(beds, target, inlet)
                    self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))
                missing = next(point for point in exits if point != end)
                with self.assertRaisesRegex(ValueError, "no continuous rail path"):
                    route_train(beds, inlet, missing)

    def test_missing_shared_track_reaches_only_unambiguous_portal_exit(self):
        domain = ("rail", 0, "", "", False)
        fork = (32, 1.3)
        main, branch, adjacent = (180, 0), (182, 28), (182, 16)
        lines = [[(0, 0), end] for end in ((-50, 0), main, fork)]
        lines.extend([[fork, adjacent], [fork, branch]])
        courses = tuple(
            (tuple(RouteNode(p, domain) for p in line), shapely.LineString(line))
            for line in lines
        )
        portals = [
            SimpleNamespace(
                ground=nodes[-1],
                structure=RouteNode(line.coords[-1], ("rail", -1, "tunnel", "", False)),
                enter_modes={"rail"},
            )
            for nodes, line in courses[-2:]
        ]

        def plan(*extra, links=courses):
            routes = [
                shapely.LineString(line)
                for line in (
                    [(-2, 0), (-50, 0)],
                    [(1, 0), main],
                    [(62, 6.64), branch],
                    *extra,
                )
            ]
            return plan_surface_rail(
                (),
                shapely.box(-55, -15, 190, 40),
                lambda xy: np.zeros(len(xy)),
                blocked=(),
                routes=routes,
                courses=links,
                graph=SimpleNamespace(
                    rail_paths=(), rail_geometry=None, portals=portals
                ),
            )

        beds = plan()
        for end in (main, branch):
            route, _ = route_train(beds, (-50, 0), end)
            reverse, _ = route_train(beds, end, (-50, 0))
            self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))
        both = plan([(92, 7.18), adjacent])
        for start, end in [((62, 6.64), branch), ((92, 7.18), adjacent)]:
            route, _ = route_train(both, start, end)
            self.assertAlmostEqual(
                route.length, shapely.Point(start).distance(shapely.Point(end))
            )

        nodes, line = courses[-1]
        elevated = RouteNode(fork, ("rail", 1, "bridge", "", False))
        stacked = plan(links=(*courses[:-1], ((elevated, nodes[-1]), line)))
        with self.assertRaisesRegex(ValueError, "no continuous rail path"):
            route_train(stacked, (-50, 0), branch)

    def test_covered_station_approaches_share_ballast_without_a_retaining_wall(self):
        outline = shapely.box(-20, -10, 20, 10)
        domain = ("rail", 0, "", "", False)
        routes = []
        courses = []
        portals = []
        for y in (0, 3.05):
            joint = (-20, y)
            lead = shapely.LineString([(-90, y), joint])
            nodes = tuple(RouteNode(point, domain) for point in lead.coords)
            courses.append((nodes, lead))
            portals.append(
                SimpleNamespace(
                    ground=nodes[-1],
                    structure=RouteNode(joint, ("rail", -1, "tunnel", "", False)),
                    enter_modes={"rail"},
                )
            )
            routes.append(shapely.LineString([*lead.coords, (90, y)]))
        graph = SimpleNamespace(rail_paths=(), rail_geometry=None, portals=portals)
        hall = StationHall(
            outline,
            outline,
            0,
            7,
            roof=outline,
            surface_joints=frozenset(line.coords[-1] for _, line in courses),
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-100, -20, 100, 20),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=routes,
            courses=courses,
            graph=graph,
            overpasses=(hall,),
        )
        [(bed, _)] = beds
        self.assertTrue(bed.footprint.covers(shapely.box(-85, 0, 85, 3.05)))
        for axis in routes:
            path, _ = route_train(beds, axis.coords[0], axis.coords[-1])
            self.assertAlmostEqual(path.length, axis.length)

    def test_clipping_a_turnout_preserves_the_through_journey(self):
        domain = ("rail", 0, "", "", False)
        node = (0, 0)
        start = (-100, -12)
        courses = tuple(
            (
                (RouteNode(node, domain), RouteNode(tip, domain)),
                shapely.LineString([node, tip]),
            )
            for tip in (start, (100, 10), (100, 22))
        )
        for reach in (14, 22):
            with self.subTest(reach=reach):
                beds = plan_surface_rail(
                    (),
                    shapely.box(-105, -30, reach + BALLAST_WIDTH / 2, 20),
                    lambda xy: np.where(xy[:, 0] > 0, -1.01, 0.0),
                    blocked=(),
                    routes=tuple(line for _, line in courses),
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                end = (reach, reach / 10)
                forward, _ = route_train(beds, start, end)
                reverse, _ = route_train(beds, end, start)
                self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

    def test_through_route_can_regrade_a_free_clipped_tail(self):
        extent = shapely.box(-100, -20, 60 + BALLAST_WIDTH / 2, 20)
        domain = ("rail", 0, "", "", False)
        pivot = (0, 0)
        lines = [
            shapely.LineString([pivot, end]) for end in [(-90, 0), (60, 0), (60, 8)]
        ]
        courses = [
            (tuple(RouteNode(point, domain) for point in line.coords), line)
            for line in lines
        ]
        turn = Turnout(
            (0, 1, 2),
            *(shapely.LineString([(-90, 0), pivot, end]) for end in [(60, 0), (60, 8)]),
        )

        def height(xy):
            return np.where(xy[:, 0] > 0, -1.0, 0.0)

        formations = plan_surface_rail(
            (),
            extent,
            height,
            blocked=(),
            routes=(
                shapely.LineString([(-90, 0), pivot]),
                shapely.LineString([(1.65, 0), (60, 0)]),
            ),
        )

        def connect(beds):
            connect_turnout_routes(
                beds,
                (turn,),
                courses,
                extent,
                height,
                shapely.Polygon(),
                (),
                (),
                shapely.STRtree([]),
                default_rail_design,
            )

        terminal = shapely.LineString([(60, -1), (60, 1)])
        attached = [
            (replace(bed, open_ends=(terminal,)), products)
            if bed.footprint.intersects(terminal)
            else (bed, products)
            for bed, products in formations
        ]

        def terminal_heights(beds):
            [bed] = [bed for bed, _ in beds if terminal in bed.open_ends]
            return bed.surface.partition_heights(shapely.get_coordinates(terminal))

        original = terminal_heights(attached)
        connect(attached)
        np.testing.assert_allclose(terminal_heights(attached), original)

        connect(formations)
        for start, stop in [((-90, 0), (60, 0)), ((60, 0), (-90, 0))]:
            path, _ = route_train(formations, start, stop)
            self.assertAlmostEqual(path.length, 150)

    def test_station_turnout_preserves_the_tunnel_approach(self):
        extent = shapely.box(-10, -20, 190, 20)

        def height(xy):
            return np.zeros(len(xy))

        pivot = (40, 0)
        mouth = (170, 0)
        lines = [shapely.LineString([pivot, end]) for end in [(0, 0), mouth, (90, 7)]]
        domain = ("rail", 0, "", "", False)
        courses = [
            (tuple(RouteNode(point, domain) for point in line.coords), line)
            for line in lines
        ]
        portal = SimpleNamespace(
            ground=courses[1][0][-1],
            structure=RouteNode(mouth, ("rail", -1, "tunnel", "", False)),
            enter_modes={"rail"},
        )
        leads = rail_tunnel_leads(courses, SimpleNamespace(portals=[portal]))
        turn = Turnout(
            (0, 1, 2),
            *(shapely.LineString([(0, 0), pivot, end]) for end in [mouth, (90, 7)]),
        )
        roof = shapely.box(170, -5, 190, 5)
        hall = StationHall(
            roof, roof, 0, 8, roof=roof, surface_joints=frozenset([mouth])
        )
        shoulder = shapely.box(20, BALLAST_WIDTH / 2 - 0.05, 65, 3)
        clear = shapely.Polygon()
        obstructed = shapely.box(20, 1, 65, 3)
        for x, blocked in (
            (160, clear),
            (170, clear),
            (170, shoulder),
            (170, obstructed),
            (185, clear),
        ):
            with self.subTest(stop=x, blocked=blocked):
                formations = plan_surface_rail(
                    (),
                    extent,
                    height,
                    blocked=(),
                    routes=(
                        shapely.LineString([(0, 0), (38.35, 0)]),
                        shapely.LineString([pivot, (x, 0)]),
                    ),
                )
                connect_turnout_routes(
                    formations,
                    (turn,),
                    courses,
                    extent,
                    height,
                    blocked,
                    (),
                    (hall,) if x > 170 else (),
                    leads,
                    default_rail_design,
                )
                if x > 170:
                    for start, stop in [((0, 0), (x, 0)), ((x, 0), (0, 0))]:
                        path, _ = route_train(formations, start, stop)
                        self.assertAlmostEqual(path.length, x)
                    continue
                tie = _matching_formation(
                    lines[1].reverse(), [bed for bed, _ in formations]
                )
                self.assertIsNotNone(tie)
                if blocked is obstructed:
                    self.assertEqual(tie.approach.length, 130)
                    with self.assertRaisesRegex(ValueError, "no continuous rail path"):
                        route_train(formations, (0, 0), mouth)
                elif x == 170:
                    self.assertEqual(tie.approach.coords[0], mouth)
                    end = tie.approach.coords[-1]
                    self.assertTrue(lines[1].dwithin(shapely.Point(end), 1e-6))
                    self.assertGreater(tie.approach.length, BALLAST_WIDTH)
                    for start, stop in [((0, 0), mouth), (mouth, (0, 0))]:
                        path, _ = route_train(formations, start, stop)
                        self.assertAlmostEqual(path.length, 170)
                    self.assertIsNone(tie.continuation)
                else:
                    route, _ = route_train(formations, (0, 0), (x, 0))
                    self.assertAlmostEqual(route.length, 160)
                    self.assertAlmostEqual(tie.approach.length, 10)
                    self.assertAlmostEqual(tie.grade, 0)
                    self.assertAlmostEqual(tie.elevation, BALLAST_DEPTH)

    def test_short_turnout_stem_joins_an_oblique_deck(self):
        track = shapely.LineString([(-40, -3.2), (0, 0)])
        deck = SimpleNamespace(
            tracks=(track,),
            mode="rail",
            footprint=track.buffer(2, cap_style="flat"),
            height=lambda p: 0.0,
            turnouts=(),
            track_recipe=lambda t: default_rail_design(t).track,
        )
        for stem in (3.1, 4.0, 5.85):
            with self.subTest(stem=stem):
                pivot = (stem, 0)
                domain = ("rail", 0, "", "", False)
                courses = tuple(
                    (
                        (RouteNode(pivot, domain), RouteNode(end, domain)),
                        shapely.LineString([pivot, end]),
                    )
                    for end in ((0, 0), (104, 0), (104, 4))
                )
                extent = shapely.box(-50, -15, 110, 15)
                beds = plan_surface_rail(
                    (),
                    extent,
                    lambda xy: np.zeros(len(xy)),
                    blocked=(),
                    decks=(deck,),
                    routes=tuple(axis for _, axis in courses),
                    courses=courses,
                    graph=SimpleNamespace(
                        rail_paths=(), rail_geometry=None, portals=()
                    ),
                )
                network = [
                    *beds,
                    *((span, ()) for span in deck_tracks((), (deck,), extent)),
                ]
                for stop in ((104, 0), (104, 4)):
                    start = track.coords[0]
                    forward, _ = route_train(network, start, stop)
                    reverse, _ = route_train(network, stop, start)
                    self.assertTrue(forward.equals_exact(reverse.reverse(), 1e-6))

    def test_competing_ground_routes_keep_a_train_path_to_the_deck(self):
        track = shapely.LineString([(-40, 0), (0, 0)])
        deck = SimpleNamespace(
            tracks=(track,),
            mode="rail",
            footprint=shapely.box(-40, -2, 0, 2),
            height=lambda p: 3.0,
            turnouts=(),
            track_recipe=lambda t: default_rail_design(t).track,
        )
        extent = shapely.box(-50, -40, 210, 40)
        domain = ("rail", 0, "", "", False)
        routes = tuple(shapely.LineString([(0, 0), (200, y)]) for y in (-7, 20))
        courses = [
            (tuple(RouteNode(p, domain) for p in line.coords), line) for line in routes
        ]
        beds = plan_surface_rail(
            (),
            extent,
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            decks=(deck,),
            routes=routes,
            courses=courses,
        )
        network = [*beds, *((span, ()) for span in deck_tracks((), (deck,), extent))]
        leads = [bed for bed, _ in beds if np.linalg.norm(bed.centreline[0]) < 1e-5]
        self.assertEqual(len(leads), 1)
        start, stop = track.coords[0], tuple(leads[0].centreline[-1])
        for a, b in ((start, stop), (stop, start)):
            route, _ = route_train(network, a, b)
            self.assertTrue(route.covers(track))

    def test_train_can_take_an_oblique_ramp_from_deck_to_surface(self):
        track = shapely.LineString([(-40, 0), (0, 0)])
        deck = SimpleNamespace(
            tracks=(track,),
            mode="rail",
            footprint=shapely.box(-40, -2, 0, 2),
            height=lambda p: 1.5,
            turnouts=(),
            track_recipe=lambda t: default_rail_design(t).track,
        )
        line = shapely.LineString([(0, 0), (200, 25)])
        extent = shapely.box(-50, -10, 210, 36)
        features = [("transportation", line, {"class": "rail"})]
        vertices = np.c_[np.array(extent.exterior.coords[:4]), np.zeros(4)]
        ramps = plan_rail_approaches(
            (deck,),
            features,
            extent,
            shapely.Polygon(),
            vertices,
            np.array([[0, 1, 2, 3]]),
            lambda xy: np.zeros(len(xy)),
            BALLAST_WIDTH,
            BALLAST_DEPTH,
        )
        ramp = ramps[(track, -1)]
        spans = list(deck_tracks((), (deck,), extent, approaches=ramps))
        beds = plan_surface_rail(
            (),
            extent,
            lambda xy: np.zeros(len(xy)),
            blocked=(ramp.footprint,),
            routes=(line,),
            deck_approaches=ramps,
        )
        network = [*beds, *((span, ()) for span in spans)]
        start, stop = track.coords[0], line.coords[-1]
        route, _ = route_train(network, start, stop)
        reverse, _ = route_train(network, stop, start)
        self.assertTrue(route.equals_exact(reverse.reverse(), 1e-6))

    def test_fitted_ramp_meets_surface_bed_in_either_mapping_direction(self):
        extent = shapely.box(-50, -10, 190, 10)
        bridge = shapely.LineString([(-40, 0), (0, 0)])
        [(ramp, _)] = plan_surface_rail(
            (),
            extent,
            lambda xy: 1.05 - 0.01 * xy[:, 0],
            blocked=(),
            routes=(shapely.LineString([(0, 0), (60, 0)]),),
        )
        line = shapely.LineString([(0, 0), (180, 0)])
        for course in (line, line.reverse()):
            with self.subTest(start=course.coords[0]):
                [(bed, _)] = plan_surface_rail(
                    (),
                    extent,
                    lambda xy: np.zeros(len(xy)),
                    blocked=(ramp.footprint,),
                    routes=(course,),
                    deck_approaches={(bridge, -1): ramp},
                )
                joint = np.array([[60.0, 0.0]])
                self.assertLess(
                    shapely.LineString(bed.centreline).distance(
                        shapely.Point(joint[0])
                    ),
                    1e-6,
                )
                np.testing.assert_allclose(
                    bed.heights(joint), ramp.heights(joint), atol=1e-6
                )
                self.assertAlmostEqual(
                    bed.heights(joint + [1, 0])[0] - bed.heights(joint)[0], -0.01
                )
                self.assertLess(bed.footprint.intersection(ramp.footprint).area, 1e-6)

    def test_bridge_descent_continues_across_a_short_station_leg(self):
        deck = SimpleNamespace(
            tracks=(shapely.LineString([(-40, 0), (0, 0)]),),
            mode="rail",
            footprint=shapely.box(-40, -2, 0, 2),
            height=lambda point: 3.5,
        )
        lines = [shapely.LineString([(x, 0), (y, 0)]) for x, y in [(0, 14), (14, 175)]]
        features = [("transportation", line, {"class": "rail"}) for line in lines]
        domain = ("rail", 0, "", "", False)
        courses = [
            (tuple(RouteNode(point, domain) for point in line.coords), line)
            for line in lines
        ]
        formations = plan_surface_rail(
            features,
            shapely.box(-41, -10, 180, 10),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            decks=(deck,),
            routes=lines,
            courses=courses,
            platforms=shapely.box(6, 2, 170, 6),
        )
        route, _ = route_train(formations, (0, 0), (175, 0))
        self.assertAlmostEqual(route.length, 175)
        first, last = sorted(
            (bed for bed, _ in formations), key=lambda b: b.centreline[0, 0]
        )
        self.assertAlmostEqual(first.heights(first.centreline)[0], 3.5 + BALLAST_DEPTH)
        self.assertAlmostEqual(last.heights(last.centreline)[-1], BALLAST_DEPTH)

    def test_sweep_catches_a_pier_between_two_sampled_poses(self):
        axis = shapely.LineString([(0, 0), (45, 0)])
        pier = shapely.box(22, 1, 23, 2)
        cars = car_footprints(axis, length=20, width=2.8, pivot_spacing=14, step=25)
        self.assertFalse(shapely.intersects(cars, pier).any())
        swept = passenger_clearance(pier, (axis,), step=25)
        self.assertTrue(swept.covers(shapely.Point(22.5, 1.4)))

    def test_platform_keeps_clear_of_car_corners_at_the_end_of_a_track(self):
        platform = shapely.box(35, 1.4, 45, 3)
        axis = shapely.LineString([(0, 0), (40, 0)])
        reserved = passenger_clearance(platform, (axis,), step=0.1)
        last = passenger_car(axis)[-1]
        self.assertGreaterEqual(last.distance(platform.difference(reserved)), 0.05)

    def test_stopped_car_levels_both_pivots_within_travel_and_pitch(self):
        nominal = np.array([2.0, 2.0])
        platform = np.array([1.91, 2.04])
        np.testing.assert_allclose(
            stopped_floor(nominal, platform, max_grade=0.03), platform
        )
        np.testing.assert_allclose(
            stopped_floor(nominal, platform, max_grade=0.0), platform.mean()
        )
        np.testing.assert_allclose(
            stopped_floor(nominal, platform, max_grade=0.03, travel=0.05), [1.95, 2.04]
        )
        self.assertIsNone(
            stopped_floor(np.array([2.0, 2.3]), platform, max_grade=0.0, travel=0.05)
        )

    def test_rigid_car_follows_the_chord_between_pivots(self):
        xy = shapely.get_coordinates(
            shapely.Point(0, 0).buffer(100, quad_segs=512).exterior
        )
        arc = shapely.LineString(xy[:256])
        bodies = passenger_car(arc)
        distance = shapely.distance(shapely.centroid(bodies), shapely.Point(0, 0))
        np.testing.assert_allclose(distance, np.sqrt(100**2 - 7**2), atol=0.0002)
        np.testing.assert_allclose(shapely.area(bodies), 20 * 2.8)

    def test_crossover_keeps_car_ends_off_the_platform(self):
        stem = np.array([[0, 0], [-40, 0]])
        exit_axis = np.array([[0, 0], [35, 4]])
        axis, _ = join_track_axes(
            stem, exit_axis, ALIGNMENT_ALLOWANCE_M, crossover=True
        )
        platform = shapely.box(-40, -6, 0, -BALLAST_WIDTH / 2)
        self.assertFalse(shapely.intersects(platform, passenger_car(axis)).any())

    def test_exit_arc_reduces_throw_without_moving_the_contacts(self):
        raw = shapely.LineString([(-30, 0), (0, 0), (30, 2)])
        fitted = round_exit_bends(raw, BALLAST_WIDTH)
        self.assertTrue(raw.boundary.equals(fitted.boundary))
        self.assertTrue(raw.buffer(ALIGNMENT_ALLOWANCE_M).covers(fitted))

        def throw(axis):
            return shapely.distance(axis, shapely.centroid(passenger_car(axis))).max()

        self.assertLess(throw(fitted), throw(raw) / 2)

    def test_route_needs_matching_gauge_and_both_rail_seats(self):
        def track(start, stop):
            return plan_surface_rail(
                (),
                shapely.box(-42, -10, 42, 10),
                lambda points: np.zeros(len(points)),
                blocked=(),
                routes=(shapely.LineString([(start, 0), (stop, 0)]),),
            )[0]

        left = track(-35, 0)
        right = track(0, 35)
        start, end = (-35, 0), (35, 0)
        axis, _ = route_train([left, right], start, end)
        self.assertAlmostEqual(axis.length, 70)
        bed, parts = right

        def displaced(rise):
            mesh = bed.surface.mesh
            vertices = mesh.vertices.copy()
            vertices[:, 2] += rise
            return replace(bed, surface=SurfaceSampler(Mesh(vertices, mesh.triangles)))

        for other in (
            replace(bed, gauge_m=1.0),
            displaced(3),
            displaced(bed.surface.mesh.vertices[:, 1] * 0.02),
        ):
            with self.assertRaisesRegex(ValueError, "no continuous"):
                route_train([left, (other, parts)], start, end)

    def test_diverging_train_clears_the_common_lead_of_the_next_switch(self):
        first = Turnout(
            (),
            shapely.LineString([(-40, 0), (0, 0)]),
            shapely.LineString([(-40, 0), (-20, 0), (5, 1.8)]),
        )
        second = Turnout(
            (),
            shapely.LineString([(0, 0), (15, 0), (40, 0)]),
            shapely.LineString([(0, 0), (15, 0), (40, -4)]),
        )
        layout = TrackLayout((), (first, second))
        bed = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
        )
        original = bed.product()
        for exit in ((5, 1.8), (40, 0), (40, -4)):
            for start, end in (((-40, 0), exit), (exit, (-40, 0))):
                line, [(_, parts)] = route_train([original], start, end)
                self.assertEqual(line.coords[0], start)
                self.assertEqual(line.coords[-1], end)
                height = indexed_surface_elevations(parts.heads[1:])
                for side in (-1, 1):
                    head = line.offset_curve(side * RAIL_HEAD_SPACING_M / 2)
                    probes = shapely.line_interpolate_point(
                        head, np.arange(0.025, head.length, 0.05)
                    )
                    self.assertTrue(
                        np.isfinite(height(shapely.get_coordinates(probes))).all()
                    )

    def test_crossover_avoids_a_fixed_track_that_blocks_the_shorter_route(self):
        turns = []
        t = np.linspace(0, 1, 21)
        for side in (-1, 1):
            start = (60 * side, 0)
            bend = np.column_stack(((48 - 40 * t) * side, 3 * (1 - np.cos(np.pi * t))))
            turns.append(
                Turnout(
                    (),
                    shapely.LineString([start, (0, 0)]),
                    shapely.LineString([start, *bend, (0, 6)]),
                )
            )
        crossing = shapely.LineString([(-6, -6), (-6, 2)])
        layout = TrackLayout((crossing,), tuple(turns))
        bed = fit_rail_bed(
            ballast_area(layout.axes),
            layout,
            layout.axes,
            lambda xy: np.zeros(len(xy)),
            (),
            (),
        )
        self.assertEqual(bed.hardware.positions, (True, False))
        original = bed.product()
        for direction in (1, -1):
            line, [(selected, meshes)] = route_train(
                [original], (-60 * direction, 0), (60 * direction, 0)
            )
            self.assertIs(meshes.sleepers, original[1].sleepers)
            self.assertIs(meshes.feet, original[1].feet)
            self.assertIs(meshes.webs, original[1].webs)
            self.assertIsNot(meshes.heads, original[1].heads)
            self.assertEqual(selected.running_axes, layout.running_axes((True, True)))
            self.assertEqual(line.coords[0], (-60 * direction, 0))
            self.assertAlmostEqual(
                line.length, sum(turn.branch.length for turn in turns)
            )
            self.assertFalse(shapely.intersects(passenger_car(line), crossing).any())
        self.assertEqual(original[0].running_axes, layout.running_axes((True, False)))
        with self.assertRaisesRegex(ValueError, "no continuous"):
            route_train([original], (-60, 0), (0, 0))
