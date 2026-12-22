import unittest
from types import SimpleNamespace

import numpy as np
from outshine.architecture.buildings.building_colours import (
    facade_colours,
    facade_finishes,
    mapped_colour,
)
from outshine.architecture.buildings.building_envelope import building_groups
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.roof_finish import pitched_finish
from outshine.geometry.geodesy import LocalMetricFrame, metres_at
from outshine.materials.palette import surface_properties
from outshine.world.mesh import assemble
from outshine.world.regional_detail import building_shells, regional_pitched_roofs
from shapely.geometry import box, mapping

PARENT = {"colour": "#c68d94", "hide_3d": True, "render_height": 17}
PART = {"render_height": 12}
PAINTED_PART = PART | {"colour": "DCD2C8"}


class BuildingColourTest(unittest.TestCase):
    def test_detached_buildings_keep_their_finish_when_the_origin_moves(self):
        def street(lon, lat):
            frame = LocalMetricFrame(lat, lon, 0, tuple(metres_at(lat)))
            outlines = [
                box(
                    *frame.metric(
                        np.array([x, x + 0.0001]), np.array([45, 45.0001])
                    ).ravel()
                )
                for x in np.linspace(7, 7.01, 24)
            ]
            tags = PART | {"id": 17}
            return (
                facade_finishes(outlines, [tags] * len(outlines), frame, {}),
                [pitched_finish(tags, p, frame) for p in outlines],
            )

        colours = street(7, 45)
        self.assertEqual(colours, street(7.002, 44.999))
        for finishes in colours:
            self.assertGreater(len(set(finishes)), 1)

    def test_mapped_roof_colour_is_independent_of_wall_paint(self):
        tags = {"building:colour": "red", "roof:colour": "#abc"}
        finish = pitched_finish(tags)
        self.assertEqual(finish.field, "roof tile #aabbcc")
        self.assertEqual(finish.courses[0], "fired clay #aabbcc")
        sheet = pitched_finish(tags | {"roof:material": "zinc"})
        self.assertEqual(sheet.field, "roof sheet #aabbcc")
        self.assertFalse(sheet.courses)
        self.assertLess(
            surface_properties(sheet.field)[2], surface_properties(finish.field)[2]
        )
        self.assertEqual(pitched_finish({"colour": "red"}).field, "roof tile")

    def test_regional_gables_keep_the_local_roof_finish(self):
        tags = PART | {"id": 101, "roof:shape": "gabled"}
        source = SimpleNamespace(
            metres=np.array([80000, 110000]), lon=9, lat=49, datum=0
        )
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )
        lot = box(10, 5, 30, 15)
        source.features = [("building", lot, tags)]
        source.height = lambda xy: np.zeros(len(xy))
        local = assemble(source, 40, facade_view=FacadeView(elevation=20))
        finish = pitched_finish(tags, lot, source)
        self.assertIn(finish.field, local)
        self.assertIn(finish.courses[0], local)
        geometry = mapping(box(10, 49, 30, 59))
        data = {
            "building": {
                "extent": 64,
                "features": [{"geometry": geometry, "properties": tags}],
            }
        }
        regional = building_shells(
            data, np.array([0, 64]), np.array([64, 0]), source, dem, 1, 700
        )
        self.assertIn(finish.field, {name for name, _, _ in regional})

    def test_regional_attic_glass_closes_both_gable_walls(self):
        source = SimpleNamespace(metres=np.array([80000, 110000]), lon=9, lat=49, datum=0)
        tags = {"roof:shape": "gabled", "roof:height": 3., "id": 101}
        meshes, _, eaves = regional_pitched_roofs(
            np.array([box(10, 5, 30, 15)]), np.array([0]), np.array([0.]), np.array([12.]),
            np.array([[0., 12.]]), np.array([False]), np.array([tags]), np.array(["walls"]), 700., source,
        )
        self.assertEqual(eaves[0], 9.)
        walls, panes = (next(v[f] for n, v, f in meshes if n == name) for name in ("walls", "glass"))
        self.assertEqual(panes.shape, (2, 4, 3))
        for end in (10., 30.):
            panel, = panes[np.all(panes[:, :, 0] == end, axis=1)]
            triangles = walls[np.all(walls[:, :, 0] == end, axis=1)]
            normal = np.cross(panel[1] - panel[0], panel[2] - panel[0])
            self.assertGreater(normal[0] * (end - 20.), 0)
            edges = triangles[:, 1:] - triangles[:, :1]
            area = np.linalg.norm(np.cross(edges[:, 0], edges[:, 1]), axis=1).sum() / 2
            self.assertAlmostEqual(area + abs(normal[0]), 15.)

    def test_wings_share_the_parent_finish_unless_painted(self):
        outlines = [
            box(0, 0, 18, 10),
            box(1, 1, 6, 8),
            box(7, 1, 12, 8),
            box(13, 1, 17, 8),
        ]
        tags = [
            {"id": 43, "hide_3d": True, "render_height": 16},
            PART | {"id": 10},
            PART | {"id": 11},
            PART | {"id": 12, "building:colour": "#835"},
        ]
        colours = facade_finishes(outlines, tags, None, building_groups(outlines, tags))
        self.assertIsNotNone(colours[0])
        self.assertEqual(colours, [colours[0]] * 3 + ["#883355"])

    def test_colour_is_opaque_and_converted_to_linear_reflectance_once(self):
        self.assertEqual(mapped_colour({"colour": "#ABC"}), "#aabbcc")
        self.assertIsNone(mapped_colour({"colour": "#1122337f"}))
        self.assertIsNone(mapped_colour({"colour": "red; blue"}))
        material, rgb, roughness = surface_properties("wall #808080")
        self.assertEqual(material, "wall")
        self.assertAlmostEqual(rgb[0], 0.21586, places=5)
        self.assertEqual(roughness, surface_properties("wall")[2])

    def test_part_finish_precedes_parent_and_ambiguous_colours_are_skipped(self):
        parent = box(0, 0, 12, 10)
        geometry = [parent, box(1, 1, 3, 3), box(4, 4, 6, 6), box(11, 1, 13, 3)]
        colours = facade_colours(geometry, [PARENT, PART, PAINTED_PART, PART])
        self.assertEqual(colours, ["#c68d94", "#c68d94", "#dcd2c8", None])
        colours = facade_colours(
            [parent, parent, geometry[1]],
            [PARENT, PARENT | {"colour": "#332211"}, PART],
        )
        self.assertIsNone(colours[-1])

    def test_local_and_regional_shells_keep_the_same_colours(self):
        rows = [
            (box(12, 12, 29, 29), PARENT),
            (box(13, 13, 18, 19), PART),
            (box(19, 13, 28, 19), PAINTED_PART),
        ]
        near = assemble(
            SimpleNamespace(
                features=[("building", g, p) for g, p in rows],
                height=lambda xy: np.zeros(len(xy)),
            ),
            40,
        )
        self.assertIn("wall #c68d94", near)
        self.assertIn("wall #dcd2c8", near)
        self.assertNotIn("wall", near)
        tile = {
            "building": {
                "extent": 64,
                "features": [
                    {"geometry": mapping(g), "properties": p} for g, p in rows
                ],
            }
        }
        source = SimpleNamespace(metres=np.ones(2), lon=0, lat=0, datum=0)
        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **kw: (np.zeros_like(lat), None)
        )
        regional = building_shells(
            tile, np.array([-32, 32]), np.array([32, -32]), source, dem, 1, 700
        )
        materials = {name for name, _, _ in regional}
        self.assertIn("regional walls #c68d94", materials)
        self.assertIn("regional walls #dcd2c8", materials)
        self.assertNotIn("regional walls", materials)
