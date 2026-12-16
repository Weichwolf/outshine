import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.attic_rooflights import draw_pitched_surface
from outshine.architecture.buildings.building_roofs import plan_roofs
from outshine.architecture.buildings.clay_roof import (
    FINISHES,
    draw_courses,
    draw_ridges,
)
from outshine.architecture.buildings.facade_layout import FacadeView
from outshine.architecture.buildings.roof_edges import (
    GABLE_OVERHANG_M,
    draw_gable_overhang,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING


class ClayRoofTest(unittest.TestCase):
    def test_caps_follow_convex_folds_only(self):
        triangles = np.array(
            [
                [[0, 0, 2], [8, 0, 2], [2, 3, 1]],
                [[8, 0, 2], [0, 0, 2], [2, -3, 1]],
            ],
            dtype=float,
        )
        mesh = MeshBuffers()
        draw_ridges(mesh, triangles)
        vertices, faces = map(np.asarray, mesh["dark clay"])
        points = vertices[faces]
        normals = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
        self.assertTrue((normals[:, 2] >= 0).all())
        for x, sign in ((0, -1), (8, 1)):
            ends = normals[np.all(points[:, :, 0] == x, axis=1)]
            self.assertGreater(len(ends), 0)
            self.assertTrue((sign * ends[:, 0] > 0).all())
        self.assertGreater(vertices[:, 2].max(), 2)
        self.assertLess(vertices[:, 2].min(), 2)
        for level in (2, 3):
            triangles[:, 2, 2] = level
            empty = MeshBuffers()
            draw_ridges(empty, triangles)
            self.assertFalse(empty)

    def test_courses_and_ridge_continue_onto_the_gable_overhang(self):
        lot = shapely.box(-10, -5, 10, 5)
        _, roofs = plan_roofs([lot], [0], [12], [{"roof:height": 3}], [True])
        roof = roofs[0][1]
        view = FacadeView(elevation=22)
        mesh = MeshBuffers()
        skirts = draw_gable_overhang(mesh, roof.overhang, view)
        draw_pitched_surface(mesh, roof, {}, view, skirts)
        points = np.concatenate([mesh[name][0] for name in FINISHES])
        lower = points[points[:, 2] < 10]
        self.assertAlmostEqual(abs(lower[:, 1]).max(), 5 + GABLE_OVERHANG_M)
        crest = points[points[:, 2] > 12.1]
        self.assertAlmostEqual(crest[:, 0].min(), -10 - GABLE_OVERHANG_M)
        self.assertAlmostEqual(crest[:, 0].max(), 10 + GABLE_OVERHANG_M)

    def test_roof_grid_moves_with_the_building(self):
        def courses(offset):
            mesh = MeshBuffers()
            x, y = offset
            draw_courses(
                mesh,
                shapely.box(x, y, x + 3, y + 5),
                np.array([0.5, 0]),
                7 - x * 0.5,
                7,
            )
            return mesh

        shift = np.array([0.18, -1.22])
        initial, moved = courses((0, 0)), courses(shift)
        for finish in FINISHES:
            points = np.asarray(initial[finish][0])
            translated = np.asarray(moved[finish][0]) - np.r_[shift, 0]
            np.testing.assert_array_equal(
                np.unique(points.round(7), axis=0),
                np.unique(translated.round(7), axis=0),
            )

    def test_courses_clear_glazing_and_drop_out_at_distance(self):
        lot = shapely.affinity.rotate(shapely.box(-10, -6, 10, 6), 27)
        _, roofs = plan_roofs([lot], [0], [15], [{"roof:shape": "hipped"}], [True])
        roof = roofs[0][1]
        mesh = MeshBuffers()
        draw_pitched_surface(mesh, roof, {}, FacadeView(elevation=25))
        v, f = map(np.asarray, mesh[WINDOW_GLAZING])
        panes = shapely.polygons(v[f][:, :, :2])
        glass = shapely.union_all(panes[shapely.area(panes) > 1e-8])
        for finish in FINISHES:
            v, f = map(np.asarray, mesh[finish])
            tiles = v[f]
            normal = np.cross(tiles[:, 1] - tiles[:, 0], tiles[:, 2] - tiles[:, 0])
            self.assertTrue((np.linalg.norm(normal, axis=1) > 1e-10).all())
            self.assertFalse(
                shapely.intersects(glass, shapely.polygons(tiles[:, :, :2])).any()
            )
        for view, tags in (
            (FacadeView(elevation=350), {}),
            (FacadeView(elevation=25), {"roof:material": "metal"}),
        ):
            plain = MeshBuffers()
            draw_pitched_surface(plain, roof, tags, view)
            self.assertTrue(set(FINISHES).isdisjoint(plain))
