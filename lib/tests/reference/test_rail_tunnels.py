import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.rail_approaches import MAXIMUM_RAIL_GRADE
from outshine.transport.rail_routes import surface_rail_courses
from outshine.transport.rail_tunnels import RAIL_BORE_CLEARANCE_M
from outshine.transport.route_graph import route_graph
from outshine.world.mesh import assemble
from outshine.world.scene import support_height

from lib.tests.reference.test_pedestrian_tunnels import metric
from lib.tests.reference.test_route_graph import WEST, layer, way


class RailTunnelTest(unittest.TestCase):
    def _scene(self, tracks, peak):
        rail = {"class": "rail", "subclass": "rail"}
        tunnel = {"brunnel": "tunnel", "layer": -1}
        ways = []
        for i, y in enumerate(tracks):
            ways.extend(
                [
                    way(1 + 3 * i, [(9, y), (31, y)], rail),
                    way(2 + 3 * i, [(31, y), (97, y)], rail | tunnel),
                    way(3 + 3 * i, [(97, y), (119, y)], rail),
                ]
            )
        ways.append(way(7, [(64, 10), (64, 118)], {"class": "secondary"}))
        graph = route_graph({WEST: layer(*ways, extent=128)})
        courses = tuple(surface_rail_courses(graph, metric))
        return SimpleNamespace(
            height=lambda xy: peak * np.maximum(0, 1 - np.abs(xy[:, 0]) / 29),
            metric=metric,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            features=[
                (
                    "transportation",
                    shapely.LineString(
                        (np.asarray(entry["geometry"]["coordinates"]) - 64) * [1, -1]
                    ),
                    entry["properties"],
                )
                for entry in ways
            ],
        )

    def test_parallel_bores_connect_their_own_rail_approaches_under_a_road(self):
        meshes = assemble(self._scene((60, 68), 8), 61)
        first, second = meshes.rail_tunnels
        self.assertFalse(first.bore.footprint.intersects(second.bore.footprint))
        self.assertFalse(first.replaced_formations & second.replaced_formations)
        floor = indexed_surface_elevations(meshes["rail ballast"])
        x = np.linspace(-54, 54, 217)
        for y in (-4, 4):
            z = floor(np.column_stack((x, np.full_like(x, y))))
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z)).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
            )
            top = support_height(meshes["bridge deck"], (0, y)).min()
            self.assertAlmostEqual(top - z[len(x) // 2], RAIL_BORE_CLEARANCE_M)
            self.assertGreater(support_height(meshes["road"], (0, y)).min(), top)
            for head in (-0.75, 0.75):
                self.assertTrue(support_height(meshes["rail head"], (0, y + head)).size)

    def test_cover_fit_preserves_rail_ties_when_the_hill_is_too_low(self):
        meshes = assemble(self._scene((60,), 3), 61)
        [tunnel] = meshes.rail_tunnels
        self.assertGreater(np.max(abs(tunnel.bore.lift.displacement)), 1.0)
        z = tunnel.bore.points
        np.testing.assert_allclose(z[[0, -1], :, 2], 0.18, atol=1e-6)
        roof = support_height(meshes["bridge deck"], (0, 4)).min()
        floor = support_height(meshes["rail ballast"], (0, 4)).min()
        self.assertAlmostEqual(roof - floor, RAIL_BORE_CLEARANCE_M)
        road = support_height(meshes["road"], (0, 4)).min()
        self.assertGreater(road, roof)
        self.assertGreater(road, 3.0)

    def test_parallel_bores_share_one_terrain_fit_beneath_the_same_road(self):
        meshes = assemble(self._scene((60, 68), 3), 61)
        first, second = meshes.rail_tunnels
        self.assertFalse(first.bore.footprint.intersects(second.bore.footprint))
        self.assertEqual(sum(t.bore.lift is not None for t in meshes.rail_tunnels), 1)
        ballast = indexed_surface_elevations(meshes["rail ballast"])
        road = indexed_surface_elevations(meshes["road"])
        roof = indexed_surface_elevations(meshes["bridge deck"])
        x = np.linspace(-54, 54, 217)
        for y in (-4, 4):
            xy = np.column_stack((x, np.full_like(x, y)))
            floor = ballast(xy)
            self.assertTrue(np.isfinite(floor).all())
            np.testing.assert_allclose(floor[[0, -1]], 0.18, atol=1e-6)
            self.assertLessEqual(
                np.abs(np.diff(floor)).max() / 0.5, MAXIMUM_RAIL_GRADE + 1e-6
            )
            centre = xy[len(x) // 2 : len(x) // 2 + 1]
            np.testing.assert_allclose(
                roof(centre) - ballast(centre), RAIL_BORE_CLEARANCE_M, atol=1e-6
            )
            self.assertGreaterEqual(
                float((road(centre) - roof(centre))[0]), 0.30 - 1e-6
            )
