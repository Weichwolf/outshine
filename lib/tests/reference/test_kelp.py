from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.sources.tiles import covering_tiles
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.kelp import (
    REACH_M,
    kelp_contacts,
    kelp_meshes,
)
from outshine.vegetation.plants.macrocystis._detail import (
    KelpDetail,
    detail_column_ribbons,
    detail_stipe,
)
from outshine.vegetation.plants.macrocystis._holdfast import HOLDFAST, draw_holdfast
from outshine.vegetation.plants.macrocystis.pyrifera import (
    CANOPY,
    CANOPY_UNDERSIDE,
    KelpMeshes,
    WaterColumn,
    add_canopy_blades,
)
from outshine.vegetation.waterline_plants import tube
from outshine.water.water_surface import WaterBody


class KelpTest(TestCase):
    def test_forked_holdfast_joins_primary_arms_and_ends_in_rock(self):
        def bottom(xy):
            return -2.0 + 0.16 * xy[:, 0] + 0.3 * xy[:, 1] ** 2

        mesh = KelpMeshes()
        root = np.zeros(2)
        crown = draw_holdfast(
            mesh, root, bottom(root[None])[0], np.random.default_rng(13), bottom,
            diameter_m=(0.20, 0.20),
        )
        primary, forks, collar = mesh.parts[HOLDFAST]
        arms = primary[0].reshape(-1, 6, 5, 3).mean(axis=2)
        branches = forks[0].reshape(-1, 4, 5, 3).mean(axis=2)
        distance = np.linalg.norm(branches[:, None, 0] - arms[None, :, 2], axis=2)
        np.testing.assert_allclose(distance.min(axis=1), 0, atol=1e-10)
        np.testing.assert_allclose(
            arms[:, 0, 2], bottom(arms[:, 0, :2]) - 0.006, atol=1e-10
        )
        np.testing.assert_allclose(
            branches[:, -1, 2], bottom(branches[:, -1, :2]) - 0.004, atol=1e-10
        )
        self.assertGreater(crown[2], bottom(root[None])[0])
        np.testing.assert_array_equal(crown[:2], root)
        for vertices, faces in (primary, forks, collar):
            triangles = vertices[faces]
            normal = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
            self.assertTrue((np.linalg.norm(normal, axis=1) > 1e-10).all())

    def test_submerged_ribbon_morphs_at_both_detail_boundaries(self):
        vertices = np.zeros((1, 13, 3, 3))
        vertices[:, :, :, 0] = np.linspace(0, 1, 13)[:, None]
        vertices[:, :, :, 1] = np.linspace(-0.05, 0.05, 3)
        vertices[:, 2::4, :, 2] = 0.04
        vertices[:, 1::2, :, 2] = 0.02 + (
            vertices[:, :-2:2, :, 2] + vertices[:, 2::2, :, 2]
        ) * 0.5

        def ribbon(scale):
            detail = SimpleNamespace(pixel_scale=lambda *_: scale)
            patches = detail_column_ribbons(vertices.copy(), detail)
            patch, = (patch for patch in patches if len(patch))
            return patch[0]

        coarse = ribbon(4 - 1e-6)
        medium = ribbon(20)
        fine = ribbon(100)
        np.testing.assert_array_equal(coarse, vertices[0, ::4])
        np.testing.assert_array_equal(medium, vertices[0, ::2])
        np.testing.assert_allclose(fine, vertices[0], rtol=0, atol=1e-14)
        np.testing.assert_allclose(
            ribbon(4 + 1e-6)[1::2], (coarse[:-1] + coarse[1:]) * 0.5,
            rtol=0, atol=1e-10,
        )
        np.testing.assert_allclose(
            ribbon(27.5 + 1e-6)[1::2], (medium[:-1] + medium[1:]) * 0.5,
            rtol=0, atol=1e-10,
        )

    def test_both_floating_blade_draws_morph_to_their_coarse_edges(self):
        def blade(detail):
            above, below = KelpMeshes(), KelpMeshes()
            add_canopy_blades(
                above, below, 0, np.zeros((1, 3)), np.array([[1, 0]]),
                np.ones(1), np.array([0.5]), detail,
            )
            top = above.assemble()[CANOPY][0]
            bottom = below.assemble()[CANOPY_UNDERSIDE][0]
            return np.column_stack((top, bottom[:, 2])).reshape(-1, 3, 4)

        full = blade(None)
        coarse = full[::2]
        chord = (coarse[:-1] + coarse[1:]) * 0.5
        error = np.linalg.norm(full[1::2] - chord, axis=-1).max()
        fading = blade(SimpleNamespace(pixel_scale=lambda *_: 0.550001 / error))
        collapsed = blade(SimpleNamespace(pixel_scale=lambda *_: 0.549999 / error))
        np.testing.assert_allclose(fading[1::2], chord, atol=1e-10, rtol=0)
        np.testing.assert_array_equal(collapsed, coarse)

    def test_stipe_keeps_attachment_nodes_as_detail_fades(self):
        centres = np.array([[0, 0, z] for z in range(5)], dtype=float)
        centres[2, 1] = 0.04
        radii = np.full(len(centres), 0.006)
        along = np.linspace(0, 1, len(centres))
        near = KelpDetail(np.array([1.0, 0, 2.0]), 680.0, 0.25)
        distant = KelpDetail(np.array([20.0, 0, 2.0]), 680.0, 0.25)
        fine, fine_rings = detail_stipe(centres, radii, along, near)
        coarse, coarse_rings = detail_stipe(centres, radii, along, distant)
        np.testing.assert_array_equal(fine[fine_rings], centres)
        np.testing.assert_array_equal(coarse[coarse_rings], centres[[0, 1, 3, 4]])

        distant_centres = centres + [19, 0, 0]
        column = WaterColumn()
        column.stipes[len(centres)].extend(
            [(centres, radii, along), (distant_centres, radii, along)]
        )
        actual, expected = KelpMeshes(), KelpMeshes()
        material = "giant kelp stipe"
        column.emit(actual, near)
        tube(expected, material, centres, radii, sides=5)
        tube(
            expected,
            material,
            distant_centres[coarse_rings],
            radii[coarse_rings],
            sides=5,
        )
        for packed, separate in zip(
            actual.assemble()[material], expected.assemble()[material], strict=True
        ):
            np.testing.assert_array_equal(packed, separate)

    def test_rock_attachment_clearance_canopy_and_shared_tile_contacts(self):
        lat, lon = 36.62, -121.90
        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([89340, 111180]),
            datum=0,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 80, 14)
            ],
        )
        extent = shapely.box(-55, -55, 55, 55)
        body = WaterBody(extent, 0.60, water_class="ocean")
        xy = np.asarray(extent.exterior.coords)[:4]
        bed = (
            np.column_stack((xy, -8.0 + 0.012 * xy[:, 0])),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        protected = shapely.box(-12, -3, 9, 2)
        survey = SimpleNamespace(
            recipe={"kelp": {"depth_m": [3, 12], "holdfasts_per_m2": 0.20}},
            kelp_eligible=lambda xy: xy[:, 0] < 9,
            substrate=SimpleNamespace(
                sample=lambda source, xy, *, attachment: (xy[:, 0] > -9).astype(float)
            ),
        )

        def contacts(eye):
            rows = list(kelp_contacts(source, body, bed, protected, eye, 2083, survey))
            self.assertGreater(len(rows), 20)
            roots = np.array([(*xy, floor) for xy, floor, *_ in rows])
            self.assertTrue(((roots[:, 0] > -9) & (roots[:, 0] < 9)).all())
            np.testing.assert_allclose(
                roots[:, 2], indexed_surface_elevations(bed)(roots[:, :2]), atol=1e-10
            )
            return roots

        eye, step = np.array([-2.0, 0.0]), np.array([3.1, 0.0])
        first, second = contacts(eye), contacts(step)
        first = first[np.linalg.norm(first[:, :2] - step, axis=1) < REACH_M]
        second = second[np.linalg.norm(second[:, :2] - eye, axis=1) < REACH_M]
        self.assertEqual(set(map(tuple, first)), set(map(tuple, second)))

        def meshes(detail=None, canopy_detail=None):
            above, below = kelp_meshes(
                source, body, bed, protected, eye, 2083, survey,
                detail=detail, canopy_detail=canopy_detail,
            )
            for mesh, dry in [(above, True), (below, False)]:
                for vertices, faces in mesh.values():
                    vertices = np.asarray(vertices)
                    self.assertTrue(np.isfinite(vertices).all())
                    self.assertLess(np.max(faces), len(vertices))
                    self.assertFalse(
                        shapely.intersects_xy(protected, *vertices[:, :2].T).any()
                    )
                    self.assertTrue(
                        shapely.contains_xy(extent, *vertices[:, :2].T).all()
                    )
                    if dry:
                        self.assertTrue((vertices[:, 2] > body.level).all())
                    else:
                        self.assertTrue((vertices[:, 2] <= body.level).all())
            return above, below

        above, below = meshes()
        self.assertIn("giant kelp canopy", above)
        self.assertIn("giant kelp float", below)
        survey.recipe["kelp"]["growth"] = {
            "surface_fronds": [14, 22, 34],
            "longest_surface_frond_m": [3.0, 7.0],
        }
        grown_top, grown_bottom = meshes()
        top, top_faces = grown_top["giant kelp canopy"]
        bottom, bottom_faces = grown_bottom["giant kelp canopy underside"]
        self.assertGreater(len(top_faces), 5 * len(above["giant kelp canopy"][1]))
        np.testing.assert_array_equal(top[:, :2], bottom[:, :2])
        np.testing.assert_array_equal(top_faces, bottom_faces[:, ::-1])
        self.assertGreater(np.ptp(top[:, 2]), 0.025)
        self.assertGreater(np.ptp(bottom[:, 2]), 0.025)
        self.assertGreater(np.ptp(top[:, 2] + bottom[:, 2]), 0.045)
        np.testing.assert_array_equal(
            grown_bottom["giant kelp holdfast"][0], below["giant kelp holdfast"][0]
        )
        distant_top, distant_bottom = meshes(
            canopy_detail=KelpDetail(np.r_[eye + 95, body.level], 680.0, 0)
        )
        distant_vertices, distant_faces = distant_top["giant kelp canopy"]
        underside, underside_faces = distant_bottom["giant kelp canopy underside"]
        self.assertLess(len(distant_faces), len(top_faces))
        np.testing.assert_array_equal(distant_vertices[:, :2], underside[:, :2])
        np.testing.assert_array_equal(distant_faces, underside_faces[:, ::-1])
        reduced_top, reduced_bottom = meshes(KelpDetail(np.r_[eye, -3.0], 680.0, 0.45))
        for name in ("giant kelp stipe", "giant kelp blade", "giant kelp float"):
            self.assertLess(len(reduced_bottom[name][1]), len(grown_bottom[name][1]))
        for reduced, full, name in (
            (reduced_top, grown_top, "giant kelp canopy"),
            (reduced_bottom, grown_bottom, "giant kelp canopy underside"),
            (reduced_bottom, grown_bottom, "giant kelp holdfast"),
        ):
            for actual, expected in zip(reduced[name], full[name], strict=True):
                np.testing.assert_array_equal(actual, expected)

        survey.recipe["kelp"]["growth"]["surface_depth"] = {
            "fade_m": [4.0, 5.0],
            "deep_fraction": 0.0,
        }
        deep_top, deep_bottom = meshes()
        self.assertEqual(deep_top, {})
        self.assertIn("giant kelp blade", deep_bottom)
        self.assertTrue((deep_bottom["giant kelp stipe"][0][:, 2] < body.level).all())
        for actual, expected in zip(
            deep_bottom["giant kelp holdfast"],
            grown_bottom["giant kelp holdfast"],
            strict=True,
        ):
            np.testing.assert_array_equal(actual, expected)
