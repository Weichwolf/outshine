import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.cable_stayed_bridges import (
    cable_stayed_design,
    concrete_start_approach,
    draw_cable_stayed,
)


class CableStayedBridgeTest(unittest.TestCase):
    def test_axis_only_approach_requires_both_mapped_carriageways(self):
        design = cable_stayed_design(
            {
                "axis_lon_lat": [[0, 0], [0.75, 0]],
                "spans_m": [160, 430, 160],
                "tower_top_elevation_m": 150,
                "tower_width_m": 5.4,
                "deck_width_m": 32.83,
                "deck_panel_m": 8.7,
                "stay_radius_m": 0.12,
                "stay_count": 176,
                "start_approach_m": 70,
            }
        )
        width = design.deck_width / 2
        outline = shapely.box(0, -width, 750, width)
        roads = [shapely.LineString([(-75, y), (45, y)]) for y in (-8, 8)]
        metric = lambda lon, lat: 1000 * np.column_stack((lon, lat))
        self.assertIsNone(concrete_start_approach(design, outline, metric, roads[:1]))
        area, _ = concrete_start_approach(design, outline, metric, roads)
        self.assertEqual(area.area, 70 * design.deck_width)
        self.assertAlmostEqual(area.intersection(outline).length, design.deck_width)
        self.assertTrue(area.covers(shapely.Point(-70, 8)))

    def test_fans_join_the_two_towers_to_both_sides_of_the_deck(self):
        design = cable_stayed_design(
            {
                "axis_lon_lat": [[0, 0], [0.75, 0]],
                "spans_m": [160, 430, 160],
                "tower_top_elevation_m": 150,
                "tower_width_m": 5.4,
                "deck_width_m": 32.83,
                "deck_panel_m": 8.7,
                "stay_radius_m": 0.12,
                "stay_count": 176,
            }
        )
        half_width = design.deck_width / 2
        along = np.array([0.81902944, 0.57375150])
        along /= np.linalg.norm(along)
        across = along[::-1] * [-1, 1]
        frame = np.stack((along, across))
        origin = np.array([302.93, -734.4])
        span = shapely.Polygon(
            np.array(
                [
                    [0, -half_width],
                    [750, -half_width],
                    [750, half_width],
                    [0, half_width],
                ]
            )
            @ frame
            + origin
        )
        source = SimpleNamespace(
            datum=0,
            metric=lambda lon, lat: 1000 * np.column_stack((lon, lat)) @ frame + origin,
        )
        upper = SimpleNamespace(
            footprint=span,
            deck_grade=None,
            stayed_spans=((design, span),),
            height=lambda points: np.full(len(np.atleast_2d(points)), 72.0),
            soffit=lambda points: np.full(len(np.atleast_2d(points)), 71.0),
        )
        lower = SimpleNamespace(
            height=lambda points: np.full(len(points), 65.0),
            soffit=lambda points: np.full(len(points), 64.0),
        )
        pieces = []
        target = SimpleNamespace(add=lambda *args: pieces.append(args))
        draw_cable_stayed(
            target,
            upper,
            lower,
            shapely.box(*span.buffer(30).bounds),
            source,
            lambda points: np.full(len(points), -5.0),
        )

        cables = (
            np.asarray(
                [
                    vertices
                    for material, vertices, faces in pieces
                    if material == "bridge stay jacket"
                    and len(vertices) == len(faces) == 16
                ]
            )
            .reshape(-1, 2, 8, 3)
            .mean(axis=2)
        )
        self.assertEqual(len(cables), 176)
        np.testing.assert_allclose(cables[:, 0, 2], 71.68)
        local = (cables[:, :, :2] - origin) @ frame.T
        stations, counts = np.unique(np.round(local[:, 1, 0], 6), return_counts=True)
        np.testing.assert_allclose(stations, [160, 590])
        np.testing.assert_array_equal(counts, [88, 88])
        self.assertTrue((abs(local[:, :, 1]) > half_width).all())

        legs = [
            vertices
            for material, vertices, _ in pieces
            if material == "bridge structural concrete" and vertices[:, 2].max() == 150
        ]
        self.assertEqual(len(legs), 4)
        for leg in legs:
            self.assertAlmostEqual(leg[:, 2].min(), -8)
            self.assertGreater(abs((leg[:, :2] - origin) @ across).min(), half_width)

        lengths = {}
        for material, vertices, _ in pieces:
            if np.isclose(vertices[:, 2].max(), 71) and np.isclose(
                vertices[:, 2].min(), 65
            ):
                edge = vertices[: len(vertices) // 2, :2]
                lengths[material] = (
                    lengths.get(material, 0) + shapely.LineString(edge).length
                )
        self.assertAlmostEqual(lengths["painted bridge steel"], 2 * 430)
        self.assertAlmostEqual(lengths["bridge structural concrete"], 4 * 160)
