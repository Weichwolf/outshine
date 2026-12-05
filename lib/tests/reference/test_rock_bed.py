from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.rendering.refracted_bed import bed_appearance
from outshine.rendering.water_transmission import aperture_geometry, capture_meshes
from outshine.sources.tiles import covering_tiles
from outshine.terrain.granodiorite import ROCK_MATERIAL
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.rock_support import RockField
from outshine.vegetation.periphyton import (
    ALGAL_FILAMENTS,
    filament_shape,
    lake_rock_filaments,
)
from outshine.water.optics import BED_MATERIAL, DEFAULT_OPTICS
from outshine.water.rock_bed import (
    LAKESHORE_FILM_ROCK,
    ROCK_BED_MATERIAL,
    LakeshorePeriphyton,
    RockyHabitat,
    coat_lakeshore_rocks,
    lakeshore_rock_material,
    rock_beds,
)
from outshine.water.water_surface import WaterBody


class RockyBedTest(TestCase):
    def setUp(self):
        lat, lon = -11.6039, 34.3001
        self.source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([109050.0, 110618.0]),
            datum=474.5,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 60, 14)
            ],
        )
        domain = shapely.box(-46, -46, 46, 46)
        self.body = WaterBody(domain, 0, water_class="lake")
        xy = np.asarray(domain.exterior.coords)[:4]
        self.bed = (
            np.column_stack((xy, -1.64 - 0.030 * xy[:, 0])),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        self.clearance = shapely.box(-6, -8, 2, 17)
        patch = shapely.box(-40, -36, 38, 40)
        polygon = np.asarray(patch.exterior.coords) / self.source.metres + [lon, lat]
        self.habitat = RockyHabitat(tuple(map(tuple, polygon)), 3.5, 0.8, 0.73)

    def query(self, eye):
        (field,) = rock_beds(
            self.source,
            self.body,
            self.bed,
            self.clearance,
            eye,
            2083,
            (self.habitat,),
            DEFAULT_OPTICS,
        )
        return field

    def test_clasts_are_stable_in_overlap_and_meet_the_bed_below_water(self):
        a, b = np.array([-4.0, -2.5]), np.array([2.5, 0.5])
        first, second = self.query(a), self.query(b)
        vertices = first.vertices
        self.assertGreater(len(vertices), 100)
        self.assertFalse(
            shapely.intersects_xy(self.clearance, *vertices[:, :2].T).any()
        )
        surface = self.body.heights(self.source, vertices[:, :2])
        self.assertTrue((vertices[:, 2] <= surface - 0.018 + 1e-12).all())
        bed = indexed_surface_elevations(self.bed)(vertices[:, :2])
        self.assertTrue((vertices[:, 2] < bed).any())
        self.assertTrue((vertices[:, 2] > bed + 0.3).any())
        self.assertLess(float(first.periphyton.min()), 0.1)
        self.assertGreater(float(first.periphyton.max()), 0.6)

        def shared(field):
            local = field.vertices[:, :2]
            keep = (np.linalg.norm(local - a, axis=1) < 28) & (
                np.linalg.norm(local - b, axis=1) < 28
            )
            return set(
                map(
                    tuple,
                    np.round(
                        np.column_stack((field.vertices, field.periphyton))[keep], 10
                    ),
                )
            )

        self.assertEqual(shared(first), shared(second))

    def test_aperture_uses_the_same_rock_mesh_and_biofilm_weights(self):
        eye = np.array([3.0, -2.0, 0.62])
        field = self.query(eye[:2])
        world = SimpleNamespace(
            eye=eye,
            aquatic=SimpleNamespace(
                bed_material=lambda vertices: (BED_MATERIAL, None),
                bed_rock_geometry={id(self.body): (field,)},
                waterline_geometry={},
                bed_plants=lambda body, bed: (),
                floating_roots=lambda *_: (),
            ),
        )
        [(name, vertices, faces, _, blend)] = [
            batch
            for batch in capture_meshes(
                world, self.body, self.bed, 0.0, np.eye(3), np.array([0.0, 0.0, 1.0])
            )
            if batch[0] == ROCK_BED_MATERIAL
        ]
        self.assertIs(vertices, field.vertices)
        self.assertIs(faces, field.faces)
        self.assertIs(blend, field.periphyton)
        appearance = bed_appearance(name, 0, True)
        self.assertEqual(appearance.base.recipe, "granodiorite")
        self.assertEqual(appearance.cover.recipe, "periphyton")

    def test_lakeshore_film_reaches_the_aperture_with_the_same_granite_base(self):
        points = np.array([
            [0, 0, -1], [1, 0, -0.4], [0, 1, -0.4],
            [0, 0, 0.05], [1, 0, 0.11], [0, 1, 0.3],
        ])
        faces = np.array([
            [0, 2, 1], [3, 4, 5], [0, 1, 4], [0, 4, 3],
            [1, 2, 5], [1, 5, 4], [2, 0, 3], [2, 3, 5],
        ])
        original = RockField((points, faces), shapely.box(0, 0, 1, 1))
        profile = LakeshorePeriphyton(1.0, 0.1)
        coated = coat_lakeshore_rocks(original, self.source, self.body, profile, DEFAULT_OPTICS, 12)
        self.assertIs(coated.mesh, original.mesh)
        self.assertEqual(lakeshore_rock_material(original), ROCK_MATERIAL)
        self.assertGreater(coated.blend[3], 0)
        np.testing.assert_array_equal(coated.blend[4:], 0)
        self.assertTrue((coated.blend[:3] > coated.blend[3]).all())
        self.assertIs(
            coat_lakeshore_rocks(original, self.source, self.body, None, DEFAULT_OPTICS, 12),
            original,
        )
        dry = WaterBody(shapely.box(4, 4, 7, 7), 0, water_class="lake")
        self.assertIs(
            coat_lakeshore_rocks(original, self.source, dry, profile, DEFAULT_OPTICS, 12),
            original,
        )

        world = SimpleNamespace(
            eye=np.array([3., -2., 0.62]),
            frame=self.source,
            look=np.array([-3., 2., -1.]) / np.sqrt(14),
            sun=np.array([0., 0., 1.]),
            focal=650,
            submerged=None,
            water_optics={(self.body.water_class, self.body.source_id): DEFAULT_OPTICS},
            lakeshore_rocks={id(self.body): coated},
            aquatic=SimpleNamespace(
                water_beds=((self.body, self.bed),),
                mapped_lagoons={},
                bed_material=lambda vertices: (BED_MATERIAL, None),
                bed_rock_geometry={},
                waterline_geometry={},
                bed_plants=lambda body, bed: (),
                floating_roots=lambda *_: (),
            ),
        )
        [(name, vertices, panels, _, cover)] = [
            batch for batch in capture_meshes(
                world, self.body, self.bed, 0, np.eye(3), np.array([0., 0., 1.]),
            ) if batch[0] != BED_MATERIAL
        ]
        self.assertEqual(name, lakeshore_rock_material(coated))
        self.assertEqual(name, LAKESHORE_FILM_ROCK)
        self.assertLessEqual(vertices[panels, 2].max(), 1e-12)
        for index in range(3):
            hit = np.linalg.norm(vertices - points[index], axis=1) < 1e-9
            self.assertTrue(hit.any())
            np.testing.assert_array_equal(cover[hit], coated.blend[index])
        intersection = np.linalg.norm(vertices, axis=1) < 1e-9
        self.assertTrue(intersection.any())
        edge_weight = (0.05 * coated.blend[0] + coated.blend[3]) / 1.05
        np.testing.assert_allclose(cover[intersection], edge_weight, rtol=0, atol=1e-7)
        self.assertEqual(bed_appearance(name, 0, True).base, bed_appearance(ROCK_MATERIAL, 0, False).base)
        self.assertEqual(bed_appearance(name, 0, True).cover.recipe, "periphyton")

        [refraction] = [
            batch for batch in aperture_geometry(world, (1., 1., 1.))
            if batch.bed is not None and batch.bed.cover is not None
        ]
        self.assertEqual(refraction.bed.cover.recipe, "periphyton")
        self.assertGreater(refraction.scatter_and_cover[:, 3].max(), 0)
        used = np.unique(refraction.faces)
        np.testing.assert_array_equal(used, np.arange(len(refraction.receiver)))

    def test_filaments_stay_rooted_and_enter_the_refracted_scene(self):
        points = np.array([[0, 0, -0.4], [0.5, 0, -0.4], [0.5, 0.5, -0.4], [0, 0.5, -0.4]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        field = RockField(
            (points, faces), shapely.box(0, 0, 0.5, 0.5), (SimpleNamespace(identifier=41),),
            np.ones(len(points)), (0, 2),
        )
        beds = tuple(
            (
                np.array([[left, 0, -1], [right, 0, -1], [right, 0.5, -1], [left, 0.5, -1]]),
                faces,
            )
            for left, right in ((0, 0.25), (0.25, 0.5))
        )
        mesh = lake_rock_filaments(self.source, self.body, field, beds, np.zeros(2), 0.012, 9)
        vertices, panels = mesh
        self.assertGreater(len(panels), 100)
        rings = vertices.reshape(-1, len(filament_shape(0)[0]), 3)
        self.assertLess(rings[:, -2, 0].min(), 0.25)
        self.assertGreater(rings[:, -2, 0].max(), 0.25)
        self.assertTrue((rings[:, -2, 2] < -0.4).all())
        self.assertTrue((rings[:, -1, 2] > -0.4).all())
        self.assertLess(vertices[:, 2].max(), -0.388)
        moved = lake_rock_filaments(self.source, self.body, field, beds, np.ones(2), 0.012, 9)
        np.testing.assert_array_equal(vertices, moved[0])
        np.testing.assert_array_equal(panels, moved[1])
        bare = RockField((points, faces), field.footprints)
        self.assertIsNone(lake_rock_filaments(self.source, self.body, bare, beds, np.zeros(2), 0.012, 9))

        world = SimpleNamespace(
            eye=np.array([3., -2., 0.62]),
            lakeshore_filaments={id(self.body): mesh},
            aquatic=SimpleNamespace(
                bed_material=lambda vertices: (BED_MATERIAL, None),
                bed_rock_geometry={},
                waterline_geometry={},
                bed_plants=lambda body, bed: (),
                floating_roots=lambda *_: (),
            ),
        )
        [batch] = [
            batch for batch in capture_meshes(
                world, self.body, self.bed, 0, np.eye(3), np.array([0., 0., 1.]),
            ) if batch[0] == ALGAL_FILAMENTS
        ]
        self.assertIs(batch[1], vertices)
        self.assertIs(batch[2], panels)
