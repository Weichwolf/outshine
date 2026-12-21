import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import (
    APPROACH_DEPTH_M,
    APPROACH_WIDTH_M,
    WALK_WIDTH_M,
    EntryCandidate,
    Frontage,
    _entry_support,
    _fit_court,
    _shared_stair_walks,
    frontages,
    pave_entrances,
)
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.wall_ground import WallGround


def strip(near, far, high, low):
    return (
        [(-8, -far, low), (8, -far, low), (8, -near, high), (-8, -near, high)],
        [[0, 1, 2], [0, 2, 3]],
    )


def entrance(bottom, street=None, obstacles=()):
    house = SimpleNamespace(
        polygon=shapely.box(-4, 0, 4, 7),
        foundation=SimpleNamespace(apron_m=0),
        bottom=bottom,
        top=bottom + 4,
        passages=(),
        group=None,
    )
    deck, faces = strip(0, APPROACH_DEPTH_M, 0.14, 0.14)
    verge, slope = strip(APPROACH_DEPTH_M, 2.55, 0.14, 0)
    terrain = {"ground": (deck + verge, faces + (np.array(slope) + 4).tolist())}
    path = {"sidewalk": strip(2.55, 4.55, 0, 0)}
    features = list(obstacles)
    if street:
        path = {"road": strip(2.55, 6.55, 0, 0)}
        axis = shapely.LineString([(-8, -4.55), (8, -4.55)])
        features.append(("transportation", axis, {"width": 4, **street}))
    return frontages(
        [house],
        [()],
        features,
        shapely.Polygon(),
        terrain,
        path,
        WallGround(terrain | path),
    )


class StairApproachFit(unittest.TestCase):
    def test_entry_support_keeps_spanning_faces_and_the_outer_landing(self):
        candidate = EntryCandidate(
            1, 0, 0, np.zeros(2), np.array([1., 0.]), np.array([0., -1.]),
            shapely.box(-2, -8, 7, 0), np.array([6., -4.]), depth=8.,
        )
        # The flight extends beyond the tie. A narrow support at the outer
        # edge of its landing has no vertex in the approach window.
        edge = APPROACH_WIDTH_M / 2
        meshes = [strip(7.999, 8.001, 2, 2), strip(-1, 9, 1, 1), strip(50, 60, 3, 3)]
        ledge, ground, remote = _entry_support([(0, False, candidate)], meshes)
        points = np.array([[edge, -8.], [6., -4.], [0., 0.]])
        np.testing.assert_array_equal(ledge(points), [2, -np.inf, -np.inf])
        np.testing.assert_array_equal(ground(points), [1, 1, 1])
        np.testing.assert_array_equal(remote(points), [-np.inf] * 3)

    def courtyard(self):
        homes = [
            SimpleNamespace(
                polygon=shapely.box(*bounds),
                foundation=SimpleNamespace(apron_m=0),
                bottom=0.45,
                top=4.45,
                passages=(),
                group=None,
            )
            for bounds in (
                (-0.55, 8.5, 4.55, 16),
                (2.9, -1, 12, 7.4),
                (-12, -1, -2.45, 7.4),
            )
        ]
        street = shapely.LineString([(-8, -3.75), (8, -3.75)])
        features = [("transportation", street, {"class": "minor", "width": 5})]
        return homes, features

    def steep_verge(self, height=0.12):
        level, faces = strip(-17, 0.65, height, height)
        verge, slope = strip(0.65, 1.25, height, 0)
        terrain = {"ground": (level + verge, faces + (np.array(slope) + 4).tolist())}
        pavement = {"road": strip(1.25, 6.25, 0, 0)}
        return terrain, pavement

    def test_shared_court_can_have_two_full_width_street_contacts(self):
        homes, features = self.courtyard()
        terrain, pavement = self.steep_verge()
        for pair in (homes[1:], homes[:0:-1]):
            fronts = frontages(
                pair,
                [(), ()],
                features,
                shapely.Polygon(),
                terrain,
                pavement,
                WallGround(terrain | pavement),
            )
            self.assertEqual(len(fronts), 2)
            walk = fronts[0].walk
            self.assertIs(fronts[1].walk, walk)
            self.assertEqual(len(walk.contact.geoms), 2)
            for tie in walk.contact.geoms:
                self.assertGreaterEqual(tie.length, WALK_WIDTH_M)

    def test_shared_court_can_trade_a_riser_for_a_flatter_approach(self):
        level, faces = strip(-4, 5, 0.15, 0.15)
        verge, slope = strip(5, 6, 0.15, 0)
        terrain = {"ground": (level + verge, faces + (np.array(slope) + 4).tolist())}
        pavement = {"sidewalk": strip(6, 9, 0, 0)}
        ground = WallGround(terrain | pavement)
        routes = WallGround(pavement)
        area = shapely.box(-3.5, -6.45, 3.5, 0)
        forms, fronts, stoops, starts, edges = [], {}, {}, [], []
        half = APPROACH_WIDTH_M / 2
        for i, x in enumerate((-2, 2)):
            foot = 0.24 * i
            forms.append(SimpleNamespace(bottom=foot + 0.64))
            fronts[i] = Frontage(0, 0, foot, area, True, risers=4)
            stoops[i] = EntryCandidate(
                1,
                0,
                0,
                np.array([x, APPROACH_DEPTH_M]),
                np.array([1.0, 0.0]),
                np.array([0.0, -1.0]),
                area,
                np.array([x, -6.45]),
            )
            starts.append(shapely.box(x - half, -0.08, x + half, 0))
            edges.append(shapely.LineString([(x - half, 0), (x + half, 0)]))
        walk = _fit_court(
            [0, 1], fronts, stoops, forms, ground, routes, area, starts, edges
        )
        self.assertIsNotNone(walk)
        self.assertEqual([f.risers for f in fronts.values()], [3, 4])
        surface = WallGround.from_triangles(walk.mesh.vertices[walk.mesh.triangles])
        self.assertLessEqual(
            np.linalg.norm(surface.slopes, axis=1).max(), MAXIMUM_GRADE + 1e-7
        )
        for edge, elevation in zip(edges, (0.16, 0.24), strict=True):
            np.testing.assert_allclose(surface.height_range(edge), elevation, atol=1e-6)
        np.testing.assert_allclose(surface.height_range(walk.contact), 0, atol=1e-6)

    def test_inside_turn_extends_the_level_stair_contact_only_in_free_space(self):
        obstacle = shapely.Point(1.55, -0.08).buffer(0.03)
        candidates = {}
        fronts = {}
        for i, x in enumerate((-2.5, 2.5)):
            toe = np.array([x, 0.0])
            turn = toe + [0, -WALK_WIDTH_M / 2]
            tie = np.array([0.0, -4.45])
            stairs = shapely.box(
                x - APPROACH_WIDTH_M / 2, 0, x + APPROACH_WIDTH_M / 2, APPROACH_DEPTH_M
            )
            landing = shapely.box(
                x - WALK_WIDTH_M / 2, -WALK_WIDTH_M, x + WALK_WIDTH_M / 2, 0
            )
            area = shapely.union_all(
                [
                    stairs,
                    landing,
                    shapely.LineString([turn, tie]).buffer(
                        WALK_WIDTH_M / 2, cap_style="flat"
                    ),
                ]
            )
            candidates[i] = EntryCandidate(
                1,
                0,
                0,
                toe + [0, APPROACH_DEPTH_M],
                np.array([1.0, 0.0]),
                np.array([0.0, -1.0]),
                area,
                tie,
                turn=turn,
            )
            fronts[i] = Frontage(
                0, 0, 0, area, True, stairs=stairs, walk=SimpleNamespace(), risers=3
            )
        pavement = {"sidewalk": strip(4, 8, 0, 0)}
        ground = WallGround({"ground": strip(-4, 4, 0.14, 0)} | pavement)
        _shared_stair_walks(
            fronts,
            candidates,
            ground,
            lambda: WallGround(pavement),
            set(),
            [SimpleNamespace(bottom=0.45)] * 2,
            lambda i, flare: not obstacle.intersects(flare),
        )
        walk = fronts[0].walk

        self.assertIs(walk, fronts[1].walk)
        floor = WallGround.from_triangles(walk.mesh.vertices[walk.mesh.triangles])
        corner = 2.5 - APPROACH_WIDTH_M / 2
        self.assertTrue(walk.footprint.disjoint(obstacle))
        self.assertTrue(fronts[0].approach.covers(shapely.Point(-corner, 0)))
        self.assertAlmostEqual(
            walk.footprint.distance(shapely.Point(corner, 0)),
            (APPROACH_WIDTH_M - WALK_WIDTH_M) / 2,
        )
        toe = np.column_stack((np.linspace(-2.5, -corner, 21), np.zeros(21)))
        np.testing.assert_allclose(floor.heights(toe), 0, atol=1e-6)

    def test_more_space_beside_rail_is_a_preference_when_both_sides_connect(self):
        homes, _ = self.courtyard()
        house = homes[0]
        house.polygon = shapely.box(-4, 0, 4, 7)
        terrain = {"ground": strip(-13, 8, 0, 0)}
        pavement = {"sidewalk": strip(3, 4, 0, 0), "paving": strip(-12, -10.5, 0, 0)}

        def approach():
            fronts = frontages(
                [house],
                [()],
                [],
                shapely.Polygon(),
                terrain,
                pavement,
                WallGround(terrain | pavement),
            )
            return fronts[0].approach.centroid.y

        self.assertLess(approach(), 0)
        terrain["rail ballast"] = strip(4.2, 6, 0, 0)
        self.assertGreater(approach(), 7)
        del pavement["paving"]
        self.assertLess(approach(), 0)

    def test_courtyard_paths_share_paving_but_leave_neighboring_stairs_free(self):
        homes, features = self.courtyard()
        terrain = {"ground": strip(-17, 1.25, 0, 0)}
        pavement = {"road": strip(1.25, 6.25, 0, 0)}
        for vertices, _ in (terrain["ground"], pavement["road"]):
            vertices[:] = [(x, y, x * 0.02) for x, y, _ in vertices]
        self.check_court(homes, features, terrain, pavement)

    def test_street_tie_moves_around_stairs_after_fitting_a_steep_verge(self):
        for shift in (-0.3, 0, 0.3):
            homes, features = self.courtyard()
            homes[0].polygon = shapely.affinity.translate(homes[0].polygon, shift, 0)
            with self.subTest(shift=shift):
                self.check_court(homes, features, *self.steep_verge())

    def test_stair_foot_lifts_to_keep_the_lowest_tread_clear(self):
        homes, features = self.courtyard()
        terrain, pavement = self.steep_verge(0.16)
        self.check_court(homes, features, terrain, pavement)
        fronts = frontages(
            homes,
            [()] * 3,
            features,
            shapely.Polygon(),
            terrain,
            pavement,
            WallGround(terrain | pavement),
        )
        for front in fronts.values():
            self.assertEqual(front.risers, 3)
            self.assertAlmostEqual(front.ground, 0.015)
            self.assertAlmostEqual(
                front.ground + (0.45 - front.ground) / front.risers, 0.16
            )

    def check_court(self, homes, features, terrain, pavement):
        for forms in (homes, homes[::-1]):
            fronts = frontages(
                forms,
                [()] * 3,
                features,
                shapely.Polygon(),
                terrain,
                pavement,
                WallGround(terrain | pavement),
            )
            self.assertEqual(len(fronts), 3)
            walk = fronts[0].walk
            self.assertIsNotNone(walk)
            surfaces = MeshBuffers()
            pave_entrances(surfaces, fronts)
            self.assertEqual(len(surfaces["paving"][1]), len(walk.mesh.triangles))
            floor = WallGround(surfaces)
            self.assertLessEqual(
                np.linalg.norm(floor.slopes, axis=1).max(), MAXIMUM_GRADE + 1e-6
            )
            for i, front in fronts.items():
                self.assertIs(front.walk, walk)
                end = shapely.get_coordinates(front.stairs)[2:4]
                axis = end[1] - end[0]
                samples = end.mean(axis=0) + np.outer(
                    np.linspace(-0.5, 0.5, 17) * WALK_WIDTH_M,
                    axis / np.linalg.norm(axis),
                )
                np.testing.assert_allclose(
                    floor.heights(samples), front.ground, atol=1e-5
                )
                self.assertAlmostEqual(front.approach.bounds[1], -1.25)
                for j, other in fronts.items():
                    if i != j:
                        self.assertTrue(front.approach.disjoint(other.stairs))

    def test_public_approach_cannot_cross_restricted_paths_at_grade(self):
        segment = shapely.LineString([(-8, -1), (8, -1)])
        for tags in ({"subclass": "steps"}, {"access": "private"}, {"foot": "no"}):
            blocked = {"class": "path", "width": 1, **tags}
            for street in (None, {"class": "minor"}):
                self.assertFalse(
                    entrance(0.70, street, [("transportation", segment, blocked)])
                )
                tunnel = blocked | {"brunnel": "tunnel"}
                self.assertTrue(
                    entrance(0.70, street, [("transportation", segment, tunnel)])
                )

    def test_fit_a_short_steep_verge_to_the_existing_path(self):
        front = entrance(0.70)[0]
        self.assertEqual(front.risers, 4)
        self.assertIsNone(front.sill)
        self.assertAlmostEqual(front.ground, 0)
        self.assertAlmostEqual(front.stairs.bounds[1], -APPROACH_DEPTH_M)
        self.assertAlmostEqual(front.walk.contact.bounds[1], -2.55)
        mesh = front.walk.mesh
        fitted = WallGround.from_triangles(mesh.vertices[mesh.triangles])
        self.assertLessEqual(
            np.linalg.norm(fitted.slopes, axis=1).max(), MAXIMUM_GRADE + 1e-6
        )
        for edge in (-APPROACH_DEPTH_M, -2.55):
            contact = mesh.vertices[np.isclose(mesh.vertices[:, 1], edge), 2]
            self.assertGreaterEqual(len(contact), 2)
            np.testing.assert_allclose(contact, 0, atol=1e-5)

    def test_connect_only_to_public_local_streets(self):
        front = entrance(0.70, {"class": "minor"})[0]
        self.assertEqual(front.risers, 4)
        self.assertAlmostEqual(front.walk.contact.bounds[1], -2.55)
        self.assertFalse(entrance(0.70, {"class": "primary"}))
        self.assertFalse(entrance(0.70, {"class": "minor", "foot": "no"}))

    def test_do_not_force_a_flight_into_too_short_a_run(self):
        self.assertFalse(entrance(1.25))
