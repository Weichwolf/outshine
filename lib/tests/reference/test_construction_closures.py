import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.construction_closures import (
    draw_construction_closures,
)
from outshine.architecture.transport.rail_path_clearance import fit_railside_paths
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_tiles import grid_point
from outshine.geometry.mesh_buffers import MeshBuffers


class ConstructionClosureTest(unittest.TestCase):
    def test_only_unfinished_walks_on_the_track_level_yield_to_rail(self):
        axis = shapely.LineString([(-20, 0), (20, 0)])
        crossing = shapely.LineString([(0, -15), (0, 15)])
        works = {"class": "path_construction"}
        routes = [
            (crossing, {"class": "path"}),
            (crossing, works | {"brunnel": "bridge", "layer": 1}),
            (crossing, works | {"brunnel": "tunnel", "layer": -1}),
            (crossing, {"class": "primary_construction"}),
            (axis, works),
        ]
        self.assertEqual(fit_railside_paths(routes, [((), axis)])[0], routes[:-1])

    def test_railside_stair_keeps_a_connected_landing_and_excludes_a_dead_end(self):
        rail = shapely.LineString([(-20, 0), (20, 0)])
        dead = shapely.LineString([(0, 1), (0, 8)])
        linked = shapely.LineString([(8, 1), (8, 8)])
        steps = {"class": "path", "subclass": "steps"}
        walk = {"class": "path", "access": "no", "foot": "yes"}
        paths = [
            (shapely.MultiLineString([dead, linked]), steps),
            (shapely.LineString([(8, -8), (8, 1)]), walk),
            (shapely.LineString([(12, 1), (12, 8)]), steps | {"layer": 1}),
        ]
        retained, skipped = fit_railside_paths(paths, [((), rail)])
        self.assertEqual(retained, paths)
        self.assertEqual(skipped, {dead.normalize()})

    def test_closed_approach_keeps_the_crossing_clear_and_lands_on_the_road(self):
        ground = ("land", 0, "", "", False)
        bridge = ("land", 1, "bridge", "", False)

        def path(start, end, kind, level, modes):
            a, b = (RouteNode(grid_point(x / 1e5, 0), level) for x in (start, end))
            attributes = RouteAttributes(
                kind, level, (1, -1), frozenset(modes), (("class", kind),)
            )
            return RoutePath(((0, 0, 0), 0), attributes, (a, b))

        graph = SimpleNamespace(
            paths=(
                path(-15, 0, "minor", ground, {"motor"}),
                path(0, 18, "minor_construction", ground, ()),
                path(-12, -2, "minor_construction", bridge, ()),
            )
        )
        xy = np.array([[-16, -2.75], [20, -2.75], [20, 2.75], [-16, 2.75]])
        z = lambda points: 1 + points @ [0.05, 0.02]
        meshes = MeshBuffers()
        meshes.add("road", np.c_[xy, z(xy)], [(0, 1, 2), (0, 2, 3)])
        crossing = shapely.LineString([(2, -6), (2, 6)])
        draw_construction_closures(
            meshes,
            graph,
            lambda lon, lat: 1e5 * np.c_[lon, lat],
            shapely.box(-21, -10, 21, 10),
            [(crossing, {"class": "path", "subclass": "footway"})],
        )
        paint = np.concatenate(
            [
                np.asarray(meshes[name][0])
                for name in ("work zone orange", "work zone white")
            ]
        )
        self.assertGreater(paint[:, 0].min(), 3.4)
        self.assertLess(paint[:, 0].max(), 3.6)
        self.assertGreater(np.ptp(paint[:, 1]), 5)
        metal = np.asarray(meshes["painted iron"][0])
        relative = metal[:, 2] - z(metal[:, :2])
        self.assertAlmostEqual(relative.min(), 0, delta=0.005)
        self.assertGreaterEqual(relative.max(), 0.95)
