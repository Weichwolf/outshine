import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_cycle_passages import (
    draw_bank_returns,
    grade_bank_exit,
    lower_bank_ride,
    share_bank_passage,
)
from outshine.architecture.transport.bank_cycleways import bank_cycleways
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import GroundRouteReplacement, ground_route_parts


class BankCyclewayTest(unittest.TestCase):
    def setUp(self):
        line = shapely.LineString
        flight = line([(0, 0), (30, 0)])
        link = line([(-1.5, -2), (0, 0)])
        floor = SimpleNamespace(
            footprint=line([(-1.5, -2), (22, -3)]).buffer(0.9, cap_style="flat")
        )
        self.plan = SimpleNamespace(
            flights=[flight], links=[link], covered=SimpleNamespace(floor=floor)
        )
        node = (5, 2)
        self.turn = SimpleNamespace(
            source=line([(2, -1), node]),
            link=line([(-3, 2), node]),
            run=line([(-3, 2), (-12, 7)]),
            width=1.8,
        )
        tags = {"bicycle": "designated", "subclass": "path", "class": "path"}
        self.east = line([node, (20, -6), (60, -18)])
        self.west = line([(-35, 24), node])
        self.paths = [(self.east, tags), (self.west, tags | {"subclass": "cycleway"})]

    def rides(self, blocker=None):
        return list(
            bank_cycleways(
                [self.plan],
                [self.turn],
                self.paths,
                shapely.box(-45, -45, 45, 45),
                shapely.Polygon() if blocker is None else blocker,
            )
        )

    def test_keep_both_accesses_and_round_the_through_ride(self):
        (ride,) = self.rides()
        self.assertEqual(ride.approach.coords[0], self.east.coords[0])
        self.assertEqual(ride.bypass.coords[0], self.east.coords[0])
        self.assertEqual(ride.through.coords[0], self.west.coords[0])
        for line in [ride.through, ride.bypass]:
            self.assertEqual(line.coords[-1], self.east.coords[1])
            legs = np.diff(line.coords, axis=0)
            units = legs / np.linalg.norm(legs, axis=1)[:, None]
            self.assertGreater((units[:-1] * units[1:]).sum(axis=1).min(), 0.95)
        remaining = ground_route_parts(carried_routes=[ride.replacement])
        (raw,) = remaining(self.east, self.paths[0][1], carriageway=False)
        self.assertLess(
            raw.hausdorff_distance(shapely.LineString(self.east.coords[1:])), 0.1
        )
        self.assertFalse(self.rides(ride.through.buffer(0.1)))

    def test_keep_unambiguous_public_pair_only(self):
        self.paths.append(self.paths[1])
        self.assertFalse(self.rides())
        self.paths.pop()
        self.paths[0][1]["access"] = "private"
        self.assertFalse(self.rides())

    def test_fit_underpass_only_lengthens_a_blocked_descent(self):
        axis = shapely.LineString([(0, 0), (40, 0), (90, 0)])
        ride = replace(
            self.rides()[0],
            bank=GroundRouteReplacement(42, axis),
            approach=shapely.LineString(axis.coords[:2]),
            through=shapely.LineString([(40, 0), (9, 0), (3, -5)]),
        )
        extent = shapely.box(-30, -20, 100, 20)
        xy = np.asarray(extent.exterior.coords[:4])
        mesh = Mesh(np.c_[xy, np.full(4, 2.0)], np.array([[0, 1, 2], [0, 2, 3]]))
        junction = SimpleNamespace(footprint=extent, mesh=mesh)
        ground = SimpleNamespace(
            heights=lambda pts: np.where(pts[:, 0] < 30, 2.0, 0.0),
            end_breaks=lambda a, b: np.empty(0),
        )
        water = shapely.box(-40, 12, 110, 22)
        body = SimpleNamespace(level_at=lambda xy: np.full(len(xy), -2.0))
        source = SimpleNamespace(metres=np.ones(2), lon=0.0, lat=0.0)

        def fit(height):
            deck = SimpleNamespace(
                footprint=shapely.box(21, -14, 34, 15),
                thickness=1.0,
                span=SimpleNamespace(
                    origin=np.array([27.0, -14]),
                    direction=np.array([0.0, 1.0]),
                    height=lambda xy: np.full(xy.shape[:-1], height),
                ),
            )
            return lower_bank_ride(
                ride,
                [deck],
                ground,
                [junction],
                source,
                [(body, water)],
                water,
                extent,
                shapely.Polygon(),
            )

        straight = fit(7.0)
        self.assertIsNotNone(straight.passage)
        self.assertTrue(straight.passage.route.line.equals(straight.bank.axis))
        low = fit(3.5)
        self.assertIsNotNone(low.passage)
        # At the low deck even the centreline needs 26.25 m to descend.
        deck_edge = shapely.LineString([(21, -14), (21, 15)])
        direct = low.bank.axis
        self.assertAlmostEqual(direct.project(direct.intersection(deck_edge)), 11.1)
        folded = low.passage.route.line
        self.assertGreaterEqual(folded.project(folded.intersection(deck_edge)), 26.25)
        self.assertGreater(low.passage.route.line.length, low.bank.axis.length)
        self.assertFalse(low.passage.footprint.intersects(water))
        self.assertTrue(low.through.is_simple)
        self.assertTrue(low.approach.is_simple)
        self.assertAlmostEqual(low.passage.surface.mesh.vertices[0, 2], 2.0)
        self.assertAlmostEqual(low.passage.surface.mesh.vertices[-1, 2], 0.0)

    def test_parallel_footway_keeps_its_fork_and_rejects_an_intermediate_join(self):
        (ride,) = self.rides()
        line = shapely.LineString
        bank = line([(0, 0), (20, 0)])
        path = line([(0, 0.3), (6, 3), (10, 3), (28, 3)])
        cut = line([(4, 0), (4, 6), (11, 6), (11, 0), (20, 0)]).buffer(
            0.8, cap_style="flat"
        )
        ride = replace(ride, approach=bank, passage=SimpleNamespace(footprint=cut))
        tags = {"class": "path", "subclass": "footway"}
        extent = shapely.box(-10, -10, 30, 15)

        def fit(paths):
            return share_bank_passage(
                ride, [(p, tags) for p in paths], extent, shapely.Polygon()
            )

        shared = fit([path.reverse()])
        self.assertEqual(shared.walk.coords[0], bank.coords[-1])
        self.assertEqual(shared.walk.coords[-1], (20, 3))
        self.assertEqual(shared.walk_claim.axis.coords[-1], (20, 3))
        self.assertIs(fit([path, line([(6, 3), (6, 9)])]), ride)

    def test_exit_preserves_split_edges_and_duplicate_vertices(self):
        cells = []
        for x in range(-6, 6):
            for y in range(-6, 6):
                a, b, c, d = (x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1)
                cells.append([a, c, d])
                if (x, y) == (0, 0):
                    cells.extend([[a, b, (1, 0.25)], [a, (1, 0.25), c]])
                else:
                    cells.append([a, b, c])
        xy = np.asarray(cells).reshape(-1, 2)
        v = np.c_[xy, 0.035 * xy[:, 1]]
        f = np.arange(len(v)).reshape(-1, 3)
        ride = SimpleNamespace(
            walk=shapely.LineString([(-2, 0), (2, 0)]),
            width=1.8,
            passage=SimpleNamespace(footprint=shapely.Polygon()),
        )
        result = grade_bank_exit(v, f, ride, shapely.Polygon())
        self.assertGreater(np.max(abs(result - v)), 0.001)
        heights = {}
        for x, y, z in result:
            self.assertEqual(heights.setdefault((x, y), z), z)
        self.assertAlmostEqual(
            heights[1, 0.25], 0.75 * heights[1, 0] + 0.25 * heights[1, 1], places=6
        )
        self.assertLessEqual(abs(heights[1, 1] - heights[1, 0]), 0.020001)

    def test_retaining_faces_stop_at_both_portal_edges(self):
        mesh = Mesh(
            np.array([[0.0, 0, 3], [10, 0, 3], [10, 5, 3], [0, 5, 3]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        bank = SimpleNamespace(mesh=mesh, footprint=shapely.box(0, 0, 10, 5))
        road = SimpleNamespace(footprint=shapely.box(-1, -5, 11, 0))
        floor = SimpleNamespace(footprint=shapely.box(4, -1, 6, 1))
        native = SimpleNamespace(
            edges=shapely.STRtree([]), heights=lambda xy: np.zeros(len(xy))
        )
        meshes = MeshBuffers()
        draw_bank_returns(meshes, [bank], [road], native, [floor], shapely.Polygon())
        meshes.pack()
        v, f = meshes["retaining wall"]
        x = v[f, 0]
        self.assertTrue(np.all((x.max(axis=1) <= 4) | (x.min(axis=1) >= 6)))
        self.assertEqual(set(x.ravel()), {0, 4, 6, 10})
        self.assertEqual(set(v[:, 2]), {0, 3})
