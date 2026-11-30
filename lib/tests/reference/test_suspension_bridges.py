import json
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.transport.suspension_bridges import (
    draw_suspension,
    suspension_designs_by_outline,
    suspension_frame,
)
from outshine.transport.viaducts import VEHICLE_CLEARANCE_M, local_viaducts
from outshine.world.mesh import Meshes
from outshine.world.road_terrain import metres_at


class SuspensionBridgeTest(unittest.TestCase):
    def setUp(self):
        path = (
            Path(__file__).parents[1]
            / "fixtures/infrastructure/tsing-ma-suspension.json"
        )
        fixture = json.loads(path.read_text())
        self.designs = suspension_designs_by_outline(fixture["suspension_designs"])
        ((self.outline_id, self.design),) = self.designs.items()
        lon, lat, _ = self.design.anchors[1]
        self.scale = metres_at(lat)
        self.center = np.array([lon, lat])
        self.source = self.crop_source(self.center, 0.0)
        self.frame = suspension_frame(self.design, self.source)
        np.testing.assert_allclose(
            np.diff(self.frame.stations),
            fixture["dimensions"]["documented_m"]["spans"],
            atol=0.05,
        )

    def crop_source(self, center, datum):
        return SimpleNamespace(
            metric=lambda lon, lat: (np.column_stack((lon, lat)) - center) * self.scale,
            datum=datum,
            covered_height=lambda xy: np.full(len(xy), -datum),
            suspension_designs=self.designs,
        )

    def decks(self, source, extent, vessels):
        frame = suspension_frame(self.design, source)
        stops = frame.stations[[0, -1]]
        edge_a, edge_b = frame.xy(stops, -16), frame.xy(stops[::-1], 16)
        outline = shapely.Polygon(np.concatenate((edge_a, edge_b)))
        features = [
            (
                "transportation",
                outline,
                {
                    "class": "bridge",
                    "layer": 2,
                    "brunnel": "bridge",
                    "id": self.outline_id,
                },
            ),
            ("water", extent, {}),
        ]
        for layer in (2, 3):
            for across in (-6, 6):
                axis = shapely.LineString(frame.xy(stops, across))
                features.append(
                    (
                        "transportation",
                        axis,
                        {"class": "motorway", "layer": layer, "brunnel": "bridge"},
                    )
                )
        if vessels:
            features.append(
                (
                    "transportation",
                    shapely.LineString([(0, -110), (0, 110)]),
                    {"class": "ferry"},
                )
            )
        return local_viaducts(
            features,
            extent,
            source.covered_height,
            suspension_designs=self.designs,
            datum=source.datum,
        )

    def test_soffit_is_shared_across_crops_and_only_upper_deck_gets_cables(self):
        mid = np.mean(self.frame.stations[1:3])
        center = self.center + self.frame.xy(mid) / self.scale
        for shift, datum, vessels in ((-40, 0, False), (32, 21, True)):
            source = self.crop_source(
                center + self.frame.along * shift / self.scale, datum
            )
            extent = shapely.box(-125, -125, 125, 125)
            lower, upper = self.decks(source, extent, vessels)
            expected = self.design.underside_elevation + 0.15
            self.assertAlmostEqual(lower.soffit(np.zeros(2)) + datum, expected)
            meshes = Meshes()
            draw_suspension(meshes, lower, source, extent, VEHICLE_CLEARANCE_M)
            draw_suspension(
                meshes,
                replace(upper, outline_id=self.outline_id + 10),
                source,
                extent,
                VEHICLE_CLEARANCE_M,
            )
            self.assertFalse(meshes)
            draw_suspension(meshes, upper, source, extent, VEHICLE_CLEARANCE_M)
            vertices, faces = meshes["bridge metal"]
            points = np.asarray(vertices)
            height = points[:, 2] + datum
            self.assertGreater(len(faces), 30)
            self.assertTrue(
                extent.buffer(1e-7).covers(shapely.MultiPoint(points[:, :2]))
            )
            self.assertTrue(
                np.any(np.isclose(height, 82 + self.design.cable_diameter / 2))
            )
            self.assertTrue(np.any(height < upper.elevation + datum))

    def test_tower_legs_clear_deck_and_reach_ground_and_saddles(self):
        extent = shapely.box(-100, -100, 100, 100)
        _, upper = self.decks(self.source, extent, False)
        meshes = Meshes()
        draw_suspension(meshes, upper, self.source, extent, VEHICLE_CLEARANCE_M)
        vertices, _ = meshes["bridge deck"]
        points = np.asarray(vertices)
        legs = points[points[:, 2] <= upper.elevation]
        self.assertGreaterEqual(len(legs), 8)
        self.assertGreater(np.min(abs(legs[:, :2] @ self.frame.across)), 16.0)
        self.assertLessEqual(points[:, 2].min(), 0)
        self.assertAlmostEqual(points[:, 2].max(), self.design.anchors[1][2])

    def test_backstay_ends_on_a_grounded_seat_outside_the_road(self):
        lon, lat, elevation = self.design.anchors[0]
        source = self.crop_source(np.array([lon, lat]), 0.0)
        extent = shapely.box(-100, -100, 100, 100)
        _, upper = self.decks(source, extent, False)
        meshes = Meshes()
        draw_suspension(meshes, upper, source, extent, VEHICLE_CLEARANCE_M)
        concrete = np.asarray(meshes["bridge deck"][0])
        cables = np.asarray(meshes["bridge metal"][0])
        self.assertFalse(
            upper.footprint.intersects(shapely.MultiPoint(concrete[:, :2]))
        )
        self.assertLessEqual(concrete[:, 2].min(), 0)
        self.assertGreater(concrete[:, 2].max(), elevation)
        self.assertLess(abs(cables[:, 2] - elevation).min(), 0.01)
