import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.terrain.ground_surface import surface_elevations
from outshine.water.coastal_survey import CoastalSurvey, SurveyedSubstrate
from outshine.water.water_bed import inferred_beds
from outshine.water.water_surface import WaterBody
from shapely.geometry import mapping


class CoastalSurveyTest(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=-82.61, lat=27.84, metres=np.array([98460.0, 111138.0]), datum=0
        )
        self.key = "ocean", "42"

    def test_cover_classes_keep_sand_open_and_feather_mapped_edges(self):
        source = self.source
        regions = [shapely.box(-12, -10, -2, 10), shapely.box(2, -10, 12, 10)]
        features = []
        for geometry, cover in zip(
            regions,
            ("Continuous Seagrass", "Patchy (Discontinuous) Seagrass"),
            strict=True,
        ):
            geo = shapely.transform(
                geometry, lambda xy: xy / source.metres + [source.lon, source.lat]
            )
            features.append(
                {"geometry": mapping(geo), "properties": {"DESCRIPT": cover}}
            )
        recipe = {
            "vertical_datum": "NAVD88",
            "water_class": self.key[0],
            "source_id": self.key[1],
            "water_level_m": -0.082,
            "seagrass": {},
        }
        survey = CoastalSurvey(source, recipe, None)
        with patch(
            "outshine.water.coastal_survey.pinned_snapshot",
            return_value=json.dumps({"features": features}),
        ):
            density = survey.plant_cover(np.array([[-7, 0], [-2.5, 0], [0, 0], [7, 0]]))
        np.testing.assert_allclose(density[[0, 2, 3]], [0.58, 0, 0.17], atol=1e-10)
        self.assertTrue(0 < density[1] < 0.15)

    def test_measured_bed_shares_wet_contact_and_preserves_unmeasured_floor(self):
        extent = shapely.box(0, 0, 32, 32)
        level = -0.082
        body = WaterBody(extent, level, water_class=self.key[0], source_id=self.key[1])
        surveyed = SimpleNamespace(
            sample=lambda source, xy: (
                np.full(len(xy), 0.75),
                (xy[:, 0] < 20).astype(float),
            )
        )
        ((_, original),) = inferred_beds(self.source, (body,), extent)
        ((_, bed),) = inferred_beds(
            self.source, (body,), extent, surveyed={self.key: surveyed}
        )
        xy = np.array([[0, 16], [12, 16], [24, 16]])
        results = surface_elevations(bed, xy)
        np.testing.assert_allclose(
            results[:2], body.heights(self.source, xy[:2]) - [0, 0.75]
        )
        self.assertAlmostEqual(results[2], surface_elevations(original, xy)[2])

    def test_attachment_uses_the_mapped_class_at_a_visual_blend_edge(self):
        from affine import Affine

        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        grid = SurveyedSubstrate(
            np.array([[1, 53, 112, np.nan]]), Affine.translation(0, -0.5), 4326
        )
        points = np.array([[0.9, 0], [1.5, 0], [2.5, 0], [3.5, 0]])
        np.testing.assert_allclose(
            grid.sample(source, points, attachment=True), [0, 1, 0.38, 0]
        )
        self.assertAlmostEqual(grid.sample(source, points)[0], 0.4, places=6)
