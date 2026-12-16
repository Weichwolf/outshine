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
from outshine.world.architecture_lights import architecture_spotlights
from outshine.world.mesh import assemble

from .test_platform_passages import scene
from .test_platform_underpass import station

FRAME = LocalMetricFrame(0, 0, 400, (111000, 111000))


class StationLightingTest(unittest.TestCase):
    def test_underpass_uses_the_height_above_its_own_floor(self):
        architecture = assemble(station(), 50).architecture
        room = architecture.platform_underpass
        lights = architecture_spotlights(FRAME, architecture)
        self.assertTrue(lights)
        for light, fixture in zip(lights, room.luminaires, strict=True):
            np.testing.assert_allclose(
                light.position(FRAME), fixture.position, atol=1e-8
            )
            height = light.elevation_m - FRAME.datum - room.floor
            self.assertAlmostEqual(light.intensity_cd / height**2, DIRECT_TARGET_LUX)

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
