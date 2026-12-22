import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.building_sites import survey_buildings
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import (
    building_form,
)
from outshine.architecture.buildings.building_foundations import (
    SINK_M,
    BuildingFoundation,
    BuildingStamps,
    building_foundations,
)
from outshine.architecture.buildings.entrances import STREET_STOREY_M, frontages
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.hillside import (
    draw_retained_wall,
    fit_hillside_storeys,
)
from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_crop import crop_triangles
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.terrain.wall_ground import WallGround
from outshine.world.mesh import assemble
from outshine.world.road_terrain import RoadTerrain, TerrainTile, _geography
from outshine.world.view import support_height


class BuildingFoundationTest(unittest.TestCase):
    def test_downhill_rooms_cut_only_the_ground_inside_their_walls(self):
        plan = shapely.box(-6, -5, 6, 5)
        source = SimpleNamespace(
            features=[("building", plan, {"render_height": 5, "building": "house"})],
            height=lambda xy: 0.4 * xy[:, 1],
        )
        mesh = assemble(source, 40, facade_view=FacadeView((0, -11)))
        glass = mesh[WINDOW_GLAZING][0]
        panes = glass[glass[:, 2] < 0]
        self.assertGreater(len(panes), 0)
        floor = mesh["interior floor"][0]
        room = floor[floor[:, 2] < 0]
        self.assertTrue(plan.contains_properly(shapely.MultiPoint(room[:, :2])))
        self.assertLess(room[:, 2].max(), panes[:, 2].min())
        self.assertEqual(
            support_height(mesh["ground"], room[:, :2].mean(axis=0)).size, 0
        )
        for y in (-5.1, 0):
            levels = support_height(mesh["ground"], (0, y))
            self.assertGreater(levels.size, 0)
            np.testing.assert_allclose(levels, 0.4 * y, atol=1e-6)

    def test_retained_wall_opens_only_complete_downhill_windows(self):
        for left, right, heights in [
            (0, 2.6, [0.90, 0.45]),
            (2.6, 0, [0.45, 0.90]),
            (2, 2, []),
            (0, 0, [1.35] * 3),
        ]:
            with self.subTest(left=left, right=right):
                ground = WallGround(
                    {
                        "ground": (
                            [
                                (-1, -1, left),
                                (11, -1, right),
                                (11, 1, right),
                                (-1, 1, left),
                            ],
                            [[0, 1, 2], [0, 2, 3]],
                        )
                    }
                )
                mesh = MeshBuffers()
                draw_retained_wall(
                    mesh,
                    np.array([0.0, 0.0]),
                    np.array([10.0, 0.0]),
                    -1,
                    2.6,
                    FacadeView((5, -6)),
                    [],
                    "foundation",
                    ground,
                )
                self.assertEqual(len(mesh.get("glass", ([], []))[1]), 2 * len(heights))
                self.assertNotIn("timber louvre", mesh)
                if heights:
                    glass = np.asarray(mesh["glass"][0]).reshape(-1, 4, 3)
                    np.testing.assert_allclose(np.ptp(glass[:, :, 2], axis=1), heights)
                    np.testing.assert_allclose(glass[:, :, 2].max(axis=1), 2.28)
                    sill = np.asarray(mesh["window sill"][0])
                    self.assertTrue(
                        np.all(sill[:, 2] > ground.heights(sill[:, :2]) + 0.15)
                    )

    def test_raised_basement_windows_leave_stairs_and_attached_walls_solid(self):
        ground = WallGround(
            {
                "ground": (
                    [(-1, -1, 11.4), (11, -1, 11.4), (11, 1, 11.4), (-1, 1, 11.4)],
                    [[0, 1, 2], [0, 2, 3]],
                )
            }
        )
        neighbour = BuildingVolume(shapely.box(0, -4, 3, 0), 10, 14)
        entry = SimpleNamespace(stairs=shapely.box(4, -4, 6, 0), station=5)
        mesh = MeshBuffers()
        draw_retained_wall(
            mesh,
            np.array([0.0, 0]),
            np.array([10.0, 0]),
            9,
            12.6,
            FacadeView((5, -6), elevation=13),
            [(neighbour, False)],
            "foundation",
            ground,
            entry=entry,
        )
        pane = np.asarray(mesh["glass"][0])
        self.assertEqual(len(pane), 4)
        self.assertGreater(pane[:, 0].min(), 6)
        np.testing.assert_allclose(np.ptp(pane[:, 2]), 0.45)

    def test_downhill_storey_connects_to_sidewalk_without_moving_roof_or_footings(self):
        lot = shapely.box(-6, 0, 6, 10)
        pad = BuildingFoundation(lot, STREET_STOREY_M - 0.5, -1, 0)
        home = building_form(lot, 0, 8, None, pad, (), "plaster", None)
        faces = [[0, 1, 2], [0, 2, 3]]
        pavement = {
            "sidewalk": ([(-7, -3, 0), (7, -3, 0), (7, 0, 0), (-7, 0, 0)], faces)
        }
        terrain = WallGround(
            {
                **pavement,
                "ground": (
                    [
                        (-7, 0, 0),
                        (7, 0, 0),
                        (7, 2, 0),
                        (-7, 2, 0),
                        (7, 10, 7),
                        (-7, 10, 7),
                    ],
                    [*faces, [3, 2, 4], [3, 4, 5]],
                ),
            }
        )
        fitted = fit_hillside_storeys(home, terrain)
        self.assertEqual(fitted.bottom, 0)
        self.assertEqual(fitted.top, home.top)
        self.assertEqual(fitted.volumes(fitted.top), home.volumes(home.top))
        entries = frontages(
            [fitted], [[]], [], shapely.Polygon(), {}, pavement, terrain
        )
        self.assertAlmostEqual(entries[0].sill, 0)
        self.assertTrue(
            terrain.buried(np.array([6, 10]), np.array([-6, 10]), 0, 6).covers(
                shapely.Point(6, 2)
            )
        )

        for z, half_width in [(3.0, 7), (0, 0.25)]:
            support = WallGround(
                {
                    "ground": (
                        [
                            (-half_width, -1, z),
                            (half_width, -1, z),
                            (half_width, 1, z),
                            (-half_width, 1, z),
                        ],
                        faces,
                    )
                }
            )
            self.assertIs(fit_hillside_storeys(home, support), home)

    def test_local_survey_owns_whole_corner_buildings(self):
        corner = shapely.box(17, 17, 25, 26)
        interior = shapely.box(-19, -19, -14, -14)
        outside = shapely.box(21, 21, 31, 31)
        plan = survey_buildings(
            [
                ("building", lot, {"render_height": 12, "id": i})
                for i, lot in enumerate((corner, interior, outside), 1)
            ],
            (),
            transport=[],
            extent=shapely.box(-20, -20, 20, 20),
        )
        self.assertEqual({lot for lot, _ in plan.footprints}, {corner, interior})

    def test_unusable_lot_at_ground_walk_and_through_rail_crossing(self):
        def survey(building=None, path=None, *, end=15, offset=0):
            tags = {"id": 1, "render_height": 8} | (building or {})
            outline = shapely.box(-2, offset - 2, 2, offset + 2)
            track = shapely.LineString([(-15, 0), (end, 0)])
            walk = shapely.LineString([(0, -15), (0, 15)])
            route = {"class": "path", "subclass": "footway"} | (path or {})
            return survey_buildings(
                [("building", outline, tags), ("transportation", walk, route)],
                (track,),
                transport=[(walk, route)],
                extent=shapely.box(-20, -20, 20, 20),
            )

        plan = survey()
        self.assertFalse(plan.footprints)
        (conflict,) = plan.omissions
        self.assertEqual(conflict.remaining_area_m2, 0)
        self.assertEqual(conflict.observation.source_id, "building:1")
        for retained in (
            survey({"building": "station"}),
            survey({"render_min_height": 4}),
            survey(path={"level": -1}),
            survey(path={"brunnel": "bridge"}),
            survey(path={"access": "private"}),
            survey(end=0),
            survey(offset=1.8),
        ):
            self.assertEqual(len(retained.footprints), 1)
            self.assertFalse(retained.omissions)

    def test_plinth_comparison_clips_replaced_terrain_and_reuses_retained_paving(self):
        domain = shapely.box(-5, -5, 5, 5)
        mesh = patch_mesh(domain, lambda xy: xy[:, 0] / 20, np.zeros(2), 0.4)
        original = mesh.vertices, mesh.triangles
        revised = mesh.vertices + [0, 0, 0.03], mesh.triangles
        before = {"ground": original, "road": original}
        after = before | {"ground": revised}
        bounds = (-1.35, -2.15, 1.15, 2.05)
        contacts = PlinthGradeContacts((), (), (), shapely.Polygon())
        old, new = contacts._comparison_meshes(before, after, bounds)
        self.assertIs(old["road"], new["road"])
        for result, reference in ((old["ground"], original), (new["ground"], revised)):
            for actual, expected in zip(
                result, crop_triangles(*reference, bounds), strict=True
            ):
                np.testing.assert_array_equal(actual, expected)

    def test_joint_grading_keeps_earth_over_the_existing_plinth_sole(self):
        footprint = shapely.box(0, 0, 2, 2)
        foundation = BuildingFoundation(footprint, 0, -1, 0)
        form = building_form(footprint, 0, 6, None, foundation, (), "wall", None)
        contacts = PlinthGradeContacts([form], [footprint], (), shapely.Polygon())

        def ground(level):
            points = np.array([[-6, -6], [8, -6], [8, 8], [-6, 8]])
            return {
                "ground": (
                    np.c_[points, np.full(4, level)],
                    np.array([[0, 1, 2], [0, 2, 3]]),
                )
            }

        area = shapely.box(-0.5, 0, 0.5, 2)
        before = ground(0.2)
        self.assertTrue(contacts.accepts(before, ground(-0.5), area, {}, {}))
        self.assertFalse(contacts.accepts(before, ground(-0.9), area, {}, {}))
        self.assertFalse(contacts.accepts(before, ground(4.0), area, {}, {}))

    def test_joint_grading_rejects_a_new_closed_puddle(self):
        footprint = shapely.box(0.5, -1, 2, 1)
        foundation = BuildingFoundation(footprint, 0, -1, 0)
        form = building_form(footprint, 0, 6, None, foundation, (), "wall", None)
        contacts = PlinthGradeContacts([form], [footprint], (), shapely.Polygon())
        domain = shapely.box(-6, -6, 6, 6)
        area = shapely.box(-1, -1, 1, 1)

        def grade(xy):
            return 0.03 * xy[:, 0]

        def basin(xy):
            radius = np.linalg.norm(xy - [-0.3, 0], axis=1)
            return grade(xy) - 0.08 * np.maximum(0, 1 - radius / 0.5)

        surfaces = []
        for height in (grade, basin):
            mesh = patch_mesh(domain, height, np.zeros(2), 0.20)
            surfaces.append({"ground": (mesh.vertices, mesh.triangles)})
        before, after = surfaces
        self.assertTrue(contacts.accepts(before, before, area, {}, {}))
        self.assertFalse(contacts.accepts(before, after, area, {}, {}))

    def test_simplifying_narrow_untyped_shapes_preserves_long_halls_and_typed_forms(
        self,
    ):
        strip = shapely.affinity.rotate(shapely.box(-9, -1.4, 9, 1.4), 26)
        hall = shapely.box(-16, 11, 16, 17)
        typed = shapely.box(12, -6, 13.3, -3)
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            features=[
                ("building", strip, {"id": 1, "render_height": 5}),
                ("building", hall, {"id": 2, "render_height": 5}),
                ("building", typed, {"id": 3, "building": "shed", "render_height": 3}),
            ],
        )
        world = assemble(source, 25)
        (omission,) = world.architecture.building_footprint_omissions
        self.assertEqual(omission.observation.source_id, "building:1")
        self.assertAlmostEqual(omission.width_m, 2.8)
        self.assertAlmostEqual(omission.length_m, 18)
        self.assertAlmostEqual(omission.minimum_width_m, 3.5)
        self.assertEqual(support_height(world["roof"], (0, 0)).size, 0)
        self.assertEqual(support_height(world["foundation"], (0, 0)).size, 0)
        self.assertTrue(support_height(world["roof"], (0, 14)).size)
        self.assertTrue(support_height(world["roof"], (12.6, -4.5)).size)

    def test_cut_fill_tapers_outside_the_building_and_reserves_the_street(self):
        footprint = shapely.box(0, 0, 24, 24).difference(shapely.box(4, 4, 20, 20))
        (foundation,) = building_foundations([footprint], lambda xy: xy[:, 0] * 0.04)
        reserve = shapely.box(-1, -1, 1, 1)
        ground = np.array(
            [
                [0, 0, 0],
                [2, 3, 0.08],
                [12, 12, 0.48],
                [-2, 2, 0],
                [-20, 2, 0],
                [1, 2, 0.04],
            ]
        )
        placed = BuildingStamps([foundation], reserve).heights(ground)
        self.assertAlmostEqual(placed[0], ground[0, 2])
        self.assertAlmostEqual(placed[1], foundation.platform_m)
        self.assertAlmostEqual(placed[2], ground[2, 2])
        self.assertGreater(placed[3], 0)
        self.assertLess(placed[3], foundation.platform_m)
        self.assertAlmostEqual(placed[4], ground[4, 2])
        self.assertGreater(placed[5], ground[5, 2])
        self.assertLess(placed[5], foundation.platform_m)

    def test_ground_and_plinth_share_the_building_site(self):
        footprint = shapely.box(-4, -3, 4, 3)
        source = SimpleNamespace(
            height=lambda xy: 0.1 * xy[:, 0],
            features=[("building", footprint, {"render_height": 5})],
        )
        meshes = assemble(source, 10)
        self.assertAlmostEqual(support_height(meshes["ground"]).max(), 0.4)
        self.assertAlmostEqual(np.max(np.array(meshes["foundation"][0])[:, 2]), 0.9)
        self.assertAlmostEqual(np.min(np.array(meshes["roof"][0])[:, 2]), 5.9)

    def test_apron_respects_local_transport_even_with_distant_reservations(self):
        footprint = shapely.box(0, 0, 6, 8)
        (foundation,) = building_foundations([footprint], lambda xy: xy[:, 0] / 8)
        near = shapely.box(-2, -2, 1, 6).difference(shapely.box(-1, 1, 0, 5))
        far = [shapely.box(60 + 5 * x, -5, 62 + 5 * x, 8) for x in range(100)]
        x, y = np.meshgrid(np.linspace(-3, 4, 43), np.linspace(-1, 6, 37))
        ground = np.c_[x.ravel(), y.ravel(), x.ravel() / 8]
        expected = BuildingStamps([foundation], near).heights(ground)
        placed = BuildingStamps(
            [foundation], shapely.MultiPolygon([near, *far])
        ).heights(ground)
        np.testing.assert_array_equal(placed, expected)

    def test_foundation_follows_the_regraded_street_across_a_tile_edge(self):
        source = SimpleNamespace(
            lon=0,
            lat=0,
            metres=np.array([111320.0, 111320.0]),
            datum=32.0,
            covered_height=lambda xy: np.full(len(xy), 20.0),
        )
        terrain = RoadTerrain(source, {})
        for x in (32767, 32768):
            key = (16, x, 32767)
            lon, lat = _geography(key)
            heights = (
                source.datum + (lon[None, :] * 0.02 + lat[:, None] * 0.03) * 111320.0
            )
            terrain.tiles[key] = TerrainTile(lon, lat, heights)
        footprint = shapely.box(-6, 2, 6, 10)
        (pad,) = building_foundations([footprint], terrain.ground_height)
        self.assertAlmostEqual(pad.platform_m, 0.42)
        points = np.array([[6.0, 10.0], [-6.0, 2.0], [0.0, 2.0], [1.0, -1.0]])
        np.testing.assert_allclose(
            terrain.ground_height(points), [0.42, -0.06, 0.06, 20.0]
        )

    def test_foundation_stays_at_the_same_height_when_the_crop_cuts_the_lot(self):
        footprint = shapely.box(5, -2, 13, 2)
        source = SimpleNamespace(
            height=lambda xy: 0.1 * xy[:, 0],
            features=[("building", footprint, {"render_height": 5})],
        )
        local = assemble(source, 8)
        wide = assemble(source, 16)
        for a, b in zip(local["foundation"], wide["foundation"], strict=True):
            np.testing.assert_array_equal(a, b)
        ground = support_height(local["ground"], (5, 0)).max()
        vertices = np.array(local["foundation"][0])
        self.assertLess(vertices[:, 2].min(), ground)
        self.assertGreater(vertices[:, 2].max(), ground)

    @np.errstate(invalid="raise")
    def test_foundation_uses_only_fully_covered_lots(self):
        available = shapely.box(-4, -3, 4, 3)
        missing = shapely.box(5, 0, 7, 2)
        (foundation,) = building_foundations(
            [available, missing],
            lambda xy: np.where(xy[:, 0] <= 6, 0.1 * xy[:, 0], np.nan),
        )
        self.assertEqual(foundation.footprint, available)

    def test_steep_lot_reaches_grade_with_a_retained_plinth(self):
        footprint = shapely.box(-4, -3, 4, 3)
        (foundation,) = building_foundations([footprint], lambda xy: 0.6 * xy[:, 0])
        ground = np.array([[-4, 0, -2.4], [0, 0, 0], [4, 0, 2.4]])
        stamps = BuildingStamps([foundation], shapely.Polygon())
        np.testing.assert_array_equal(stamps.heights(ground), ground[:, 2])
        self.assertAlmostEqual(foundation.seat_m, 0)
        self.assertLess(foundation.sole_m, ground[:, 2].min())

    def test_retained_plinth_reaches_a_depression_between_footprint_corners(self):
        footprint = shapely.box(-9, -9, 9, 9)

        def height(xy):
            x, y = xy.T
            dip = np.maximum(0, 1 - (abs(x) + abs(y + 9)) / 3)
            return 0.08 * y - 7 * dip

        source = SimpleNamespace(
            height=height,
            features=[("building", footprint, {"render_height": 6})],
        )
        world = assemble(source, 24)
        floor, _ = WallGround(world).height_range(footprint.boundary)
        walls, _ = world["foundation"]
        roof, _ = world["roof coping"]
        self.assertAlmostEqual(floor, -7.72)
        self.assertAlmostEqual(np.min(np.asarray(walls)[:, 2]), floor - SINK_M)
        self.assertAlmostEqual(np.max(np.asarray(roof)[:, 2]), 6)
