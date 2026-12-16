import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_colours import building_seed
from outshine.architecture.buildings.building_envelope import (
    FLAT_ROOF_DEPTH_M,
    BuildingVolume,
)
from outshine.architecture.buildings.building_form import building_form, draw_building
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.roof_edges import draw_flat_roof
from outshine.architecture.buildings.roof_plant import crown_shells, draw_plant_room
from outshine.architecture.buildings.setback import (
    Setback,
    ribbon_floor,
    setback_storey,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from shapely.affinity import rotate


class SetbackTest(unittest.TestCase):
    def setUp(self):
        self.tags = {"id": 1, "building": "apartments"}

    def form(self, plan):
        source = SimpleNamespace(height=lambda xy: [120.0])
        return building_form(plan, 0, 29, source, None, (), "wall", None)

    def roof(self, form, neighbours=()):
        mesh = MeshBuffers()
        draw_building(
            mesh,
            form,
            form.top,
            None,
            FacadeView((20, -30), 700, form.top - 1),
            neighbours,
            tags=self.tags,
        )
        roofs = {}
        for name in ("roof", "roof terrace", "roof coping", "roof ballast"):
            if name not in mesh:
                continue
            xyz, faces = map(np.asarray, mesh[name])
            triangles = xyz[faces]
            self.assertTrue((np.ptp(triangles[:, :, 2], axis=1) == 0).all())
            for z in np.unique(triangles[:, 0, 2]):
                at_level = triangles[triangles[:, 0, 2] == z]
                surface = shapely.union_all(shapely.polygons(at_level[:, :, :2]))
                previous = roofs.get(z, shapely.Polygon())
                self.assertAlmostEqual(surface.intersection(previous).area, 0)
                roofs[z] = surface.union(previous)
        return roofs

    def test_top_floor_and_exposed_roof_partition_the_block(self):
        plan = shapely.box(0, 0, 40, 32).difference(shapely.box(12, 12, 28, 20))
        form = self.form(plan)
        roofs = self.roof(form)
        self.assertEqual(len(roofs), 4)
        bed = roofs[form.top - 0.27]
        rim = roofs[form.top]
        self.assertTrue(rim.covers(setback_storey(form, self.tags).plan.boundary))
        self.assertAlmostEqual(bed.intersection(rim).area, 0)
        upper = rim.union(bed)
        terrace = roofs[min(roofs)]
        coping = roofs[min(roofs) + 1.1]
        self.assertTrue(coping.covers(plan.boundary))
        self.assertAlmostEqual(terrace.distance(plan.boundary), 0.3)
        self.assertAlmostEqual(terrace.intersection(coping).area, 0)
        lower = terrace.union(coping)
        self.assertGreater(upper.distance(plan.boundary), 1)
        self.assertAlmostEqual(upper.area + lower.area, plan.area)
        self.assertTrue(upper.union(lower).equals(plan))
        self.assertEqual(form.top, 149)
        self.assertAlmostEqual(form.top - min(roofs), (29 - 3.35) / 8)

    def test_occupied_upper_rooms_stay_below_ballast_and_modules(self):
        form = self.form(shapely.box(0, 0, 40, 18))
        self.assertFalse(setback_storey(form, self.tags).mechanical)
        mesh = MeshBuffers()
        draw_building(
            mesh,
            form,
            form.top,
            None,
            FacadeView((-4, -7), 700, 154),
            (),
            tags=self.tags,
        )
        deck = np.asarray(mesh["roof ballast"][0])[:, 2].min()
        ceiling = np.asarray(mesh["interior plaster"][0])[:, 2].max()
        self.assertGreater(ceiling, setback_storey(form, self.tags).base + 2)
        self.assertLess(ceiling, deck)
        self.assertGreater(np.asarray(mesh["solar glass"][0])[:, 2].min(), deck)

    def test_paired_modules_clear_rotated_court_drains_and_coping(self):
        roof = rotate(
            shapely.box(0, 0, 32, 24).difference(shapely.box(8, 8, 24, 16)), 37
        )
        mesh = MeshBuffers()
        draw_flat_roof(mesh, roof, 17, {}, view=FacadeView(elevation=25))
        bed, faces = map(np.asarray, mesh["roof ballast"])
        area = shapely.union_all(shapely.polygons(bed[faces, :2]))
        panels, faces = map(np.asarray, mesh["solar glass"])
        surfaces = panels[faces]
        self.assertGreater(len(surfaces), 0)
        self.assertLess(panels[:, 2].max(), 17)
        self.assertGreater(panels[:, 2].min(), 16.73)
        self.assertTrue(shapely.covers(area, shapely.points(panels[:, :2])).all())
        self.assertTrue(
            area.covers(shapely.union_all(shapely.polygons(surfaces[:, :, :2])))
        )
        self.assertAlmostEqual(np.asarray(mesh["frame"][0])[:, 2].min(), 16.73)
        groups = panels.reshape(-1, 8, 3)
        slopes = groups[:, 2, 2] - groups[:, 0, 2]
        self.assertTrue((slopes > 0).all())
        directions = groups[:, 2, :2] - groups[:, 1, :2]
        np.testing.assert_allclose(directions.sum(axis=0), 0, atol=1e-10)

    def test_no_array_on_tight_protected_or_hidden_roofs(self):
        for width, tags, eye in (
            (6, {}, 25),
            (18, {"solar": "no"}, 25),
            (18, {"roof:material": "tiles"}, 25),
            (18, {}, 16),
        ):
            mesh = MeshBuffers()
            draw_flat_roof(
                mesh,
                shapely.box(0, 0, width, 6),
                17,
                tags,
                view=FacadeView(elevation=eye),
            )
            self.assertNotIn("solar glass", mesh)

    def test_mechanical_room_in_a_rotated_courtyard_wing(self):
        self.tags = {"building": "office"}
        plan = rotate(
            shapely.box(0, 0, 50, 40).difference(shapely.box(9, 9, 41, 31)), 37
        )
        form = self.form(plan)
        storey = setback_storey(form, self.tags)
        self.assertTrue(storey.mechanical)
        self.assertTrue(plan.contains(storey.plan))
        self.assertGreater(storey.plan.distance(plan.boundary), 1.5)
        roofs = self.roof(form)
        self.assertEqual(len(roofs), 3)
        self.assertAlmostEqual(roofs[form.top].area, storey.plan.area)
        self.assertAlmostEqual(sum(r.area for r in roofs.values()), plan.area)
        self.assertIsNone(
            setback_storey(self.form(shapely.box(0, 0, 100, 6)), self.tags)
        )

    def test_tower_reserves_plant_inside_the_top_of_a_stacked_complex(self):
        plan = rotate(shapely.box(0, 0, 26, 32), 27)
        source = SimpleNamespace(height=lambda xy: [0])
        form = building_form(plan, 0, 144, source, None, (), "wall", 4)
        lower = BuildingVolume(plan.buffer(1), 0, 105)
        neighbours = [(lower, False)]
        crown = setback_storey(form, self.tags, neighbours)
        self.assertTrue(crown.mechanical)
        self.assertAlmostEqual(crown.base, 137.6)
        self.assertTrue(plan.contains_properly(crown.plan.buffer(2)))
        roofs = self.roof(form, neighbours)
        deck = form.top - FLAT_ROOF_DEPTH_M
        self.assertAlmostEqual(
            roofs[form.top].union(roofs[deck]).symmetric_difference(crown.plan).area, 0
        )
        mesh = MeshBuffers()
        draw_building(
            mesh,
            form,
            form.top,
            None,
            FacadeView((20, -30), 700, 160),
            neighbours,
            tags=self.tags,
        )
        panels = np.asarray(mesh["solar glass"][0])
        trim = np.asarray(mesh["street trim"][0])
        fans = trim[trim[:, 2] > form.top]
        for points in (panels, fans):
            self.assertGreater(len(points), 0)
            self.assertGreater(points[:, 2].min(), deck)
            self.assertTrue(
                shapely.covers(roofs[deck], shapely.points(points[:, :2])).all()
            )
        self.assertAlmostEqual(roofs[crown.base].intersection(crown.plan).area, 0)
        blocker = BuildingVolume(plan, 135, 160)
        self.assertIsNone(setback_storey(form, self.tags, [(blocker, False)]))

    def test_screen_banks_match_the_visible_side_of_the_detailed_plant_room(self):
        plan = shapely.Polygon([(-9, 100), (9, 100), (9, 110), (-9, 110)])
        for height in (3.2, 6.4):
            local = MeshBuffers()
            draw_plant_room(
                local, plan, 120, 120 + height, FacadeView((0, 95), 700, 121), "wall"
            )
            steel = np.asarray(local["painted iron"][0])
            front = steel[steel[:, 1] < 100]
            remote = crown_shells(
                {0: Setback(plan, 120, True)}, np.array([120 + height])
            )
            (grilles,) = [v[f] for name, v, f in remote if name == "painted iron"]
            self.assertEqual(len(grilles), 3 if height < 5 else 6)
            self.assertTrue((grilles[:, :, 1] < 100).all())
            np.testing.assert_allclose(
                np.unique(front, axis=0), np.unique(grilles.reshape(-1, 3), axis=0)
            )
            self.assertLess(grilles[:, :, 2].max(), 120 + height - 0.45)
            self.assertGreater(grilles[:, :, 2].min(), 120)

    def test_preserve_shared_wall_and_protected_shapes(self):
        form = self.form(shapely.box(0, 0, 20, 20))
        wing = BuildingVolume(shapely.box(20, 0, 40, 20), 120, 149)
        self.assertEqual(list(self.roof(form, [(wing, False)])), [form.top])
        for tags in (
            {"historic": "yes"},
            {"roof:shape": "gabled"},
            {"building": "warehouse"},
            {"building:part": "yes"},
        ):
            self.assertIsNone(setback_storey(form, self.tags | tags))

    def test_reject_a_pinched_link_or_unusable_spur(self):
        left = shapely.box(0, 0, 20, 20)
        right = shapely.box(28, 0, 48, 20)
        # This building recedes 2.55 m on each side. Only 0.9 m remains.
        neck = shapely.box(15, 7, 33, 13)
        for plan in (left.union(neck), left.union(neck).union(right)):
            self.assertIsNone(ribbon_floor(plan, building_seed(self.tags, None, None)))
        wider = shapely.box(15, 6, 33, 14)
        self.assertIsNotNone(
            ribbon_floor(
                left.union(wider).union(right), building_seed(self.tags, None, None)
            )
        )

    def test_reject_narrow_or_split_floor(self):
        thin = shapely.box(0, 0, 100, 6)
        wings = shapely.union_all(
            [
                shapely.box(0, 0, 20, 20),
                shapely.box(24, 0, 44, 20),
                shapely.box(18, 9, 26, 11),
            ]
        )
        for plan in (thin, wings):
            self.assertIsNone(ribbon_floor(plan, building_seed(self.tags, None, None)))
