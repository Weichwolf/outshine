import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from outshine.rendering.water_transmission import aperture_geometry
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.mapped_lagoon import MappedLagoon, canonical_habitat_geojson
from outshine.water.sediment_relief import SedimentRelief
from outshine.water.surveyed_reef import LAGOON_BED
from outshine.water.water_bed import bed_contact_height, inferred_beds
from outshine.water.water_surface import WaterBody
from outshine.world.view import direction
from shapely import box, to_geojson


def habitat_zone(label, geometry):
    return label, json.loads(to_geojson(geometry))


class MappedLagoonTest(TestCase):
    def setUp(self):
        self.metres = np.array([111_000, 111_000])
        self.source = SimpleNamespace(lon=0.0, lat=0.0, metres=self.metres, datum=0.0)
        self.body = WaterBody(
            box(0, -80, 185, 80), 0.0, water_class="ocean", source_id="10"
        )
        self.key = "ocean", self.body.source_id
        zones = [
            habitat_zone("Inner Reef Flat", box(0, -0.001, 0.0011, 0.001)),
            habitat_zone("Reef Crest", box(0.0011, -0.001, 0.0018, 0.001)),
        ]
        substrate = [
            habitat_zone("Sand", box(0, -0.001, 0.0004, 0.001)),
            habitat_zone("Coral/Algae", box(0.0004, -0.001, 0.001, 0.001)),
            habitat_zone("Seagrass", box(0.001, -0.001, 0.0018, 0.001)),
        ]
        recipe = {
            "bounds_lon_lat": [0.0, -0.001, 0.002, 0.001],
            "geomorphic": {},
            "benthic": {},
        }
        with patch.object(MappedLagoon, "_rows", side_effect=[zones, substrate]):
            self.lagoon = MappedLagoon(recipe, None)

    def test_complete_wfs_download_is_stable_under_server_metadata_and_order(self):
        rows = [
            {"id": str(idx), "properties": {"class_name": name}, "geometry": geom}
            for idx, (name, geom) in enumerate(
                (
                    habitat_zone("Sand", box(0, 0, 1, 1)),
                    habitat_zone("Rock", box(1, 0, 2, 1)),
                )
            )
        ]
        payload = {"type": "FeatureCollection", "numberMatched": 2, "features": rows}
        original = canonical_habitat_geojson(json.dumps(payload))
        rows.reverse()
        for row in rows:
            row["id"] = "new-id"
        payload["timeStamp"] = "later"
        self.assertEqual(original, canonical_habitat_geojson(json.dumps(payload)))
        payload["numberMatched"] = 3
        with self.assertRaisesRegex(ValueError, "incomplete"):
            canonical_habitat_geojson(json.dumps(payload))

    def test_mapped_depth_is_shared_by_bed_and_contacts_and_respects_the_shore(self):
        lagoons = {self.key: self.lagoon}
        extent = box(-20, -40, 185, 40)
        _, (vertices, _) = next(
            inferred_beds(self.source, [self.body], extent, lagoons=lagoons, seed=9)
        )
        height = bed_contact_height(
            self.source,
            [self.body],
            extent,
            lambda xy: np.full(len(xy), np.nan),
            lagoons=lagoons,
            seed=9,
        )
        np.testing.assert_allclose(height(vertices[:, :2]), vertices[:, 2], atol=2e-7)
        shore = vertices[vertices[:, 0] == 0]
        np.testing.assert_array_equal(
            shore[:, 2], self.body.heights(self.source, shore[:, :2])
        )
        probes = np.array([[70, 0], [155, 0]])
        depths = self.body.heights(self.source, probes) - height(probes)
        self.assertGreater(depths[0], 1.6)
        self.assertAlmostEqual(depths[1], 0.9, places=3)
        cover = self.lagoon.substrate(
            self.source, np.array([[25, 0], [65, 0], [155, 0]]), 9
        )
        self.assertEqual(cover[0], 0)
        self.assertGreater(cover[1], 0.86)
        self.assertGreater(cover[2], 0.60)

    def test_sediment_mesh_and_support_queries_share_the_fitted_shallow_bed(self):
        reserve = box(2, -4, 9, 4)
        sediment = SedimentRelief(reserve)
        lagoons = {self.key: self.lagoon}
        extent = box(-20, -34, 144, 33)
        inputs = {"lagoons": lagoons, "sediment": sediment, "seed": 9}
        ((_, mesh),) = inferred_beds(self.source, (self.body,), extent, **inputs)
        ((_, overlapping),) = inferred_beds(
            self.source, (self.body,), box(-10, 8, 148, 55), **inputs
        )
        vertices = mesh[0]
        sample = bed_contact_height(
            self.source, (self.body,), extent, lambda xy: np.full(len(xy), np.nan), **inputs
        )
        original = bed_contact_height(
            self.source, (self.body,), extent,
            lambda xy: np.full(len(xy), np.nan), lagoons=lagoons, seed=9,
        )
        np.testing.assert_allclose(sample(vertices[:, :2]), vertices[:, 2], atol=1e-9)
        bank = vertices[:, 0] == 0
        np.testing.assert_array_equal(
            vertices[bank, 2], self.body.heights(self.source, vertices[bank, :2])
        )
        protected = np.array([[3.5, -2.5], [6.0, 0.0], [8.5, 1.0], [25.0, 0.0]])
        np.testing.assert_array_equal(sample(protected), original(protected))
        ((_, aligned_control),) = inferred_beds(
            self.source, (self.body,), extent, lagoons=lagoons,
            sediment=SedimentRelief(extent), seed=9,
        )
        np.testing.assert_array_equal(mesh[0][:, :2], aligned_control[0][:, :2])
        np.testing.assert_array_equal(mesh[1], aligned_control[1])
        np.testing.assert_allclose(
            indexed_surface_elevations(mesh)(protected),
            indexed_surface_elevations(aligned_control)(protected), atol=1e-8,
        )

        east, north = np.meshgrid(np.linspace(2.0, 14.0, 37), np.linspace(12.0, 28.0, 39))
        xy = np.column_stack((east.ravel(), north.ravel()))
        self.assertGreater(np.ptp(sample(xy) - original(xy)), 0.08)
        elevation = indexed_surface_elevations(mesh)(xy)
        np.testing.assert_allclose(elevation, indexed_surface_elevations(overlapping)(xy), atol=1e-8)
        self.assertLess(np.percentile(abs(elevation - sample(xy)), 95), 0.023)

        survey = {
            self.key: SimpleNamespace(
                sample=lambda _, xy: (np.full(len(xy), 2.1), np.ones(len(xy)))
            )
        }
        ((_, surveyed),) = inferred_beds(
            self.source, (self.body,), extent, surveyed=survey, **inputs,
        )
        ((_, survey_control),) = inferred_beds(
            self.source, (self.body,), extent, surveyed=survey, lagoons=lagoons, seed=9,
        )
        for a, b in zip(surveyed, survey_control, strict=True):
            np.testing.assert_array_equal(a, b)

    def test_the_optical_capture_keeps_the_mapped_reef_beyond_the_near_aperture(self):
        points = np.array(
            [[54, -8, -1.6], [66, -8, -1.6], [66, 8, -1.6], [54, 8, -1.6]]
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        world = SimpleNamespace(
            frame=self.source,
            eye=np.array([0.0, 0.0, 38.0]),
            look=direction(90, -32),
            sun=np.array([0.0, 0.0, 1.0]),
            focal=700,
            submerged=None,
            rocky_habitats={},
            water_optics={},
            aquatic=SimpleNamespace(
                water_beds=[(self.body, (points, faces))],
                mapped_lagoons={self.key: self.lagoon},
                bed_rock_geometry={},
                waterline_geometry={},
                bed_material=lambda v: (
                    LAGOON_BED,
                    self.lagoon.substrate(self.source, v[:, :2], 9),
                ),
                bed_plants=lambda *_: (),
                floating_roots=lambda *_: (),
            ),
        )
        (batch,) = aperture_geometry(world, (1, 1, 1))
        self.assertGreater(batch.light[:, 3].min(), 0.99)
        self.assertGreater(batch.scatter_and_cover[:, 3].min(), 0.85)
        world.aquatic.mapped_lagoons = {}
        self.assertFalse(tuple(aperture_geometry(world, (1, 1, 1))))
