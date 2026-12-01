from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.places.sources import covering_tiles
from outshine.rendering.water_transmission import capture_meshes, submerged_light
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.optics import BED_MATERIAL, DEFAULT_OPTICS
from outshine.water.rock_bed import ROCK_BED_MATERIAL, RockyHabitat, rock_beds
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
            bed_material=lambda vertices: (BED_MATERIAL, None),
            bed_rock_geometry={id(self.body): (field,)},
            waterline_geometry={},
            bed_plants=lambda body, bed: (),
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
        diffuse, beam, scatter = submerged_light(
            name,
            np.ones(2),
            np.ones(2),
            0.8,
            (1.0, 1.0, 1.0),
            DEFAULT_OPTICS,
            blend=np.array([0.0, 1.0]),
        )
        colour = diffuse + beam + scatter
        self.assertTrue((colour[1] < colour[0]).all())
