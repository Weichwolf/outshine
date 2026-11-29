from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.places.sources import covering_tiles
from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation.aquatic_plants import (
    REACH_M,
    SURFACE_GAP_M,
    AquaticForm,
    CoverZone,
    aquatic_batches,
)
from outshine.vegetation.aquatic_shoots import submerged_shoot
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.water.optics import DEFAULT_OPTICS
from outshine.water.water_bed import inferred_beds
from outshine.water.water_surface import WaterBody


class AquaticPlantsTest(TestCase):
    def test_real_tile_scatter_follows_bed_and_keeps_overlap_and_exclusions(self):
        lat, lon = 48.226, 16.507
        source = SimpleNamespace(
            lat=lat,
            lon=lon,
            metres=np.array([74300, 111180]),
            datum=150,
            receipts=[
                {"kind": "vector", "tile": tile}
                for tile in covering_tiles(lat, lon, 65, 14)
            ],
        )
        extent = shapely.box(-55, -55, 55, 55)
        body = WaterBody(shapely.box(-17, -50, 50, 50), 0, water_class="pond")
        ((_, bed),) = inferred_beds(source, (body,), extent)
        protected = shapely.box(-13, -2, 7, 2)
        form = AquaticForm("milfoil", (0.40, 4.0), 17)

        def query(centre, zones=()):
            batches = list(
                aquatic_batches(
                    source,
                    body,
                    bed,
                    protected,
                    centre,
                    2083,
                    (form,),
                    DEFAULT_OPTICS,
                    cover_zones=zones,
                )
            )
            self.assertTrue(batches)
            for _, geometry, plants in batches:
                vertices = np.concatenate(
                    [
                        scatter_mesh(mesh, plants[:, :3], plants[:, 3], plants[:, 4])[0]
                        for mesh in geometry.values()
                    ]
                )
                self.assertFalse(
                    shapely.intersects_xy(protected, *vertices[:, :2].T).any()
                )
                self.assertTrue(
                    shapely.contains_xy(body.footprint, *vertices[:, :2].T).all()
                )
                self.assertTrue(
                    (
                        vertices[:, 2]
                        <= body.heights(source, vertices[:, :2]) - SURFACE_GAP_M + 0.001
                    ).all()
                )
            return np.concatenate([plants[:, :3] for _, _, plants in batches])

        a, b = np.array([-8.0, -3.0]), np.array([-6.0, 1.0])
        first, second = query(a), query(b)
        self.assertGreater(len(first), 20)
        z = surface_elevations(bed, first[:, :2])
        np.testing.assert_allclose(first[:, 2], z, atol=1e-10, rtol=0)
        depth = body.heights(source, first[:, :2]) - z
        self.assertTrue(((depth > form.depth[0]) & (depth < form.depth[1])).all())
        common_a = first[np.linalg.norm(first[:, :2] - b, axis=1) < REACH_M]
        common_b = second[np.linalg.norm(second[:, :2] - a, axis=1) < REACH_M]
        self.assertEqual(set(map(tuple, common_a)), set(map(tuple, common_b)))

        local_zone = shapely.box(-14, 2.5, 4, 22)
        geographic = np.asarray(local_zone.exterior.coords) / source.metres + [lon, lat]
        zone = CoverZone(tuple(map(tuple, geographic)), 0, 2.5)
        reduced = query(a, (zone,))
        self.assertTrue(shapely.contains_xy(local_zone, *first[:, :2].T).any())
        self.assertFalse(shapely.contains_xy(local_zone, *reduced[:, :2].T).any())
        marks = set(map(tuple, first))
        self.assertLess(set(map(tuple, reduced)), marks)
        outside = shapely.distance(local_zone, shapely.points(first[:, :2])) > 2.51
        self.assertLessEqual(set(map(tuple, first[outside])), set(map(tuple, reduced)))

    def test_stonewort_distance_mesh_keeps_the_same_stems_and_whorls(self):
        for variant in range(6):
            near = submerged_shoot("stonewort", variant)
            far = submerged_shoot("stonewort", variant, detailed=False)
            np.testing.assert_array_equal(
                near["submerged stems"][0], far["submerged stems"][0]
            )
            np.testing.assert_array_equal(
                near["submerged stems"][1], far["submerged stems"][1]
            )
            self.assertLess(len(far["stonewort"][1]), len(near["stonewort"][1]))
            self.assertLessEqual(
                set(map(tuple, far["stonewort"][0])),
                set(map(tuple, near["stonewort"][0])),
            )
