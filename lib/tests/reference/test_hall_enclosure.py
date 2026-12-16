"""Station shaft contacts must survive the actual paving and guard geometry."""

import unittest
from itertools import pairwise
from types import SimpleNamespace

import shapely
from outshine.architecture.buildings.enclosure_contacts import (
    retained_walk_clearance,
    verified_enclosure,
)
from outshine.architecture.buildings.hall_enclosure import (
    draw_enclosure,
    passage_lights,
    shaft_sides,
)
from outshine.architecture.buildings.station_flights import station_flight
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.materials.palette import TUNNEL_LIGHT_LENS


class HallEnclosure(unittest.TestCase):
    def setUp(self):
        self.stair = station_flight(shapely.LineString([(0, 0), (9.5, 0)]), 0, 4)
        self.transfer = SimpleNamespace(stair=self.stair, openings=())
        self.floor = shapely.box(-5, -0.9, 0, 0.9)
        self.hall = SimpleNamespace(
            elevation=0, ceiling=3, footprint=shapely.box(-8, -2, -5, 2)
        )
        self.platform = SimpleNamespace(footprint=shapely.box(3.5, -4, 14, 4))

    def pavement(self, width=4, gap=None):
        meshes = MeshBuffers()
        area = self.platform.footprint.intersection(shapely.box(0, -width, 14, width))
        area = area.difference(self.stair.footprint)
        if gap is not None:
            area = area.difference(gap)
        add_polygon_cap(meshes, "paving", area, lambda xy: 4.0)
        meshes.pack()
        return meshes["paving"]

    def draw(self, sides, pavement):
        return draw_enclosure(self.transfer, self.floor, self.hall, sides, pavement)

    def test_final_lamp_tracks_the_stair_after_clipping_at_the_hall(self):
        for length in (1.25, 2.4, 2.41, 5, 7.8, 64.27):
            floor = shapely.box(-length, -0.9, 0, 0.9)
            axis = shapely.LineString([(-length - 5, 0), (0, 0)])
            lights = passage_lights(axis, floor, 2.5)
            self.assertAlmostEqual(lights[-1].position[0], -0.4)
            self.assertLessEqual(lights[0].position[0] + length, 2.0)
            for a, b in pairwise(lights):
                self.assertLessEqual(b.position[0] - a.position[0], 4 + 1e-9)
            for light in lights:
                for x, y, _ in light.roof_seat:
                    self.assertTrue(floor.contains(shapely.Point(x, y)))

    def test_only_the_final_clipped_span_gets_a_stair_lamp(self):
        floor = shapely.union_all(
            [shapely.box(-8, -1, -4, 1), shapely.box(-2, -1, 0, 1)]
        )
        axis = shapely.LineString([(-10, 0), (0, 0)])
        lights = passage_lights(axis, floor, 2.5)
        centres = sorted(light.position[0] for light in lights)
        self.assertEqual(len(centres), 2)
        self.assertAlmostEqual(centres[0], -6)
        self.assertAlmostEqual(centres[1], -0.4)

    def test_recessed_lenses_complete_the_ceiling_at_clear_height(self):
        pavement = self.pavement()
        sides = shaft_sides(self.stair, self.platform, pavement)
        axis = shapely.LineString([(-8, 0), (0, 0)])
        lights = passage_lights(axis, self.floor, 2.5)
        self.assertEqual(len(lights), 2)
        parts = draw_enclosure(
            self.transfer, self.floor, self.hall, sides, pavement, lights
        )

        def checked():
            return verified_enclosure(
                parts, self.floor, 2.5, self.stair, sides, self.platform, lights
            )

        self.assertTrue(checked())
        original = lights
        lights = (lights[0], lights[0])
        self.assertFalse(checked())
        lights = original
        parts[TUNNEL_LIGHT_LENS][0][:, 2] -= 0.01
        self.assertFalse(checked())
        del parts[TUNNEL_LIGHT_LENS]
        self.assertFalse(checked())

    def test_clip_at_platform_boundary_and_check_each_emitted_surface(self):
        pavement = self.pavement()
        sides = shaft_sides(self.stair, self.platform, pavement)
        for side in sides:
            self.assertAlmostEqual(side.crest[:, :, 0].min(), 3.5)
            self.assertAlmostEqual(side.crest[:, :, 0].max(), 9.5)
        parts = self.draw(sides, pavement)

        def checked():
            return verified_enclosure(
                parts, self.floor, 2.5, self.stair, sides, self.platform
            )

        self.assertTrue(checked())
        self.assertFalse(
            verified_enclosure(
                parts, self.floor, 2.5, self.stair, sides[:1], self.platform
            )
        )
        for name in ("station passage ceiling", "station wall panel", "painted iron"):
            surface = parts.pop(name)
            self.assertFalse(checked())
            parts[name] = surface
        v, f = parts["painted iron"]
        # Keep all posts. Delete only one part of the continuous handrail.
        edges = v[f]
        remove = (edges[:, :, 2].min(axis=1) > 4.9) & (edges[:, :, 0].min(axis=1) < 4)
        parts["painted iron"] = v, f[~remove]
        self.assertFalse(checked())

    def test_missing_lip_and_unsupported_post_cannot_be_filled_by_extrapolation(self):
        gap = self.pavement(gap=shapely.box(5, 0.8, 5.3, 1.3))
        self.assertIsNone(shaft_sides(self.stair, self.platform, gap))
        narrow = self.pavement(width=0.95)
        sides = shaft_sides(self.stair, self.platform, narrow)
        self.assertIsNotNone(sides)
        self.assertIsNone(self.draw(sides, narrow))

    def test_retained_walk_cannot_be_sealed_from_the_side(self):
        pavement = self.pavement()
        sides = shaft_sides(self.stair, self.platform, pavement)
        parts = self.draw(sides, pavement)
        walk = MeshBuffers()
        add_polygon_cap(walk, "sidewalk", shapely.box(4, 0.5, 5, 1.5), lambda xy: 2.0)
        walk.pack()
        spans = {"sidewalk": (slice(None),)}
        self.assertFalse(retained_walk_clearance(parts, walk, spans))
        walk["sidewalk"][0][:, 2] = -3.0
        self.assertTrue(retained_walk_clearance(parts, walk, spans))

    def test_low_edges_do_not_require_a_guard(self):
        self.platform.footprint = shapely.box(8.5, -4, 14, 4)
        pavement = self.pavement()
        sides = shaft_sides(self.stair, self.platform, pavement)
        parts = self.draw(sides, pavement)
        self.assertNotIn("painted iron", parts)
        self.assertTrue(
            verified_enclosure(parts, self.floor, 2.5, self.stair, sides, self.platform)
        )
