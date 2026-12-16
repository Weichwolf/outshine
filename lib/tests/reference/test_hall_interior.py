import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import (
    building_form,
    building_walls,
    draw_building,
)
from outshine.architecture.buildings.entrances import WALK_WIDTH_M, Frontage
from outshine.architecture.buildings.facade_layout import HALL, HALL_PITCH_M, FacadeView
from outshine.architecture.buildings.hall_roof import draw_rooflights
from outshine.architecture.buildings.interiors.hall import (
    BEAM_DEPTH,
    CLEAR_AISLE_HEIGHT_M,
    POST,
    _frame,
    _runs,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.world.mesh import assemble
from outshine.world.view import support_height
from shapely.affinity import rotate


def build(plan, eye, **kwargs):
    mesh = MeshBuffers()
    building_walls(
        mesh,
        plan,
        0,
        5,
        FacadeView(eye),
        [],
        grounded=True,
        wall="wall",
        windows=HALL,
        **kwargs,
    )
    mesh.pack()
    return mesh


class HallInteriorTests(unittest.TestCase):
    def test_tapered_hall_keeps_shared_aisles_around_loading_access(self):
        plan = shapely.Polygon([(0, 0), (85, 0), (81, 32), (0, 46)])
        dock = shapely.box(18, 0, 40, 14)
        runs = list(_runs(plan, dock))
        self.assertGreater(len(runs), 8)
        for _, a, b, posts in runs:
            distances = np.linalg.norm(np.diff(posts, axis=0), axis=1)
            self.assertLessEqual(max(distances), 2 * HALL_PITCH_M)
            self.assertGreaterEqual(min(distances), POST + WALK_WIDTH_M)
            self.assertAlmostEqual(np.linalg.norm(posts[0] - a), POST / 2)
            self.assertAlmostEqual(np.linalg.norm(posts[-1] - b), POST / 2)
            self.assertTrue(dock.disjoint(shapely.LineString(posts)))
            self.assertTrue(np.any(np.isclose(posts[:, 1], 23)))

    def test_steel_girders_have_a_closed_web_and_full_bearing_flanges(self):
        for width, height, tapered in (
            (6, 6, False),
            (10, 6, True),
            (10, 3.7, False),
            (10, 4, True),
        ):
            with self.subTest(width=width, height=height):
                self.check_girder(width, height, tapered)

    def check_girder(self, width, height, tapered):
        mesh = MeshBuffers()
        _frame(mesh, shapely.box(0, 0, 18, width), 0, height, None)
        mesh.pack()
        points, faces = mesh["painted iron"]
        levels = np.unique(points[:, 2])
        self.assertAlmostEqual(levels[-1], height)
        if tapered:
            self.assertGreater(len(levels), 4)
            self.assertGreaterEqual(levels[0], CLEAR_AISLE_HEIGHT_M - 1e-8)
            self.assertLess(levels[0], height - BEAM_DEPTH)
        else:
            self.assertEqual(len(levels), 4)
        midspan = support_height(mesh["painted iron"], (6, width / 2))
        self.assertAlmostEqual(midspan.min(), height - BEAM_DEPTH)
        edges = np.vstack([faces[:, [i, (i + 1) % 3]] for i in range(3)])
        oriented = set(map(tuple, edges))
        self.assertEqual(len(oriented), len(edges))
        self.assertTrue(all((b, a) in oriented for a, b in oriented))
        a, b, c = points[faces].transpose(1, 0, 2)
        volume = np.sum(a * np.cross(b, c)) / 6
        span = np.ptp(points[:, 1])
        count = len(np.unique(points[points[:, 2] == levels[0], 0])) // 2
        self.assertGreater(volume, 0)
        self.assertLess(volume, count * span * BEAM_DEPTH * POST / 4)

    def test_retained_hall_excavates_the_floor_and_keeps_the_courtyard_grade(self):
        court = shapely.box(-6, -6, 6, 6)
        plan = shapely.box(-32, -21, 32, 21).difference(court)
        tags = {"building": "warehouse", "render_height": 5, "roof:shape": "flat"}
        source = SimpleNamespace(
            features=[("building", plan, tags)], height=lambda xy: xy[:, 0] * 0.08
        )
        mesh = assemble(source, 50)
        floor = support_height(mesh["interior floor"], (23, 1.1))
        self.assertEqual(len(floor), 1)
        self.assertLess(floor[0], 0)
        points, faces = mesh["ground"]
        soil = shapely.union_all(shapely.polygons(points[faces, :2]))
        self.assertAlmostEqual(soil.intersection(plan).area, 0)
        self.assertTrue(soil.covers(court))
        for x in (-35, 0, 35):
            hits = support_height(mesh["ground"], (x, 1.1))
            self.assertGreater(len(hits), 0)
            np.testing.assert_allclose(hits, x * 0.08, atol=1e-7)

    def test_terminal_walk_climbs_to_a_raised_hall_without_blocking_cross_traffic(self):
        plan = shapely.box(-32, -21, 32, 21)
        tags = {"building": "warehouse", "render_height": 5, "roof:shape": "flat"}
        path = {"class": "path", "subclass": "footway"}

        def hall(*lines, grade=0.0):
            return assemble(
                SimpleNamespace(
                    features=[
                        ("building", plan, tags),
                        *(
                            ("transportation", shapely.LineString(line), path)
                            for line in lines
                        ),
                    ],
                    height=lambda xy: xy[:, 0] * grade,
                ),
                50,
            )

        terminal = [(32, 0), (45, 0)]
        mesh = hall(terminal)
        self.assertIn("entrance door", mesh)
        (front,) = mesh.architecture.building_entrances.values()
        self.assertTrue(front.stairs.covers(shapely.Point(33, 0)))
        for station, height in zip(
            (32.3, 32.9, 33.2, 33.5), (0.5, 0.375, 0.25, 0.125), strict=True
        ):
            self.assertAlmostEqual(
                max(support_height(mesh["foundation"], (station, 0))), height
            )
        self.assertAlmostEqual(max(support_height(mesh["sidewalk"], (33.65, 0))), 0)
        uphill = hall(terminal, grade=0.01)
        (front,) = uphill.architecture.building_entrances.values()
        self.assertAlmostEqual(front.ground, front.stairs.bounds[2] * 0.01)
        shifted = hall([(32, 3.7), (45, 3.7)])
        (front,) = shifted.architecture.building_entrances.values()
        self.assertAlmostEqual(front.stairs.centroid.y, 3.7)
        crossing = hall(terminal, [(33, -15), (33, 15)])
        self.assertFalse(crossing.architecture.building_entrances)

    def test_hillside_stair_reaches_grade_with_a_landing_and_clear_basement(self):
        source = SimpleNamespace(
            features=[
                (
                    "building",
                    shapely.box(-32, -21, 32, 21),
                    {"building": "warehouse", "render_height": 5, "roof:shape": "flat"},
                ),
                (
                    "transportation",
                    shapely.LineString([(32, 3.7), (45, 3.7)]),
                    {"class": "path", "subclass": "footway"},
                ),
            ],
            height=lambda xy: -0.08 * xy[:, 0],
        )
        mesh = assemble(source, 50, facade_view=FacadeView((42, 4)))
        (front,) = mesh.architecture.building_entrances.values()
        _, left, toe, right = front.stairs.bounds
        self.assertAlmostEqual(toe, 39.62)
        self.assertAlmostEqual(front.ground, -0.08 * toe)
        self.assertIn("entrance door", mesh)
        for x in (35.44, 36.1, 36.9):
            self.assertAlmostEqual(
                max(support_height(mesh["foundation"], (x, 3.7))), front.ground / 2
            )
        points, faces = mesh["window sill"]
        panels = points[faces]
        ledges = panels[
            (panels[:, :, 0].min(axis=1) > 31) & (panels[:, :, 2].max(axis=1) < 0)
        ]
        self.assertGreater(len(ledges), 0)
        self.assertTrue(
            np.all(
                (ledges[:, :, 1].max(axis=1) < left)
                | (ledges[:, :, 1].min(axis=1) > right)
            )
        )

    def test_grade_walk_stops_at_enclosed_hall_but_remains_in_court(self):
        plan = shapely.box(-32, -21, 32, 21).difference(shapely.box(-6, -6, 6, 6))
        tags = {"building": "warehouse", "render_height": 5, "roof:shape": "flat"}
        walk = shapely.LineString([(-45, 0), (45, 0)])
        source = SimpleNamespace(
            features=[
                ("building", plan, tags),
                ("transportation", walk, {"class": "path", "subclass": "footway"}),
            ],
            height=lambda xy: xy[:, 0] * 0.08,
        )
        mesh = assemble(source, 50)
        self.assertIn("interior floor", mesh)
        for x in (-40, 0, 40):
            self.assertTrue(len(support_height(mesh["sidewalk"], (x, 0))))
        for x in (-20, 20):
            self.assertFalse(len(support_height(mesh["sidewalk"], (x, 0))))

    def test_service_bay_is_not_part_of_the_hall_floor_cut(self):
        plan = shapely.box(0, 0, 68, 34)
        bay = shapely.box(8, 0, 14, 7)
        floor = building_walls(
            MeshBuffers(),
            plan,
            0,
            5,
            FacadeView((15, -6)),
            [],
            grounded=True,
            wall="wall",
            windows=HALL,
            service_bays=bay,
        )
        self.assertTrue(floor.equals(plan.difference(bay)))

    def test_long_lanterns_glaze_both_slopes_between_hall_frames(self):
        plan = rotate(shapely.box(0, 0, 82, 42), 31)
        mesh = MeshBuffers()
        openings = draw_rooflights(mesh, plan, plan.buffer(-1), 6)
        mesh.pack()
        points, faces = mesh[WINDOW_GLAZING]
        panes = points[faces]
        normals = np.cross(panes[:, 1] - panes[:, 0], panes[:, 2] - panes[:, 0])
        self.assertTrue((normals[:, 2] > 0).all())
        self.assertTrue((np.linalg.norm(normals[:, :2], axis=1) > 0).all())
        np.testing.assert_allclose(normals[:, :2].sum(axis=0), 0, atol=1e-8)
        self.assertAlmostEqual(
            shapely.area(shapely.polygons(panes[:, :, :2])).sum(), openings.area
        )
        for _, a, b, _ in _runs(plan, None):
            self.assertGreater(openings.distance(shapely.LineString([a, b])), POST / 2)

    def test_interrupted_roof_keeps_short_lights_in_available_strips(self):
        plan = shapely.box(0, 0, 68, 34)
        bed = shapely.box(0, 3, 68, 8)
        mesh = MeshBuffers()
        openings = draw_rooflights(mesh, plan, bed, 5)
        self.assertTrue(bed.contains_properly(openings))
        self.assertEqual(np.ptp(np.asarray(mesh[WINDOW_GLAZING][0])[:, 2]), 0)

    def test_rooflights_share_holes_through_deck_and_ceiling_between_frames(self):
        plan = rotate(
            shapely.box(0, 0, 68, 34).difference(shapely.box(15, 10, 41, 26)), 29
        )
        form = building_form(
            plan,
            0,
            4.5,
            SimpleNamespace(height=lambda xy: [0.0]),
            None,
            (),
            "wall",
            None,
            windows=HALL,
        )
        mesh = MeshBuffers()
        draw_building(
            mesh,
            form,
            form.top,
            None,
            FacadeView((15, -6), 700, 17),
            (),
            tags={"building": "warehouse"},
        )
        mesh.pack()

        def footprint(material, above=0):
            points, faces = mesh[material]
            triangles = points[faces]
            triangles = triangles[triangles[:, :, 2].min(axis=1) > above]
            polygons = shapely.polygons(triangles[:, :, :2])
            return shapely.union_all(polygons[shapely.area(polygons) > 1e-9])

        deck = mesh["roof membrane"][0][:, 2].min()
        panes = footprint(WINDOW_GLAZING, deck)
        self.assertGreater(panes.area, 0)
        self.assertTrue(plan.contains_properly(panes))
        self.assertAlmostEqual(
            footprint("roof membrane").intersection(panes).area, 0, places=4
        )
        self.assertAlmostEqual(
            footprint("interior plaster")
            .symmetric_difference(plan.difference(panes))
            .area,
            0,
            places=4,
        )
        self.assertTrue(footprint("painted iron").disjoint(panes))
        self.assertAlmostEqual(
            footprint("interior floor", -1).area, plan.area, places=4
        )

    def test_attached_wing_only_blocks_its_own_rooflight_bays(self):
        plan = shapely.box(0, 0, 68, 34)
        wing = shapely.box(26, -1, 42, 36)
        form = building_form(
            plan,
            0,
            5,
            SimpleNamespace(height=lambda xy: [0.0]),
            None,
            (),
            "wall",
            None,
            windows=HALL,
        )
        for top, owned in ((5, False), (9, True)):
            mesh = MeshBuffers()
            draw_building(
                mesh,
                form,
                form.top,
                None,
                FacadeView((20, -10), 700, 18),
                [(BuildingVolume(wing, 0, top), owned)],
                tags={"building": "warehouse"},
            )
            mesh.pack()
            points, faces = mesh[WINDOW_GLAZING]
            panes = points[faces]
            glass = shapely.union_all(
                shapely.polygons(panes[panes[:, :, 2].min(axis=1) > 4.8, :, :2])
            )
            self.assertTrue(wing.disjoint(glass))
            self.assertLess(glass.bounds[0], 26)
            self.assertGreater(glass.bounds[2], 42)
            points, faces = mesh["interior plaster"]
            ceiling = shapely.union_all(shapely.polygons(points[faces][:, :, :2]))
            self.assertAlmostEqual(ceiling.area + glass.area, plan.area, places=4)

    def test_common_floor_and_roof_stop_at_the_court(self):
        plan = rotate(
            shapely.box(0, 0, 68, 34).difference(shapely.box(15, 10, 41, 26)), 29
        )
        mesh = build(plan, (15, -6))
        self.assertIn(WINDOW_GLAZING, mesh)
        self.assertNotIn("interior joinery", mesh)
        for surface in ("interior floor", "interior plaster"):
            points, faces = mesh[surface]
            triangles = shapely.polygons(points[faces][:, :, :2])
            self.assertAlmostEqual(shapely.area(triangles).sum(), plan.area)
            self.assertAlmostEqual(
                shapely.union_all(triangles).symmetric_difference(plan).area, 0
            )
        beams, faces = mesh["painted iron"]
        self.assertTrue(plan.contains(shapely.MultiPoint(beams[:, :2])))
        for triangle in beams[faces]:
            self.assertTrue(
                plan.covers(shapely.MultiPoint(triangle[:, :2]).convex_hull)
            )
        self.assertAlmostEqual(
            beams[:, 2].max(), mesh["interior plaster"][0][:, 2].min()
        )

    def test_posts_bear_on_floor_and_leave_entry_free(self):
        plan = shapely.Polygon([(0, 0), (68, 0), (68, 34), (0, 34)])
        front = Frontage(
            0, 6.8, 0, shapely.box(5, -2, 8, 0), False, public_use="library"
        )
        seats = []
        mesh = build(plan, (7, -6), front=front, lights=seats)
        self.assertEqual(len(seats), 1)
        trim = mesh["street trim"][0]
        posts = trim[shapely.contains_xy(plan, trim[:, 0], trim[:, 1])]
        self.assertGreater(len(posts), 0)
        self.assertAlmostEqual(posts[:, 2].min(), mesh["interior floor"][0][:, 2].min())
        for x, y, z in posts[posts[:, 2] > 3]:
            self.assertAlmostEqual(
                support_height(mesh["painted iron"], (x, y)).min(), z
            )
        access = shapely.box(5.8, 0, 7.8, 3)
        self.assertFalse(shapely.intersects_xy(access, posts[:, 0], posts[:, 1]).any())
        self.assertTrue(np.any((abs(posts[:, 0] - 6.8) < 0.2) & (posts[:, 1] > 3)))

    def test_no_detail_without_resolved_glazing(self):
        mesh = build(shapely.box(0, 0, 68, 34), (34, -300))
        self.assertNotIn("interior floor", mesh)
        self.assertNotIn("painted iron", mesh)
