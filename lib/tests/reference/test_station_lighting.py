"""Compare emitted spotlights with the station walking surfaces below them."""

import unittest
from itertools import pairwise
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.station_lighting import (
    DIRECT_TARGET_LUX,
    MAXIMUM_INTENSITY_CD,
    passage_luminaires,
)
from outshine.architecture.transport.tunnel_lighting import PEDESTRIAN_LUMINAIRE_CD
from outshine.geometry.geodesy import LocalMetricFrame
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.world.architecture_lights import architecture_spotlights
from outshine.world.mesh import assemble

from .test_platform_passages import scene
from .test_platform_underpass import station

FRAME = LocalMetricFrame(0, 0, 400, (111000, 111000))


class StationLightingTest(unittest.TestCase):
    def test_underpass_uses_the_height_above_its_own_floor(self):
        architecture = assemble(station(), 50).architecture
        room = architecture.platform_underpass
        lights = [
            light
            for light in architecture_spotlights(FRAME, architecture)
            if light.pitch_deg == -90
        ]
        self.assertTrue(lights)
        for light, fixture in zip(lights, room.luminaires, strict=True):
            np.testing.assert_allclose(
                light.position(FRAME), fixture.position, atol=1e-8
            )
            height = light.elevation_m - FRAME.datum - room.floor
            self.assertAlmostEqual(light.intensity_cd / height**2, DIRECT_TARGET_LUX)

    def test_post_lights_reach_both_flights_from_fitted_guards(self):
        world = assemble(station(), 50)
        room = world.architecture.platform_underpass
        all_lights = architecture_spotlights(FRAME, world.architecture)
        lights = [light for light in all_lights if light.pitch_deg != -90]
        vertices, faces = world[TUNNEL_LIGHT_LENS]
        self.assertEqual(len(faces), 2 * (len(room.luminaires) + len(lights)))
        posts, _ = world["painted iron"]
        for light, placed in zip(lights, room.stair_lights, strict=True):
            mount = np.asarray(placed.fixture.mount)
            # The metal upright extends above the housing at this location.
            corners = posts[
                (np.linalg.norm(posts[:, :2] - mount[:2], axis=1) < 0.06)
                & (posts[:, 2] > mount[2])
            ]
            self.assertGreaterEqual(len(corners), 4)
            self.assertTrue(
                shapely.MultiPoint(corners[:, :2]).convex_hull.contains(
                    shapely.Point(mount[:2])
                )
            )
            position = np.asarray(light.position(FRAME))
            inward = position - mount
            self.assertGreater(inward[:2] @ light.direction[:2], 0)
            # The lens covers the emitter and faces down.
            lens = vertices[faces]
            overhead = np.isclose(lens[:, :, 2], position[2] + 0.007).all(axis=1)
            a, b, c = lens[overhead].transpose(1, 0, 2)
            self.assertTrue((np.cross(b - a, c - a)[:, 2] < 0).all())
            self.assertTrue(
                shapely.union_all(shapely.polygons(lens[overhead, :, :2])).covers(
                    shapely.Point(position[:2])
                )
            )
        for stair in room.stairs:
            centres = stair.sections.mean(axis=1)
            h = stair.heights
            treads = np.c_[(centres[:-1] + centres[1:]) / 2, h]
            rising = np.diff(h) > 0
            risers = np.c_[centres[1:-1], (h[1:] + h[:-1]) / 2][rising]
            downhill = (centres[:-2] - centres[2:])[rising]
            # A beam from behind a riser cannot light its visible face.
            samples = np.vstack((treads, risers))
            normals = np.vstack(
                (
                    np.tile([0, 0, 1], (len(treads), 1)),
                    np.c_[downhill, np.zeros(len(risers))],
                )
            )
            reached = np.zeros(len(samples), dtype=bool)
            # The approach light also reaches the foot of the flight.
            for light in all_lights:
                rays = samples - light.position(FRAME)
                distance = np.linalg.norm(rays, axis=1)
                reached |= (
                    (distance < light.reach_m)
                    & (rays @ light.direction > distance * light.beam_cosines[0])
                    & ((rays * normals).sum(axis=1) < 0)
                )
            self.assertTrue(reached.all())

    def test_descending_stair_uses_individual_treads_and_sloping_exit(self):
        architecture = scene(outlet="yes").architecture
        (passage,) = architecture.platform_passages
        tunnel = passage.tunnel
        stair = tunnel.flight
        lights = architecture_spotlights(FRAME, architecture)
        tested = set()
        for light in lights:
            x, y, z = light.position(FRAME)
            for i, (a, b) in enumerate(pairwise(stair.sections)):
                if shapely.Polygon(np.vstack((a, b[::-1]))).contains(
                    shapely.Point(x, y)
                ):
                    height = z - stair.heights[i]
                    self.assertAlmostEqual(
                        light.intensity_cd / height**2, DIRECT_TARGET_LUX
                    )
                    tested.add(i)
        self.assertGreaterEqual(len(tested), 2)
        # The exterior tunnel slopes but its roof follows the floor.
        exit_lights = lights[-len(tunnel.luminaires) :]
        self.assertGreater(np.ptp([light.elevation_m for light in exit_lights]), 0.5)
        np.testing.assert_allclose(
            [light.intensity_cd for light in exit_lights], exit_lights[0].intensity_cd
        )

    def test_missing_floor_does_not_drive_the_lamp_to_the_cap(self):
        fixtures = tuple(SimpleNamespace(position=(0, 0, z)) for z in (12, 2.5))
        room = SimpleNamespace(
            luminaires=fixtures,
            floor=np.array([[-1, -1, 0], [1, -1, 0], [0, 1, 0]], float),
            faces=np.array([[0, 1, 2]]),
        )
        tall, normal = passage_luminaires(None, (room,), ())
        self.assertEqual(tall.intensity_cd, MAXIMUM_INTENSITY_CD)
        self.assertAlmostEqual(normal.intensity_cd, DIRECT_TARGET_LUX * 2.5**2)
        room.floor[:, 0] += 5
        for light in passage_luminaires(None, (room,), ()):
            self.assertEqual(light.intensity_cd, PEDESTRIAN_LUMINAIRE_CD)
