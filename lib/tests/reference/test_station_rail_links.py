import unittest
from dataclasses import replace
from itertools import permutations, product
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.boarding_pads import fit_boarding_pads
from outshine.architecture.buildings.boarding_walks import (
    fit_boarding_walks,
)
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.buildings.covered_station_rails import (
    covered_station_rails,
    join_covered_rail_axes,
)
from outshine.architecture.buildings.platform_ramps import fit_crossing_walks
from outshine.architecture.buildings.platform_side_stairs import (
    _combine,
    plan_platform_side_stairs,
)
from outshine.architecture.buildings.rail_cross_track_covers import (
    clear_station_overhangs,
    plan_cross_track_covers,
)
from outshine.architecture.buildings.rail_station import (
    StationHall,
    plan_surface_station_halls,
)
from outshine.architecture.buildings.station_grade import (
    fit_deck_clearance,
    station_grade,
)
from outshine.architecture.buildings.station_rail_links import (
    draw_station_rail_link,
    plan_station_rail_links,
    station_aisles,
    through_station_hall,
)
from outshine.architecture.buildings.station_stops import _spans_door, boarding_stop
from outshine.architecture.buildings.station_walks import fit_platform_access
from outshine.architecture.buildings.surface_platforms import (
    MAXIMUM_BOARDING_ERROR_M,
    PlatformLanding,
    SurfacePlatform,
    _boarding_edges,
    ballast_partition,
    fit_platform_layout,
    plan_surface_platforms,
    platform_rims,
    seat_platform_fronts,
    station_walk_reservations,
)
from outshine.architecture.transport.bridge_approach import earthwork_meshes
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.elevated_rail import (
    ElevatedRailDeck,
    deck_footprint,
)
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pavement_junction_fit import peak_surface_change
from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.platform_surfaces import draw_elevated_platform
from outshine.architecture.transport.rail_arch import plan_rail_arch
from outshine.architecture.transport.rail_deck_alignment import approach_rise
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
)
from outshine.architecture.transport.rail_network import route_ground_rail
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    PLATFORM_REACH_M,
    RAIL_CONTACT_TOLERANCE_M,
)
from outshine.architecture.transport.rail_vehicle import car_footprints
from outshine.architecture.transport.station_lighting import station_luminaires
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.architecture.transport.viaduct_tracks import ViaductTrack
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.lattice import terrain_grid
from outshine.world.mesh import assemble

from lib.tests.fixtures.infrastructure.grade_certificates import audit_ties
from lib.tests.fixtures.infrastructure.rail_vehicle import body_clearance
from lib.tests.fixtures.infrastructure.stair_review import platform_stair_profile


class StationRailLinkTest(unittest.TestCase):
    def test_station_clearance_carries_through_raised_building_parts(self):
        outline = shapely.box(-50, -20, 50, 20)
        rails = shapely.box(-50, -3, 50, 3)
        hall = StationHall(rails, rails, 0, 8, roof=rails)
        part = building_form(
            shapely.box(-25, -15, 25, 15),
            3,
            16,
            SimpleNamespace(height=lambda xy: np.zeros(len(xy))),
            None,
            (),
            "wall",
            None,
        )
        adjacent = replace(part, polygon=shapely.box(-25, 5, 25, 15))
        separate = replace(part, polygon=shapely.box(40, 0, 80, 10))
        parent = replace(part, polygon=outline, station=hall, minimum_height=0)
        fitted, other, outside, _ = clear_station_overhangs(
            [part, adjacent, separate, parent], {outline: hall}
        )
        self.assertEqual(fitted.volumes(fitted.top)[0].bottom, hall.ceiling)
        self.assertEqual(fitted.top, part.top)
        self.assertEqual(fitted.soffit, hall.ceiling)
        self.assertIs(other, adjacent)
        self.assertIs(outside, separate)

    def test_station_concourse_spans_separate_track_bays(self):
        outline = shapely.box(-5, -18, 5, 18)
        form = SimpleNamespace(
            polygon=outline, bottom=0, top=8, minimum_height=0, passages=()
        )
        platforms = [
            (
                "transportation",
                shapely.box(-25, y - 2, 25, y + 2),
                {"subclass": "platform"},
            )
            for y in (-6, 6)
        ]

        def fit(offsets):
            axes = [shapely.LineString([(-50, y), (50, y)]) for y in offsets]
            return plan_cross_track_covers(
                platforms, [form], shapely.box(-60, -40, 60, 40), axes, lambda _: 0
            )

        hall = fit([-10, -2, 2, 10])[outline]
        self.assertEqual(len(shapely.get_parts(hall.openings)), 3)
        self.assertTrue(hall.solid_below(outline).covers(shapely.Point(0, 6)))
        self.assertFalse(fit([-10, -6, -2, 2, 6, 10]))

    def test_cross_track_roof_follows_a_connected_bridge_approach(self):
        outline = shapely.box(-2, -8, 2, 8)
        form = SimpleNamespace(
            polygon=outline, bottom=0, top=8, minimum_height=0, passages=()
        )
        axes = [shapely.LineString([(-50, y), (50, y)]) for y in (-2, 2)]
        features = [
            ("transportation", shapely.box(-20, -1, 20, 1), {"subclass": "platform"})
        ]
        halls = plan_cross_track_covers(
            features, [form], shapely.box(-60, -40, 60, 40), axes, lambda _: 0
        )
        original = halls[outline]
        node = SimpleNamespace(cut=None, domain=("rail", 0, "", "", False))
        courses = [((node, node), axis) for axis in axes]
        deck = SimpleNamespace(
            mode="rail",
            courses=[shapely.LineString([(50, 2), (80, 2)])],
            height=lambda _: 6.5,
        )
        volumes = [BuildingVolume(outline, original.ceiling, 8)]
        raised = fit_deck_clearance(halls, [deck], volumes, courses)
        self.assertAlmostEqual(
            halls[outline].ceiling - original.ceiling, 6.5 - approach_rise(48)
        )
        self.assertEqual(raised[0].bottom, halls[outline].ceiling)
        self.assertGreater(raised[0].top, raised[0].bottom)
        self.assertIs(fit_deck_clearance(halls, [deck], raised, courses), raised)

    def test_wide_island_has_a_clear_path_between_opposite_boarding_edges(self):
        outline = shapely.box(0, -25, 100, 25)
        form = SimpleNamespace(
            polygon=outline, minimum_height=0, passages=(), bottom=0, top=8
        )
        tracks = [shapely.LineString([(-10, y), (90, y)]) for y in (-8, 8)]
        island = shapely.box(-5, -6, 86, 6)
        remote = shapely.box(10, 18, 50, 20)
        features = [
            ("transportation", area, {"subclass": "platform"})
            for area in (island, remote)
        ]
        hall = plan_surface_station_halls(
            features, [form], outline, lambda area: 0, tracks
        )[outline]
        walls = hall.solid_below(outline)
        self.assertTrue(walls.disjoint(shapely.box(20, -6, 22, 6)))
        self.assertTrue(walls.covers(remote))

    def test_covered_terminal_tracks_continue_from_surface_leads_to_the_stops(self):
        outline = shapely.box(0, -25, 200, 25)
        form = SimpleNamespace(
            polygon=outline, minimum_height=0, passages=(), bottom=0, top=12
        )
        extent = shapely.box(-60, -30, 150, 30)
        leads = [shapely.LineString([(-50, y), (-20, y)]) for y in (-4, 4, 14, 20)]
        tracks = [shapely.LineString([(-20, y), (185, y)]) for y in (-4, 4, 14, 20)]
        tags = {"class": "rail", "brunnel": "tunnel"}
        features = [
            ("transportation", shapely.box(0, -2, 180, 2), {"subclass": "platform"}),
            ("transportation", shapely.box(0, 18, 180, 19), {"subclass": "platform"}),
            ("transportation", tracks[0], tags),
            ("transportation", tracks[1].reverse(), tags),
            ("transportation", shapely.LineString([(185, 4), (180, 4.1)]), tags),
            ("transportation", tracks[2], tags | {"layer": -2}),
            ("transportation", tracks[3], tags | {"service": "siding"}),
        ]
        routes, covers = covered_station_rails(features, [form], extent, leads)
        self.assertCountEqual(covers[outline], tracks[:2])
        axes = join_covered_rail_axes(routes, covers[outline])
        halls = plan_surface_station_halls(
            features, [form], extent, lambda area: 0, axes, covers=covers
        )
        self.assertEqual(
            halls[outline].surface_joints,
            {point for track in tracks[:2] for point in track.coords},
        )
        solid = halls[outline].solid_below(outline)
        for rail in tracks[:2]:
            self.assertTrue(solid.disjoint(rail.intersection(extent)))
        continuation = (
            "transportation",
            shapely.LineString([(185, 4), (192, 4)]),
            tags,
        )
        self.assertFalse(
            plan_surface_station_halls(
                [*features, continuation],
                [form],
                extent,
                lambda area: 0,
                axes,
                covers=covers,
            )
        )
        self.assertFalse(covered_station_rails(features, [form], extent, leads[1:])[1])
        crossing = (
            "transportation",
            shapely.box(80, -10, 85, 10),
            {"subclass": "platform"},
        )
        self.assertFalse(
            covered_station_rails([crossing, *features[1:]], [form], extent, leads)[1]
        )

    def test_terminal_shed_opens_only_platform_tracks_across_the_view_edge(self):
        outline = shapely.box(0, -15, 100, 15)
        form = SimpleNamespace(
            polygon=outline, minimum_height=0, passages=(), bottom=0, top=6
        )
        routes = [shapely.LineString([(-20, y), (90, y)]) for y in (-4, 4, 12)]
        platform = shapely.box(-10, -2, 88, 2)
        features = [("transportation", platform, {"subclass": "platform"})]
        for extent in (shapely.box(-30, -20, 60, 20), shapely.box(-30, -20, 110, 20)):
            halls = plan_surface_station_halls(
                features, [form], extent, lambda area: 0, routes
            )
            solid = halls[outline].solid_below(outline)
            for track in routes[:2]:
                self.assertTrue(solid.disjoint(track.interpolate(50)))
            self.assertTrue(solid.covers(routes[-1].interpolate(50)))
            self.assertTrue(solid.covers(shapely.Point(98, 4)))
            self.assertFalse(
                plan_surface_station_halls(
                    features, [form], extent, lambda area: 0, routes[:1]
                )
            )

    def test_platform_tracks_meet_a_bridge_inside_the_station_wall(self):
        outline = shapely.box(0, -12, 100, 12)
        form = SimpleNamespace(
            polygon=outline, minimum_height=0, passages=(), bottom=0, top=6
        )
        routes = [shapely.LineString([(4, y), (110, y)]) for y in (-4, 4)]
        routes[1] = routes[1].reverse()
        platform = (
            "transportation",
            shapely.box(8, -2, 110, 2),
            {"subclass": "platform"},
        )
        bridges = shapely.MultiLineString([[(-20, -4), (4, -4)], [(4, 4), (-20, 4)]])

        def plan(kind, extra=()):
            features = [
                platform,
                ("transportation", bridges, {"class": "rail", "brunnel": kind}),
                *extra,
            ]
            return plan_surface_station_halls(
                features, [form], outline, lambda area: 0, routes
            )

        solid = plan("bridge")[outline].solid_below(outline)
        self.assertTrue(solid.disjoint(bridges))
        self.assertTrue(solid.covers(shapely.Point(2, 10)))
        self.assertFalse(plan("tunnel"))
        fork = (
            "transportation",
            shapely.LineString([(4, -4), (-20, -7)]),
            {"class": "rail", "brunnel": "bridge"},
        )
        self.assertFalse(plan("bridge", [fork]))

    def test_low_cross_wing_clears_the_shared_platform_and_both_tracks(self):
        shed = shapely.box(0, -12, 100, 12)
        wing = shapely.box(38, -16, 44, 16)
        forms = [
            SimpleNamespace(
                polygon=outline, minimum_height=0, passages=(), bottom=0, top=height
            )
            for outline, height in [(shed, 10), (wing, 4)]
        ]
        routes = [shapely.LineString([(-10, y), (110, y)]) for y in (-4, 4)]
        island = shapely.box(6, -2, 94, 2)
        halls = plan_surface_station_halls(
            [("transportation", island, {"subclass": "platform"})],
            forms,
            shed,
            lambda area: 0,
            routes,
        )
        room = halls[wing]
        solid = room.solid_below(wing)
        self.assertTrue(solid.disjoint(shapely.box(37, -5, 45, 5)))
        self.assertTrue(solid.contains(shapely.Point(40, 14)))
        self.assertGreater(room.ceiling, forms[1].top)
        self.assertGreaterEqual(room.ceiling_limit, room.ceiling)

    def test_wing_beside_track_clears_the_car_even_when_the_axis_misses(self):
        shed = shapely.box(0, -12, 100, 12)
        wing = shapely.box(36, -10, 52, 3.95)
        forms = [
            SimpleNamespace(polygon=p, minimum_height=0, passages=(), bottom=0, top=9)
            for p in (shed, wing)
        ]
        routes = [shapely.LineString([(-10, y), (110, y)]) for y in (-4, 4)]
        island = shapely.box(6, -2, 94, 2)
        for order in (forms, forms[::-1]):
            halls = plan_surface_station_halls(
                [("transportation", island, {"subclass": "platform"})],
                order,
                shed,
                lambda area: 0,
                routes,
            )
            room = halls[wing]
            shoulder = shapely.box(37, 2.35, 51, 3.94)
            self.assertTrue(room.lower_routes.covers(shoulder))
            self.assertTrue(room.solid_below(wing).disjoint(shoulder))
            self.assertTrue(room.solid_below(wing).covers(shapely.Point(40, -9)))

    def test_external_platform_edge_does_not_cut_a_station_wall(self):
        shed = shapely.box(0, -10, 100, 10)
        form = SimpleNamespace(
            polygon=shed, minimum_height=0, passages=(), bottom=0, top=10
        )
        platforms = [shapely.box(6, 2, 94, 4), shapely.box(-8, -4, 0, -3)]
        track = shapely.LineString([(-10, 0), (110, 0)])
        halls = plan_surface_station_halls(
            [("transportation", p, {"subclass": "platform"}) for p in platforms],
            [form],
            shed,
            lambda area: 0,
            [track],
        )
        solid = halls[shed].solid_below(shed)
        self.assertTrue(solid.disjoint(track))
        self.assertTrue(solid.covers(shapely.Point(0, -3.5)))
        self.assertFalse(solid.contains(shapely.Point(50, 3)))

    def test_wing_touching_the_platform_end_only_inherits_the_track_area(self):
        shed = shapely.box(0, -12, 100, 12)
        wing = shapely.box(94, 0, 99, 10)
        forms = [
            SimpleNamespace(polygon=p, minimum_height=0, passages=(), bottom=0, top=9)
            for p in (shed, wing)
        ]
        routes = [shapely.LineString([(-10, y), (110, y)]) for y in (-4, 4)]
        halls = plan_surface_station_halls(
            [("transportation", shapely.box(6, -2, 94, 2), {"subclass": "platform"})],
            forms,
            shed,
            lambda area: 0,
            routes,
        )
        solid = halls[wing].solid_below(wing)
        self.assertTrue(solid.disjoint(routes[1]))
        self.assertTrue(solid.covers(shapely.Point(94, 1)))

    def test_short_wing_inherits_only_a_confirmed_through_track(self):
        shed = shapely.box(0, -12, 100, 12)
        wing = shapely.box(36, 2, 39, 10)
        outside = shapely.affinity.translate(wing, xoff=80)
        forms = [
            SimpleNamespace(polygon=p, minimum_height=0, passages=(), bottom=0, top=9)
            for p in (shed, wing, outside)
        ]
        tracks = [shapely.LineString([(-10, y), (140, y)]) for y in (-4, 4)]
        platform = (
            "transportation",
            shapely.box(8, -2, 90, 2),
            {"subclass": "platform"},
        )
        for parts in (forms, forms[::-1]):
            halls = plan_surface_station_halls(
                [platform],
                parts,
                shapely.box(-20, -20, 150, 20),
                lambda area: 0,
                tracks,
            )
            wall = halls[wing].solid_below(wing)
            self.assertTrue(wall.disjoint(tracks[1]))
            self.assertTrue(wall.covers(shapely.Point(37, 9)))
            self.assertNotIn(outside, halls)

    def test_crossing_walk_meets_platform_ramp_before_first_boarding_stop(self):
        panel = SimpleNamespace(axes=(shapely.LineString([(0, -4), (80, -4)]),))
        tags = {"class": "path", "subclass": "footway"}
        edge = shapely.LineString([(15, 0), (65, 0)])
        platform = SurfacePlatform(
            shapely.box(0, 0, 80, 4),
            np.zeros(2),
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            np.array([0.0, 80.0]),
            np.array([1.2, 1.2]),
            0.0,
            boarding_edges=(edge,),
        )

        shell = shapely.box(0, -3, 80, 5)
        hall = StationHall(platform.footprint, shapely.Polygon(), 0, 5, roof=shell)

        def fit(x, end=6, ceiling=5):
            halls = {shell: replace(hall, ceiling=ceiling)}
            walk = shapely.LineString([(x, -6), (x, end)])
            (fitted,) = fit_crossing_walks(
                (platform,), [(walk, tags)], (panel,), lambda xy: xy[:, 1] * 0.01, halls
            )
            if fitted is platform:
                self.assertEqual(halls[shell].openings, hall.openings)
            else:
                self.assertTrue(halls[shell].solid_below(shell).disjoint(walk))
            return fitted

        for sign in (-1, 1):
            x = 5 if sign == 1 else 75
            fitted = fit(x)
            self.assertTrue(
                fitted.footprint.disjoint(shapely.LineString([(x, -6), (x, 6)]))
            )
            ramp = fitted.end_ramp
            start = sign * ramp.toe
            self.assertTrue(fitted.boarding_edges)
            for e in fitted.boarding_edges:
                self.assertTrue(
                    np.all(
                        (shapely.get_coordinates(e)[:, 0] - start) * sign
                        >= ramp.run - 1e-6
                    )
                )
            for y in (0.0, 2.0, 4.0):
                stations = np.linspace(0, ramp.run + 1, 201)
                xy = np.column_stack(
                    (start + sign * stations, np.full_like(stations, y))
                )
                z = fitted.heights(xy)
                self.assertAlmostEqual(z[0], y * 0.01)
                self.assertAlmostEqual(z[-1], 1.2)
                self.assertLessEqual(
                    np.max(np.abs(np.diff(z))) / stations[1], MAXIMUM_GRADE + 1e-6
                )
            self.assertIs(fit(x, ceiling=1), platform)
            self.assertIs(fit(x, 2), platform)
            self.assertIs(fit(40), platform)

    def test_station_ramp_ends_on_platform_before_tracks_in_either_direction(self):
        hall = SimpleNamespace(approach_space=shapely.box(-20, -4, 20, 4))
        platform = shapely.MultiLineString([[(-20, 7), (20, 7)], [(-20, 10), (20, 10)]])
        access = shapely.LineString([(0, 15), (0, -3)])
        through = shapely.LineString([(5, 15), (5, -15)])
        tags = {"class": "path", "subclass": "footway", "ramp": 1}
        for line in (access, access.reverse()):
            paved = [
                (platform, {"class": "path", "subclass": "platform"}),
                (line, tags),
                (through, tags),
                (line, tags | {"layer": -1}),
            ]
            _, (ramp, _), (crossing, _), (tunnel, _) = fit_platform_access(
                paved, [hall]
            )
            self.assertTrue(ramp.equals(shapely.LineString([(0, 15), (0, 7)])))
            self.assertEqual(crossing, through)
            self.assertEqual(tunnel, line)

    def test_eased_parallel_tracks_carry_passing_cars_between_fixed_ends(self):
        axes = (
            shapely.LineString([(-45, 0), (45, 0)]),
            shapely.LineString([(-45, 4.1), (0, 2.91), (45, 3.55)]),
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-50, -10, 50, 10),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=axes,
        )
        sweeps = []
        for axis in axes:
            ends = [axis.coords[0], axis.coords[-1]]
            route = route_ground_rail(beds, (), (), (), ends)[0]
            self.assertLessEqual(route.hausdorff_distance(axis), 0.2 + 1e-6)
            cars = car_footprints(
                route, length=20, width=2.8, pivot_spacing=14, step=0.25
            )
            sweeps.append(shapely.union_all(cars))
        self.assertGreater(sweeps[0].distance(sweeps[1]), 0.1)

    def test_diverging_track_recovers_where_sleepers_fit_between_shoulders(self):
        routes = (
            shapely.LineString([(-70, 0), (70, 0)]),
            shapely.LineString([(-60, 0), (-20, 3.2), (60, 3.2)]),
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-80, -12, 80, 12),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=routes,
        )
        self.assertEqual(len(beds), 2)
        (main, _), (branch, products) = beds
        self.assertTrue(branch.footprint.covers(shapely.Point(55, 3.2)))
        self.assertAlmostEqual(main.footprint.intersection(branch.footprint).area, 0)
        for _, vertices, _ in products:
            self.assertTrue(
                shapely.covers(
                    branch.footprint.buffer(1e-5), shapely.points(vertices[:, :2])
                ).all()
            )

    def test_platform_keeps_its_boarding_area_at_a_window_edge(self):
        extent = shapely.box(-40, -10, 40, 10)
        rail = shapely.LineString([(-38, 0), (38, 0)])
        [(bed, _)] = plan_surface_rail(
            (), extent, lambda xy: np.zeros(len(xy)), blocked=(), routes=(rail,)
        )
        platform = shapely.box(-29, 1.75, 29, 7)
        touching = shapely.box(-20, 10, 20, 14)
        mapped = shapely.MultiPolygon([platform, touching])
        [result] = plan_surface_platforms(mapped, (), (), (bed,), extent)
        self.assertTrue(result.footprint.covers(platform))
        self.assertTrue(result.footprint.disjoint(touching))

    def test_rail_passes_under_a_high_concourse_but_not_a_low_storey(self):
        rail = shapely.LineString([(-39, 0), (39, 0)])
        outline = shapely.box(-3, -18, 3, 18)
        x = np.linspace(-10, 10, 81)
        for bottom in (0, 4, 7):
            with self.subTest(bottom=bottom):
                source = SimpleNamespace(
                    datum=0.0,
                    height=lambda xy: np.zeros(len(xy)),
                    features=(
                        ("transportation", rail, {"class": "rail"}),
                        (
                            "building",
                            outline,
                            {
                                "render_min_height": bottom,
                                "render_height": 15,
                                "id": 123,
                            },
                        ),
                    ),
                )
                world = assemble(source, 40)
                self.assertIn(outline, world.architecture.building_footprints)
                heads = indexed_surface_elevations(world["rail head"])
                for side in (-1, 1):
                    z = heads(np.c_[x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)])
                    if bottom == 7:
                        np.testing.assert_allclose(
                            z, BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
                        )
                    else:
                        self.assertFalse(np.any(np.isfinite(z[abs(x) < 3])))
                        self.assertTrue(np.all(np.isfinite(z[abs(x) > 8])))

    def test_track_follows_station_clearance_across_a_sloping_view_edge(self):
        outline = shapely.box(-60, -10, 10, 10)
        extent = shapely.box(-50, -12, 50, 12)
        track = shapely.LineString([(-70, 0), (70, 0)])
        ceiling = LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED + BALLAST_DEPTH
        hall = StationHall(outline, outline, 0, ceiling, roof=outline)
        for axis in (track, track.reverse()):
            [(bed, products)] = plan_surface_rail(
                (),
                extent,
                lambda xy: -0.01 * xy[:, 0],
                blocked=(),
                routes=(axis,),
                overpasses=(hall,),
            )
            self.assertTrue(
                bed.footprint.covers(shapely.LineString([(-48, 0), (48, 0)]))
            )
            heads = next(
                vertices for name, vertices, _ in products if name == "rail head"
            )
            self.assertLessEqual(
                heads[heads[:, 0] <= 10, 2].max() + LOWER_CLEARANCE["rail"],
                ceiling + 1e-6,
            )
            self.assertAlmostEqual(
                bed.surface.sample(np.array([[40.0, 0.0]])).points_enu_m[0, 2],
                BALLAST_DEPTH - 0.4,
            )

    def test_shared_rail_grade_uses_the_full_station_survey_before_clipping(self):
        def survey(xy):
            x, y = xy.T
            return 0.0006 * x**2 + 0.015 * x + 0.07 * y

        source = SimpleNamespace(
            datum=0.0,
            height=survey,
            coarse_height=survey,
            features=[
                (
                    "transportation",
                    shapely.LineString([(-80, 0), (20, 0)]),
                    {"class": "path", "subclass": "platform"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-85, y), (20, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-4, 4)
                ),
            ],
        )
        samples = np.array([[-25, 0], [-10, 0], [0, 0], [10, 0]])
        views = [assemble(source, radius) for radius in (32, 96)]
        for material, y in (("rail ballast", -4), ("rail ballast", 4), ("paving", 0)):
            elevations = [
                indexed_surface_elevations(world[material])(samples + [0, y])
                for world in views
            ]
            self.assertTrue(np.isfinite(elevations).all())
            np.testing.assert_allclose(
                *elevations, atol=0.005 if material == "paving" else 1e-6
            )

    def test_station_exit_retains_grade_across_overlapping_windows(self):
        platform = shapely.box(-60, -4, 60, 4)
        end = 60 + 2 * PLATFORM_REACH_M + BALLAST_WIDTH
        distance = end + np.arange(-1, 40, dtype=float)
        for direction in (-1, 1):

            def terrain(xy, direction=direction):
                return 0.2 * xy[:, 1] + direction * 0.12 * np.maximum(
                    0, abs(xy[:, 0]) - end
                )

            for side in (-1, 1):
                xy = np.c_[side * distance, np.zeros_like(distance)]
                levels = []
                for offset in (0, 40 * side):
                    window = shapely.box(offset - 120, -30, offset + 120, 30)
                    heights = station_grade(terrain, platform, window, survey=terrain)
                    levels.append(heights(xy))
                np.testing.assert_allclose(*levels)
                grades = np.diff(levels[0])
                self.assertLessEqual(abs(grades).max(), MAXIMUM_RAIL_GRADE + 1e-7)
                self.assertLessEqual(
                    abs(np.diff(grades)).max(), MAXIMUM_GRADE_CHANGE + 1e-7
                )
                self.assertGreater(direction * (levels[0][-1] - levels[0][0]), 0.5)

    def test_distant_slope_does_not_extend_a_station_cut(self):
        def height(xy):
            return 0.2 * xy[:, 1]

        grade = station_grade(
            height, shapely.box(-30, -3, 30, 3), shapely.box(-250, -250, 250, 250)
        )
        approaches = np.array([[0, -200], [0, 200]])
        np.testing.assert_allclose(grade(approaches), height(approaches))
        np.testing.assert_allclose(grade(np.array([[0, -6], [0, 6]])), 0, atol=1e-8)

    def test_platform_lip_leaves_no_ground_strip_at_a_train_door(self):
        bed = SimpleNamespace(footprint=shapely.box(0, 0, 20, 3))
        island = SimpleNamespace(
            footprint=shapely.box(4, 3.000001, 16, 6), heights=None
        )
        rims = platform_rims([island], [bed])
        partition = ballast_partition(bed.footprint, rims[id(bed)])
        threshold = shapely.box(9, 2.75, 11, 3.15)
        self.assertTrue(partition.union(island.footprint).covers(threshold))

    def test_depressed_island_has_one_wall_below_the_door(self):
        def section(y, height):
            footprint = shapely.box(0, y, 20, y + 3)
            return SimpleNamespace(
                footprint=footprint,
                retaining_edge=footprint.boundary,
                heights=lambda xyz: np.full(len(xyz), height),
            )

        track = section(0, -5.0)
        island = section(3, -4.0)
        rims = platform_rims([island], [track])
        shared = []
        for work in (track, island):
            xy = shapely.get_coordinates(work.footprint)[:-1]
            ground = np.c_[xy, np.zeros(len(xy))]
            faces = np.array([[0, 1, 2], [2, 3, 0]])
            walls = []
            list(
                earthwork_meshes(
                    ground,
                    faces,
                    work,
                    "paving",
                    shared_rims=rims[id(work)],
                    wall_sections=walls,
                )
            )
            [(bottom, top)] = walls
            joint = (bottom[:, :, 1] == 3).all(axis=1)
            np.testing.assert_allclose(top[~joint, :, 2], 0)
            shared.extend(zip(bottom[joint], top[joint], strict=True))
        [(base, lip)] = shared
        np.testing.assert_allclose(base[:, 2], -5)
        np.testing.assert_allclose(lip[:, 2], -4)

    def test_platform_descent_requires_a_lower_route_at_the_opposite_end(self):
        path = shapely.LineString([(0, 6), (12, 6)])
        for reverse, level, start in [
            (False, -1, 12),
            (True, -1, 12),
            (False, 0, 12),
            (False, -1, 11),
        ]:
            with self.subTest(reverse=reverse, level=level, start=start):
                source = SimpleNamespace(
                    datum=0.0,
                    height=lambda xy: 0.015 * xy[:, 0],
                    features=[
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
                        (
                            "transportation",
                            shapely.LineString([(-2, 8), (-2, 6), (0, 6)]),
                            {"class": "path", "subclass": "footway"},
                        ),
                        (
                            "transportation",
                            path.reverse() if reverse else path,
                            {"class": "path", "subclass": "steps"},
                        ),
                        (
                            "transportation",
                            shapely.LineString([(start, 6), (18, 6)]),
                            {"class": "path", "subclass": "footway", "level": level},
                        ),
                    ],
                )
                world = assemble(source, 48)
                (platform,) = world.architecture.surface_platforms
                joined = level == -1 and start == 12
                self.assertEqual(len(platform.landings), int(joined))
                x = np.linspace(0.001, 11.999, 400)
                xy = np.column_stack((x, np.full_like(x, 6.0)))
                steps = indexed_surface_elevations(world["sidewalk"])(xy)
                self.assertAlmostEqual(steps[-1], 0.18, places=5)
                if joined:
                    top = indexed_surface_elevations(world["paving"])(
                        np.array([[-0.001, 6.0]])
                    )[0]
                    self.assertGreater(top, 1.0)
                    self.assertAlmostEqual(steps[0], top, places=4)
                    drops = -np.diff(steps)
                    self.assertTrue(np.all((drops >= -1e-6) & (drops < 0.18)))
                else:
                    self.assertAlmostEqual(steps[0], 0.0, places=5)

    def test_platform_walk_recovers_width_opposite_an_open_stair(self):
        rail = shapely.LineString([(-48, 0), (48, 0)])
        walk = shapely.LineString([(-34, 7), (34, 7)])
        stair = shapely.LineString([(-10, 5.6), (10, 5.6)])
        opening = shapely.box(-10, 2, 10, 6.5)
        outline = shapely.box(-36, 1.72, 36, 10).difference(
            shapely.union_all(
                [shapely.box(-10, 0, 10, 6.5), shapely.box(-13, 7.35, 13, 11)]
            )
        )
        for line in (walk, walk.reverse()):
            world = assemble(
                SimpleNamespace(
                    datum=0.0,
                    height=lambda xy: np.zeros(len(xy)),
                    features=[
                        ("transportation", rail, {"class": "rail", "subclass": "rail"}),
                        (
                            "transportation",
                            outline,
                            {"class": "path", "subclass": "platform"},
                        ),
                        (
                            "transportation",
                            line,
                            {"class": "path", "subclass": "footway"},
                        ),
                        (
                            "transportation",
                            stair,
                            {"class": "path", "subclass": "steps", "level": -1},
                        ),
                    ],
                ),
                48,
            )
            [platform] = world.architecture.surface_platforms
            self.assertLess(platform.footprint.intersection(opening).area, 1e-6)
            xy = np.array(
                [(x, y) for x in np.arange(-9, 9, 0.25) for y in (6.51, 7.4, 8.29)]
            )
            np.testing.assert_allclose(
                indexed_surface_elevations(world["paving"])(xy),
                platform.heights(xy),
                atol=1e-5,
            )

    def test_platform_walk_keeps_reserved_and_unconnected_gaps(self):
        rail = shapely.LineString([(-48, 0), (48, 0)])
        bed = SimpleNamespace(
            footprint=rail.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(rail,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
        )
        extent = shapely.box(-48, -15, 48, 15)
        outline = shapely.box(-35, 1.72, 35, 8)
        path = shapely.LineString([(-30, 7), (30, 7)])
        tags = {"class": "path", "subclass": "footway"}
        gap = shapely.box(-1, 6.9, 1, 9)
        narrow = outline.difference(gap)
        for area, line, props, blocked in (
            (narrow, path, tags, [gap]),
            (narrow, path, dict(tags, access="private"), []),
            (narrow, path, dict(tags, layer=1), []),
            (outline.difference(shapely.box(-1, 0, 1, 9)), path, tags, []),
            (outline.difference(shapely.box(-1, 6.9, 1, 7.5)), path, tags, []),
            (outline.difference(shapely.box(-8, 6.9, 8, 9)), path, tags, []),
            (narrow, shapely.LineString([(-30, 7), (0, 7), (0, 14)]), tags, []),
        ):
            with self.subTest(area=area, props=props, line=line):
                platforms = fit_platform_layout(
                    [(line, props)], area, (), (), [bed], extent, excluded=blocked
                )
                self.assertTrue(platforms)
                self.assertFalse(
                    any(p.footprint.covers(shapely.Point(0, 7)) for p in platforms)
                )
        [restored] = fit_platform_layout(
            [(path, tags)], narrow, (), (), [bed], extent, excluded=()
        )
        self.assertTrue(restored.footprint.covers(shapely.Point(0, 7)))

    def test_platform_supports_the_full_width_of_isolated_footway_tips(self):
        source = SimpleNamespace(
            datum=0.0,
            height=lambda xy: np.zeros(len(xy)),
            features=[
                (
                    "transportation",
                    shapely.box(-36, -2, 36, 2),
                    {"class": "path", "subclass": "platform"},
                ),
                (
                    "transportation",
                    shapely.LineString([(-36.25, 0), (36.25, 0)]),
                    {"class": "path", "subclass": "footway"},
                ),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-48, y), (48, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-4, 4)
                ),
            ],
        )
        world = assemble(source, 48)
        [platform] = world.architecture.surface_platforms
        self.assertEqual(len(platform.stops), 2)
        xy = np.array(
            [(x, y) for x in (-36.24, -35.9, 35.9, 36.24) for y in (-0.85, 0, 0.85)]
        )
        paving = indexed_surface_elevations(world["paving"])(xy)
        np.testing.assert_allclose(paving, platform.heights(xy), atol=1e-5)

    def test_platform_does_not_absorb_ground_connections_or_reserved_space(self):
        axis = shapely.LineString([(-55, 0), (55, 0)])
        bed = SimpleNamespace(
            footprint=axis.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(axis,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
        )
        outline = shapely.box(-40, 1.72, 10, 6)
        extent = shapely.box(-50, -8, 50, 8)
        tags = {"class": "path", "subclass": "footway"}
        tip = (10.25, 4)
        walk = shapely.LineString([(-20, 4), tip])
        steps = (shapely.LineString([tip, (16, 4)]), dict(tags, subclass="steps"))
        for transport, excluded in (
            ([(walk, tags), steps], ()),
            ([(walk, dict(tags, layer=1))], ()),
            ([(walk, tags)], (shapely.box(10.1, 3, 12, 5),)),
            ([(shapely.LineString([(-20, 4), (16, 4)]), tags)], ()),
        ):
            with self.subTest(transport=transport, excluded=excluded):
                [platform] = fit_platform_layout(
                    transport, outline, (), (), (bed,), extent, excluded=excluded
                )
                self.assertFalse(platform.footprint.covers(shapely.Point(tip)))

    def test_open_platform_path_serves_both_tracks_at_grade(self):
        path = shapely.LineString([(-36, 0), (36, 0)])
        tracks = [
            (
                "transportation",
                shapely.LineString([(-48, y), (48, y)]),
                {"class": "rail", "subclass": "rail"},
            )
            for y in (-4, 4)
        ]

        def station(geometry, **tags):
            source = SimpleNamespace(
                datum=0.0,
                height=lambda xy: np.zeros(len(xy)),
                features=[
                    *tracks,
                    (
                        "transportation",
                        geometry,
                        {"class": "path", "subclass": "platform", **tags},
                    ),
                ],
            )
            return assemble(source, 48)

        world = station(path)
        [platform] = world.architecture.surface_platforms
        self.assertEqual(len(platform.stops), 2)
        paving = indexed_surface_elevations(world["paving"])
        for stop in platform.stops:
            self.assertTrue(stop.car.disjoint(platform.footprint))
            np.testing.assert_allclose(
                paving(stop.landings[:, :2]),
                stop.doors[:, 2],
                atol=MAXIMUM_BOARDING_ERROR_M,
            )
        for tags in ({"brunnel": "tunnel"}, {"layer": 1}, {"subclass": "footway"}):
            with self.subTest(tags=tags):
                self.assertFalse(station(path, **tags).architecture.surface_platforms)
        fragment = shapely.LineString([(-6, 0), (6, 0)])
        self.assertFalse(station(fragment).architecture.surface_platforms)
        crosswalk = shapely.LineString([(0, -36), (0, 36)])
        self.assertFalse(station(crosswalk).architecture.surface_platforms)

    def test_island_tracks_share_a_grade_on_transverse_terrain(self):
        island = shapely.box(-31, -4, 31, 4)
        source = SimpleNamespace(
            datum=0.0,
            height=lambda xy: 0.01 * xy[:, 0] + 0.1 * xy[:, 1],
            features=[
                ("transportation", island, {"class": "path", "subclass": "platform"}),
                *(
                    (
                        "transportation",
                        shapely.LineString([(-48, y), (48, y)]),
                        {"class": "rail", "subclass": "rail"},
                    )
                    for y in (-7, 7)
                ),
            ],
        )
        world = assemble(source, 48)
        [platform] = world.architecture.surface_platforms
        self.assertEqual(len(platform.stops), 2)
        self.assertEqual(
            {np.sign(stop.track_point[1]) for stop in platform.stops}, {-1, 1}
        )
        paving = indexed_surface_elevations(world["paving"])
        for stop in platform.stops:
            self.assertTrue(stop.car.disjoint(platform.footprint))
            self.assertEqual(len(stop.doors), 2)
            np.testing.assert_allclose(
                paving(stop.landings[:, :2]), stop.landings[:, 2], atol=1e-5
            )
            np.testing.assert_allclose(
                stop.landings[:, 2], stop.doors[:, 2], atol=MAXIMUM_BOARDING_ERROR_M
            )
        heads = indexed_surface_elevations(world["rail head"])
        stations = np.linspace(-28, 28, 57)
        for side in (-1, 1):
            rail = np.column_stack(
                (stations, np.full_like(stations, side * (7 - RAIL_HEAD_SPACING_M / 2)))
            )
            edge = np.column_stack(
                (stations, np.full_like(stations, side * (7 - BALLAST_WIDTH / 2)))
            )
            self.assertTrue(
                shapely.dwithin(
                    shapely.points(edge), platform.footprint.boundary, 1e-5
                ).all()
            )
            np.testing.assert_allclose(
                platform.heights(edge) - heads(rail), 0.8, atol=MAXIMUM_BOARDING_ERROR_M
            )
        self.assertGreater(np.ptp(heads(rail)), 0.45)

    def test_short_track_joint_keeps_the_platform_front_continuous(self):
        island = shapely.box(0, 2.7, 40, 8)
        pieces = tuple(
            shapely.LineString([(start, 0), (end, 0)])
            for start, end in ((0, 18), (21, 18), (21, 40))
        )
        rail = shapely.LineString([(0, 0), (40, 0)])
        full = seat_platform_fronts((island,), (rail,))
        split = seat_platform_fronts((island,), pieces)
        self.assertAlmostEqual(full.symmetric_difference(split).area, 0)
        self.assertTrue(seat_platform_fronts((island,), pieces[1:2]).equals(island))
        gap = seat_platform_fronts((island,), (pieces[0], pieces[2]))
        self.assertFalse(gap.covers(shapely.Point(20, 2)))

    def test_short_joint_requires_unambiguous_end_contacts(self):
        island = shapely.box(0, 2.7, 40, 8)
        left = shapely.LineString([(0, 0), (18, 0)])
        right = shapely.LineString([(21, 0), (40, 0)])
        fork = shapely.LineString([(21, 0), (33, -8)])
        probe = shapely.Point(20, 2)

        def seated(offset, *extra):
            joint = shapely.LineString([(18 + offset, 0), (21, 0)])
            return seat_platform_fronts((island,), (left, right, joint, *extra)).covers(
                probe
            )

        self.assertTrue(seated(RAIL_CONTACT_TOLERANCE_M / 10))
        self.assertFalse(seated(2 * RAIL_CONTACT_TOLERANCE_M))
        self.assertFalse(seated(0, fork))

    def test_island_only_tilts_across_the_walk_when_opposite_tracks_need_it(self):
        half = 5 - BALLAST_WIDTH / 2
        island = shapely.box(0, -half, 80, half)
        extent = shapely.box(-10, -10, 90, 10)

        def bed(start, end, y, level):
            axis = shapely.LineString([(start, y), (end, y)])
            return SimpleNamespace(
                footprint=axis.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
                running_axes=(axis,),
                surface=SimpleNamespace(
                    partition_heights=lambda xy: np.full(len(xy), level)
                ),
            )

        for start in (45, 0):
            for rise in (-0.06, 0.06):
                beds = (bed(0, 35, -5, 0), bed(start, 80, 5, rise))
                (deck,) = plan_surface_platforms(island, (), (), beds, extent)
                low, across, far = deck.heights(
                    np.array([[15, -half], [15, half], [60, half]])
                )
                self.assertAlmostEqual(far - low, rise)
                self.assertAlmostEqual(across - low, 0 if start else rise)
                if start:
                    # No boarding fronts in the gap. A single constant
                    # grade connects the two surveyed heights.
                    x = np.linspace(35, start, 21)
                    z = deck.heights(np.c_[x, np.zeros_like(x)])
                    np.testing.assert_allclose(z, np.linspace(low, far, len(x)))

    def test_island_between_diverging_grades_marks_only_usable_boarding_runs(self):
        extent = shapely.box(-10, -10, 50, 10)

        def height(xy):
            return np.where(xy[:, 1] > 0, xy[:, 0] * 0.014, 0.0)

        routes = tuple(shapely.LineString([(0, y), (40, y)]) for y in (-5, 5))
        beds = plan_surface_rail((), extent, height, blocked=(), routes=routes)
        half = 5 - BALLAST_WIDTH / 2
        [platform] = plan_surface_platforms(
            shapely.box(0, -half, 40, half), (), (), [bed for bed, _ in beds], extent
        )
        self.assertEqual(
            {np.sign(edge.coords[0][1]) for edge in platform.boarding_edges}, {-1, 1}
        )
        for edge in platform.boarding_edges:
            xy = np.asarray(edge.coords)
            rail = height(xy) + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
            np.testing.assert_allclose(
                platform.heights(xy) - rail, 0.8, atol=MAXIMUM_BOARDING_ERROR_M + 1e-7
            )

    def test_high_bypass_track_keeps_the_lower_boarding_front(self):
        extent = shapely.box(-10, -10, 90, 10)
        routes = tuple(shapely.LineString([(0, y), (80, y)]) for y in (-5, 5))
        half = 5 - BALLAST_WIDTH / 2
        area = shapely.box(0, -half, 80, half)

        def height(xy):
            return np.where(xy[:, 1] > 0, 2.5, 0.01 * xy[:, 0])

        beds = plan_surface_rail((), extent, height, blocked=(), routes=routes)
        for limit in (extent, shapely.box(15, -10, 70, 10)):
            [platform] = plan_surface_platforms(
                area, (), (), [bed for bed, _ in beds], limit
            )
            [edge] = platform.boarding_edges
            self.assertGreater(edge.length, 50)
            self.assertTrue(np.allclose(np.asarray(edge.coords)[:, 1], -half))
            xy = np.asarray(edge.coords)
            level = height(xy) + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + 0.8
            np.testing.assert_allclose(
                platform.heights(xy), level, atol=MAXIMUM_BOARDING_ERROR_M
            )
            stops = [
                boarding_stop(platform, shapely.LineString(bed.centreline), bed.surface)
                for bed, _ in beds
            ]
            self.assertEqual(sum(stop is not None for stop in stops), 1)

    def test_shared_profile_without_a_two_door_stop_uses_the_lower_track(self):
        extent = shapely.box(-10, -10, 90, 10)
        routes = tuple(shapely.LineString([(0, y), (80, y)]) for y in (-5, 5))
        half = 5 - BALLAST_WIDTH / 2
        beds = plan_surface_rail(
            (),
            extent,
            lambda xy: np.where(xy[:, 1] > 0, 1.0, 0.0),
            blocked=(),
            routes=routes,
        )
        [platform] = plan_surface_platforms(
            shapely.box(0, -half, 80, half), (), (), [bed for bed, _ in beds], extent
        )
        [edge] = platform.boarding_edges
        self.assertTrue(np.allclose(np.asarray(edge.coords)[:, 1], -half))
        self.assertGreater(edge.length, 75)

    def test_platform_edge_makes_room_for_an_adjacent_track(self):
        rail = shapely.LineString([(-12, 0), (12, 0)])
        platform = shapely.box(-15, 0.8, 15, 5)
        fitted, _ = station_walk_reservations(platform, shapely.Polygon(), (rail,))
        self.assertTrue(fitted.is_valid)
        self.assertAlmostEqual(fitted.distance(rail), BALLAST_WIDTH / 2)
        self.assertTrue(fitted.covers(shapely.Point(0, 3)))

    def test_platform_fits_path_ends_without_erasing_paths_or_crossings(self):
        rail = shapely.LineString([(-20, 0), (20, 0)])
        platform = shapely.box(-15, 1.1, 15, 5)
        end = shapely.box(-1, 0.6, 1, 1.1)
        crossing = shapely.box(4, -0.2, 5, 1.1)
        path = shapely.box(-18, 0.8, -15, 2)
        separate = shapely.box(8, 0.5, 9, 1)
        rear = shapely.box(-1, 5, 1, 6)
        reserved = shapely.union_all([path, crossing, separate, rear])
        fitted, walks = station_walk_reservations(
            platform, reserved.union(end), (rail,)
        )
        self.assertTrue(walks.equals(reserved))
        self.assertAlmostEqual(fitted.distance(rail), BALLAST_WIDTH / 2)

    def test_platform_core_survives_a_track_clearance_proposal(self):
        rail = shapely.LineString([(-12, 0), (12, 0)])
        platform = shapely.box(-15, 0.8, 15, 2.5)
        fitted, _ = station_walk_reservations(platform, shapely.Polygon(), (rail,))
        self.assertTrue(fitted.equals(platform))

    def test_rail_bed_handles_area_overlap_and_edge_contact_at_platforms(self):
        rail = shapely.LineString([(-12, 0), (12, 0)])
        platform = shapely.MultiPolygon(
            [
                shapely.box(-8, BALLAST_WIDTH / 2, -2, 3),
                shapely.box(0, 1.5, 8, 3),
            ]
        )
        [(bed, _)] = plan_surface_rail(
            (),
            shapely.box(-18, -5, 18, 8),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            platforms=platform,
            routes=(rail,),
        )
        self.assertTrue(bed.footprint.covers(rail))
        self.assertLess(bed.footprint.intersection(platform).area, 1e-6)

    def test_surface_tracks_continue_past_platform_rings_and_other_storeys(self):
        rail = shapely.LineString([(-39, 0), (39, 0)])
        boundary = shapely.LineString(shapely.box(-29, 1.75, 29, 7).exterior)
        stairs = shapely.LineString([(0, -6), (0, 7)])
        source = SimpleNamespace(
            datum=0.0,
            height=lambda xy: np.zeros(len(xy)),
            features=(
                ("transportation", rail, {"class": "rail"}),
                ("transportation", boundary, {"class": "path", "subclass": "platform"}),
                (
                    "transportation",
                    stairs,
                    {"class": "path", "subclass": "steps", "level": -1},
                ),
            ),
        )
        with np.errstate(divide="raise", invalid="raise"):
            world = assemble(source, 40)
        metal = world["bridge metal"][0]
        self.assertTrue(np.isfinite(metal).all())
        self.assertGreater(np.ptp(metal[:, 0]), 50)
        rail_head = indexed_surface_elevations(world["rail head"])
        x = np.linspace(-27, 27, 217)
        for side in (-1, 1):
            points = np.c_[x, np.full_like(x, side * 0.73)]
            np.testing.assert_allclose(
                rail_head(points), BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
            )
        [platform] = world.architecture.surface_platforms
        self.assertGreater(sum(line.length for line in platform.boarding_edges), 52.0)

    def test_curved_boarding_front_clears_car_ends_and_centre(self):
        angle = np.linspace(-0.6, 0.6, 121)
        rail = shapely.LineString(80 * np.column_stack((np.cos(angle), np.sin(angle))))
        formation = SimpleNamespace(
            footprint=rail.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(rail,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
        )
        cars = car_footprints(rail, length=20, width=2.8, pivot_spacing=14, step=0.05)
        for side in (-1, 1):
            outline = rail.buffer(side * 6, single_sided=True).difference(
                rail.buffer(2.2)
            )
            [platform] = fit_platform_layout(
                (), outline, (), (), (formation,), rail.envelope.buffer(10), excluded=()
            )
            gaps = shapely.distance(cars, platform.footprint)
            self.assertGreater(gaps.min(), 0.04)
            self.assertLess(gaps.max(), 0.15)
            self.assertGreater(sum(edge.length for edge in platform.boarding_edges), 80)

    @staticmethod
    def _boarding_platform(grade, *, setback=0.15, separation=8.0):
        stations = np.array([-15.0, 15.0])
        platform = SurfacePlatform(
            shapely.box(-15, 0, 15, 6),
            np.zeros(2),
            np.array([1.0, 0.0]),
            np.array([0.0, 1.0]),
            stations,
            grade * stations,
            0.01,
        )
        xy = np.array([[0.0, setback], [separation, setback]])
        landings = np.c_[xy, platform.heights(xy)]
        stop = SimpleNamespace(doors=landings - [0, 0.4, 0], landings=landings)
        return replace(platform, stops=(stop,))

    def test_boarding_walk_limits_height_change_between_mesh_knots(self):
        # The two diagonals have identical endpoints on the boundary but
        # their interpolated elevations differ at the centre.
        corners = [[0, 0, 0], [1, 0, 0.1], [1, 1, 0], [0, 1, 0.1]]
        before = Mesh(corners, [[0, 1, 2], [0, 2, 3]])
        after = Mesh(corners, [[0, 1, 3], [1, 2, 3]])
        self.assertAlmostEqual(peak_surface_change(before, after), 0.1)

    def test_boarding_walk_keeps_the_door_and_stair_contacts(self):
        head = PlatformLanding(
            np.array([[-4, 1], [-4, 3]]),
            0,
            1.5,
            shapely.LineString([[-4, 2], [-2.5, 2]]),
        )
        for grade, changes in ((0.0, False), (0.019, True)):
            platform = replace(self._boarding_platform(grade), landings=(head,))
            xy = np.array(platform.footprint.exterior.coords)[:4]
            vertices = np.c_[xy, platform.heights(xy)]
            faces = np.array([[0, 1, 2], [0, 2, 3]])
            revised, (points, _) = fit_boarding_walks(platform, vertices, faces)
            walk, other = revised.boarding_walks
            np.testing.assert_allclose(other.coords[0], [8, 0.15], atol=2e-6)
            np.testing.assert_allclose(
                np.array(other.coords)[2:], np.array(walk.coords)[1:]
            )
            self.assertEqual(bool(revised.walk_surfaces), changes)
            self.assertEqual(points is vertices, not changes)
            fixed = np.array([walk.coords[0], walk.coords[-1], [0, 0], [8, 0.15]])
            np.testing.assert_allclose(
                revised.heights(fixed), platform.heights(fixed), atol=2e-6
            )
            # A missing panel between landing and stair must not be filled.
            missing, _ = fit_boarding_walks(platform, vertices, faces[:1])
            self.assertIs(missing, platform)

    def test_boarding_walk_extends_to_a_second_stop_on_the_same_side(self):
        head = PlatformLanding(
            np.array([[-4, 1], [-4, 3]]),
            0,
            1.5,
            shapely.LineString([[-4, 2], [-2.5, 2]]),
        )
        platform = self._boarding_platform(0, separation=4)
        (first,) = platform.stops
        other = SimpleNamespace(
            doors=first.doors + [9, 0, 0], landings=first.landings + [9, 0, 0]
        )
        xy = np.array(platform.footprint.exterior.coords)[:4]
        vertices = np.c_[xy, platform.heights(xy)]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        for stop, count in (
            (other, 4),
            (
                SimpleNamespace(
                    doors=other.landings + [0, 0.4, 0], landings=other.landings
                ),
                2,
            ),
        ):
            source = replace(platform, stops=(stop, first), landings=(head,))
            fitted, (points, _) = fit_boarding_walks(source, vertices, faces)
            self.assertIs(points, vertices)
            self.assertEqual(len(fitted.boarding_walks), count)
            for walk, x in zip(
                fitted.boarding_walks, [0, 4, 9, 13][:count], strict=True
            ):
                np.testing.assert_allclose(walk.coords[0], [x, 0.15], atol=2e-6)
                np.testing.assert_allclose(walk.coords[-1], [-4, 2], atol=2e-6)

    def test_next_car_detours_around_a_cut_and_keeps_the_shared_walk(self):
        platform = self._branch_platform()
        _, near, _ = platform.stops
        far = SimpleNamespace(
            doors=near.doors + [44, 0, 0], landings=near.landings + [44, 0, 0]
        )
        rectangle = shapely.box(-10, 0, 55, 6)
        xy = np.array(rectangle.exterior.coords)[:4]
        vertices = np.c_[xy, platform.heights(xy)]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        for depth, count in ((1.45, 4), (5.5, 2)):
            footprint = rectangle.difference(shapely.box(8.8, -1, 9.2, depth))
            source = replace(platform, stops=(near, far), footprint=footprint)
            fitted, (points, triangles) = fit_boarding_walks(source, vertices, faces)
            self.assertIs(points, vertices)
            self.assertIs(triangles, faces)
            self.assertEqual(len(fitted.boarding_walks), count)
            if count == 4:
                _, sibling, extension, end = fitted.boarding_walks
                np.testing.assert_allclose(extension.coords[4:], sibling.coords[1:])
                np.testing.assert_allclose(end.coords[2:], extension.coords[1:])
                walk = shapely.LineString(end.coords[1:])
                self.assertTrue(footprint.covers(walk.buffer(0.4)))

    def _branch_platform(self):
        platform = self._boarding_platform(0, separation=4)
        (first,) = platform.stops
        head = PlatformLanding(
            np.array([[-4, 2], [-4, 4]]),
            0,
            1.5,
            shapely.LineString([[-4, 3], [-2.5, 3]]),
        )

        def car(dx):
            return SimpleNamespace(
                doors=first.doors + [dx, 0, 0], landings=first.landings + [dx, 0, 0]
            )

        return replace(
            platform,
            footprint=shapely.box(-55, 0, 15, 6),
            stops=(car(-44), first, car(9)),
            landings=(head,),
        )

    def test_boarding_branch_retains_a_level_strip_and_refuses_a_gap(self):
        from outshine.world.ground_contacts import _boarding_partitions

        platform = self._branch_platform()

        def batch(low, high):
            xy = np.array(shapely.box(low, 0, high, 6).exterior.coords)[:4]
            return (
                "island",
                np.c_[xy, platform.heights(xy)],
                np.array([[0, 1, 2], [0, 2, 3]]),
            )

        for gap, count in ((0, 6), (2, 4)):
            parts = [batch(-55, -22 - gap), batch(-22, 15)]
            ((_, points, faces),) = _boarding_partitions(
                parts, {"island": (platform, "paving")}
            )
            fitted, (v, f) = fit_boarding_walks(platform, points, faces)
            self.assertIs(v, points)
            self.assertIs(f, faces)
            self.assertFalse(fitted.walk_surfaces)
            self.assertEqual(len(fitted.boarding_walks), count)
            if not gap:
                near, _, _, _, extension, far = fitted.boarding_walks
                np.testing.assert_allclose(extension.coords[3:], near.coords[1:])
                np.testing.assert_allclose(far.coords[2:], extension.coords[1:])

    def test_boarding_branch_checks_crossfall_across_the_fixed_seam(self):
        from outshine.architecture.transport.heights import _face_gradients

        platform = self._branch_platform()
        x = [-55, -45, -44, -43, -42, -40, -39, -38, -37, -36, -24, -8, -6, 15]
        y = [0, 0.15, 0.75, 1.35, 2, 6]
        xy = np.stack(np.meshgrid(x, y), axis=-1).reshape(-1, 2)
        n = len(x)
        corners = np.arange(len(xy)).reshape(-1, n)[:-1, :-1].ravel()
        faces = (corners[:, None, None] + np.array([[0, 1, n], [n, 1, n + 1]])).reshape(
            -1, 3
        )
        for crossfall, count in ((0.0199, 6), (0.022, 4)):
            z = platform.heights(xy)
            z += np.where(
                xy[:, 0] < -7, (xy[:, 1] - 0.15) * (crossfall - platform.crossfall), 0
            )
            # A local ridge forces the remote patch to be fitted.
            z[(xy[:, 0] == -42) & (xy[:, 1] == 0.75)] += 0.012
            original = np.c_[xy, z]
            fitted, (v, f) = fit_boarding_walks(platform, original, faces)
            self.assertEqual(len(fitted.boarding_walks), count)
            if count == 4:
                self.assertIs(v, original)
                self.assertFalse(fitted.walk_surfaces)
                continue
            self.assertEqual(len(fitted.walk_surfaces), 1)
            strip = shapely.box(-44, 0.35, -9, 1.15)
            cells = shapely.polygons(v[f, :2])
            selected = f[shapely.area(shapely.intersection(cells, strip)) > 1e-10]
            gradients = _face_gradients(v[:, :2], selected, v[:, 2])
            self.assertLessEqual(abs(gradients[:, 1]).max(), 0.02)

    def test_boarding_walk_preserves_near_route_across_a_gap_between_doors(self):
        head = PlatformLanding(
            np.array([[-4, 1], [-4, 3]]),
            0,
            1.5,
            shapely.LineString([[-4, 2], [-2.5, 2]]),
        )
        platform = replace(self._boarding_platform(0), landings=(head,))
        xy = np.vstack(
            [
                np.array(shapely.box(a, 0, b, 6).exterior.coords)[:4]
                for a, b in [(-15, 3), (5, 15)]
            ]
        )
        vertices = np.c_[xy, platform.heights(xy)]
        panels = np.array([[0, 1, 2], [0, 2, 3]])
        revised, (points, _) = fit_boarding_walks(
            platform, vertices, np.vstack([panels, panels + 4])
        )
        (walk,) = revised.boarding_walks
        np.testing.assert_allclose(walk.coords[0], [0, 0.15], atol=2e-6)
        self.assertIs(points, vertices)

    def test_boarding_pad_preserves_the_lip_and_normal_grade(self):
        for sign in (-1, 1):
            platform = self._boarding_platform(sign * 0.026)
            fitted = fit_boarding_pads(platform)
            self.assertEqual(len(fitted.boarding_pads), 2)
            self.assertIs(fit_boarding_pads(fitted), fitted)
            fixed = np.array([[-0.6, 0], [0.6, 0], [0, 0.15], [0, 1.35], [1, 1]])
            np.testing.assert_allclose(fitted.heights(fixed), platform.heights(fixed))
            for x, y, z in platform.stops[0].landings:
                offsets = np.array([[-0.6, 0], [0.6, 0], [-0.6, 1.2], [0.6, 1.2]])
                np.testing.assert_allclose(
                    fitted.heights(offsets + [x, y]),
                    z + offsets @ [sign * 0.0198, 0.01],
                )

    def test_taper_accounts_for_original_grade_outside_the_levelled_pad(self):
        platform = self._boarding_platform(0.031)
        self.assertIs(fit_boarding_pads(platform), platform)
        xy = np.asarray(platform.footprint.exterior.coords)[:4]
        vertices = np.c_[xy, platform.heights(xy)]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        fitted, (v, f) = fit_boarding_walks(platform, vertices, faces)
        self.assertEqual(len(fitted.boarding_pads), 2)
        from outshine.architecture.transport.heights import _face_gradients

        slopes = _face_gradients(v[:, :2], f, v[:, 2])
        self.assertLessEqual(np.linalg.norm(slopes, axis=1).max(), 0.08)

    def test_mesh_pad_keeps_the_door_and_lip_when_the_taper_is_too_steep(self):
        from outshine.architecture.transport.heights import _face_gradients

        platform = self._boarding_platform(0.033)
        self.assertIs(fit_boarding_pads(platform), platform)
        xy = np.asarray(platform.footprint.exterior.coords)[:4]
        original = np.c_[xy, platform.heights(xy)]
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        with audit_ties() as attempts:
            fitted, (v, f) = fit_boarding_walks(platform, original, faces)
        self.assertEqual(attempts[0]["status"], "infeasible mesh")
        accepted = [a for a in attempts if a["status"] == "fitted mesh"]
        self.assertEqual(len(accepted), 2)
        for entry in accepted:
            self.assertAlmostEqual(
                entry["peak_change_m"] - entry["excluded_change_m"], 2e-6
            )
        self.assertEqual(len(fitted.boarding_pads), 2)
        cells = shapely.polygons(v[f, :2])
        for pad in fitted.boarding_pads:
            self.assertIsNotNone(pad.surface)
            self.assertGreater(pad.extent.distance(platform.footprint.boundary), 0)
            self.assertAlmostEqual(fitted.heights(pad.origin[None])[0], pad.level)
            self.assertTrue(shapely.union_all(cells).buffer(1e-6).covers(pad.extent))
            for area, limit in [(pad.extent, 0.08), (pad.core.buffer(-0.01), 0.02)]:
                selected = f[shapely.area(shapely.intersection(cells, area)) > 1e-10]
                slopes = _face_gradients(v[:, :2], selected, v[:, 2])
                measured = (
                    np.linalg.norm(slopes, axis=1)
                    if limit == 0.08
                    else abs(slopes[:, 0])
                )
                self.assertLessEqual(measured.max(), limit)
            # The two lateral edges force a change of at least half the
            # difference between the old and allowed rises.
            knots = v[shapely.contains_xy(pad.extent, *v[:, :2].T)]
            np.testing.assert_allclose(fitted.heights(knots), knots[:, 2], atol=1e-7)
            peak = max(abs(knots[:, 2] - platform.heights(knots)))
            self.assertGreaterEqual(peak + 1e-8, 0.61 * (0.033 - 0.0198))
            self.assertLess(peak, 0.010)
        again, _ = fit_boarding_walks(fitted, v, f)
        self.assertIs(again, fitted)

    def test_mesh_pad_growth_stops_at_the_adjacent_stair(self):
        from outshine.architecture.buildings.boarding_pads import available_pads

        edge = np.array([[0.91, 0.25], [0.91, 1.25]])
        head = PlatformLanding(edge, 0.0, 0.1, shapely.LineString(edge))
        platform = replace(self._boarding_platform(0.033), landings=(head,))
        initial = list(available_pads(platform, extra=0))
        self.assertEqual(len(initial), 2)
        ((remote, _),) = available_pads(platform, extra=0.11)
        np.testing.assert_allclose(remote.origin, platform.stops[0].landings[1, :2])

    def test_boarding_pad_checks_internal_slopes_only_inside_the_door(self):
        platform = self._boarding_platform(0.0, setback=0.35)
        # Opposite grades cancel in the chord across the first landing.
        ridge = replace(
            platform,
            stations=np.array([-15, -0.2, 0, 0.2, 15]),
            elevation=np.array([0, 0, 0.006, 0, 0]),
        )
        fitted = fit_boarding_pads(ridge)
        self.assertEqual(len(fitted.boarding_pads), 1)
        outside = replace(ridge, stations=ridge.stations + 0.805)
        self.assertIs(fit_boarding_pads(outside), outside)

    def test_boarding_pad_leaves_compliant_or_constrained_decks_alone(self):
        for platform in (
            self._boarding_platform(0.02),
            self._boarding_platform(0.026, setback=0.02),
            self._boarding_platform(0.026, separation=1.0),
        ):
            self.assertIs(fit_boarding_pads(platform), platform)

    def test_boarding_follows_corners_across_the_ring_origin(self):
        xy = np.c_[np.arange(0.0, 10.5, 0.5), np.zeros(21)]
        for rise in (-0.04, 0.04):
            outline = shapely.Polygon(
                [(5.25, rise), (5.5, 0), (10, 0), (10, 3), (0, 3), (0, 0), (5, 0)]
            )
            platform = SimpleNamespace(
                footprint=outline, heights=lambda points: np.zeros(len(points))
            )
            for points in (xy, xy[::-1]):
                (edge,) = _boarding_edges(platform, [(points, np.zeros(len(points)))])
                self.assertTrue(outline.boundary.buffer(2e-6).covers(edge))
                self.assertIn((5.25, rise), edge.coords)
                np.testing.assert_allclose(
                    np.asarray(edge.coords)[[0, -1]], points[[0, -1]]
                )

    def test_boarding_does_not_bridge_an_inlet_or_an_invalid_corner(self):
        xy = np.c_[np.arange(0.0, 10.5, 0.5), np.zeros(21)]
        for rise in (0.04, 1.0):
            outline = shapely.Polygon(
                [(0, 0), (5, 0), (5.25, rise), (5.5, 0), (10, 0), (10, 3), (0, 3)]
            )
            platform = SimpleNamespace(
                footprint=outline,
                heights=lambda points, rise=rise: points[:, 1] * (5 if rise < 1 else 0),
            )
            left, right = _boarding_edges(platform, [(xy, np.zeros(len(xy)))])
            self.assertEqual(left.coords[-1], (5.0, 0.0))
            self.assertEqual(right.coords[0], (5.5, 0.0))

    def test_boarding_requires_one_reachable_lip_across_the_whole_door(self):
        door = np.array([0.0, 0.0])
        pad = np.array([0.0, 0.4])
        across = np.array([0.6, 0.0])
        for edge in (
            shapely.LineString([(-1, 0.25), (0.53, 0.25)]),
            shapely.LineString([(-1, 0.25), (0, 0.45), (1, 0.25)]),
            shapely.MultiLineString(
                [[(-1, 0.25), (0.1, 0.25)], [(0.15, 0.25), (1, 0.25)]]
            ),
        ):
            self.assertFalse(_spans_door(edge, door, pad, across))
        lip = shapely.LineString([(-1, 0.25), (0, 0.31), (1, 0.25)])
        self.assertTrue(_spans_door(lip, door, pad, across))
        self.assertTrue(_spans_door(lip.reverse(), door, pad, -across))

    def test_two_doors_require_enough_frontage_and_step_reach(self):
        axis = shapely.LineString([(-32, 0), (32, 0)])
        bed = SimpleNamespace(
            footprint=axis.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(axis,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
        )
        extent = shapely.box(-40, -10, 40, 10)
        for length in (10, 25):
            area = shapely.box(-length / 2, 1.65, length / 2, 5)
            (platform,) = plan_surface_platforms(area, (), (), (bed,), extent)
            self.assertIsNone(
                boarding_stop(platform, axis, bed.surface, step_reach=0.2)
            )
            stop = boarding_stop(platform, axis, bed.surface)
            self.assertEqual(stop is not None, length == 25)

    def test_platform_and_track_crops_keep_the_same_door_landings(self):
        island = shapely.box(-60, 1.65, 66, 5)
        for start, end in ((-40, 34.7), (42.7, -30.2), (-44, 44)):
            axis = shapely.LineString([(start, 0), (end, 0)])
            bed = SimpleNamespace(
                footprint=axis.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
                running_axes=(axis,),
                surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
            )
            extent = shapely.box(min(start, end), -10, max(start, end), 10)
            (platform,) = plan_surface_platforms(island, (), (), (bed,), extent)
            stop = boarding_stop(platform, axis, bed.surface)
            np.testing.assert_allclose(stop.track_point, [3, 0], atol=1e-6)
            np.testing.assert_allclose(
                np.sort(stop.landings[:, 0]), [-4, 10], atol=1e-6
            )

    def test_window_edge_keeps_platform_without_inventing_a_stop(self):
        def station(radius, rail_start=-45, path_start=-45):
            source = SimpleNamespace(
                datum=0.0,
                height=lambda xy: np.zeros(len(xy)),
                features=[
                    (
                        "transportation",
                        shapely.LineString([(rail_start, 0), (0, 0)]),
                        {"class": "rail", "subclass": "rail"},
                    ),
                    (
                        "transportation",
                        shapely.LineString([(0, 3), (path_start, 3)]),
                        {"class": "path", "subclass": "platform"},
                    ),
                ],
            )
            return assemble(source, radius)

        local = station(16)
        [tip] = local.architecture.surface_platforms
        self.assertFalse(tip.stops)
        full = station(50)
        [platform] = full.architecture.surface_platforms
        self.assertEqual(len(platform.stops), 1)
        overlap = platform.footprint.intersection(shapely.box(-16, -16, 16, 16))
        self.assertAlmostEqual(tip.footprint.symmetric_difference(overlap).area, 0)
        xy = np.array([[-15, 3], [-8, 3], [-1, 3]])
        np.testing.assert_allclose(
            indexed_surface_elevations(local["paving"])(xy),
            indexed_surface_elevations(full["paving"])(xy),
            atol=1e-5,
        )
        for ends in ({"rail_start": -14}, {"path_start": -14}):
            with self.subTest(ends=ends):
                self.assertFalse(station(16, **ends).architecture.surface_platforms)

    def test_wide_island_keeps_both_faces_beyond_the_surveyed_end(self):
        rails = []
        for y in (-5.5, 5.5):
            axis = shapely.LineString([(-60, y), (60, y)])
            rails.append(
                SimpleNamespace(
                    footprint=axis.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
                    running_axes=(axis,),
                    surface=SimpleNamespace(
                        partition_heights=lambda xy: np.zeros(len(xy))
                    ),
                )
            )
        path = shapely.LineString([(-45, 0), (45, 0)])
        tags = {"class": "path", "subclass": "platform"}
        mapped = shapely.box(-50, -3, -12, 3)
        window = shapely.box(-5, -10, 50, 10)
        for line, extent in (
            (path, window),
            (path.reverse(), shapely.box(-55, -10, 50, 10)),
        ):
            [island] = fit_platform_layout(
                [(line, tags)], mapped, (), (), rails, extent, excluded=()
            )
            self.assertEqual(len(island.stops), 2)
            self.assertTrue(island.footprint.covers(shapely.box(0, -3, 40, 3)))
        crossing = shapely.box(-35, -12, -20, 12)
        self.assertFalse(
            fit_platform_layout(
                [(path, tags)], crossing, (), (), rails, window, excluded=()
            )
        )

    def test_platform_path_continues_a_partial_outline_across_the_view_boundary(self):
        rail = shapely.LineString([(-55, 0), (55, 0)])
        bed = SimpleNamespace(
            footprint=rail.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(rail,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.zeros(len(xy))),
        )
        outline = shapely.box(-50, 1.72, -15, 6)
        tags = {"class": "path", "subclass": "platform"}
        path = shapely.LineString([(-35, 4), (45, 4)])
        barrier = shapely.box(34, 0, 50, 8)
        for left in (-52, -10):
            with self.subTest(left=left):
                extent = shapely.box(left, -10, 52, 10)
                [platform] = fit_platform_layout(
                    [(path, tags)], outline, (), (), (bed,), extent, excluded=(barrier,)
                )
                self.assertEqual(len(platform.stops), 1)
                self.assertTrue(platform.footprint.covers(shapely.Point(25, 4)))
                self.assertAlmostEqual(platform.footprint.intersection(barrier).area, 0)
                if left == -52:
                    self.assertTrue(platform.footprint.covers(shapely.Point(-45, 5)))

    def test_platform_ring_uses_fitted_surface_rail_despite_source_layer(self):
        rail = shapely.LineString([(-32, 0), (32, 0)])
        formation = SimpleNamespace(
            footprint=rail.buffer(BALLAST_WIDTH / 2, cap_style="flat"),
            running_axes=(rail,),
            surface=SimpleNamespace(partition_heights=lambda xy: np.full(len(xy), 0.4)),
        )
        outline = shapely.box(-25, 1.72, 25, 6)
        boundary = shapely.LineString(outline.exterior)
        tags = {"class": "path", "subclass": "platform", "layer": 1, "id": 85}
        extent = shapely.box(-35, -10, 35, 10)
        args = (shapely.Polygon(), (), (), (formation,), extent)
        [fitted] = fit_platform_layout(((boundary, tags),), *args, excluded=())
        self.assertEqual((fitted.source_way, fitted.source_layer), (85, 1))
        self.assertTrue(fitted.footprint.covers(outline))
        self.assertAlmostEqual(fitted.footprint.distance(rail), BALLAST_WIDTH / 2)
        self.assertEqual(fitted.footprint.bounds, (-25, BALLAST_WIDTH / 2, 25, 6))
        self.assertGreater(sum(edge.length for edge in fitted.boarding_edges), 45)
        xy = shapely.get_coordinates(fitted.boarding_edges)
        np.testing.assert_allclose(fitted.heights(xy), 0.4 + RAIL_TOP_ABOVE_BED + 0.8)
        upper = (rail, {"class": "rail", "layer": 2, "brunnel": "bridge"})
        self.assertFalse(
            fit_platform_layout(((boundary, tags), upper), *args, excluded=())
        )
        self.assertFalse(
            fit_platform_layout(((boundary, tags),), *args, excluded=(outline,))
        )

    def test_closed_platform_boundaries_keep_voids_without_closing_open_paths(self):
        outline = shapely.box(0, 0, 20, 6)
        void = shapely.box(5, 2, 7, 4)
        path = shapely.LineString([(0, 0), (-2, -5), (-4, -2)])
        [area] = platform_outlines(
            shapely.MultiLineString([outline.exterior, void.exterior, path])
        )
        self.assertTrue(area.equals(outline.difference(void)))

    def setUp(self):
        self.rows = (-2.0, 2.0)
        before = tuple(shapely.LineString([(-35, y), (0, y)]) for y in self.rows)
        after = tuple(shapely.LineString([(120, y), (180, y)]) for y in self.rows)
        self.approach = Viaduct(
            deck_footprint(before),
            shapely.Polygon(),
            2,
            frozenset(),
            shapely.Polygon(),
            np.array([0.0, 0.0]),
            np.array([1.0, 0.0]),
            35,
            9,
            -0.01,
            tracks=tuple(ViaductTrack(line, RailRecipe()) for line in before),
        )
        wet = deck_footprint(after)
        arch = plan_rail_arch(wet, after, np.array([[124, 0], [176, 0]]))
        self.assertIsNotNone(arch)
        self.bridge = ElevatedRailDeck(
            wet, after, after, (), np.array([1.0, 0.0]), 8, "rail", (), arch=arch
        )
        self.building = SimpleNamespace(
            polygon=shapely.box(9, -13, 89, 13),
            bottom=0,
            top=20,
            station=None,
            passages=(),
        )
        self.platform = (
            "transportation",
            shapely.box(17, 4.8, 72, 8),
            {"class": "path", "subclass": "platform", "layer": 2},
        )
        self.road = (
            "transportation",
            shapely.LineString([(103, -20), (103, 20)]),
            {"class": "tertiary"},
        )
        rail = {"class": "rail", "brunnel": "bridge"}
        self.courses = tuple(
            ("transportation", shapely.LineString(rows), dict(rail, layer=level))
            for y in self.rows
            for rows, level in (
                ([(-35, y), (55, y)], 1),
                ([(55, y), (180, y)], 2),
            )
        )
        self.extent = shapely.box(-230, -230, 230, 230)
        self.water = shapely.box(130, -20, 174, 20)

    def plan(self, features, ground_m=0.0, engaged=()):
        source = SimpleNamespace(
            features=features,
            viaduct_context=self.courses,
            height=lambda xy: np.full(len(xy), ground_m),
        )
        vertices, quads = terrain_grid(source, 230)
        return plan_station_rail_links(
            source,
            self.extent,
            (self.approach,),
            (self.bridge,),
            [] if self.building is None else [self.building],
            vertices,
            quads,
            self.water,
            engaged,
        )

    def test_through_station_matches_both_decks_across_mapped_layer_change(self):
        [link] = self.plan((self.platform, self.road))
        self.assertEqual(len(link.tracks), 2)
        self.assertEqual(len(link.hardware), 4)
        self.assertEqual(link.building, self.building.polygon)
        self.assertTrue(
            link.hall.openings.covers(shapely.LineString([(9, 2), (89, 2)]))
        )
        self.assertTrue(link.footprint.touches(self.approach.footprint))
        self.assertTrue(link.footprint.touches(self.bridge.footprint))
        self.assertTrue(
            all(not pier.intersects(self.road[1]) for pier in link.supports)
        )
        np.testing.assert_allclose(link.height(np.array([[0, 2], [120, -2]])), [9, 8])
        self.assertLessEqual(link.hall.floor, 8 - SLAB_DEPTH)

    def test_link_requires_station_evidence_and_keeps_existing_clearance(self):
        self.assertFalse(self.plan((self.road,)))
        self.assertFalse(self.plan((self.platform, self.road), ground_m=5))
        self.assertFalse(self.plan((self.platform,), engaged=(self.bridge.tracks[0],)))

    def test_open_station_supports_the_platform_and_both_running_tracks(self):
        self.building = None
        [link] = self.plan((self.platform, self.road))
        self.assertIsNone(link.building)
        [platform] = link.hall.fitted_platforms
        self.assertTrue(link.footprint.buffer(2e-6).covers(platform.footprint))
        self.assertTrue(link.supports)
        for support in link.supports:
            self.assertTrue(link.footprint.covers(support))
            self.assertFalse(support.intersects(self.road[1]))
        meshes = MeshBuffers()
        draw_station_rail_link(meshes, link, lambda xy: np.zeros(len(xy)))
        meshes.pack()
        self.assertIn("station terrazzo", meshes)
        self.assertIn("bridge metal", meshes)
        self.assertNotIn("road", meshes)
        levels = dict(link.layer_footprints)
        for y in self.rows:
            for x, level in ((30, 1), (90, 2)):
                point = shapely.Point(x, y)
                self.assertTrue(levels[level].covers(point))
                self.assertFalse(levels[3 - level].covers(point))
            axis = shapely.LineString([(-20, y), (140, y)])
            poses, collisions = body_clearance(
                meshes, axis, False, indexed_surface_elevations(meshes["rail head"])
            )
            self.assertGreater(poses, 1000)
            self.assertEqual(collisions, [])

    def test_joint_stair_placement_keeps_access_before_minimizing_overlap(self):
        a, b, c = (shapely.box(x, 0, x + 1, 1) for x in (0, 2, 4))
        first = (("near", a, 0), ("far", b, 2))
        second = (("short", a, 1), ("long", c, 5))
        self.assertEqual(_combine([first, second]), ("far", "short"))
        self.assertEqual(_combine([first, second[:1]]), ("far", "short"))
        self.assertEqual(_combine([first[:1], second[:1]]), ())

    def test_stair_selection_matches_complete_placement_search(self):
        sites = [shapely.box(x, 0, x + 1, 1) for x in (0, 2, 4)]
        # Each platform has two placements. Equal site IDs conflict.
        for options in product(permutations(range(3), 2), repeat=3):
            groups = [
                [(site, sites[site], rank * weight) for rank, site in enumerate(pair)]
                for weight, pair in zip((1, 2, 4), options, strict=True)
            ]
            feasible = [
                (sum(option[2] for option in plan), tuple(option[0] for option in plan))
                for plan in product(*groups)
                if len({option[0] for option in plan}) == 3
            ]
            self.assertEqual(_combine(groups), min(feasible)[1] if feasible else ())

    def test_open_station_side_stair_meets_pavement_and_turns_onto_platform(self):
        self.building = None
        [link] = self.plan((self.platform,))
        platforms = link.hall.fitted_platforms
        pavement = Mesh(
            np.array([[72, 8, 0], [94, 8, 0], [94, 13, 0], [72, 13, 0]], float),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )

        def ground(xy):
            return np.zeros(len(xy))

        def plan(blocked):
            return plan_platform_side_stairs(
                platforms, self.extent, blocked, ground, pavement
            )

        [access] = plan(link.footprint)
        self.assertFalse(plan(link.footprint.union(shapely.box(72, 8, 94, 13))))
        flight = access.flight
        self.assertTrue(
            shapely.box(72, 8, 94, 13).covers(shapely.LineString(flight.ports[0].edge))
        )
        self.assertLessEqual(np.diff(np.r_[0, flight.heights]).max(), 0.2)
        self.assertTrue(flight.footprint.covers(access.pier))
        self.assertLess(access.pier.bounds[2], 72)
        meshes = MeshBuffers()
        draw_station_rail_link(meshes, link, ground, stairs=(access,))
        meshes.add("paving", pavement.vertices, pavement.triangles)
        meshes.pack()
        materials = ("paving", "station terrazzo")
        profile = platform_stair_profile(meshes, access, materials)
        self.assertEqual(profile["status"], "treads and risers verified")
        self.assertEqual(profile["obstructions"], [])
        self.assertEqual(profile["risers"], len(np.unique(flight.heights)))
        # Removing the receiving pavement must leave the first step unsupported.
        del meshes["paving"]
        self.assertEqual(
            platform_stair_profile(meshes, access, materials)["status"],
            "missing level tread coverage",
        )
        top = indexed_surface_elevations(meshes["station terrazzo"])
        midpoints = (flight.sections[1:] + flight.sections[:-1]).mean(axis=1) / 2
        np.testing.assert_allclose(top(midpoints), flight.heights)
        centre = np.asarray(access.mouth_edge.centroid.coords)[0]
        xy = centre + [[-0.5, -0.5], [0.5, -0.5], [0.5, 0.5], [-0.5, 0.5]]
        z = top(xy)
        self.assertTrue(np.isfinite(z).all())
        self.assertLess(np.ptp(z), MAXIMUM_GRADE)
        floor = np.c_[xy, z + 0.03][[[0, 1, 2], [0, 2, 3]]]
        self.assertFalse(
            ClearanceCut(floor, 2.1).intersects_surface(*meshes["bridge metal"])
        )

    def test_covered_station_keeps_stair_volume_clear_and_lights_the_platform(self):
        [link] = self.plan((self.platform,))
        pavement = Mesh(
            np.array([[72, 8, 0], [94, 8, 0], [94, 13, 0], [72, 13, 0]], float),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        [access] = plan_platform_side_stairs(
            link.hall.fitted_platforms,
            self.extent,
            link.footprint,
            lambda xy: np.zeros(len(xy)),
            pavement,
        )
        hall = through_station_hall(link, (access,))
        self.assertTrue(hall.at_grade)
        self.assertTrue(hall.openings.covers(access.flight.footprint))
        self.assertTrue(hall.openings.covers(access.footprint))
        self.assertFalse(hall.solid_below(link.building).is_empty)
        xy = shapely.get_coordinates(link.building)[:4]
        roof = np.c_[xy, np.full(4, hall.ceiling)]
        lights = station_luminaires(
            station_aisles(hall, (access,)), roof[[[2, 1, 0], [3, 2, 0]]]
        )
        self.assertTrue(lights)
        for light in lights:
            self.assertTrue(
                np.allclose(np.asarray(light.fixture.roof_seat)[:, 2], hall.ceiling)
            )

    def test_open_station_requires_boarding_and_underdeck_clearance(self):
        self.building = None
        self.assertFalse(self.plan((self.road,)))
        self.assertFalse(self.plan((self.platform, self.road), ground_m=5))
        distant = self.platform[0], shapely.box(10, 15, 70, 20), self.platform[2]
        self.assertFalse(self.plan((distant,)))

    def test_mapped_platform_tracks_the_sloped_rail_and_keeps_its_finishes(self):
        [link] = self.plan((self.platform, self.road))
        [platform] = link.hall.fitted_platforms
        self.assertTrue(link.hall.openings.buffer(2e-6).covers(platform.footprint))
        rail = shapely.LineString([(0.0, 2.0), (120.0, 2.0)])
        self.assertGreaterEqual(
            platform.footprint.distance(rail), BALLAST_WIDTH / 2 - 2e-6
        )
        [edge] = platform.boarding_edges
        self.assertGreater(edge.length, 50)
        edge_points = shapely.get_coordinates(edge)
        self.assertLessEqual((edge_points[:, 1] - 2.0).max(), 1.8)
        rail_points = edge_points.copy()
        rail_points[:, 1] = 2.0
        rise = platform.heights(edge_points) - (
            link.height(rail_points) + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED
        )
        np.testing.assert_allclose(rise, 0.8, atol=MAXIMUM_BOARDING_ERROR_M)
        self.assertGreater(np.ptp(platform.elevation), 0.5)
        products = MeshBuffers()
        draw_elevated_platform(products, platform, link.hall.floor)
        for name in ("platform nosing", "platform tactile", "station terrazzo"):
            self.assertGreater(len(products[name][1]), 0)
        self.assertEqual(
            np.min(np.asarray(products["tunnel concrete"][0])[:, 2]), link.hall.floor
        )
