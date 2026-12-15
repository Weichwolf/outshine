import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_colours import building_seed
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import building_form, draw_building
from outshine.architecture.buildings.facade import FacadeView
from outshine.architecture.buildings.setback import ribbon_floor, setback_storey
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
            FacadeView((20, -30), 700, 145),
            neighbours,
            tags=self.tags,
        )
        roofs = {}
        for name in ("roof", "roof terrace", "roof coping"):
            if name not in mesh:
                continue
            xyz, faces = map(np.asarray, mesh[name])
            triangles = xyz[faces]
            self.assertEqual(np.ptp(xyz[:, 2]), 0)
            roofs[xyz[0, 2]] = shapely.union_all(shapely.polygons(triangles[:, :, :2]))
        return roofs

    def test_top_floor_and_exposed_roof_partition_the_block(self):
        plan = shapely.box(0, 0, 40, 32).difference(shapely.box(12, 12, 28, 20))
        form = self.form(plan)
        roofs = self.roof(form)
        self.assertEqual(len(roofs), 3)
        upper = roofs[form.top]
        terrace = roofs[min(roofs)]
        coping = roofs[min(roofs) + 1.1]
        self.assertTrue(coping.covers(plan.boundary))
        self.assertAlmostEqual(terrace.distance(plan.boundary), 0.2)
        self.assertAlmostEqual(terrace.intersection(coping).area, 0)
        lower = terrace.union(coping)
        self.assertGreater(upper.distance(plan.boundary), 1)
        self.assertAlmostEqual(upper.area + lower.area, plan.area)
        self.assertTrue(upper.union(lower).equals(plan))
        self.assertEqual(form.top, 149)
        self.assertAlmostEqual(form.top - min(roofs), (29 - 3.35) / 8)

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
