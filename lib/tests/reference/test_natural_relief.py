from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.natural_relief import (
    BEACH_RELIEF,
    natural_surface_relief,
    relief_reaches,
)


def plane(left, bottom, right, top):
    xy = np.array([[left, bottom], [right, bottom], [right, top], [left, top]])
    return np.column_stack((xy, 0.14 * xy[:, 0])), np.array([[0, 1, 2], [0, 2, 3]])


class NaturalReliefTest(TestCase):
    def setUp(self):
        self.source = SimpleNamespace(
            lon=55.827, lat=-4.37, datum=6.0, metres=np.array([110999.0, 110585.0])
        )
        self.ground = plane(-13, -14, 13, 14)
        self.path = plane(-0.85, -14, 0.85, 14)

    def test_preserves_fit_at_the_path_and_pins_the_world_lattice(self):
        source = self.source
        params = (844, 1.65, 2699, BEACH_RELIEF)
        scene = natural_surface_relief(
            self.ground,
            source,
            np.zeros(2),
            *params,
            reserve=self.path,
        )
        before = indexed_surface_elevations(self.ground)
        after = indexed_surface_elevations(scene)
        stations = np.column_stack((np.zeros(29), np.linspace(-13.7, 13.7, 29)))
        np.testing.assert_allclose(after(stations), before(stations), atol=1e-6)
        patches = np.stack(
            np.meshgrid(np.linspace(2.6, 8.5, 21), np.linspace(-4, 5, 23)), axis=-1
        )
        xy = patches.reshape(-1, 2)
        self.assertGreater(np.ptp(after(xy) - before(xy)), 0.08)

        shift = np.array([3.7, -8.1])
        moved = SimpleNamespace(**vars(source))
        moved.lon, moved.lat = (source.lon, source.lat) + shift / source.metres
        shift_xyz = np.r_[shift, 0]
        shifted = natural_surface_relief(
            (self.ground[0] - shift_xyz, self.ground[1]),
            moved,
            -shift,
            *params,
            reserve=(self.path[0] - shift_xyz, self.path[1]),
        )
        repeat = indexed_surface_elevations(shifted)
        np.testing.assert_allclose(after(xy), repeat(xy - shift), atol=1e-5)

    def test_keeps_the_habitat_edge_and_uses_fewer_triangles_from_the_air(self):
        water_bank = shapely.box(-13, -14, 11, 14)
        near = natural_surface_relief(
            self.ground,
            self.source,
            np.zeros(2),
            844,
            1.65,
            2699,
            BEACH_RELIEF,
            habitat=water_bank,
        )
        aerial = natural_surface_relief(
            self.ground,
            self.source,
            np.zeros(2),
            844,
            85,
            2699,
            BEACH_RELIEF,
            habitat=water_bank,
        )
        self.assertEqual(relief_reaches(BEACH_RELIEF, 844, 85), ())
        self.assertGreater(len(near[1]), len(aerial[1]))
        boundary = np.column_stack((np.full(21, 11.0), np.linspace(-13.7, 13.7, 21)))
        unmodified = indexed_surface_elevations(self.ground)(boundary)
        for mesh in (near, aerial):
            np.testing.assert_allclose(
                indexed_surface_elevations(mesh)(boundary), unmodified, atol=1e-6
            )
