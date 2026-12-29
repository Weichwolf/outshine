import unittest
from itertools import pairwise, product
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_colours import facade_finishes
from outshine.architecture.buildings.building_envelope import (
    BuildingVolume,
    building_neighbours,
)
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.entrance_canopies import CANOPY_WIDTH_M
from outshine.architecture.buildings.entrances import (
    APPROACH_DEPTH_M,
    ENTRY_REACH_M,
    STREET_STOREY_M,
    WALK_WIDTH_M,
    Frontage,
    _access_network,
    _entry_candidates,
    _route_hits,
    frontages,
)
from outshine.architecture.buildings.facade import draw_facade, flat_bays
from outshine.architecture.buildings.facade_coverage import FacadeRepeat
from outshine.architecture.buildings.facade_layout import (
    FLASHING_DEPTH_M,
    PORTRAIT,
    RIBBON,
    SILL_MARGIN_M,
    STANDARD,
    FacadeView,
    window_proportions,
)
from outshine.architecture.buildings.interiors.window_cover import LINEN_GLASS
from outshine.architecture.buildings.street_facade import (
    draw_street_storey,
    street_openings,
)
from outshine.architecture.buildings.terrace import draw_terrace_fronts
from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.sources.tiles import tile_geography
from outshine.terrain.wall_ground import WallGround
from outshine.world.regional_detail import building_shells, visible_windows
from shapely.affinity import rotate


class FacadeTest(unittest.TestCase):
    def test_short_chamfer_closes_the_wall_around_a_turn(self):
        plan = shapely.Polygon([(0, 0), (3, 0), (3, 2.996), (2.996, 3), (0, 3)])
        view = FacadeView((1, 1))
        lower, upper = MeshBuffers(), MeshBuffers()
        building_walls(lower, plan, 0, 3, view, [], bays=False, wall="wall")
        draw_terrace_fronts(
            upper, SimpleNamespace(plan=plan, base=3), shapely.Polygon(),
            SimpleNamespace(top=5, wall="wall"), view,
        )
        for mesh, height in ((lower, 3), (upper, 2)):
            points, faces = mesh["wall"]
            a, b, c = np.asarray(points)[faces].transpose(1, 0, 2)
            areas = np.linalg.norm(np.cross(b - a, c - a), axis=1) / 2
            self.assertAlmostEqual(areas.sum(), plan.length * height)

    def test_ribbon_clears_a_low_wing_without_changing_openings_at_distance(self):
        # The upper sill is at 4 m. The wing leaves room for flashing only.
        for roof, open_above in ((3.95, True), (3.99, False)):
            face = shapely.box(0, 0, 10.2, 6.4) - shapely.box(3.4, 0, 10.2, roof)
            for distance in (10, 140):
                with self.subTest(roof=roof, distance=distance):
                    mesh = MeshBuffers()
                    draw_facade(
                        mesh,
                        np.array([0.0, 0.0]),
                        np.array([10.2, 0.0]),
                        0,
                        6.4,
                        FacadeView((5, -distance)),
                        grounded=False,
                        bays=True,
                        windows=RIBBON,
                        exposed=face,
                    )
                    vertices, faces = map(np.asarray, mesh["wall"])
                    panel = shapely.union_all(
                        shapely.polygons(vertices[faces][:, :, [0, 2]])
                    )
                    self.assertFalse(panel.covers(shapely.Point(1.7, 4.8)))
                    for x in (5.1, 8.5):
                        self.assertEqual(
                            panel.covers(shapely.Point(x, 4.8)), not open_above
                        )
                    if distance == 10 and open_above:
                        ledges = np.asarray(mesh["window sill"][0])
                        thin = ledges[ledges[:, 0] > 3.4, 2]
                        self.assertAlmostEqual(thin.min(), 4 - FLASHING_DEPTH_M)
                        self.assertGreater(thin.min(), roof)
                        self.assertAlmostEqual(ledges[:, 2].min(), 0.8 - SILL_MARGIN_M)

    def test_street_ledges_follow_the_upper_window_family(self):
        for windows in (PORTRAIT, STANDARD, RIBBON):
            mesh = MeshBuffers()
            building_walls(
                mesh,
                shapely.box(0, 0, 13.6, 10),
                0,
                STREET_STOREY_M + 3.2,
                FacadeView((7, -8)),
                [],
                grounded=True,
                wall="wall",
                windows=windows,
            )
            ledges = np.asarray(mesh["window sill"][0])
            front = ledges[ledges[:, 1] < 0]
            ground = front[:, 2] < STREET_STOREY_M
            edges = np.unique(front[ground, 0])
            np.testing.assert_allclose(edges, np.unique(front[~ground, 0]))
            np.testing.assert_allclose(
                edges[1::2] - edges[::2], 3.4 * windows.width + 2 * SILL_MARGIN_M
            )

    def test_low_ribbon_front_keeps_its_width_below_the_upper_floor(self):
        mesh = MeshBuffers()
        draw_facade(
            mesh,
            np.zeros(2),
            np.array([10.2, 0]),
            0,
            5.5,
            FacadeView((5, -10)),
            grounded=True,
            bays=True,
            windows=RIBBON,
        )
        ledges = np.asarray(mesh["window sill"][0])
        lower = ledges[:, 2] < 3
        np.testing.assert_allclose(
            np.unique(ledges[lower, 0]), np.unique(ledges[~lower, 0])
        )

    def test_ribbon_stops_at_the_door_and_continues_above_it(self):
        mesh = MeshBuffers()
        draw_facade(
            mesh,
            np.zeros(2),
            np.array([13.6, 0]),
            0,
            6.4,
            FacadeView((5, -10)),
            grounded=True,
            bays=True,
            windows=RIBBON,
            wall_opening=shapely.box(4.5, 0, 5.7, 2.3),
        )
        panels = np.asarray(mesh["painted iron"][0]).reshape(-1, 8, 3)
        centres = panels.mean(axis=1)
        upper = centres[:, 2] > 3.5
        np.testing.assert_allclose(centres[~upper, 0], [10.2])
        np.testing.assert_allclose(centres[upper, 0], [3.4, 6.8, 10.2])
        sills = np.asarray(mesh["window sill"][0]).reshape(-1, 8, 3)
        spans = sorted((s[:, 0].min(), s[:, 0].max()) for s in sills if s[0, 2] > 3.5)
        self.assertEqual(len(spans), 7)
        for a, b in pairwise(spans):
            self.assertAlmostEqual(a[1], b[0])

    def test_off_axis_entry_shrinks_neighbouring_ribbon_without_moving_it(self):
        entry = SimpleNamespace(station=3.0, sill=0.0, public_use=None)
        for level in (1, 2):
            door, right = street_openings(
                6.8, STREET_STOREY_M, [level] * 2, entry, 0, RIBBON
            )
            self.assertEqual(door[1], "entrance door")
            (left, _, end, _), material, detailed = right
            self.assertEqual(material, "glass")
            self.assertEqual(detailed, level == 2)
            self.assertAlmostEqual((left + end) / 2, 5.1)
            self.assertAlmostEqual(
                left - SILL_MARGIN_M, entry.station + CANOPY_WIDTH_M / 2
            )

    def test_recessed_bays_have_rooms_beside_a_low_entrance(self):
        footprint = shapely.Polygon(
            [(0, 0), (5, 0), (5, 1), (10, 1), (10, 0), (15, 0), (15, 14), (0, 14)]
        )
        mesh = MeshBuffers()
        building_walls(
            mesh,
            footprint,
            0,
            5,
            FacadeView((7, -8)),
            [],
            grounded=True,
            wall="wall",
            front=Frontage(0, 2.5, -0.3, shapely.Polygon(), low=True),
        )
        panes = np.asarray(mesh[WINDOW_GLAZING][0]).reshape(-1, 4, 3).mean(axis=1)
        recessed = panes[(panes[:, 1] > 1) & (panes[:, 1] < 1.5)]
        self.assertEqual(len(recessed), 2)
        self.assertLess(recessed[:, 2].min(), 2.5)
        self.assertGreater(recessed[:, 2].max(), 2.5)
        lobby = shapely.box(2, 0, 3, 3)
        floors = np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)
        for floor in floors:
            plan = shapely.Polygon(floor[:, :2])
            self.assertTrue(footprint.contains_properly(plan))
            if floor[0, 2] < 2.5:
                self.assertTrue(lobby.disjoint(plan))

    def test_small_house_shares_the_four_corners_without_overlapping_rooms(self):
        for width, family in product((6, 7, 8), (STANDARD, RIBBON)):
            footprint = shapely.box(0, 0, width, width)
            floors = []
            ring = np.asarray(footprint.exterior.coords)
            for a, b in pairwise(ring):
                axis = (b - a) / width
                eye = (a + b) / 2 + 5 * axis[::-1] * [1, -1]
                mesh = MeshBuffers()
                draw_facade(
                    mesh,
                    a,
                    b,
                    0,
                    3.2,
                    FacadeView(eye),
                    grounded=False,
                    bays=True,
                    room_footprint=footprint,
                    windows=family,
                )
                floor = np.asarray(mesh["interior floor"][0])
                self.assertEqual(len(floor), 4)
                floors.append(shapely.Polygon(floor[:, :2]))
            for i, room in enumerate(floors):
                self.assertTrue(footprint.contains_properly(room))
                self.assertTrue(shapely.disjoint(room, floors[:i]).all())

    def test_narrow_wing_shares_depth_between_opposed_facades(self):
        for angle, depth in product((0, 37), (3.35, 3.5, 4.5)):
            footprint = rotate(shapely.box(0, 0, 17, depth), angle)
            plans = []
            for a, b in pairwise(np.asarray(footprint.exterior.coords)):
                axis = (b - a) / np.linalg.norm(b - a)
                eye = (a + b) / 2 + 5 * axis[::-1] * [1, -1]
                mesh = MeshBuffers()
                draw_facade(
                    mesh,
                    a,
                    b,
                    0,
                    3.2,
                    FacadeView(eye),
                    grounded=False,
                    bays=True,
                    room_footprint=footprint,
                )
                points = np.asarray(mesh.get("interior floor", ([], []))[0])
                if np.linalg.norm(b - a) > 10:
                    self.assertEqual(WINDOW_GLAZING in mesh, depth >= 3.5)
                for floor in points.reshape(-1, 4, 3):
                    room = shapely.Polygon(floor[:, :2])
                    self.assertTrue(footprint.contains_properly(room))
                    self.assertTrue(shapely.disjoint(room, plans).all())
                    plans.append(room)

    def test_upper_rooms_are_stable_and_disjoint_on_both_sides_of_a_corner(self):
        footprint = shapely.box(0, 0, 18, 16)

        def corner(eye):
            mesh = MeshBuffers()
            building_walls(
                mesh,
                footprint,
                0,
                12,
                FacadeView(eye, elevation=7),
                [],
                grounded=True,
                wall="wall",
            )
            glazing = np.asarray(mesh[WINDOW_GLAZING][0])
            panes = glazing[glazing[:, 2] > STREET_STOREY_M]
            self.assertTrue(np.isclose(panes[:, 0], 0.18).any())
            self.assertTrue(np.isclose(panes[:, 1], 0.18).any())
            rooms = np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)
            upper = rooms[:, 0, 2] > STREET_STOREY_M
            return rooms[upper]

        first, second = corner((-6, -8)), corner((-8, -6))
        np.testing.assert_allclose(first, second, atol=1e-12, rtol=0)
        for level in np.unique(first[:, 0, 2]):
            floors = shapely.polygons(first[first[:, 0, 2] == level, :, :2])
            for index, room in enumerate(floors):
                self.assertTrue(shapely.disjoint(room, floors[:index]).all())
            # The two sets of bays now share exactly one floor at the corner.
            self.assertEqual(
                sum(np.allclose(room.bounds[:2], (0.18, 0.18)) for room in floors), 1
            )

    def test_upper_rooms_keep_the_same_walls_as_the_camera_moves_along_the_facade(self):
        footprint = shapely.box(0, 0, 86, 12)

        def rooms_at(eye):
            mesh = MeshBuffers()
            draw_facade(
                mesh,
                np.array([0, 0]),
                np.array([86, 0]),
                0,
                12,
                FacadeView(eye, focal=300, elevation=7),
                grounded=True,
                bays=True,
                room_footprint=footprint,
                room_floor_min=4,
            )
            floors = np.asarray(mesh["interior floor"][0]).reshape(-1, 4, 3)
            stations = floors[:, :, 0]
            return floors[(stations.min(axis=1) < 36) & (stations.max(axis=1) > 36)]

        first, second = rooms_at((29, -9)), rooms_at((31, -9))
        self.assertGreater(len(first), 0)
        np.testing.assert_allclose(first, second, atol=1e-12, rtol=0)

    def test_upper_windows_have_rooms_on_the_near_exposed_facade(self):
        footprint = shapely.box(0, 0, 12, 10)

        def build(eye, blocked=None):
            mesh = MeshBuffers()
            building_walls(
                mesh,
                footprint,
                0,
                11,
                FacadeView(eye, elevation=7),
                [],
                grounded=True,
                wall="wall",
                blocked_openings=blocked,
            )
            return mesh

        def upper_panes(mesh):
            glazed = np.asarray(mesh.get(WINDOW_GLAZING, ([], []))[0]).reshape(-1, 3)
            upper = glazed[glazed[:, 2] > STREET_STOREY_M]
            # Side windows may also light a room on the near facade.
            side = np.isclose(upper[:, 0], 0.18) | np.isclose(upper[:, 0], 11.82)
            self.assertTrue(np.all(upper[side, 1] < 3))
            return upper[~side]

        near = build((6, -5))
        panes = upper_panes(near)
        self.assertGreater(len(panes), 0)
        np.testing.assert_allclose(panes[:, 1], 0.18)
        floors = np.asarray(near["interior floor"][0])
        floors = floors[floors[:, 2] > STREET_STOREY_M]
        self.assertGreater(len(floors), 0)
        self.assertTrue(
            shapely.contains(footprint, shapely.points(floors[:, :2])).all()
        )
        self.assertEqual(len(upper_panes(build((6, -100)))), 0)

        def blocked(a, b):
            if a[1] == b[1] == 0:
                return shapely.box(0, 7.5, 12, 11)
            return None

        clipped = upper_panes(build((6, -5), blocked))
        self.assertGreater(len(clipped), 0)
        self.assertLess(len(clipped), len(panes))
        self.assertLess(clipped[:, 2].max(), 7.5)

    def test_sidewalk_contact_brings_the_door_and_landing_to_pavement_height(self):
        footprint = shapely.box(-6, 0, 6, 10)
        building = SimpleNamespace(
            polygon=footprint,
            bottom=0.0,
            top=10.0,
            foundation=SimpleNamespace(apron_m=0.0),
            passages=(),
            group=None,
        )
        faces = [[0, 1, 2], [0, 2, 3]]
        for height, obstacle, expected in (
            (0.0, False, True),
            (0.07, False, True),
            (0.12, False, False),
            (0.07, True, False),
        ):
            with self.subTest(height=height, obstacle=obstacle):
                pavement = {
                    "sidewalk": (
                        [
                            (-7, -3, height),
                            (7, -3, height),
                            (7, 0, height),
                            (-7, 0, height),
                        ],
                        faces,
                    ),
                }
                surfaces = dict(pavement)
                if obstacle:
                    surfaces["ground"] = (
                        [
                            (-6, 0.95, 0.2),
                            (6, 0.95, 0.2),
                            (6, 1.03, 0.2),
                            (-6, 1.03, 0.2),
                        ],
                        faces,
                    )
                ground = WallGround(surfaces)
                entries = frontages(
                    [building], [[]], [], shapely.Polygon(), {}, pavement, ground
                )
                if not expected:
                    self.assertEqual(entries, {})
                    continue
                entry = entries[0]
                self.assertAlmostEqual(entry.sill, height)
                mesh = MeshBuffers()
                building_walls(
                    mesh,
                    footprint,
                    building.bottom,
                    building.top,
                    FacadeView((0, -8)),
                    [],
                    wall="wall",
                    front=entry,
                    street=True,
                    wall_ground=ground,
                )
                self.assertAlmostEqual(
                    np.asarray(mesh["entrance door"][0])[:, 2].min(), height
                )
                reveal, reveal_faces = map(np.asarray, mesh["window sill"])
                self.assertFalse(
                    np.isclose(reveal[reveal_faces, 2], height).all(axis=1).any()
                )
                vertices, triangles = map(np.asarray, mesh["foundation"])
                self.assertAlmostEqual(vertices[:, 1].min(), 0.0)
                self.assertAlmostEqual(vertices[vertices[:, 1] == 0.0, 2].min(), height)
                self.assertGreater(vertices[:, 1].max(), 0.0)
                self.assertAlmostEqual(vertices[:, 2].min(), 0.0)
                a, b, c = vertices[triangles].transpose(1, 0, 2)
                normals = np.cross(b - a, c - a)
                self.assertTrue((normals[:, 2] > 0).all())
                self.assertLessEqual(np.max(abs(normals[:, 1] / normals[:, 2])), 0.08)

    def test_prepared_access_routes_keep_tree_order_and_boundary_contacts(self):
        court = shapely.box(0, 0, 30, 30) - shapely.box(5, 5, 25, 25)
        island = shapely.box(10, 10, 20, 20)
        network = _access_network(shapely.MultiPolygon([court, island]))
        self.assertTrue(shapely.is_prepared(network.geometries).all())
        probes = np.array([
            shapely.Point(-ENTRY_REACH_M, 10),
            shapely.Point(np.nextafter(-ENTRY_REACH_M, -np.inf), 10),
            shapely.box(0, 0, 5, 5),
            shapely.box(5, 5, 10, 10),
            shapely.LineString([(-1, 15), (31, 15)]),
            shapely.box(12, 12, 14, 14),
            shapely.Point(100, 100),
        ])
        for test, predicate, reach in (
            (shapely.dwithin, "dwithin", ENTRY_REACH_M),
            (shapely.covers, "covered_by", None),
            (shapely.intersects, "intersects", None),
        ):
            for query in (*probes, probes, probes[::-1], probes[:0]):
                expected = network.query(query, predicate, reach)
                np.testing.assert_array_equal(_route_hits(network, query, test), expected)

    def test_door_batches_keep_each_wall_frame_and_route_order(self):
        # Twenty stations per side. The last facade crosses the batch boundary.
        home = SimpleNamespace(polygon=shapely.box(-34, -34, 34, 34), bottom=0.)
        ring = shapely.box(-40, -40, 40, 40).difference(shapely.box(-38, -38, 38, 38))
        probes = []

        def heights(xy):
            probes.append(len(xy))
            return np.zeros(len(xy))

        candidates = _entry_candidates(
            home, _access_network(ring), shapely.STRtree([]), shapely.Polygon(), [],
            tall=True, ground=SimpleNamespace(heights=heights),
        )
        self.assertEqual(probes, [64 * 3, 16 * 3])
        np.testing.assert_array_equal([entry.side for entry in candidates], np.repeat(np.arange(4), 20))
        np.testing.assert_allclose(
            [entry.station for entry in candidates], np.tile((np.arange(20) + .5) * 3.4, 4),
        )
        for entry in candidates:
            np.testing.assert_allclose(entry.tie, entry.point + 4.45 * entry.normal)
            self.assertTrue(ring.covers(shapely.Point(entry.tie)))

    def test_terminal_walks_reject_either_side_hit_and_short_paths(self):
        home = SimpleNamespace(polygon=shapely.box(0, 0, 17, 10), bottom=0.)
        # Five bays. Only the second and fifth have clear, full-length paths.
        paths = shapely.MultiPolygon([
            shapely.box(0.5, -4, 2.6, 0),
            shapely.box(4.2, -4, 6, 0),
            shapely.box(7.6, -2, 9.4, 0),
            shapely.box(11, -4, 13.1, 0),
            shapely.box(14.4, -4, 16.2, 0),
        ])
        candidates = _entry_candidates(
            home, _access_network(paths), shapely.STRtree([]), shapely.Polygon(), [],
            tall=True,
        )
        ties = [
            entry.tie for entry in candidates
            if not entry.direct and entry.turn is None
        ]
        end = -(APPROACH_DEPTH_M + WALK_WIDTH_M)
        np.testing.assert_allclose(ties, [[5.1, end], [15.3, end]])

    def test_rotating_the_street_preserves_all_four_approaches(self):
        for angle in range(0, 180, 5):
            with self.subTest(angle=angle):
                home = SimpleNamespace(
                    polygon=rotate(shapely.box(-6, 0, 6, 10), angle, origin=(0, 0)),
                    bottom=0,
                )
                sidewalk = rotate(shapely.box(-12, -6, 12, -4), angle, origin=(0, 0))
                candidates = _entry_candidates(
                    home,
                    shapely.STRtree([sidewalk]),
                    shapely.STRtree([]),
                    shapely.Polygon(),
                    [],
                    tall=True,
                )
                np.testing.assert_allclose(
                    sorted(c.station for c in candidates), [1.5, 4.5, 7.5, 10.5]
                )

    def test_parts_of_one_street_front_share_an_entrance(self):
        shapes = [
            shapely.orient_polygons(shapely.box(x, 0, x + 14, 12)) for x in (-14, 0)
        ]
        homes = [
            SimpleNamespace(
                polygon=p,
                bottom=0.5,
                top=11,
                foundation=SimpleNamespace(apron_m=6),
                passages=(),
                group=1,
            )
            for p in shapes
        ]
        neighbours = building_neighbours(
            shapes, [[BuildingVolume(p, -0.3, 11)] for p in shapes]
        )
        road = [
            (
                "transportation",
                shapely.LineString([(-24, -6), (24, -6)]),
                {"class": "path"},
            )
        ]
        ground = {
            "ground": (
                [(-24, -12, 0), (24, -12, 0), (24, 0, 0), (-24, 0, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )
        }
        walkways = {
            "sidewalk": (
                [(-24, -6.9, 0), (24, -6.9, 0), (24, -5.1, 0), (-24, -5.1, 0)],
                [[0, 1, 2], [0, 2, 3]],
            )
        }
        entries = frontages(
            homes, neighbours, road, shapely.Polygon(), ground, walkways
        )
        self.assertEqual(len(entries), 1)
        index, entry = next(iter(entries.items()))
        self.assertFalse(entry.low)
        # Separate outlines can have distinct doors along the same continuous street.
        homes[1].group = 2
        self.assertEqual(
            len(
                frontages(homes, neighbours, road, shapely.Polygon(), ground, walkways)
            ),
            2,
        )
        a, b = np.asarray(shapes[index].exterior.coords)[entry.side : entry.side + 2]
        mesh = MeshBuffers()
        draw_street_storey(
            mesh,
            a,
            b,
            0.5,
            0.5 + STREET_STOREY_M,
            "wall #c68d94",
            FacadeView((0, -10)),
            None,
            entry,
        )
        self.assertIn("street trim", mesh)
        self.assertIn("street base #c68d94", mesh)
        self.assertIn("entrance door", mesh)
        self.assertGreater(np.min(np.asarray(mesh["glass"][0])[:, 2]), 1.4)

    def test_tower_bays_respect_use_and_occupied_height(self):
        tags = {"building": "office", "render_height": 100}
        self.assertEqual(window_proportions(tags).pier_spacing, 2)
        for override in ({"historic": "yes"}, {"render_min_height": 80}):
            self.assertFalse(window_proportions(tags | override).pier_spacing)

    def test_oblique_tower_keeps_storeys_and_glass_area(self):
        def facade(x):
            return visible_windows(
                np.array([[x - 17, 100]]),
                np.array([[x + 17, 100]]),
                np.array([0]),
                np.array([64]),
                np.array([True]),
                400,
                lambda use: np.array([[0.52], [0.73], [0], [2]]),
            )

        front = facade(0)[1].reshape(-1, 4, 3)
        oblique = facade(300)[1].reshape(-1, 4, 3)
        self.assertLess(len(oblique), len(front))
        centres = front[:3, :, 0].mean(axis=1)
        self.assertLess(centres[1] - centres[0], centres[2] - centres[1])
        for panes in (front, oblique):
            self.assertEqual(len(np.unique(panes[:, 0, 2])), 20)
            sizes = np.ptp(panes, axis=1)
            self.assertAlmostEqual(sizes[:, 0] @ sizes[:, 2], 34 * 64 * 0.52 * 0.73)
        self.assertIsNone(facade(1000))

    def test_nested_tower_parts_start_at_their_supporting_deck(self):
        source = SimpleNamespace(lon=0, lat=0, datum=0, metres=np.ones(2))
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )
        parts = [
            (shapely.box(35, 350, 92, 410), {"hide_3d": True, "render_height": 150}),
            (shapely.box(40, 360, 80, 400), {"render_height": 90}),
            (shapely.box(40, 364, 74, 400), {"render_height": 120}),
            (shapely.box(40, 370, 70, 400), {"render_height": 150}),
            (
                shapely.box(80, 360, 90, 400),
                {"render_height": 18, "roof:shape": "flat"},
            ),
        ]
        for order in (parts, reversed(parts)):
            features = [
                {"geometry": shapely.geometry.mapping(p), "properties": tags}
                for p, tags in order
            ]
            products = building_shells(
                {"building": {"extent": 500, "features": features}},
                np.array([0, 500]),
                np.array([500, 0]),
                source,
                dem,
                1,
                900,
            )
            walls = np.concatenate(
                [
                    v[f]
                    for name, v, f in products
                    if name.startswith("regional walls") and f.shape[1] == 4
                ]
            )
            heights = {
                round(float(w[:, 2].max())): round(float(w[:, 2].min())) for w in walls
            }
            self.assertEqual(heights, {18: 0, 90: 0, 120: 90, 144: 120})
            # Only the highest part receives the plant room. Its roof retains the mapped height.
            (roof,) = [v[f] for name, v, f in products if name == "roof membrane"]
            self.assertEqual(roof.shape, (1, 4, 3))
            curvature = (55**2 + 115**2) / (2 * 6371000.0)
            np.testing.assert_allclose(roof[:, :, 2], 150 - curvature)
            self.assertTrue(
                shapely.box(40, 100, 70, 130).contains_properly(
                    shapely.Polygon(roof[0, :, :2])
                )
            )
            panes = next(v[f] for name, v, f in products if name == "glass")
            front = panes[np.all(panes[:, :, 1] < 100, axis=1)]
            tower = front[front[:, :, 0].max(axis=1) <= 80]
            intervals = sorted({(p[:, 2].min(), p[:, 2].max()) for p in tower})
            self.assertEqual(len(intervals), 28 + 9 + 7)
            self.assertTrue(all(a[1] <= b[0] for a, b in pairwise(intervals)))

    def test_regional_tower_keeps_floor_bays_only_on_source_walls(self):
        source = SimpleNamespace(lon=0, lat=0, datum=0, metres=np.ones(2))
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )

        def shells(plan, radius=1, **tags):
            feature = {
                "geometry": shapely.geometry.mapping(plan),
                "properties": {"render_height": 144, **tags},
            }
            return building_shells(
                {"building": {"extent": 500, "features": [feature]}},
                np.array([0, 500]),
                np.array([500, 0]),
                source,
                dem,
                radius,
                900,
            )

        def panes(plan, **tags):
            return [v[f] for name, v, f in shells(plan, **tags) if name == "glass"]

        tower = shapely.box(40, 376, 64, 400)
        (whole,) = panes(tower)
        self.assertEqual(len(np.unique(whole[:, :, 2].mean(axis=1))), 43)
        self.assertLess(whole[:, :, 2].max(), 144 - 2 * 3.2)
        (historic,) = panes(tower, historic="yes")
        self.assertEqual(len(np.unique(historic[:, :, 2].mean(axis=1))), 45)
        self.assertFalse(shells(tower, radius=112))
        self.assertFalse(shells(tower, radius=100))
        (cut,) = panes(shapely.box(-8, 376, 16, 400))
        self.assertTrue((cut[:, :, 0] > 0).all())
        self.assertTrue((cut[:, :, 1] < 100).all())
        self.assertFalse(panes(tower, subclass="chimney"))
        self.assertFalse(panes(shapely.Point(52, 388).buffer(8, quad_segs=4)))
        self.assertFalse(panes(shapely.box(40, 376, 46, 400)))

    def test_regional_windows_keep_the_mapped_parent_proportions(self):
        tile_id = (14, 8936, 5684)
        lat, lon = tile_geography([[2048, 2048]], 4096, tile_id)
        source = LocalMetricFrame(lat[0], lon[0], 0, tuple(metres_at(lat[0])))

        def local(points):
            lat, lon = tile_geography(points, 4096, tile_id)
            return source.metric(lon, lat)

        nw, se = local([[0, 0], [4096, 4096]])
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )
        parent = {"hide_3d": True, "render_height": 16}
        part = {"render_min_height": 2.4, "render_height": 12}
        shell = shapely.box(2028, 1970, 2068, 2010)
        wing = shapely.box(2035, 1977, 2061, 2003)
        outline = shapely.Polygon(local(shell.exterior.coords))
        width = np.ptp(local(wing.exterior.coords)[:, 0])
        widths = set()
        for identity in range(1, 9):
            features = [
                {
                    "id": ident,
                    "geometry": shapely.geometry.mapping(box),
                    "properties": tags,
                }
                for ident, box, tags in ((identity, shell, parent), (100, wing, part))
            ]
            tile = {"building": {"extent": 4096, "features": features}}
            products = building_shells(
                tile, nw, se, source, dem, 10, 700, tile_id=tile_id
            )
            (colour,) = facade_finishes(
                [outline], [parent | {"id": identity}], source, {}
            )
            self.assertIn(f"regional walls {colour}", {name for name, _, _ in products})
            panes = next(v[f] for name, v, f in products if name == "glass")
            windows = window_proportions(parent | {"id": identity}, outline, source)
            widths.add(windows.width)
            np.testing.assert_allclose(
                np.ptp(panes[:, :, 0], axis=1), width / 3 * windows.width
            )
            np.testing.assert_allclose(
                np.ptp(panes[:, :, 2], axis=1), 3.2 * windows.height
            )
        self.assertGreater(len(widths), 1)

    def test_detached_members_of_a_tile_feature_keep_their_own_windows_after_a_move(
        self,
    ):
        def street(lat, lon):
            frame = LocalMetricFrame(lat, lon, 0.0, tuple(metres_at(lat)))
            return [
                window_proportions(
                    {"id": 42},
                    shapely.Polygon(
                        frame.metric(
                            x + np.array([0, 0.0001, 0.0001, 0]),
                            np.array([45, 45, 45.0001, 45.0001]),
                        )
                    ),
                    frame,
                )
                for x in 12 + np.arange(16) * 0.0002
            ]

        before = street(45, 12)
        self.assertGreater(len(set(before)), 1)
        self.assertEqual(before, street(45.0003, 12.0008))

    def test_building_identity_and_use_keep_the_opening_across_detail_levels(self):
        families = {window_proportions({"id": i}) for i in range(32)}
        self.assertGreater(len(families), 1)
        historical = window_proportions({"historic": "yes", "building": "office"})
        office = window_proportions({"building": "office"})
        self.assertGreater(office.width, historical.width)
        self.assertLess(office.height, historical.height)
        for windows in families | {office, historical}:
            for distance in (10, 120):
                with self.subTest(windows=windows, distance=distance):
                    meshes = MeshBuffers()
                    draw_facade(
                        meshes,
                        np.zeros(2),
                        np.array([3.4, 0]),
                        0,
                        3.2,
                        FacadeView((1.7, -distance)),
                        grounded=False,
                        bays=True,
                        windows=windows,
                    )
                    pane = np.vstack(
                        [meshes[k][0] for k in ("glass", LINEN_GLASS) if k in meshes]
                    )[:, [0, 2]]
                    centre = (pane.min(axis=0) + pane.max(axis=0)) / 2
                    np.testing.assert_allclose(centre, [1.7, 1.6])
                    quads = pane.reshape(-1, 4, 2)
                    sizes = quads[:, 2] - quads[:, 0]
                    self.assertTrue((sizes > 0).all())
                    self.assertAlmostEqual(
                        np.prod(sizes, axis=1).sum(), np.prod(np.ptp(pane, axis=0))
                    )
                    frame = 0.12 if distance == 10 else 0
                    np.testing.assert_allclose(
                        np.ptp(pane, axis=0) + frame,
                        [windows.width * 3.4, windows.height * 3.2],
                    )

    def test_blinds_keep_their_hem_across_view_and_clipped_wall_runs(self):
        def hems(distance, exposed=None):
            mesh = MeshBuffers()
            draw_facade(
                mesh,
                np.zeros(2),
                np.array([102.0, 0]),
                0,
                9.6,
                FacadeView((1, -distance)),
                grounded=False,
                bays=True,
                windows=RIBBON,
                exposed=exposed,
            )
            cloth = np.asarray(mesh[LINEN_GLASS][0]).reshape(-1, 4, 3)
            return {(round(p[:, 0].mean(), 5), round(p[0, 2], 5)) for p in cloth}

        far = hems(120)
        self.assertGreater(len(far), 30)
        self.assertEqual(hems(15), far)
        self.assertEqual(
            hems(15, shapely.box(34, 0, 102, 9.6)), {hem for hem in far if hem[0] > 34}
        )

    def test_ribbon_mullions_follow_visible_apertures_until_subpixel(self):
        def wall(distance):
            mesh = MeshBuffers()
            draw_facade(
                mesh,
                np.zeros(2),
                np.array([10.2, 0]),
                0,
                6.4,
                FacadeView((5, -distance)),
                grounded=False,
                bays=True,
                windows=RIBBON,
                exposed=shapely.box(3.4, 0, 10.2, 6.4),
            )
            return mesh

        flat = wall(90)
        panels, triangles = flat["painted iron"]
        self.assertEqual(len(triangles), 4)
        np.testing.assert_allclose(
            np.asarray(panels).reshape(-1, 4, 3)[:, :, 0].mean(axis=1), 6.8
        )
        vertices, faces = flat["frame"]
        bars = np.asarray(vertices).reshape(-1, 4, 3)
        self.assertEqual(len(faces), 16)
        self.assertEqual(len(bars), 8)
        self.assertGreater(bars[:, :, 0].min(), 3.4)
        np.testing.assert_allclose(np.ptp(bars[:, :, 0], axis=1), 0.055)
        self.assertNotIn("frame", wall(180))

    def test_flat_facade_fills_the_wall_once(self):
        repeat = FacadeRepeat(29, 12, 8, 4, 0.42, 0.55)
        areas = {}
        triangles = {}
        for material, points, indices in flat_bays(repeat):
            a, b, c = points[indices].transpose(1, 0, 2)
            areas[material] = np.cross(b - a, c - a)[:, 2].sum() / 2
            triangles[material] = len(indices)
        self.assertAlmostEqual(sum(areas.values()), 29 * 12)
        self.assertAlmostEqual(areas["glass"], 29 * 12 * 0.42 * 0.55)
        self.assertEqual(triangles["glass"], 2 * repeat.columns * repeat.rows)

    def test_long_wall_keeps_near_relief_and_distant_openings_in_the_same_grid(self):
        meshes = MeshBuffers()
        draw_facade(
            meshes,
            np.array([0, 0]),
            np.array([220, 0]),
            0,
            12,
            FacadeView((8, -24), 700),
            grounded=True,
            bays=True,
        )
        points = np.asarray(meshes["glass"][0])
        near = points[points[:, 1] > 0]
        far = points[points[:, 1] == 0]
        self.assertGreater(len(near), 0)
        self.assertGreater(len(far), 0)
        self.assertLess(near[:, 0].max(), far[:, 0].min())
        self.assertLess(np.asarray(meshes["window sill"][0])[:, 0].max(), 85)
        for detail in (near, far):
            self.assertEqual(len(np.unique(np.round(detail[:, 2], 6))), 8)
        self.assertEqual(np.asarray(meshes["wall"][0])[:, 0].max(), 220)
