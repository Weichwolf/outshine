import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.vegetation import yushan_cane
from outshine.vegetation.atlas import grid_cell
from outshine.vegetation.plants.yushania import niitakayamensis as cane

from lib.tests.fixtures.vegetation.build_atlas import taiwan_vegetation_evidence


class YushanCaneTest(unittest.TestCase):
    def test_taiwan_map_code_one_also_contains_bare_ground(self):
        def feature(code, formation, west):
            footprint = shapely.box(west, 24.131, west + 0.001, 24.132)
            return {
                "type": "Feature",
                "properties": {"code": code, "formation": formation},
                "geometry": json.loads(shapely.to_geojson(footprint)),
            }

        features = [
            feature(1, "亞高山針葉林", 121.270),
            feature(1, "天然裸露地", 121.272),
            feature(30, "亞高山－上部山地－山地草本植群", 121.274),
        ]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            source = output / "source.geojson"
            source.write_text(json.dumps({"features": features}))
            key, _ = grid_cell(24.131, 121.27)
            with patch(
                "lib.tests.fixtures.vegetation.build_atlas.pinned_source",
                return_value=source,
            ):
                rows, _ = taiwan_vegetation_evidence(output, output, (key,), False)
            forest, opening = rows
            self.assertEqual(
                (forest["taiwan_formation"], opening["taiwan_formation"]), (1, 30)
            )
            np.testing.assert_allclose(
                forest["bounds"], (121.270, 24.131, 121.271, 24.132)
            )

    def test_exposed_cane_needs_native_montane_open_ground(self):
        xy = np.column_stack((np.arange(6), np.zeros(6)))
        heights = np.array([3010, 3010, 3010, 2220, 3720, 3070])
        source = SimpleNamespace(
            lon=121.28,
            lat=24.17,
            metres=np.array([101500, 111000]),
            datum=3000,
            covered_height=lambda rows: heights[rows[:, 0].astype(int)] - 3000,
        )
        atlas = SimpleNamespace(native_mask=lambda lat, lon, taxon: lon < 4.5)
        cover = SimpleNamespace(
            atlas=atlas,
            source=source,
            coordinates=lambda rows: rows.T,
            land_cells=lambda rows, **options: (
                np.array([30, 10, 60, 20, 20, 20]),
                np.full(6, 283),
            ),
        )
        stand = yushan_cane.CaneStand(cover, {}, np.array([0, 0, 1.65]), 2063)
        sites, density, scale = stand.site_fields(xy)
        np.testing.assert_array_equal(sites, [0])
        self.assertGreater(density[0], 0.15)
        self.assertLess(
            scale[0] * max(v[:, 2].max() for v, _ in cane.clump(0, 2).values()), 0.60
        )

    def test_leaf_area_and_filtered_coverage_transfer_together(self):
        optical_areas = []
        triangles = []
        for detail in range(3):
            optical = 0.0
            mesh = cane.clump(1, detail)
            for material in (cane.LEAVES, cane.CURED):
                vertices, faces = mesh[material]
                p, q, r = vertices[faces].transpose(1, 0, 2)
                optical += np.abs(np.cross(q - p, r - p)[:, 2]).sum() / 2
            optical_areas.append(optical)
            triangles.append(sum(len(faces) for _, faces in mesh.values()))
        self.assertLess(triangles[0], triangles[2] / 3)
        self.assertTrue(np.all(0.65 < np.array(optical_areas) / optical_areas[2]))
        share = yushan_cane.geometry_share(np.array([1, 40, 85]))
        residual = yushan_cane.unresolved_canopy(0.65, 1, share)
        self.assertEqual(residual[0], 0)
        self.assertTrue(np.all(np.diff(residual) > 0))
