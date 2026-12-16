import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.bank_cycle_passages import (
    _minimum_bank_profile,
    _preserve_walk_slopes,
    bank_continuations,
    draw_bank_returns,
    grade_bank_exit,
    grade_bank_paths,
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

    def test_dry_abutment_keeps_both_sides_of_a_blocked_path(self):
        from outshine.architecture.transport.bank_head_passages import (
            draw_bank_bore,
            extend_bank_passage,
        )
        from outshine.geometry.clearance_cut import ClearanceCut
        from outshine.geometry.triangle_projection import project_triangles

        axis = shapely.LineString([(-65, -2), (64, -2)])
        claim = GroundRouteReplacement(7, shapely.LineString([(-65, -2), (-60, -2)]))
        ride = replace(
            self.rides()[0],
            replacement=claim,
            continuations=(("bypass", shapely.LineString([(-60, -2), (-18, -2)])),),
        )
        paths = [(axis, {"id": 7, "class": "path", "subclass": "path"})]
        domain = shapely.box(-70, -30, 70, 30)
        building = shapely.box(-10, -5, -6, 1)
        water = shapely.box(-70, -30, 70, -10)
        crest = shapely.box(-4, 0, 28, 10)
        deck = SimpleNamespace(
            footprint=shapely.box(0, -20, 28, 0),
            thickness=1.8,
            span=SimpleNamespace(
                origin=np.array([14.0, 0]),
                direction=np.array([0.0, 1.0]),
                height=lambda xy: np.full(xy.shape[:-1], 2.5),
            ),
        )
        source = SimpleNamespace(metres=np.ones(2), lon=0.0, lat=0.0)
        body = SimpleNamespace(level_at=lambda xy: np.full(len(xy), -1.7))
        x = np.array([-70, -18, -9, 31, 36, 70])
        vertices = np.array(
            [
                (a, b, z)
                for a, z in zip(x, [0, 0, 3.5, 3.5, 0, 0], strict=True)
                for b in [-30, 30]
            ]
        )
        faces = (np.arange(0, 10, 2)[:, None] + [0, 2, 3, 0, 3, 1]).reshape(-1, 3)

        def plan(blocked):
            return extend_bank_passage(
                ride,
                paths,
                [deck],
                source,
                [(body, water)],
                water,
                domain,
                crest,
                blocked,
                (vertices, faces),
            )

        self.assertIs(plan(shapely.Polygon()), ride)
        self.assertIs(plan(domain), ride)
        result = plan(building)
        bore = result.bore
        self.assertIsNotNone(bore)
        self.assertTrue(bore.openings.disjoint(crest))
        self.assertTrue(
            bore.footprint.disjoint(water.union(building).union(deck.footprint))
        )
        self.assertGreaterEqual(bore.points[:, :, 2].min(), -1.45 - 1e-7)
        np.testing.assert_allclose(bore.points[[0, -1], :, 2], 0, atol=1e-7)
        np.testing.assert_allclose(
            bore.points[[0, -1], :, :2].mean(axis=1),
            np.array(result.bore_claim.axis.coords)[[0, -1]],
        )
        meshes = MeshBuffers()
        result = draw_bank_bore(
            meshes, result, lambda xy: np.interp(xy[:, 0], x, vertices[::2, 2]), crest
        )
        self.assertTrue(result.luminaires)
        meshes.pack()
        v, f = meshes[result.material]
        floor = v[f[result.bore_faces]]
        self.assertEqual(len(floor), len(bore.faces))
        path = dict(result.continuations)["bypass"]
        strip = path.buffer(0.5, cap_style="flat")
        cells, owner = shapely.get_parts(
            shapely.intersection(shapely.polygons(floor[:, :, :2]), strip),
            return_index=True,
        )
        keep = shapely.area(cells) > 1e-10
        points, faces_in_strip = project_triangles(cells[keep], floor[owner[keep]])
        sweep = ClearanceCut(points[faces_in_strip] + [0, 0, 0.05], 2.55)
        self.assertFalse(
            [name for name, mesh in meshes.items() if sweep.intersects_surface(*mesh)]
        )

    def test_bore_keeps_the_other_stair_contact_unless_it_has_an_exposed_drop(self):
        from outshine.architecture.transport.bank_head_passages import (
            reseat_bank_stairs,
        )
        from outshine.architecture.transport.stair_landings import local_landings
        from outshine.architecture.transport.stairs import fit_stairway

        axis = shapely.LineString([(0, 0), (6, 0)])

        def initial(xy):
            return np.clip(xy[:, 0] / 6, 0, 1) * 0.16

        stair = fit_stairway(axis, 1.8, initial)
        paths = [
            (
                "transportation",
                shapely.LineString([(a, 0), (b, 0)]),
                {"class": "path", "subclass": "footway"},
            )
            for a, b in [(-5, 0), (6, 12)]
        ]
        landings, _ = local_landings(
            paths, [stair], shapely.box(-20, -10, 20, 10), shapely.Polygon(), initial
        )
        grid = np.array([(x, y, 1.28) for x in range(-9, 17) for y in range(-5, 6)])
        grid[:, 2] = np.interp(grid[:, 0], [1, 5], [0.0, 1.28])
        faces = np.array(
            [
                [i, i + 11, i + 12, i, i + 12, i + 1]
                for i in range(len(grid) - 11)
                if i % 11 != 10
            ]
        ).reshape(-1, 3)
        footprint = shapely.box(9, -4, 11, 4)
        lining = np.c_[np.array(footprint.exterior.coords[:4]), np.full(4, -1.70)]
        bore = SimpleNamespace(
            footprint=footprint,
            openings=shapely.Polygon(),
            clearance=2.68,
            lining_floor=lambda: (lining, np.array([[0, 1, 2], [0, 2, 3]])),
        )
        old = [(p, p.material) for p in landings]

        def plan(parts):
            return reseat_bank_stairs(
                [bore], [stair], [stair], parts, old, (grid, faces), shapely.Polygon()
            )

        stairs, ground, updated, works, _ = plan(landings)
        self.assertIs(stairs[0], ground[0])
        self.assertEqual(stairs[0].ports[0].elevation, 0)
        self.assertEqual(stairs[0].ports[1].elevation, 1.28)
        self.assertTrue(stairs[0].footprint.equals(stair.footprint))
        self.assertEqual(len(updated), 4)
        for orig, after, (work, _) in zip(landings, updated, works, strict=True):
            self.assertIs(after, work)
            if orig.footprint.centroid.x < 0:
                self.assertIs(orig, after)
            else:
                self.assertTrue(orig.footprint.equals(after.footprint))
                np.testing.assert_allclose(after.corner_values[:, 1], 1.0)
        blocked = [replace(p, shared_walk=p.footprint) for p in landings]
        self.assertIsNone(plan(blocked))
        grid[:, 2] = np.interp(grid[:, 0], [1, 5], [0.8, 1.28])
        both, _, _, _, _ = plan(landings)
        self.assertAlmostEqual(both[0].ports[0].elevation, 0.8)
        self.assertAlmostEqual(both[0].ports[1].elevation, 1.28)
        self.assertEqual(len(both[0].heights), 4)
        lining[:, 2] += 0.001
        self.assertIsNone(plan(landings))

    def test_minimum_bank_crests_include_both_pins_and_local_water_level(self):
        route = SimpleNamespace(
            station=np.arange(6.0),
            floor=np.array([0, 0, 0, 1.0, 0, 0]),
        )
        # The second face on panel 1 restricts descent to 0.03 m.
        # The inner face on panel 4 restricts ascent to 0.04 m.
        pavement = SimpleNamespace(
            prior=np.array([1.06, 0, 0, 0, 0, 1.1]),
            offset_bounds=lambda: (
                np.array([0, 0, 0, -0.02, 0, 0]),
                np.array([0, 0.01, 0, 0.03, 0, 0]),
            ),
            longitudinal_grade_terms=lambda route: (
                np.array([0, 1, 2, 3, 4, 1]),
                np.array([1, 1, 1, 1, 2, -2.0]),
                np.array([0, 0, 0, 0, 0, 0.02]),
            ),
        )
        np.testing.assert_allclose(
            _minimum_bank_profile(route, pavement),
            [1.06, 0.99, 0.95, 1.05, 1.06, 1.1],
        )
        route.floor[3] = 1.2
        self.assertIsNotNone(_minimum_bank_profile(route, pavement))
        route.floor[3] += 0.001
        self.assertIsNone(_minimum_bank_profile(route, pavement))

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

        def fit(height, *, grade=0.0):
            deck = SimpleNamespace(
                footprint=shapely.box(21, -14, 34, 15),
                thickness=1.0,
                span=SimpleNamespace(
                    origin=np.array([27.0, -14]),
                    direction=np.array([0.0, 1.0]),
                    height=lambda xy: height + grade * xy[..., 1],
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

        # The path turns along the descending span beyond the deck.
        # Extrapolating the soffit there incorrectly rules out every return.
        axis = shapely.LineString([(0, 0), (40, 0), (75, 35)])
        ride = replace(ride, bank=GroundRouteReplacement(42, axis))
        ground.heights = lambda pts: np.full(len(pts), 2.0)
        sloping = fit(5.1, grade=-0.12)
        self.assertIsNotNone(sloping.passage)
        self.assertTrue(sloping.passage.route.line.equals(sloping.bank.axis))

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

    def test_retained_path_stops_at_first_obstacle_even_on_reversed_source(self):
        (ride,) = self.rides()
        ride = replace(ride, passage=SimpleNamespace(footprint=shapely.Polygon()))
        extent = shapely.box(-45, -45, 45, 45)
        obstacle = shapely.box(30, -30, 31, 0)
        source = (self.east.reverse(), self.paths[0][1])
        plan = bank_continuations(ride, [source], extent, obstacle)
        ((name, line),) = plan.continuations
        self.assertEqual(name, "bypass")
        self.assertEqual(line.coords[0], ride.bypass.coords[-1])
        self.assertAlmostEqual(line.distance(obstacle), ride.width / 2)
        self.assertLess(line.coords[-1][0], 30)
        self.assertEqual(list(plan.claims()), list(ride.claims()))
        extended = dict(plan.extended_routes())
        for key in ("bypass", "through"):
            self.assertAlmostEqual(
                extended[key].length, getattr(ride, key).length + line.length
            )
        ambiguous = bank_continuations(ride, [source, source], extent, obstacle)
        self.assertFalse(ambiguous.continuations)

    def test_refine_coarse_shore_without_moving_water_or_ramp(self):
        axis = shapely.LineString([(-4, 0), (4, 0)])
        cells = []
        for x in range(-12, 12, 4):
            for y in range(-9, 9, 6):
                a, b, c, d = (x, y), (x + 4, y), (x + 4, y + 6), (x, y + 6)
                cells.extend([[a, b, c], [a, c, d]])
        xy = np.asarray(cells).reshape(-1, 2)
        v = np.c_[xy, 0.12 * xy[:, 1]]
        f = np.arange(len(v)).reshape(-1, 3)
        shore = shapely.box(-12, 2.8, 12, 10)
        floor = shapely.box(-12, -10, 12, -2.8)
        ride = SimpleNamespace(
            walk=None,
            width=1.8,
            continuations=(("approach", axis),),
            passage=SimpleNamespace(footprint=floor),
        )
        result, faces = grade_bank_paths(v, f, ride, shore)
        self.assertGreater(len(faces), len(f))
        points = result[np.abs(result[:, 1]) >= 2.8]
        np.testing.assert_allclose(points[:, 2], 0.12 * points[:, 1], atol=1e-7)
        tris = result[faces]
        cells = shapely.polygons(tris[:, :, :2])
        active = tris[shapely.intersects(cells, axis.buffer(ride.width / 2))]
        edges = active[:, 1:] - active[:, :1]
        slopes = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]
        strip = axis.buffer(ride.width / 2, cap_style="flat")
        across = shapely.intersects(shapely.polygons(active[:, :, :2]), strip)
        self.assertLessEqual(np.max(abs(slopes[across, 1])), 0.020001)
        self.assertLessEqual(np.max(np.linalg.norm(slopes, axis=1)), 0.080001)

    def test_short_access_requires_an_open_public_branch(self):
        line = shapely.LineString
        (ride,) = self.rides()
        fork = line([(-10, 5), (-5, 5)])
        ride = replace(
            ride,
            passage=SimpleNamespace(footprint=shapely.Polygon()),
            walk_claim=GroundRouteReplacement(23, fork),
        )
        tags = {"class": "path", "subclass": "footway"}
        source = line([(-10, 5), (-5, 5), (5, 5)])
        access = line([(0, 5), (0, 9)])
        transport = [
            (source, tags | {"id": 23}),
            (access, tags),
            (line([(1, 5), (1, 8)]), tags | {"access": "private"}),
            (line([(2, 5), (2, 9)]), tags),
            (line([(3, 5), (3, 8)]), tags | {"brunnel": "bridge"}),
            (line([(4, 5), (4, 15)]), tags),
        ]
        plan = bank_continuations(
            ride, transport, shapely.box(-25, -25, 25, 25), shapely.box(1.9, 8, 2.1, 10)
        )
        self.assertEqual(plan.side_walks, (access,))
        self.assertEqual(plan.constrained_walks, (transport[3][0],))

    def test_constrained_side_access_cannot_get_steeper_in_either_direction(self):
        from scipy.sparse import csc_matrix

        points = np.array([[0.0, 0, 0], [1, 0, 0.15], [0, 1, -0.06]])
        faces = np.array([[0, 1, 2]])
        mesh = Mesh(points, faces)
        limit = (csc_matrix((0, 3)), np.empty(0))
        rows, upper = _preserve_walk_slopes(
            mesh,
            shapely.polygons(points[faces, :2]),
            [shapely.LineString([(0, 0), (1, 0)])],
            limit,
        )
        for z in ([0, 0.15, -0.06], [0, 0.08, -0.02]):
            self.assertTrue(np.all(rows @ z <= upper + 1e-9))
        for z in ([0, 0.16, 0], [0, -0.16, 0], [0, 0, 0.07], [0, 0, -0.07]):
            self.assertTrue(np.any(rows @ z > upper))

    def test_smoothing_keeps_previous_strip_fixed_beyond_tangent(self):
        x, y = np.meshgrid(np.arange(-24, 17), np.arange(-8, 9))
        v = np.c_[x.ravel(), y.ravel(), (y * np.where(x > 0, 0.05, 0.015)).ravel()]
        a = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        f = np.vstack(
            (
                np.c_[a, a + 1, a + x.shape[1]],
                np.c_[a + 1, a + x.shape[1] + 1, a + x.shape[1]],
            )
        )
        ride = SimpleNamespace(
            walk=None,
            width=1.8,
            bypass=shapely.LineString([(-18, 0), (0, 0)]),
            continuations=(("bypass", shapely.LineString([(0, 0), (8, 0)])),),
            passage=SimpleNamespace(footprint=shapely.Polygon()),
        )
        result, _ = grade_bank_paths(v, f, ride, shapely.Polygon())
        prior = (v[:, 0] < -9) & (abs(v[:, 1]) <= 1)
        np.testing.assert_allclose(result[: len(v)][prior], v[prior], atol=1e-7)
        self.assertGreater(np.max(abs(result[: len(v), 2] - v[:, 2])), 0.01)
