import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_form, draw_building
from outshine.architecture.buildings.entrances import WALK_WIDTH_M
from outshine.architecture.buildings.facade_layout import HALL, FacadeView
from outshine.architecture.buildings.interiors.hall import POST, _runs
from outshine.architecture.buildings.interiors.warehouse import RAIL, UPRIGHT, _banks
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.world.view import support_height
from shapely.affinity import rotate


def hall(tags, height=5, eye=(0, 0), stair_access=None):
    plan = shapely.box(-26, -18, 26, 18)
    form = building_form(
        plan,
        0,
        height,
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
        height,
        None,
        FacadeView(eye, 700, 1.7),
        (),
        tags={"id": 17} | tags,
        stair_access=stair_access,
    )
    mesh.pack()
    return mesh


class WarehouseTest(unittest.TestCase):
    def test_storage_respects_use_and_height(self):
        for tags in (
            {"building": "sports_hall"},
            {"building": "hangar"},
            {"building:use": "sports_centre"},
            {"railway": "station"},
            {"building": "train_station"},
        ):
            self.assertNotIn(UPRIGHT, hall(tags))
        self.assertNotIn(UPRIGHT, hall({"building": "warehouse"}, 4))
        self.assertIn(UPRIGHT, hall({"building": "warehouse"}))
        self.assertIn(UPRIGHT, hall({}))

    def test_ground_stair_displaces_only_conflicting_racks_and_posts(self):
        original = hall({"building": "warehouse"})
        rack = original[UPRIGHT][0][0, :2]
        posts = original["street trim"][0][:, :2]
        post = posts[np.linalg.norm(posts, axis=1).argmin()]
        access = shapely.LineString([rack, post]).buffer(0.9)
        revised = hall({"building": "warehouse"}, stair_access=access)
        for name in (UPRIGHT, RAIL, "street trim"):
            vertices, faces = revised[name]
            self.assertGreater(len(faces), 0)
            panels = shapely.polygons(vertices[faces, :2])
            self.assertFalse(shapely.intersects(panels, access).any(), name)

    def test_distant_shelves_keep_each_occupied_slot_and_load_height(self):
        def loads(mesh):
            result = []
            for name, (points, _) in mesh.items():
                if not name.startswith("kraft carton"):
                    continue
                boxes = points.reshape(-1, 8, 3)
                centres = boxes.mean(axis=1)
                if (
                    name == "kraft carton"
                    and np.ptp(boxes[0, :, :2], axis=0).min() < 0.8
                ):
                    centres = centres.reshape(-1, 2, 3).mean(axis=1)
                top = boxes[:, :, 2].max(axis=1)
                stride = len(top) // len(centres)
                result.extend(
                    (name, round(x, 4), round(y, 4), round(z, 4))
                    for (x, y, _), z in zip(centres, top[::stride], strict=True)
                )
            return sorted(result)

        near = hall({"building": "warehouse"})
        far = hall({"building": "warehouse"}, eye=(100, 0))
        self.assertTrue(loads(near))
        self.assertEqual(loads(near), loads(far))
        self.assertLess(len(far[RAIL][1]), len(near[RAIL][1]))

    def test_access_and_posts_clear_rotated_banks(self):
        plan = rotate(
            shapely.box(-40, -27, 40, 27).difference(shapely.box(-12, -8, 12, 8)), 28
        )
        access = shapely.box(-25, -28, 3, -12)
        runs = tuple(_runs(plan, access))
        posts = shapely.MultiPoint(np.vstack([line[-1] for line in runs]))
        shapes = []
        for centre, axes in _banks(plan, runs, access, POST):
            rect = shapely.Polygon(
                centre
                + np.array([[-1.39, -1.12], [1.39, -1.12], [1.39, 1.12], [-1.39, 1.12]])
                @ axes
            )
            self.assertTrue(plan.contains(rect))
            self.assertGreater(rect.distance(access), WALK_WIDTH_M)
            self.assertGreater(rect.distance(posts), WALK_WIDTH_M + POST / 2)
            shapes.append(rect)
        self.assertGreater(len(shapes), 10)
        self.assertTrue(shapely.MultiPolygon(shapes).is_valid)

    def test_loads_bear_on_pallets_and_racks_touch_the_floor(self):
        mesh = hall({"building": "warehouse"})
        floor = mesh["interior floor"][0][:, 2].min()
        self.assertAlmostEqual(mesh[UPRIGHT][0][:, 2].min(), floor)
        self.assertGreater(mesh[RAIL][0][:, 2].min(), floor)
        cases = mesh["kraft carton"][0].reshape(-1, 8, 3)
        for case in cases:
            x, y, z = case.min(axis=0)
            hits = support_height(mesh["timber louvre"], (x, y))
            self.assertTrue(np.isclose(hits, z).any())
