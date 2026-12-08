import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.rail_routes import surface_rail_lines
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.tram_rails import (
    RAIL_HEAD_RISE_M,
    RAIL_HEAD_SPACING_M,
)
from outshine.architecture.transport.tram_tunnels import (
    SHELL_CLEARANCE_M,
    TRAM_BODY_HEIGHT_M,
    TRAM_COLLECTOR_ENVELOPE_M,
    _fits_running_rails,
)
from outshine.architecture.transport.tunnel_lighting import MAX_SPACING_M
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble

from lib.tests.reference.test_pedestrian_tunnels import metric
from lib.tests.reference.test_route_graph import ROAD, WEST, layer, way


class TramTunnelTest(unittest.TestCase):
    def test_running_rails_require_continuous_support_on_both_sides(self):
        panels = [
            shapely.box(0, 0, 12, 6),
            shapely.box(0, 6, 5, 12),
            shapely.box(7, 6, 12, 12),
        ]
        triangles = shapely.get_parts(shapely.constrained_delaunay_triangles(panels))
        xy = shapely.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
        bore = SimpleNamespace(
            footprint=shapely.box(0, 0, 12, 12),
            points=np.column_stack((xy, np.zeros(len(xy)))),
            faces=np.arange(len(xy)).reshape(-1, 3),
        )
        self.assertFalse(
            _fits_running_rails(bore, (shapely.LineString([(1, 6), (11, 6)]),))
        )

    def test_running_rails_reject_a_steep_diagonal_on_a_level_shell_axis(self):
        bore = SimpleNamespace(
            footprint=shapely.box(0, 0, 12, 12),
            points=np.array([[0, 0, 0], [12, 0, 0], [12, 12, 1.5], [0, 12, 1.5]]),
            faces=np.array([[0, 1, 2], [0, 2, 3]]),
        )
        straight = shapely.LineString([(2, 6), (10, 6)])
        diagonal = shapely.LineString([(2, 2), (10, 10)])
        self.assertTrue(_fits_running_rails(bore, (straight,)))
        self.assertFalse(_fits_running_rails(bore, (diagonal,)))

    def test_two_tram_tracks_share_a_bore_and_rejoin_their_surface_rails(self):
        tram = {"class": "transit", "subclass": "tram"}
        buried = {"layer": -1, "brunnel": "tunnel"}
        ways = [
            way(
                i * 3 + j + 1,
                [(a, y), (b, y)],
                tram
                | ({"electrified": "rail"} if i else {})
                | (buried if j == 1 else {}),
            )
            for i, y in enumerate((63, 64))
            for j, (a, b) in enumerate(zip((1, 50, 78), (50, 78, 127), strict=True))
        ]
        ways.append(way(30, [(64, 16), (64, 112)], ROAD))
        graph = route_graph({WEST: layer(*ways, extent=128)})

        def project(lon, lat):
            return metric(lon, lat) * 4

        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            metric=project,
            transport_graph=graph,
            features=[
                (
                    "transportation",
                    shapely.LineString(
                        (np.asarray(row["geometry"]["coordinates"]) - 64) * [4, -4]
                    ),
                    row["properties"],
                )
                for row in ways
            ],
            street_tram_lines=tuple(
                surface_rail_lines(graph, project, kind="transit", mode="tram")
            ),
        )
        scene = assemble(source, 250)
        [tunnel] = scene.architecture.tram_tunnels
        self.assertEqual(len(tunnel.tracks), 2)
        bore = tunnel.bore
        self.assertEqual(bore.clearance, SHELL_CLEARANCE_M)
        self.assertTrue(scene.support.transport_openings.equals(bore.openings))
        self.assertFalse(
            bore.openings.intersects(shapely.LineString([(0, -100), (0, 100)]))
        )
        guards = np.asarray(scene["painted iron"][0])
        portal_x = bore.points[list(bore.covered), :, 0].mean(axis=1)
        self.assertTrue(np.any(guards[:, 0] < portal_x[0]))
        self.assertTrue(np.any(guards[:, 0] > portal_x[1]))
        self.assertFalse(shapely.intersects_xy(bore.footprint, *guards[:, :2].T).any())
        heads = indexed_surface_elevations(scene["rail head"])
        floor = indexed_surface_elevations((bore.points.reshape(-1, 3), bore.faces))
        soffit = indexed_surface_elevations(scene["bridge deck"])
        bulbs = np.asarray([light.position for light in tunnel.luminaires])
        self.assertGreaterEqual(len(bulbs), 2)
        self.assertLessEqual(
            max(np.linalg.norm(np.diff(bulbs[:, :2], axis=0), axis=1)), MAX_SPACING_M
        )
        self.assertTrue(np.all(bulbs[:, 2] < soffit(bulbs[:, :2])))
        self.assertEqual(len(scene[TUNNEL_LIGHT_LENS][1]), 2 * len(bulbs))
        self.assertEqual(len(tunnel.overhead_tracks), 1)
        [overhead] = tunnel.overhead_tracks
        conductor, _ = scene["conductor rail"]
        conductor = np.asarray(conductor)
        self.assertTrue(np.allclose(conductor[:, 1], overhead.coords[0][1], atol=0.04))
        self.assertFalse(
            shapely.intersects_xy(bore.openings, *conductor[:, :2].T).any()
        )
        above_head = conductor[:, 2] - floor(conductor[:, :2]) - RAIL_HEAD_RISE_M
        self.assertAlmostEqual(
            above_head.min(), TRAM_BODY_HEIGHT_M + TRAM_COLLECTOR_ENVELOPE_M
        )
        self.assertTrue(np.all(conductor[:, 2] < soffit(conductor[:, :2])))
        wire = np.asarray(scene["contact wire"][0])
        self.assertTrue(np.allclose(wire[:, 1], overhead.coords[0][1], atol=0.01))
        self.assertLess(wire[:, 0].min(), portal_x[0] - 1)
        self.assertGreater(wire[:, 0].max(), portal_x[1] + 1)
        wire_above_head = wire[:, 2] - floor(wire[:, :2]) - RAIL_HEAD_RISE_M
        self.assertGreaterEqual(
            wire_above_head.min(),
            TRAM_BODY_HEIGHT_M + TRAM_COLLECTOR_ENVELOPE_M - 0.008,
        )
        for track in tunnel.tracks:
            y = track.coords[0][1]
            for sign in (-1, 1):
                rail_y = y + sign * RAIL_HEAD_SPACING_M / 2
                span = bore.footprint.intersection(
                    shapely.LineString([(-249, rail_y), (249, rail_y)])
                )
                left, _, right, _ = span.bounds
                stations = np.linspace(left - 1, right + 1, 1001)
                xy = np.column_stack((stations, np.full(len(stations), rail_y)))
                heights = heads(xy)
                self.assertTrue(np.isfinite(heights).all())
                self.assertLessEqual(
                    np.max(abs(np.diff(heights) / np.diff(stations))), 0.06001
                )
                inside = (stations > left + 1e-4) & (stations < right - 1e-4)
                np.testing.assert_allclose(
                    heights[inside],
                    floor(xy[inside]) + RAIL_HEAD_RISE_M,
                    atol=1e-6,
                    rtol=0,
                )
                middle = np.array([[0.0, rail_y]])
                self.assertAlmostEqual(
                    float(soffit(middle)[0] - heads(middle)[0]),
                    SHELL_CLEARANCE_M - RAIL_HEAD_RISE_M,
                )

        ways[1]["properties"]["lit"] = "no"
        source.transport_graph = route_graph({WEST: layer(*ways, extent=128)})
        unlit = assemble(source, 250)
        [unlit_tunnel] = unlit.architecture.tram_tunnels
        self.assertFalse(unlit_tunnel.luminaires)
        self.assertNotIn(TUNNEL_LIGHT_LENS, unlit)
