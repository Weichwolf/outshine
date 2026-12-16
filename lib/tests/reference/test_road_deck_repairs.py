import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import shapely
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.crossing_profiles import ProfileJoin
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.road_bridge_networks import RoadBridgeNetwork
from outshine.architecture.transport.road_bridges import BridgeGround, RoadDeckEndGap
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadDeckContact,
    RoadSpanLayout,
    plan_road_span,
    prepare_road_span,
)
from outshine.architecture.transport.road_deck_joints import (
    RoadDeckApproach,
    RoadDeckJoint,
)
from outshine.architecture.transport.road_deck_transition import (
    RoadDeckTransition,
    plan_deck_transition,
)
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.road_merge_patch import (
    RoadMergeContact,
    fit_road_merge_patch,
)
from outshine.architecture.transport.stacked_road_profiles import (
    RoadOpening,
    RoadSurface,
    fit_stacked_road_profiles,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import (
    Viaduct,
    draw_viaduct,
    source_road_decks,
)
from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.lattice import terrain_grid
from outshine.world import ground_deck_repairs, mesh, road_deck_repairs
from outshine.world.coupled_forks import CoupledForkRepair, _deck_grade_limit
from outshine.world.geometry_products import LocalGeometry, ViaductSurface
from outshine.world.returning_terminal_repairs import ReturningTerminalRepair
from outshine.world.road_connection_repairs import (
    RoadConnectionRepair,
    _raised_clearance,
    accepts_road_connection,
    fit_road_connection,
    prepare_road_connection,
    replaced_bridge_outlines,
)
from outshine.world.road_crossing_component import road_crossing_component
from outshine.world.road_overpass_replacements import (
    RetainedGroundRoute,
    _keeps_lower_route,
    _lower_roads,
)
from outshine.world.road_terminal_repairs import _shift_fork_arm
from scipy.sparse import csc_matrix
from shapely.affinity import rotate


def _assembly_repair(start):
    road = SimpleNamespace(
        footprint=shapely.box(start, 0, start + 10, 4), ground_replacements=()
    )
    return RoadConnectionRepair(FittedRoadConnection(road, ()), shapely.Polygon(), ())


class RoadDeckRepairTest(unittest.TestCase):
    def test_a_movable_deck_uses_the_grades_of_its_own_carriageways(self):
        pavement = shapely.box(0, 0, 40, 6)
        deck = Viaduct(
            pavement,
            pavement,
            1,
            frozenset(),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            40,
            5,
            0,
            outline_id=1,
            carriageway_uses=frozenset({("secondary", 1), ("service", 1)}),
        )
        self.assertEqual(_deck_grade_limit(deck), GRADE_LIMITS["secondary"])
        self.assertIsNone(
            _deck_grade_limit(replace(deck, carriageway_uses=frozenset()))
        )
        uncertain = replace(
            deck, carriageway_uses=frozenset({("secondary", 1), ("rail", 1)})
        )
        self.assertIsNone(_deck_grade_limit(uncertain))

    def test_coupled_clearance_keeps_cuts_and_support_columns(self):
        empty = shapely.Polygon()
        area = shapely.box(-42, -3, 42, 3)
        axis = shapely.LineString([(-42, 0), (42, 0)])
        sides = tuple(shapely.LineString([(x, -3), (x, 3)]) for x in (-42, 42))
        layout = RoadSpanLayout((axis,), area, sides, (), area)
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=())
        ground = BridgeGround(source, *terrain_grid(source, 60))
        tags = {"class": "motorway", "layer": 2}
        evidence = ((1, 2, axis),)
        world = LocalGeometry()
        records = []
        for layer, east, height in ((1, -7, 4.0), (3, 7, 17.0)):
            footprint = shapely.box(east - 3, -12, east + 3, 12)
            deck = Viaduct(
                footprint,
                footprint,
                layer,
                frozenset(),
                empty,
                np.array([east, -12.0]),
                np.array([0.0, 1.0]),
                24.0,
                height,
                0.0,
                supports=(),
                outline_id=layer,
            )
            starts = {
                name: len(world.geometry.get(name, ((), ()))[1])
                for name in ("road", "bridge deck")
            }
            draw_viaduct(world.geometry, deck, source.height)
            records.append(
                ViaductSurface(
                    deck,
                    {
                        name: slice(start, len(world[name][1]))
                        for name, start in starts.items()
                    },
                )
            )
        world = replace(world, viaduct_surfaces=tuple(records))
        world.support.raised_pavement_faces = {"road": slice(0, len(world["road"][1]))}
        participants = frozenset(id(item.deck) for item in records)
        default, _ = prepare_road_connection(
            source,
            world,
            layout,
            tags,
            ground,
            None,
            source.height,
            empty,
            observed_sections=evidence,
        )
        coupled, _ = prepare_road_connection(
            source,
            world,
            layout,
            tags,
            ground,
            None,
            source.height,
            empty,
            observed_sections=evidence,
            coupled_owners=participants,
        )
        self.assertTrue(default.profile.clearance_floors)
        self.assertTrue(default.profile.clearance_ceilings)
        self.assertFalse(
            coupled.profile.clearance_floors or coupled.profile.clearance_ceilings
        )
        self.assertTrue(default.lower_area.equals(coupled.lower_area))
        self.assertTrue(default.pier_exclusions.equals(coupled.pier_exclusions))
        self.assertTrue(
            default.profile.terrain_relief_area.equals(
                coupled.profile.terrain_relief_area
            )
        )
        pier = shapely.Point(7, 0)
        roof = replace(records[1].deck, supports=((pier, pier.buffer(0.5)),))
        supported = replace(
            world, viaduct_surfaces=(records[0], replace(records[1], deck=roof))
        )
        clearance = _raised_clearance(
            supported,
            layout,
            2,
            observed_sections=evidence,
            coupled_owners={id(roof)},
        )
        self.assertTrue(clearance.columns.covers(pier))
        self.assertFalse(clearance.ceilings)
        self.assertTrue(clearance.floors)

    def test_crossing_fit_keeps_owned_contacts_and_stops_at_fixed_decks(self):
        merge = shapely.LineString([(8, 0), (8, 4)])
        first = shapely.box(8, 0, 16, 4)
        origin = np.array([8.0, 2.0])
        deck = Viaduct(
            first,
            first,
            2,
            frozenset(),
            shapely.Polygon(),
            origin,
            np.array([1.0, 0.0]),
            8.0,
            6.0,
            0.0,
            outline_id=100,
        )
        contact = RoadDeckContact(100, 2, shapely.box(8, 0, 9, 4), merge)
        layout = RoadSpanLayout(
            (), shapely.box(0, 0, 8, 4), (), ((deck, contact),), shapely.Polygon()
        )
        cuts = shapely.MultiPolygon(
            [shapely.box(1, -3, 2, 7), shapely.box(5, -3, 6, 7)]
        )
        seam = shapely.LineString([(1, 7), (2, 7)])
        connections = tuple(
            FittedRoadConnection(SimpleNamespace(footprint=part), (), span_seams=seams)
            for part, seams in (
                (cuts, (seam,)),
                (shapely.box(1, 7, 2, 8), (seam,)),
                (shapely.box(12, -1, 14, 5), ()),
            )
        )
        decks = (deck, replace(deck, outline_layer=4))
        result = road_crossing_component(layout, connections, decks, {0, 1, 3})
        self.assertEqual(result.members, (0, 1, 2, 4))
        self.assertEqual(
            [(item.first, item.second, item.area.area) for item in result.overlaps],
            [(0, 1, 4.0), (0, 1, 4.0)],
        )
        self.assertEqual(
            result.joins, (ProfileJoin(0, 4, merge), ProfileJoin(1, 2, seam))
        )

    def test_seam_measurement_sees_a_narrow_step_on_different_mesh_knots(self):
        def strip(x_extent, stations, height):
            y, x = np.meshgrid(stations, x_extent, indexing="ij")
            z = np.broadcast_to(np.asarray(height)[:, None], y.shape)
            return Mesh(
                np.c_[x.ravel(), y.ravel(), z.ravel()],
                profile_triangles(len(stations), 2),
            )

        edge = shapely.LineString([(0, 0), (0, 4)])
        first = strip((-1, 0), (0, 0.123, 0.124, 0.125, 4), (0, 0, 0.017, 0, 0))
        second = strip((1e-7, 1), (0, 4), (0, 0))
        self.assertAlmostEqual(pavement_seam_step(first, second, edge), 0.017)
        short = strip((0, 1), (0, 3.9), (0, 0))
        self.assertIsNone(pavement_seam_step(first, short, edge))

    def test_shared_merge_patch_preserves_three_retained_pavement_contacts(self):
        def terrain(xy):
            return np.zeros(len(xy))

        def road_height(xy):
            return 8 + 0.01 * xy[:, 0] + 0.015 * xy[:, 1]

        ground = BridgeGround(
            SimpleNamespace(height=terrain),
            *terrain_grid(SimpleNamespace(height=terrain), 35),
        )
        main = shapely.LineString([(-30, 0), (30, 0)])
        ramp = shapely.LineString([(0, -28), (0, 0)])
        patch = shapely.box(-10, -2, 10, 2).union(shapely.box(-2, -10, 2, 0))
        outside = (
            (
                main,
                shapely.box(-27, -2, -10, 2),
                shapely.LineString([(-10, -2), (-10, 2)]),
            ),
            (
                main.reverse(),
                shapely.box(10, -2, 27, 2),
                shapely.LineString([(10, -2), (10, 2)]),
            ),
            (
                ramp,
                shapely.box(-2, -26, 2, -10),
                shapely.LineString([(-2, -10), (2, -10)]),
            ),
        )
        contacts = []
        for axis, area, edge in outside:
            pavement = patch_mesh(area, road_height, np.zeros(2), 1.7)
            vertices = pavement.vertices[pavement.triangles].reshape(-1, 3)
            partition = Mesh(vertices, np.arange(len(vertices)).reshape(-1, 3))
            contacts.append(RoadMergeContact(edge, partition, area, axis, 4))
        lower = shapely.box(-3, -8, 3, 2)
        courses = patch.intersection(main), patch.intersection(ramp)

        def merge(lower_height):
            crossing = patch_mesh(
                lower, lambda xy: terrain(xy) + lower_height, np.zeros(2), 2
            )
            return fit_road_merge_patch(
                patch,
                courses,
                (0.07, 0.07),
                contacts,
                ground,
                occupied=shapely.Polygon(),
                lower=((crossing, lower, 4.8),),
            )

        fitted = merge(1.5)
        self.assertIsNotNone(fitted)
        for contact in contacts:
            self.assertLessEqual(
                pavement_seam_step(fitted, contact.pavement, contact.edge),
                CONTACT_TOLERANCE_M,
            )
        self.assertIsNone(merge(6.5))

    def test_lower_route_keeps_its_full_pavement_and_headroom(self):
        axis = shapely.LineString([(0, 0), (8, 0)])
        area = shapely.box(0, -1.5, 8, 1.5)
        route = RetainedGroundRoute("sidewalk", axis, area, 2.7, pavement=area)
        sections = np.array([-1.5, -0.5, 0.5, 1.5])
        xy = np.column_stack((np.repeat([0, 8], len(sections)), np.tile(sections, 2)))
        faces = np.array([[i, i + 4, i + 5, i, i + 5, i + 1] for i in range(3)])
        faces = faces.reshape(-1, 3)
        floor = Mesh(np.column_stack((xy, np.zeros(len(xy)))), faces)
        soffit = Mesh(np.column_stack((xy, np.full(len(xy), 3.0))), faces)
        self.assertTrue(_keeps_lower_route(soffit, floor, area, route))

        narrow = Mesh(floor.vertices, faces[:4])
        self.assertFalse(
            _keeps_lower_route(soffit, narrow, shapely.box(0, -1.5, 8, 0.5), route)
        )

        low = soffit.vertices.copy()
        low[xy[:, 1] == 1.5, 2] = 2.6
        self.assertFalse(_keeps_lower_route(Mesh(low, faces), floor, area, route))

    def test_source_road_keeps_both_matching_decks_before_another_level(self):
        axis = shapely.LineString([(0, 0), (40, 0)])
        upper_route = shapely.LineString([(0, 1), (40, 1)])
        unshared_route = shapely.LineString([(0, -1), (40, -1)])
        area = shapely.box(0, -3, 20, 3)
        first = Viaduct(
            area,
            area,
            1,
            frozenset((id(axis), id(upper_route), id(unshared_route))),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1.0, 0.0]),
            20,
            5,
            0,
            shared_road_sources=frozenset({2}),
        )
        next_area = shapely.box(20, -3, 40, 3)
        second = replace(first, footprint=next_area, pavement=next_area)
        guessed = replace(
            first, outline_layer=3, elevation=11, shared_road_sources=frozenset()
        )
        routes = [
            (axis, {"id": 1, "layer": 1}),
            (upper_route, {"id": 2, "layer": 2}),
            (unshared_route, {"id": 3, "layer": 4}),
        ]
        self.assertEqual(
            source_road_decks((first, guessed, second), routes),
            {id(axis): (first, second), id(upper_route): (first, second)},
        )

    def test_shifted_ground_fork_arm_retains_both_port_tangents(self):
        source = shapely.LineString([(0, 0), (18, 0), (39, 0.8)])
        shifted = _shift_fork_arm(source, 0.5)
        original = np.asarray(source.coords)
        revised = np.asarray(shifted.coords)
        np.testing.assert_array_equal(revised[[0, -1]], original[[0, -1]])
        for points in (slice(0, 2), slice(-2, None)):
            tangent = np.diff(original[points], axis=0)[0]
            chord = np.diff(revised[points], axis=0)[0]
            np.testing.assert_allclose(
                chord / np.linalg.norm(chord),
                tangent / np.linalg.norm(tangent),
                atol=2e-12,
                rtol=0,
            )
        self.assertGreater(source.hausdorff_distance(shifted), 0.35)

    def test_ground_replacement_revises_only_carriageway_reservations(self):
        repair = _assembly_repair(0)
        domain = repair.connection.road.footprint
        repair = replace(
            repair,
            floors=tuple(
                (name, None, domain, 5) for name in ("road", "sidewalk", "water")
            ),
        )
        replaced_ground = shapely.box(0, 0, 3, 4)
        revised = repair.with_ground_replaced(replaced_ground)
        self.assertTrue(revised.cuts.equals(replaced_ground))
        self.assertTrue(revised.floors[0][2].equals(shapely.box(3, 0, 10, 4)))
        self.assertEqual(revised.floors[1:], repair.floors[1:])

    def test_bridge_outline_retires_after_all_same_level_carriers_are_replaced(self):
        outline = shapely.box(0, -4, 20, 4)
        extent = shapely.box(-10, -10, 30, 10)
        ramp = shapely.LineString([(-5, 0), (25, 0)])
        walk = shapely.LineString([(-5, 2), (25, 2)])
        features = (
            ("transportation", outline, {"class": "bridge", "brunnel": "bridge"}),
            (
                "transportation",
                ramp,
                {"class": "motorway", "brunnel": "bridge", "id": 1},
            ),
            ("transportation", walk, {"class": "path", "layer": 2, "id": 2}),
        )
        full = {(1, 1): ramp.buffer(CONTACT_TOLERANCE_M)}
        partial = {
            (1, 1): shapely.LineString([(-5, 0), (15, 0)]).buffer(CONTACT_TOLERANCE_M)
        }
        self.assertEqual(
            replaced_bridge_outlines(features, full, extent), {id(outline)}
        )
        self.assertFalse(replaced_bridge_outlines(features, partial, extent))
        shared = features[:2] + (
            ("transportation", walk, {"class": "path", "layer": 1, "id": 2}),
        )
        self.assertFalse(replaced_bridge_outlines(shared, full, extent))
        self.assertFalse(replaced_bridge_outlines(features[:1], full, extent))

    def test_coupled_spans_mount_with_a_drivable_shared_seam(self):
        empty = shapely.Polygon()
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        ground = BridgeGround(source, *terrain_grid(source, 50))
        decks = tuple(
            Viaduct(
                area,
                area,
                1,
                frozenset(),
                empty,
                np.asarray(area.centroid.coords[0]),
                np.array([1.0, 0.0]),
                20.0,
                height,
                0.0,
                supports=(),
                outline_id=identifier,
            )
            for identifier, (area, height) in enumerate(
                ((shapely.box(-42, -5, -22, 5), 4.0), (shapely.box(22, -5, 42, 5), 6.0))
            )
        )
        layouts = (
            plan_road_span(
                shapely.LineString([(-30, 0), (0, 0)]),
                3.75,
                (0, 5),
                deck_ends=(decks[0], None),
            ),
            plan_road_span(
                shapely.LineString([(0, 0), (30, 0)]),
                3.75,
                (5, 0),
                deck_ends=(None, decks[1]),
            ),
        )
        seam = layouts[0].ground_edges[0]
        prepared = tuple(
            prepare_road_span(
                replace(layout, ground_edges=(), cuts=empty, span_seams=(seam,)),
                {"class": "motorway"},
                ground,
                source.height,
                cut_depth_m=0.0,
                occupied=empty,
            )
            for layout in layouts
        )
        fitted = fit_stacked_road_profiles(
            tuple(span.profile for span in prepared),
            (),
            ground,
            source,
            joins=(ProfileJoin(0, 1, seam),),
        )
        self.assertIsNotNone(fitted)
        connections = tuple(
            span.connection(top, 1) for span, top in zip(prepared, fitted, strict=True)
        )
        repairs = tuple(RoadConnectionRepair(item, empty, ()) for item in connections)
        mounted = mesh.assemble(source, 50, decks, planned_road_connections=connections)
        for repair in repairs:
            self.assertTrue(accepts_road_connection(mounted, repair))
        partial = mesh.assemble(
            source, 50, decks, planned_road_connections=connections[:1]
        )
        self.assertFalse(accepts_road_connection(partial, repairs[0]))

    def test_stacked_fit_changes_only_the_allowed_pavement_heights(self):
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        ground = BridgeGround(source, *terrain_grid(source, 64))
        low_area = shapely.box(-3, -50, 3, 50)
        high_area = shapely.box(-50, -3, 50, 3)
        low = patch_mesh(low_area, lambda xy: np.full(len(xy), 4.0), np.zeros(2), 2)
        high = patch_mesh(high_area, lambda xy: 9.0 + 0.01 * xy[:, 1], np.zeros(2), 2)
        weights = (1.0 - (high.vertices[:, 0] / 50.0) ** 2) ** 2
        lower = RoadSurface(
            low,
            (),
            (),
            np.empty(0),
            0.0,
            height_basis=csc_matrix((len(low.vertices), 0)),
        )
        upper = RoadSurface(
            high,
            (shapely.LineString([(-50, 0), (50, 0)]),),
            tuple(shapely.LineString([(x, -3), (x, 3)]) for x in (-50, 50)),
            np.array([0.07]),
            0.0,
            height_basis=csc_matrix(weights[:, None]),
        )
        overlap = low_area.intersection(high_area)
        openings = (RoadOpening(1, 0, overlap, 5.8),)
        for optimize in (False, True):
            with self.subTest(optimize=optimize):
                source.optimize_bridge_surfaces = optimize
                fitted = fit_stacked_road_profiles(
                    (lower, upper), openings, ground, source
                )
                self.assertIsNotNone(fitted)
                np.testing.assert_array_equal(fitted[0].vertices, low.vertices)
                heights = fitted[1].vertices[:, 2]
                delta = heights - high.vertices[:, 2]
                np.testing.assert_allclose(delta, delta[weights.argmax()] * weights)
                points, top_faces, bottom_faces = surface_overlay(high, low, overlap)
                separation = face_height(fitted[1], top_faces, points) - face_height(
                    low, bottom_faces, points
                )
                self.assertGreaterEqual(separation.min(), 5.8 - CONTACT_TOLERANCE_M)
        rescaled = replace(upper, height_basis=upper.height_basis * 1e-8)
        same = fit_stacked_road_profiles((lower, rescaled), openings, ground, source)
        self.assertIsNotNone(same)
        np.testing.assert_allclose(
            same[1].vertices, fitted[1].vertices, atol=2e-6, rtol=0
        )
        fixed = replace(upper, height_basis=csc_matrix((len(high.vertices), 0)))
        self.assertIsNone(
            fit_stacked_road_profiles((lower, fixed), openings, ground, source)
        )

    def test_span_under_an_owned_deck_keeps_headroom_and_avoids_piers(self):
        empty = shapely.Polygon()
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])

        def deck(identity, area, layer, elevation, *, supports=()):
            return Viaduct(
                area,
                area,
                layer,
                frozenset(),
                empty,
                np.asarray(area.centroid.coords[0]),
                np.array([1.0, 0.0] if identity != 3 else [0.0, 1.0]),
                20.0,
                elevation,
                0.0,
                supports=supports,
                outline_id=identity,
            )

        west = deck(1, shapely.box(-42, -5, -22, 5), 1, 6.0)
        east = deck(2, shapely.box(22, -5, 42, 5), 1, 6.0)
        crossing = shapely.box(-4, -10, 4, 10)
        route = shapely.LineString([(-30, 0), (30, 0)])
        layout = plan_road_span(route, 3.75, (0, 0), deck_ends=(west, east))
        ground = BridgeGround(source, *terrain_grid(source, 50))
        tags = {"class": "motorway", "layer": 1}
        pier = (np.zeros(2), shapely.Point(0, 0).buffer(0.5))

        for layer, level, supports, valid in (
            (3, 12.5, (), True),
            (3, 10.0, (), False),
            (3, 12.5, (pier,), False),
            (0, 3.0, (), False),
        ):
            with self.subTest(layer=layer, level=level, pier=bool(supports)):
                upper = deck(3, crossing, layer, level, supports=supports)
                decks = (west, east, upper)
                world = mesh.assemble(source, 50, decks)
                repair = fit_road_connection(
                    source, world, layout, tags, ground, None, source.height, empty
                )
                if not valid:
                    self.assertIsNone(repair)
                    continue
                self.assertIsNotNone(repair)
                mounted = mesh.assemble(
                    source, 50, decks, planned_road_connections=(repair.connection,)
                )
                self.assertTrue(accepts_road_connection(mounted, repair))
                lower_z = indexed_surface_elevations(mounted["road"])(
                    [[0, 0]], ceiling=8
                )
                upper_z = indexed_surface_elevations(mounted["road"])([[0, 0]])
                self.assertTrue(np.isfinite(lower_z).all())
                np.testing.assert_allclose(upper_z, level)

    def test_span_under_an_assembled_road_network_uses_the_emitted_soffit(self):
        empty = shapely.Polygon()
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        ground = BridgeGround(source, *terrain_grid(source, 50))
        sides = (shapely.box(-42, -5, -22, 5), shapely.box(22, -5, 42, 5))
        west, east = tuple(
            Viaduct(
                bounds,
                bounds,
                1,
                frozenset(),
                empty,
                np.asarray(bounds.centroid.coords[0]),
                np.array([1.0, 0.0]),
                20.0,
                6.0,
                0.0,
                supports=(),
                outline_id=identity,
            )
            for identity, bounds in enumerate(sides, 1)
        )
        route = shapely.LineString([(-30, 0), (30, 0)])
        layout = plan_road_span(route, 3.75, (0, 0), deck_ends=(west, east))
        axis = shapely.LineString([(0, -18), (0, 18)])
        footprint = shapely.box(-4, -18, 4, 18)
        xy = np.asarray(footprint.exterior.coords)[:4]
        for layer, level, piers, ground_approach, accepted in (
            (2, 12.5, (), False, True),
            (2, 10.0, (), False, False),
            (2, 12.5, None, False, False),
            (1, 12.5, (), False, False),
            (1, 12.5, (), True, True),
            (1, 10.0, (), True, False),
        ):
            with self.subTest(
                layer=layer, level=level, piers=piers, ground_approach=ground_approach
            ):
                top = Mesh(
                    np.c_[xy, np.full(4, level)], np.array([[0, 1, 2], [0, 2, 3]])
                )
                road = RoadBridgeNetwork(
                    footprint,
                    empty,
                    empty,
                    layer,
                    frozenset(),
                    None,
                    top,
                    close_surface(top, SLAB_DEPTH),
                    (),
                    (axis,),
                    piers=piers,
                )
                upper = FittedRoadConnection(road, (), ())
                world = mesh.assemble(
                    source, 50, (west, east), planned_road_connections=(upper,)
                )
                plan = (
                    replace(layout, cuts=shapely.box(-8, -6, 8, 6))
                    if ground_approach
                    else layout
                )
                repair = fit_road_connection(
                    source,
                    world,
                    plan,
                    {"class": "motorway", "layer": 1},
                    ground,
                    None,
                    source.height,
                    empty,
                )
                if not accepted:
                    self.assertIsNone(repair)
                    continue
                self.assertIsNotNone(repair)
                mounted = mesh.assemble(
                    source,
                    50,
                    (west, east),
                    planned_road_connections=(upper, repair.connection),
                )
                self.assertTrue(accepts_road_connection(mounted, repair))
                heights = indexed_surface_elevations(mounted["road"])
                self.assertLess(heights([[0, 0]], ceiling=8)[0], level - 4.8)
                self.assertEqual(heights([[0, 0]])[0], level)

    def test_bridge_crosses_above_and_below_the_same_network(self):
        empty = shapely.Polygon()
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        west, east = (
            Viaduct(
                area,
                area,
                1,
                frozenset(),
                empty,
                np.asarray(area.centroid.coords[0]),
                np.array([1.0, 0.0]),
                20.0,
                11.0,
                0.0,
                supports=(),
                outline_id=identity,
            )
            for identity, area in enumerate(
                (shapely.box(-55, -5, -35, 5), shapely.box(35, -5, 55, 5)), 1
            )
        )
        pieces = (shapely.box(-20, -10, -14, 10), shapely.box(14, -10, 20, 10))
        panels = tuple(
            patch_mesh(piece, lambda xy, z=z: np.full(len(xy), z), np.zeros(2), 2)
            for piece, z in zip(pieces, (5.0, 17.0), strict=True)
        )
        left, right = panels
        top = Mesh(
            np.vstack((left.vertices, right.vertices)),
            np.vstack((left.triangles, right.triangles + len(left.vertices))),
        )
        road = RoadBridgeNetwork(
            shapely.union_all(pieces),
            empty,
            empty,
            2,
            frozenset(),
            None,
            top,
            close_surface(top, SLAB_DEPTH),
            (),
            (
                shapely.LineString([(-17, -10), (-17, 10)]),
                shapely.LineString([(17, -10), (17, 10)]),
            ),
            piers=(),
        )
        existing = FittedRoadConnection(road, ())
        world = mesh.assemble(
            source, 60, (west, east), planned_road_connections=(existing,)
        )
        ground = BridgeGround(source, *terrain_grid(source, 60))
        route = shapely.LineString([(-45, 0), (45, 0)])
        layout = plan_road_span(route, 3.75, (0, 0), deck_ends=(west, east))
        tags = {"class": "motorway", "layer": 1}
        args = (source, world, layout, tags, ground, None, source.height, empty)
        self.assertIsNone(fit_road_connection(*args))
        repair = fit_road_connection(
            *args,
            observed_sections=(
                (10, 3, shapely.LineString([(-30, 0), (0, 0)])),
                (11, 1, shapely.LineString([(0, 0), (30, 0)])),
            ),
        )
        self.assertIsNotNone(repair)
        mounted = mesh.assemble(
            source,
            60,
            (west, east),
            planned_road_connections=(existing, repair.connection),
        )
        self.assertTrue(accepts_road_connection(mounted, repair))
        self.assertGreaterEqual(
            repair.connection.road.height([[-17, 0]])[0], 10.8 - CONTACT_TOLERANCE_M
        )
        self.assertLessEqual(
            repair.connection.road.height([[17, 0]])[0], 11.2 + CONTACT_TOLERANCE_M
        )

    def test_mounted_transition_consumes_only_its_replaced_source_sections(self):
        layer = 1
        width = 2.5
        approach_axes = (
            shapely.LineString([(-36, 0), (0, 0)]),
            shapely.LineString([(0, 0), (36, 0)]),
        )
        empty = shapely.Polygon()
        decks = tuple(
            Viaduct(
                bounds,
                bounds,
                layer,
                frozenset(),
                empty,
                np.zeros(2),
                np.array([1.0, 0.0]),
                32.0,
                6.0,
                0.0,
                outline_id=identifier,
            )
            for identifier, bounds in (
                (101, shapely.box(-36, -width, -4, width)),
                (102, shapely.box(4, -width, 36, width)),
            )
        )
        tags = {"class": "motorway", "brunnel": "bridge", "layer": layer}
        ways = (11, 12)
        approaches = tuple(
            RoadDeckApproach(deck, axis, way, empty, 0, "motorway", width)
            for deck, axis, way in zip(decks, approach_axes, ways, strict=True)
        )
        transition = plan_deck_transition(
            RoadDeckJoint(*approaches, (0, 0), 0.0),
            width,
            shapely.box(-40, -40, 40, 40),
            (),
            empty,
            empty,
        )
        self.assertIsNotNone(transition)
        side_route = shapely.LineString([(-10, 10), (10, 10)])
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("transportation", axis, tags | {"id": way})
                for axis, way in zip(approach_axes, ways, strict=True)
            ]
            + [("transportation", side_route, tags | {"id": 11})],
        )
        options = {"planned_road_connections": (transition.connection,)}
        world = mesh.assemble(source, 40, transition.replace_decks(decks), **options)
        pavement = indexed_surface_elevations(world["road"])
        probes = [[-1.0, 0.0], [1.0, 0.0]]
        np.testing.assert_allclose(pavement(probes), 6.0)
        self.assertFalse(np.isfinite(pavement(probes, ceiling=0.5)).any())
        self.assertAlmostEqual(pavement([[0.0, 10.0]])[0], 0.035)

        unmounted = mesh.assemble(source, 40, **options)
        self.assertFalse(unmounted.architecture.bridge_networks)
        old = indexed_surface_elevations(unmounted["road"])
        np.testing.assert_allclose(old(probes), 0.035)

        partial = replace(
            transition.connection,
            replaced_source_sections=(
                (11, layer, shapely.LineString([(-36, 0), (-1, 0)])),
                (12, layer, shapely.LineString([(1, 0), (36, 0)])),
            ),
        )
        world = mesh.assemble(
            source,
            40,
            transition.replace_decks(decks),
            planned_road_connections=(partial,),
        )
        pavement = indexed_surface_elevations(world["road"])
        np.testing.assert_allclose(
            pavement([[x, y] for x in (-0.5, 0.5) for y in (-2.4, 0.0, 2.4)]), 6.0
        )
        self.assertTrue(np.isneginf(pavement([[-0.5, 2.6], [0.5, -2.6]])).all())
        (cap,) = world.unfitted_routes
        self.assertEqual(cap.source_id, 11)
        self.assertTrue(cap.footprint.covers(side_route))

    def test_transition_fits_between_two_retained_carriageways(self):
        empty = shapely.Polygon()
        parents = tuple(
            Viaduct(
                outline,
                outline,
                2,
                frozenset(),
                empty,
                np.zeros(2),
                np.array([1.0, 0.0]),
                36.0,
                7.5,
                0.0,
                outline_id=identifier,
            )
            for identifier, outline in (
                (101, shapely.box(-45, -3.5, -4, 3.5)),
                (102, shapely.box(4, -3.5, 45, 3.5)),
            )
        )
        approaches = tuple(
            RoadDeckApproach(
                deck, shapely.LineString(axis), way, empty, 0, "motorway", 3.5
            )
            for deck, axis, way in (
                (parents[0], [(-45, 0), (0, 0)], 11),
                (parents[1], [(0, 0), (45, 0)], 12),
            )
        )
        joint = RoadDeckJoint(*approaches, (0, 0), 0.0)
        extent = shapely.box(-50, -50, 50, 50)
        footprint = shapely.box(-2.5, -31, 2.5, 31)
        axis = shapely.LineString([(0, -30), (0, 30)])
        keep_open = footprint.union(shapely.box(-50, -3.5, 50, 3.5))

        def crossing(layer, height, angle=0):
            deck_area = rotate(footprint, angle, origin=(0, 0))
            course = rotate(axis, angle, origin=(0, 0))
            xy = shapely.get_coordinates(deck_area)[:4]
            top = Mesh(np.c_[xy, np.full(4, height)], np.array([[0, 1, 2], [0, 2, 3]]))
            return RoadBridgeNetwork(
                deck_area,
                empty,
                keep_open,
                layer,
                frozenset(),
                None,
                top,
                close_surface(top, SLAB_DEPTH),
                (),
                (course,),
            )

        lower, upper = crossing(1, 0.8), crossing(3, 12.8, 30)
        transition = plan_deck_transition(
            joint, 3.5, extent, (), empty, empty, retained_decks=(lower, upper)
        )
        self.assertIsNotNone(transition)
        shared = lower.footprint.intersection(upper.footprint).intersection(
            transition.connection.road.footprint
        )
        self.assertGreater(shared.area, 0.0)
        self.assertLess(transition.vertical_adjustment_m, 0.0)
        self.assertIsNone(
            plan_deck_transition(
                joint,
                3.5,
                extent,
                (),
                empty,
                empty,
                retained_decks=(lower, crossing(3, 12.3, 30)),
            )
        )
        source = SimpleNamespace(height=lambda xy: np.zeros(len(xy)), features=[])
        world = mesh.assemble(
            source,
            50,
            transition.replace_decks(parents),
            planned_road_connections=(
                FittedRoadConnection(lower, (), ()),
                transition.connection,
                FittedRoadConnection(upper, (), ()),
            ),
        )
        report = road_deck_repairs.measure_deck_transition(
            world, transition.connection, transition.width
        )
        self.assertGreaterEqual(
            report["minimum_road_clearance_m"], 4.8 - CONTACT_TOLERANCE_M
        )
        self.assertGreaterEqual(
            report["minimum_overhead_road_clearance_m"], 4.8 - CONTACT_TOLERANCE_M
        )
        pavement = indexed_surface_elevations(world["road"])
        for deck, height in ((upper, 12.8), (lower, 0.8)):
            stations = shapely.get_coordinates(
                shapely.line_interpolate_point(deck.axes[0], np.linspace(0, 60, 121))
            )
            np.testing.assert_allclose(
                pavement(stations, ceiling=height + 0.01), height
            )
        self.assertTrue(
            next(
                record.piers
                for record in world.road_bridge_surfaces
                if record.network is upper
            )
        )

    def test_cut_excludes_only_the_replaced_part_of_its_own_clearance_floor(self):
        inlet = shapely.LineString([(-20, 0), (20, 0)])
        cross_street = shapely.LineString([(-5, -10), (-5, 10)])
        tags = {"class": "minor", "width": 4}
        source = SimpleNamespace(
            road_bridge_context=(
                {},
                ((inlet, tags | {"id": 1}), (cross_street, tags | {"id": 2})),
            )
        )
        layout = SimpleNamespace(
            footprint=shapely.box(-10, -5, 10, 5),
            cuts=shapely.box(-10, -5, -CONTACT_TOLERANCE_M / 2, 5),
            ground_sources=frozenset({1}),
        )
        remaining, through = _lower_roads(source, layout)
        self.assertEqual((remaining.source_way, through.source_way), (1, 2))
        inlet_floor_at_seam = shapely.box(0, -2, 10, 2)
        self.assertTrue(inlet_floor_at_seam.covers(remaining.area))
        self.assertLessEqual(
            remaining.area.hausdorff_distance(inlet_floor_at_seam), CONTACT_TOLERANCE_M
        )
        self.assertLessEqual(
            remaining.axis.hausdorff_distance(shapely.LineString([(0, 0), (10, 0)])),
            CONTACT_TOLERANCE_M,
        )
        self.assertTrue(through.axis.equals(shapely.LineString([(-5, -5), (-5, 5)])))
        self.assertTrue(through.area.equals(shapely.box(-7, -5, -3, 5)))

    def test_old_gap_is_resolved_only_on_the_source_section_the_transition_replaces(
        self,
    ):
        section = shapely.LineString([(20, 0), (30, 0)])
        transition = RoadDeckTransition(
            None,
            (),
            FittedRoadConnection(None, (), ((21, 2, section),)),
            4.0,
            (10, 10),
            0.0,
            1,
        )
        raw = shapely.LineString([(25, 0), (30, 0)])
        straddling = shapely.LineString([(19, 0), (30, 0)])
        gaps = (
            RoadDeckEndGap(2, raw, 3.0, 21),
            RoadDeckEndGap(3, raw, 3.0, 21),
            RoadDeckEndGap(2, raw, 3.0, 23),
            RoadDeckEndGap(2, straddling, 3.0, 21),
        )
        world = SimpleNamespace(architecture=ArchitecturePlan(road_deck_end_gaps=gaps))
        road_deck_repairs.publish_deck_transition(world, transition)
        self.assertEqual(world.architecture.road_deck_transitions, (transition,))
        self.assertEqual(world.architecture.road_deck_end_gaps, gaps[1:])

    def test_deck_join_checks_the_lane_across_a_segmented_seam(self):
        axis = shapely.LineString([(-20, 0), (0, 0)])
        road = SimpleNamespace(axes=(axis,), height=lambda xy: np.zeros(len(xy)))
        seam = shapely.MultiLineString(
            [[(0, -2), (0, 0)], [(0, 0), (0, 2)], [(0, -2), (3, -2)]]
        )

        def pavement(xy, *, ceiling):
            return np.where(xy[:, 0] > 0, 0.0, -np.inf)

        step = ground_deck_repairs._joint_step
        self.assertEqual(step(road, seam, (0, 0), 4.0, pavement), 0.0)
        broken = seam.difference(shapely.box(-1, 1, 1, 3))
        self.assertEqual(step(road, broken, (0, 0), 4.0, pavement), np.inf)

    def test_retiring_a_terminal_cannot_erase_the_path_beyond_the_new_span(self):
        class World(dict):
            def __init__(self, architecture, **surfaces):
                super().__init__(surfaces)
                self.architecture = architecture

        road = SimpleNamespace(footprint=shapely.box(0, 0, 10, 4))
        transition = SimpleNamespace(
            connection=SimpleNamespace(road=road),
            width=4.5,
            terminals=(SimpleNamespace(retired=shapely.box(10, 0, 20, 4)),),
        )
        sidewalk = (
            np.array([[12, 1, 0], [16, 1, 0], [12, 3, 0]]),
            np.array([[0, 1, 2]]),
        )
        before = World(ArchitecturePlan(), sidewalk=sidewalk)
        after = World(ArchitecturePlan(bridge_networks=(road,)))
        with patch.object(road_deck_repairs, "measure_deck_transition"):
            self.assertFalse(
                road_deck_repairs.accepts_deck_transition(transition, before, after)
            )
            after["sidewalk"] = sidewalk
            self.assertTrue(
                road_deck_repairs.accepts_deck_transition(transition, before, after)
            )

    def test_mounted_repair_publishes_the_transition(self):
        baseline = SimpleNamespace(architecture=ArchitecturePlan())
        mounted = SimpleNamespace(architecture=ArchitecturePlan())
        transition = Mock()
        transition.replace_decks.return_value = ("new decks",)
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, mounted)
            ) as assemble,
            patch.object(mesh, "road_overpass_replacements", return_value=iter(())),
            patch.object(
                mesh, "motorway_deck_repair", return_value=(transition, ("new mouths",))
            ),
            patch.object(mesh, "accepts_deck_transition", return_value=True),
        ):
            self.assertIs(mesh.assemble(None, 250, ("old decks",)), mounted)
        self.assertEqual(mounted.architecture.road_deck_transitions, (transition,))
        self.assertEqual(assemble.call_args.args[2:], (("new decks",), ("new mouths",)))

    def test_new_pedestrian_connection_preserves_a_measured_deck_joint(self):
        baseline, mounted, blocked = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        transition = Mock()
        transition.replace_decks.return_value = ("new deck",)
        path = object()
        with (
            patch.object(mesh, "_assemble", side_effect=(baseline, mounted, blocked)),
            patch.object(mesh, "road_overpass_replacements", return_value=iter(())),
            patch.object(mesh, "motorway_deck_repair", return_value=(transition, ())),
            patch.object(mesh, "accepts_deck_transition", side_effect=(True, False)),
            patch.object(mesh, "layered_path_repairs", return_value=(path,)),
            patch.object(mesh, "accepts_layered_path", return_value=True),
        ):
            self.assertIs(mesh.assemble(None, 250, ("old decks",)), mounted)
        self.assertEqual(mounted.architecture.road_deck_transitions, (transition,))

    def test_unusable_additional_inlets_keep_the_previously_feasible_fork(self):
        baseline, rejected, fallback = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        full = SimpleNamespace(connection="three inlets")
        simple = SimpleNamespace(connection="one inlet")
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, rejected, fallback)
            ) as build,
            patch.object(mesh, "road_fork_repairs", return_value=iter((full, simple))),
            patch.object(mesh, "accepts_road_connection", side_effect=(False, True)),
        ):
            self.assertIs(mesh.assemble(None, 250), fallback)
        self.assertEqual(fallback.architecture.road_forks, (simple,))
        self.assertEqual(
            [
                call.kwargs.get("planned_road_connections")
                for call in build.call_args_list
            ],
            [None, (full.connection,), (simple.connection,)],
        )

    def test_failed_terminal_leaves_other_terminals_eligible_for_assembly(self):
        baseline, combined, retained = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        first, second = _assembly_repair(0), _assembly_repair(10)
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, combined, retained)
            ) as build,
            patch.object(
                mesh, "road_terminal_repairs", side_effect=((first, second), ())
            ),
            patch.object(
                mesh, "accepts_road_connection", side_effect=(True, False, True)
            ) as accepts,
        ):
            self.assertIs(mesh.assemble(None, 250), retained)
        self.assertEqual(retained.architecture.road_terminal_connections, (first,))
        self.assertEqual(
            build.call_args.kwargs["planned_road_connections"], (first.connection,)
        )
        self.assertIs(accepts.call_args.args[0], retained)

    def test_returning_terminal_installs_both_sections_together(self):
        baseline, rejected, fitted = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        first = tuple(
            SimpleNamespace(connection=label) for label in ("low A", "high A")
        )
        second = tuple(
            SimpleNamespace(connection=label) for label in ("low B", "high B")
        )
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, rejected, fitted)
            ) as build,
            patch.object(
                mesh,
                "returning_terminal_repairs",
                return_value=iter(
                    ReturningTerminalRepair(spans, {}) for spans in (first, second)
                ),
            ),
            patch.object(
                mesh, "accepts_road_connection", side_effect=(True, False, True, True)
            ),
        ):
            self.assertIs(mesh.assemble(None, 250), fitted)
        self.assertFalse(rejected.architecture.road_terminal_connections)
        self.assertEqual(fitted.architecture.road_terminal_connections, second)
        self.assertEqual(
            [
                call.kwargs.get("planned_road_connections")
                for call in build.call_args_list
            ],
            [None, ("low A", "high A"), ("low B", "high B")],
        )

    def test_terminal_assembly_preserves_a_previously_accepted_crossing(self):
        paired, intact, uncertain = map(_assembly_repair, (0, 10, 20))
        baseline = SimpleNamespace(architecture=ArchitecturePlan(road_forks=(paired,)))
        combined, retained = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(2)
        )
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, combined, retained)
            ) as build,
            patch.object(
                mesh,
                "road_terminal_repairs",
                side_effect=((intact,), (uncertain,)),
            ) as plan,
            patch.object(
                mesh,
                "accepts_road_connection",
                side_effect=(True, True, False, True, True),
            ),
        ):
            self.assertIs(mesh.assemble(None, 250), retained)
        self.assertEqual(retained.architecture.road_terminal_connections, (intact,))
        self.assertEqual(retained.architecture.road_forks, (paired,))
        self.assertEqual(
            [call.kwargs for call in plan.call_args_list],
            [{}, {"reserved": (intact,), "crossings_only": True}],
        )
        self.assertEqual(
            build.call_args.kwargs["planned_road_connections"], (intact.connection,)
        )

    def test_connected_road_forks_are_verified_together(self):
        baseline, first, combined = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        a = SimpleNamespace(connection="first fork")
        b = SimpleNamespace(connection="next fork")
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, first, combined)
            ) as build,
            patch.object(
                mesh,
                "road_fork_repairs",
                side_effect=(iter((a,)), iter((b,)), iter(())),
            ) as planned,
            patch.object(mesh, "accepts_road_connection", return_value=True) as accepts,
        ):
            self.assertIs(mesh.assemble(None, 250), combined)
        self.assertEqual(combined.architecture.road_forks, (a, b))
        self.assertIs(planned.call_args_list[1].args[1], first)
        self.assertEqual(
            build.call_args.kwargs["planned_road_connections"],
            (a.connection, b.connection),
        )
        self.assertEqual(
            [entry.args for entry in accepts.call_args_list[-2:]],
            [(combined, a), (combined, b)],
        )

    def test_fork_reprofiles_are_adopted_only_when_built_headroom_survives(self):
        fork = _assembly_repair(0)
        repair = CoupledForkRepair((fork,), (fork.connection,), {}, ())
        for cleared in (False, True):
            with self.subTest(cleared=cleared):
                before = SimpleNamespace(architecture=ArchitecturePlan())
                built = SimpleNamespace(architecture=ArchitecturePlan())
                with (
                    patch.object(mesh, "_assemble", side_effect=(before, built)),
                    patch.object(
                        mesh,
                        "road_fork_repairs",
                        side_effect=(iter((repair,)), iter(())),
                    ),
                    patch.object(mesh, "accepts_road_connection", return_value=True),
                    patch.object(
                        CoupledForkRepair, "keeps_clearance", return_value=cleared
                    ) as check,
                ):
                    result = mesh.assemble(None, 250)
                check.assert_called_once_with(built)
                self.assertIs(result, built if cleared else before)
                self.assertEqual(
                    result.architecture.road_forks, (fork,) if cleared else ()
                )

    def test_failed_compact_passage_keeps_the_larger_fork_fit(self):
        wider, compact = (_assembly_repair(start) for start in (0, 1))
        fallback = CoupledForkRepair((wider,), (wider.connection,), {}, ())
        repair = CoupledForkRepair(
            (compact,), (compact.connection,), {}, (), fallback=fallback
        )
        before, rejected, built = (
            SimpleNamespace(architecture=ArchitecturePlan()) for _ in range(3)
        )
        with (
            patch.object(mesh, "_assemble", side_effect=(before, rejected, built)),
            patch.object(
                mesh, "road_fork_repairs", side_effect=(iter((repair,)), iter(()))
            ),
            patch.object(mesh, "accepts_road_connection", return_value=True),
            patch.object(
                CoupledForkRepair, "keeps_clearance", side_effect=(False, True)
            ),
        ):
            self.assertIs(mesh.assemble(None, 250), built)
        self.assertEqual(built.architecture.road_forks, (wider,))

    def test_a_coupled_fork_keeps_the_lift_only_when_all_spans_pass(self):
        spans = tuple(SimpleNamespace(connection=object()) for _ in range(3))
        repair = Mock(spans=spans)
        old_deck, new_deck = object(), object()
        repair.replace_decks.return_value = (new_deck,)
        for third_span_passes in (True, False):
            with self.subTest(third_span_passes=third_span_passes):
                before = SimpleNamespace(architecture=ArchitecturePlan())
                trial = SimpleNamespace(architecture=ArchitecturePlan())
                with (
                    patch.object(
                        mesh, "_assemble", side_effect=(before, trial)
                    ) as build,
                    patch.object(
                        mesh, "coupled_road_fork_repairs", return_value=iter((repair,))
                    ),
                    patch.object(
                        mesh,
                        "accepts_road_connection",
                        side_effect=(True, True, third_span_passes),
                    ),
                ):
                    result = mesh.assemble(None, 250, (old_deck,))
                self.assertIs(result, trial if third_span_passes else before)
                self.assertEqual(
                    result.architecture.road_forks, spans if third_span_passes else ()
                )
                self.assertEqual(build.call_args.args[2], (new_deck,))
                self.assertEqual(
                    build.call_args.kwargs["planned_road_connections"],
                    tuple(span.connection for span in spans),
                )

    def test_a_repair_that_breaks_the_previous_overpass_is_rolled_back(self):
        baseline, draft, mounted = (object() for _ in range(3))
        previous = SimpleNamespace(architecture=ArchitecturePlan())
        replacement, repaired, transition = Mock(), Mock(), Mock()
        replacement.rejoin.return_value = repaired
        repaired.accepts.side_effect = (True, False)
        retained = RetainedGroundRoute(
            "road", shapely.LineString([(0, 0), (8, 0)]), shapely.box(0, -2, 8, 2), 4.8
        )
        repaired.lower_roads = (retained,)
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, draft, previous, mounted)
            ) as assemble,
            patch.object(
                mesh, "road_overpass_replacements", return_value=iter((replacement,))
            ),
            patch.object(mesh, "motorway_deck_repair", return_value=(transition, ())),
            patch.object(mesh, "accepts_deck_transition", return_value=True),
        ):
            self.assertIs(mesh.assemble(None, 250), previous)
        self.assertEqual(previous.architecture.overpass_lower_routes, (retained,))
        self.assertEqual(
            assemble.call_args.kwargs["planned_road_connections"],
            (repaired.connection, transition.connection),
        )
