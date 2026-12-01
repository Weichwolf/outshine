import json
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.suspension_bridges import (
    draw_suspension,
    suspension_designs_by_outline,
    suspension_frame,
)
from outshine.architecture.transport.viaduct_excavation import viaduct_excavation
from outshine.architecture.transport.viaducts import (
    VEHICLE_CLEARANCE_M,
    draw_viaduct,
    local_viaducts,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.lattice import lattice
from outshine.world.road_terrain import metres_at
from outshine.world.scene import support_height


class SuspensionBridgeTest(unittest.TestCase):
    def setUp(self):
        path = (
            Path(__file__).parents[1]
            / "fixtures/infrastructure/tsing-ma-suspension.json"
        )
        fixture = json.loads(path.read_text())
        self.profiled = {
            key: replace(design, grade_control=None)
            for key, design in suspension_designs_by_outline(
                fixture["suspension_designs"]
            ).items()
        }
        self.designs = {
            key: replace(design, deck_controls=())
            for key, design in self.profiled.items()
        }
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

    def decks(
        self,
        source,
        extent,
        vessels,
        *,
        approach=False,
        designs=None,
        wet=True,
        trim_road=0.0,
        linked=False,
    ):
        frame = suspension_frame(self.design, source)
        stops = frame.stations[[0, -1]]

        def outline(identifier, interval, layer=2):
            left, right = frame.xy(interval, -16), frame.xy(interval[::-1], 16)
            return (
                "transportation",
                shapely.Polygon(np.vstack((left, right))),
                {
                    "class": "bridge",
                    "layer": layer,
                    "brunnel": "bridge",
                    "id": identifier,
                },
            )

        existing = outline(self.outline_id, stops)
        features = [existing]
        if wet:
            features.append(("water", existing[1] if approach else extent, {}))
        if approach:
            stops[0] -= 300.0
            concrete = self.design.concrete_approaches[0]
            features.append(outline(concrete.outline_id, np.array([stops[0], 0.0])))
        if linked:
            identifier, layer = self.design.connected_decks[0]
            end = stops[0] - 120.0
            features.append(outline(identifier, np.array([end, stops[0]]), layer))
            stops[0] = end
        route_stops = stops + [trim_road, 0.0]
        for layer in (2, 3):
            for across in (-6, 6):
                axis = shapely.LineString(frame.xy(route_stops, across))
                features.append(
                    (
                        "transportation",
                        axis,
                        {
                            "class": "motorway",
                            "layer": layer,
                            "brunnel": "bridge",
                            "oneway": 1,
                            "lanes": "2",
                        },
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
            suspension_designs=designs or self.designs,
            datum=source.datum,
            project=source.metric,
        )

    def test_prescribed_approach_height_does_not_follow_local_relief(self):
        ferry, inland = np.asarray(self.profiled[self.outline_id].deck_controls)
        for point, datum, natural in ((ferry, 3.0, 0.0), (inland, 58.0, 63.0)):
            source = self.crop_source(point[:2], datum)
            source.covered_height = lambda xy, z=natural - datum: np.full(len(xy), z)
            domain = shapely.box(-75, -75, 75, 75)
            # Dry elevated land stays outside the observed ferry opening.
            lower, upper = self.decks(
                source,
                domain,
                natural == 0,
                approach=True,
                designs=self.profiled,
                wet=natural == 0,
            )
            self.assertTrue(lower.prescribed_profile)
            self.assertAlmostEqual(lower.height([0, 0]) + datum, point[2])
            self.assertAlmostEqual(
                upper.height([0, 0]) - lower.height([0, 0]), upper.stack_spacing
            )

    def test_excavation_follows_the_intersection_with_each_terrain_triangle(self):
        extent = shapely.box(0, 0, 2, 2)
        deck = SimpleNamespace(footprint=extent, height=lambda xy: np.zeros(len(xy)))
        vertices = np.array([[0, 0, -1], [2, 0, 1], [2, 2, 1], [0, 2, -1]], dtype=float)
        triangles = np.array([[0, 1, 2], [0, 2, 3]])
        cut = viaduct_excavation(
            deck, vertices, triangles, extent, shapely.box(1, 1, 2, 2)
        )
        self.assertAlmostEqual(cut.area, 1.0)
        self.assertTrue(cut.covers(shapely.Point(1.5, 0.5)))
        self.assertFalse(cut.intersects(shapely.Point(0.5, 0.5)))

    def test_concrete_approach_reuses_both_deck_levels_in_a_dry_crop(self):
        origin = np.array(self.design.anchors[0][:2])
        domain = shapely.box(-80, -80, 80, 80)
        for offset, datum in ((0, 0), (-170, 17)):
            source = self.crop_source(
                origin + self.frame.along * offset / self.scale, datum
            )
            lower, upper = self.decks(source, domain, False, approach=True)
            self.assertEqual((lower.outline_layer, upper.outline_layer), (2, 3))
            self.assertFalse(lower.concrete_approach.is_empty)
            self.assertTrue(lower.footprint.covers(shapely.Point(0, 0)))
            self.assertAlmostEqual(lower.elevation + datum, 63.15)
            self.assertAlmostEqual(
                upper.elevation - lower.elevation, upper.stack_spacing
            )
            if offset == 0:
                self.assertGreater(upper.footprint.area, upper.concrete_approach.area)
                meshes = MeshBuffers()
                draw_viaduct(
                    meshes, upper, source.covered_height, extent=domain, lower=lower
                )
                vertices = np.asarray(meshes["bridge deck"][0])
                self.assertTrue(np.any(vertices[:, 2] == lower.elevation))
            else:
                self.assertTrue(upper.footprint.equals(upper.concrete_approach))

    def test_concrete_approach_markings_keep_phase_when_source_is_clipped(self):
        source = self.crop_source(np.asarray(self.design.paint_origin), 0.0)
        domain = shapely.box(-50, -50, 50, 50)
        _, before = self.decks(source, domain, False, approach=True)
        _, clipped = self.decks(source, domain, False, approach=True, trim_road=6.5)
        overlap = domain.buffer(-15)
        a = before.road_paint.intersection(overlap)
        b = clipped.road_paint.intersection(overlap)
        self.assertGreater(a.area, 1.0)
        self.assertLess(a.symmetric_difference(b).area, 1e-6)

    def test_concrete_pier_remains_grounded_across_the_crop_boundary(self):
        origin = np.asarray(self.design.paint_origin)
        source = self.crop_source(origin, 0.0)
        domain = shapely.box(0.75, -30, 30, 30)
        lower, _ = self.decks(source, domain, False, approach=True)
        source.height = source.covered_height
        vertices, quads = lattice(
            [-10, 1.2, 10], [-10, 0.3, 10], [[0, 0, 0], [0, -2, 0], [0, 0, 0]]
        )
        ground = BridgeGround(source, vertices, quads)
        meshes = MeshBuffers()
        draw_viaduct(
            meshes, lower, ground.height, extent=domain, ground_minimum=ground.minimum
        )

        lowest = support_height(meshes["bridge deck"], (1.2, 0.3)).min()
        self.assertAlmostEqual(lowest, -2.20)
        self.assertEqual(support_height(meshes["bridge deck"], (0, 0)).size, 0)

    def test_connected_deck_keeps_both_route_levels_across_different_outline_layers(
        self,
    ):
        west = np.asarray(self.design.anchors[0][:2])
        source = self.crop_source(west - 300 * self.frame.along / self.scale, 0.0)
        domain = shapely.box(-40, -40, 40, 40)
        lower, upper = self.decks(source, domain, False, approach=True, linked=True)
        self.assertEqual((lower.outline_layer, upper.outline_layer), (2, 3))
        cuts = np.outer([-8, 8], self.frame.along) + 6.0 * self.frame.across
        self.assertTrue(lower.concrete_approach.covers(shapely.Point(cuts[1])))
        self.assertFalse(lower.concrete_approach.covers(shapely.Point(cuts[0])))

        meshes = MeshBuffers()
        for deck in (lower, upper):
            draw_viaduct(
                meshes, deck, source.covered_height, extent=domain, lower=lower
            )
        for xy in cuts:
            visible = np.unique(support_height(meshes["road"], xy).round(6))
            np.testing.assert_allclose(visible, [lower.height(xy), upper.height(xy)])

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
            meshes = MeshBuffers()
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
        meshes = MeshBuffers()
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
        meshes = MeshBuffers()
        draw_suspension(meshes, upper, source, extent, VEHICLE_CLEARANCE_M)
        concrete = np.asarray(meshes["bridge deck"][0])
        cables = np.asarray(meshes["bridge metal"][0])
        self.assertFalse(
            upper.footprint.intersects(shapely.MultiPoint(concrete[:, :2]))
        )
        self.assertLessEqual(concrete[:, 2].min(), 0)
        self.assertGreater(concrete[:, 2].max(), elevation)
        self.assertLess(abs(cables[:, 2] - elevation).min(), 0.01)
