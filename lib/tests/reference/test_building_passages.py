import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.buildings.building_passages import (
    GROUND_CEILING_M,
    PORTAL_WIDTH_M,
    BuildingPassage,
    building_passages,
    ground_passages,
    passage_wings,
    stair_continuations,
)
from outshine.architecture.buildings.covered_bridge_walks import (
    _clear_stairs,
    covered_bridge_walks,
    seat_bridge_walks,
)
from outshine.architecture.buildings.hall_concourses import (
    HallConcourse,
    connect_hall,
    hall_concourse,
)
from outshine.architecture.buildings.interiors.entrance_lighting import (
    ENTRANCE_LIGHT_REACH_M,
    concourse_light_seats,
    passage_light_seats,
)
from outshine.architecture.covered_access import PassagePlan
from outshine.architecture.site_plan import AccessPlan, ArchitecturePlan
from outshine.architecture.station_access import StationAccess
from outshine.architecture.transport.passage_guards import (
    draw_passage_guards,
    draw_platform_opening_guards,
)
from outshine.architecture.transport.stairs import (
    GroundFlight,
    fit_counted_stairway,
    fit_stairway,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.geometry.sampling import SurfaceSampler
from outshine.materials.palette import ENTRANCE_LIGHT_LENS
from outshine.rendering.passage_light import (
    PORTAL_MARGIN_M,
    near_lower_deck,
    passage_probe_regions,
)
from outshine.terrain.ground_surface import indexed_surface_elevations, path_width
from outshine.world.geometry_products import LocalGeometry
from outshine.world.mesh import assemble
from outshine.world.view import support_height

FOOTWAY = {"class": "path", "subclass": "footway", "surface": "paving_stones"}
TUNNEL = FOOTWAY | {"brunnel": "tunnel", "layer": -1}
HOUSE = {"render_height": 12, "render_min_height": 0}


def line(*points):
    return shapely.LineString(points)


class Survey:
    def __init__(self, features):
        self.features = features

    def height(self, points):
        return np.asarray(points)[:, 1] * 0.04


class BuildingPassageTest(unittest.TestCase):
    def setUp(self):
        self.block = shapely.box(-4, -5, 4, 5)
        self.tunnel = line((0, -5), (0, 5))
        self.walks = [
            (line((0, -9), (0, -5)), FOOTWAY),
            (line((0, 5), (0, 9)), FOOTWAY),
        ]

    def test_ground_passage_needs_two_public_connections_and_a_clear_block(self):
        axis = line((0, -11), (0, 11))
        tags = FOOTWAY | {"level": 0}
        links = [
            (line((0, -14), (0, -11)), FOOTWAY),
            (shapely.box(-2, 11, 2, 14), {"class": "path", "subclass": "pedestrian"}),
        ]

        def openings(properties=tags, paths=links, occupied=(), water=None, route=axis):
            return list(
                ground_passages(
                    [(route, properties), *paths],
                    {self.block: 12},
                    shapely.box(-15, -15, 15, 15),
                    Survey([]).height,
                    occupied,
                    water,
                )
            )

        ((block, passage),) = openings()
        self.assertEqual(block, self.block)
        self.assertEqual(passage.route, self.tunnel)
        self.assertEqual(passage.ground_axis, axis)
        self.assertFalse(passage.vault)
        self.assertFalse(openings(FOOTWAY))
        for override in ({"access": "private"}, {"level": 1}, {"brunnel": "tunnel"}):
            self.assertFalse(openings(tags | override))
        self.assertFalse(openings(paths=links[:1]))
        self.assertFalse(openings(paths=links + [(line((0, 0), (6, 0)), FOOTWAY)]))
        self.assertFalse(openings(occupied=[self.block]))
        self.assertFalse(openings(water=shapely.box(-1, -1, 1, 1)))

    def test_stair_hall_needs_a_connected_ground_entry_and_two_public_heads(self):
        walk = FOOTWAY | {"level": 0}
        steps = walk | {"subclass": "steps"}
        street = (line((-12, -5), (-12, 5)), FOOTWAY)
        entry = (line((-12, 0), (0, 0), (0, 2)), walk)
        fork = (line((-2, 2), (0, 2), (2, 2)), walk)
        left = (line((-2, 2), (-2, 10)), steps)
        right = (line((2, 2), (2, 10)), steps)
        extent = shapely.box(-14, -14, 14, 14)

        def halls(*arms, water=None, claimed=()):
            return list(
                ground_passages(
                    arms, {self.block: 12}, extent, Survey([]).height, claimed, water
                )
            )

        roads = (street, entry, fork, left, right)
        ((_, hall),) = halls(*roads)
        self.assertTrue(hall.at_ground)
        self.assertIsNone(hall.ground_axis)
        self.assertEqual(len(hall.ground_branches), 4)
        for path in hall.ground_branches:
            self.assertTrue(hall.corridor.covers(path.buffer(0.4)))
        self.assertFalse(halls(*roads[1:]))
        self.assertFalse(halls(*roads[:-1]))
        self.assertFalse(halls(*roads, claimed=[self.block]))
        self.assertFalse(halls(*roads, water=shapely.box(-1, -1, 1, 1)))
        for changes in ({"level": 1}, {"access": "private"}, {"brunnel": "bridge"}):
            self.assertFalse(halls(*roads[:-1], (right[0], steps | changes)))
        self.assertFalse(halls(*roads[:-1], (line((2, -8), (2, 10)), steps)))
        self.assertFalse(
            halls(street, entry, (line((-2, 3), (2, 3)), walk), left, right)
        )
        self.assertFalse(halls(street, entry, fork, left, left))

    def test_follow_fitted_public_stairs_across_a_second_building(self):
        steps = FOOTWAY | {"subclass": "steps", "level": 0}
        axis = line((0, 2), (0, 12))
        flight = fit_stairway(axis, 1.8, lambda xy: xy[:, 1] / 6)
        entry = line((0, 2), (0, 5))
        hall = BuildingPassage(
            entry, entry.buffer(1), steps, 0, 4, vault=False, ground_branches=(entry,)
        )
        second = shapely.box(-6, 5.1, 6, 14)
        walk = line((-4, 5.1), (-4, 14))
        through = BuildingPassage(
            walk, walk.buffer(0.9), FOOTWAY, 0, 3, vault=False, ground_axis=walk
        )
        extent = shapely.box(-20, -20, 20, 20)

        def openings(tags=steps, water=None, path=axis, block=second, old=through):
            return list(
                stair_continuations(
                    {self.block: [hall], block: [old]},
                    {self.block: 5, block: 6},
                    [GroundFlight(path, tags, flight, False)],
                    extent,
                    water,
                )
            )

        for course in (axis, axis.reverse()):
            ((host, cut),) = openings(path=course)
            self.assertEqual(host, second)
            self.assertTrue(cut.corridor.disjoint(through.corridor))
            self.assertTrue(
                cut.corridor.covers(course.intersection(second).buffer(0.4))
            )
            self.assertAlmostEqual(cut.crown_m, 2 + GROUND_CEILING_M)
            self.assertTrue(cut.at_ground)
        self.assertFalse(openings(steps | {"access": "private"}))
        self.assertFalse(openings(steps | {"level": 1}))
        self.assertFalse(openings(water=shapely.box(-1, 6, 1, 8)))
        self.assertFalse(openings(path=line((1, 2), (1, 12))))
        self.assertFalse(openings(block=shapely.box(-0.95, 6, 0.95, 10)))
        self.assertFalse(
            openings(
                old=BuildingPassage(
                    axis, axis.buffer(1), FOOTWAY, 0, 3, ground_axis=axis
                )
            )
        )

    def test_stair_hall_has_walkable_pavement_to_both_stair_heads(self):
        walk = FOOTWAY | {"level": 0}
        stairs = walk | {"subclass": "steps"}
        source = Survey(
            [
                ("building", self.block, HOUSE | {"render_height": 5}),
                ("transportation", line((-10, -9), (10, -9)), FOOTWAY),
                ("transportation", line((-12, -5), (-12, 5)), FOOTWAY),
                ("transportation", line((-12, 0), (0, 0), (0, 2)), walk),
                ("transportation", line((-2, 2), (0, 2), (2, 2)), walk),
                *(("transportation", line((x, 2), (x, 10)), stairs) for x in (-2, 2)),
            ]
        )
        source.height = lambda points: np.zeros(len(points))
        world = assemble(source, 16)
        (hall,) = world.architecture.covered_walks
        self.assertEqual(len(hall.ground_branches), 4)
        original = Survey(source.features[:2])
        original.height = source.height
        before = assemble(original, 16)
        self.assertEqual(len(world.architecture.building_entrances), 1)
        for material in ("entrance door", "exterior entrance luminaire diffuser"):
            np.testing.assert_allclose(world[material][0], before[material][0])
        for x in (-2, 2):
            path = line((-10, 0), (0, 0), (0, 2), (x, 2))
            for guide in (path, path.reverse()):
                route = world.paved_walk_route(
                    guide.coords[0],
                    guide.coords[-1],
                    path.buffer(1),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_traces=300,
                )
                self.assertIsNotNone(route)

    def test_level_concourse_follows_stair_walk_and_protects_boarding_tracks(self):
        paths = (line((0, -8), (0, 0.2)), line((1.4, -8), (1.4, 0)))
        stairs = [fit_counted_stairway(path, 1.4, (1.6, 0), 10) for path in paths]
        hall = BuildingPassage(
            paths[0],
            shapely.box(-1, -9, 2.4, 1),
            FOOTWAY,
            0,
            3,
            vault=False,
            ground_branches=paths,
        )
        form = building_form(
            shapely.box(-6, -10, 6, 30), 0, 5, Survey([]), None, (hall,), "wall", None
        )
        outline = shapely.box(-2, 3, 0, 25)
        platform = (outline, {"subclass": "platform", "layer": 1, "id": 42})
        walk = line((1.4, 0), (1.4, 3), (1.4, 25))
        cross = (line((-1, 12), (2, 12)), FOOTWAY | {"level": 1})
        track = line((-3, 3), (-3, 25))

        empty = shapely.Polygon()

        # A separate owner can occupy the old volume. Replacing the hall
        # must neither remove that owner nor publish half a revision.
        tower = form.volumes(form.top)[0]
        before = PassagePlan((form,), (hall,), towers=(tower,))
        transport = [platform, (walk, FOOTWAY | {"level": 1}), cross]
        pairs = [(hall, stairs)]
        self.assertIs(
            before.fit_halls(pairs, transport, stairs, (outline,), form.polygon), before
        )
        self.assertIs(
            before.fit_halls(pairs, transport, stairs[:1], (), form.polygon), before
        )
        after = before.fit_halls(pairs, transport, stairs, (), form.polygon)
        self.assertEqual(len(after.halls), 1)
        self.assertIs(after.walks[0], after.forms[0].passages[0])
        self.assertIsNot(after.walks[0], hall)
        self.assertEqual(after.volumes, (*after.forms[0].volumes(form.top), tower))
        self.assertIs(after.volumes[-1], tower)
        self.assertEqual(before.halls, ())
        self.assertIs(before.forms[0].passages[0], hall)
        self.assertEqual(before.volumes.count(tower), 2)

        station = StationAccess((), (), (), (), after)
        floor = after.halls[0]
        meshes = MeshBuffers()
        for flight in stairs:
            for tread, height in zip(flight.treads, flight.heights, strict=True):
                add_polygon_cap(meshes, flight.material, tread, lambda xy, z=height: z)
        meshes.pack()
        paving = MeshBuffers()
        add_polygon_cap(paving, "paving", floor.footprint, floor.heights)
        paving.pack()
        points, faces = paving["paving"]
        panels = points[faces]

        def check(cells, flights=stairs):
            return station.check_halls({id(floor): [cells]}, flights, meshes)

        self.assertIsNone(check(panels, stairs[::-1]))
        self.assertIsNotNone(check(panels[:-1]))
        self.assertIsNotNone(check(panels + [0, 0, 0.01]))
        self.assertIsNotNone(check(panels, stairs[:1]))
        missing = station.check_halls({id(floor): [panels]}, stairs, {})
        self.assertEqual(missing.walk_index, 0)
        self.assertEqual(missing.source_way, floor.source_way)
        self.assertIsNone(missing.corridor)
        rejected = before.reject_hall(missing)
        self.assertIs(
            rejected.fit_halls(pairs, transport, stairs, (), form.polygon), rejected
        )
        linked = before.reject_hall(replace(missing, corridor=outline))
        retry = linked.fit_halls(pairs, transport, stairs, (), form.polygon)
        self.assertEqual(len(retry.halls), 1)
        self.assertIsNone(retry.halls[0].link)
        self.assertIs(retry.walks[0], retry.forms[0].passages[0])

        def plan(path=walk, extra=(cross,), reserved=empty, pair=stairs):
            transport = [platform, (path, FOOTWAY | {"level": 1}), *extra]
            return hall_concourse(transport, form, hall, pair, reserved)

        for path, pair in ((walk, stairs), (walk.reverse(), stairs[::-1])):
            floor, revised, building = plan(path, pair=pair)
            self.assertTrue(floor.footprint.covers(outline))
            # The stair stagger may trim the envelope but cannot widen it.
            strip = line((1.4, 3), (1.4, 25)).buffer(
                path_width(FOOTWAY) / 2, cap_style="square"
            )
            envelope = shapely.union_all([outline, strip, floor.edge]).convex_hull
            self.assertTrue(floor.footprint.buffer(1e-6).covers(strip))
            self.assertLess(
                floor.footprint.convex_hull.hausdorff_distance(envelope), 1e-6
            )
            self.assertTrue(revised.corridor.buffer(2e-6).covers(floor.footprint))
            self.assertEqual(building.top, form.top)
            self.assertFalse(any(p.intersection(outline).area for p in building.piers))
            for stair in stairs:
                self.assertTrue(floor.edge.covers(line(*stair.ports[-1].edge)))
            np.testing.assert_array_equal(floor.heights(np.ones((3, 3))), 0)
            seats = list(concourse_light_seats(floor))
            self.assertTrue(seats)
            radius = np.sqrt(ENTRANCE_LIGHT_REACH_M**2 - floor.ceiling**2)
            coverage = shapely.union_all(
                [shapely.Point(s.ceiling_seat[:2]).buffer(radius) for s in seats]
            )
            self.assertTrue(coverage.covers(outline))
        self.assertIsNone(plan(extra=()))
        self.assertIsNone(plan(reserved=outline))
        self.assertIsNone(plan(extra=((cross[0], cross[1] | {"access": "private"}),)))
        self.assertIsNone(plan(extra=((cross[0], cross[1] | {"level": 2}),)))
        self.assertIsNone(plan(path=line((1, 0), (1, 3), (1, 25))))
        self.assertIsNone(
            plan(extra=(cross, (track, {"subclass": "tram", "layer": 1})))
        )
        self.assertIsNotNone(
            plan(extra=(cross, (track, {"subclass": "tram", "layer": -1})))
        )

    def test_concourse_link_preserves_walk_level_and_requires_every_opening(self):
        axis = line((0, -6), (0, -4), (0, 0))
        main = shapely.box(-2, -6, 2, 1)
        hall = BuildingPassage(
            axis, main, FOOTWAY, 0, 3, vault=False, ground_branches=(axis,)
        )
        floor = HallConcourse(
            main, line((-1, -6), (1, -6)), 0, shapely.box(-1, -4, 0, -1), 42, 1, axis, 3
        )

        def block(a, b, passages=()):
            return building_form(
                shapely.box(a, -8, b, 8), 0, 5, Survey([]), None, passages, "wall", None
            )

        # Clipping the cut to the oblique facade before subtraction leaves
        # a full-height sliver across the walk despite its negligible area.
        facade = [(4, -8), (4.1, 8)]
        host = replace(
            block(-4, 4, (hall,)),
            polygon=shapely.Polygon([(-4, -8), *facade, (-4, 8)]),
        )
        next_block = replace(
            block(4, 12), polygon=shapely.Polygon([*facade, (12, 8), (12, -8)])
        )
        last = block(12, 20)
        walk = FOOTWAY | {"level": 1}
        corridor = {"class": "path", "subclass": "corridor"}
        branch = (line((4, 0), (0, 0)), walk)
        link = (line((16, 0), (4, 0)), corridor)
        interior = (line((16, 3), (16, 0), (17, 0)), walk | {"indoor": 1})
        extent = shapely.box(-10, -10, 22, 12)
        empty = shapely.Polygon()

        def fit(
            path=link,
            target=interior,
            end=last,
            reserved=empty,
            window=extent,
        ):
            return connect_hall(
                [target, path, branch],
                floor,
                hall,
                host,
                [end, next_block],
                reserved,
                window,
            )

        joined, opening, forms = fit()
        self.assertEqual(joined.elevation, floor.elevation)
        self.assertEqual(joined.link.route.length, 16)
        second = (line((4, 0), (16, 3)), corridor)
        alternate, _, _ = connect_hall(
            [interior, link, branch, second], floor, hall, host, [last, next_block],
            empty, extent, rejected={joined.link.corridor},
        )
        self.assertEqual(alternate.link.route.coords[-1], (16, 3))
        retained, retained_opening, retained_forms = connect_hall(
            [interior, link, branch, second], floor, hall, host, [last, next_block],
            empty, extent, rejected={joined.link.corridor, alternate.link.corridor},
        )
        self.assertIs(retained, floor)
        self.assertIs(retained_opening, hall)
        self.assertEqual(tuple(retained_forms), (host.polygon,))
        self.assertEqual(len(forms), 3)
        self.assertTrue(joined.footprint.covers(main))
        self.assertTrue(opening.corridor.covers(main))
        for form in forms.values():
            self.assertTrue(form.piers)
            self.assertEqual(form.top, host.top)
            self.assertFalse(
                any(
                    p.distance(joined.link.route) < path_width(walk) / 2 - 1e-6
                    for p in form.piers
                )
            )
        self.assertFalse(list(passage_light_seats(joined.link, joined.link.corridor)))
        seats = list(concourse_light_seats(joined))
        self.assertTrue(any(s.ceiling_seat[0] > 12 for s in seats))

        # The suggested turn still needs the full swept clearance.
        triangles = shapely.constrained_delaunay_triangles(joined.footprint)
        xy = shapely.get_coordinates(triangles).reshape(-1, 4, 2)[:, :3].reshape(-1, 2)
        faces = np.arange(len(xy)).reshape(-1, 3)
        world = LocalGeometry(
            architecture=ArchitecturePlan().with_access(
                AccessPlan(covered_walks=(joined.link,), hall_concourses=(joined,))
            ),
            geometry={"paving": (np.c_[xy, np.zeros(len(xy))], faces)}
        )
        world.support.ground_pavement_faces = {"paving": [slice(None)]}

        def turn(a, b):
            return world.paved_walk_route(
                a,
                b,
                joined.footprint,
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
                maximum_traces=4,
            )

        a, b = (0, -5), (16, 0)
        self.assertAlmostEqual(turn(a, b).length, 21)
        self.assertAlmostEqual(turn(b, a).length, 21)
        wall = np.array([[4, -1, 0], [4, 1, 0], [4, 1, 2], [4, -1, 2]], float)
        world.geometry["wall"] = (wall, np.array([[0, 1, 2], [0, 2, 3]]))
        self.assertIsNone(turn(a, b))

        narrower, _, _ = fit(path=(link[0], corridor | {"width": 1.2}))
        self.assertAlmostEqual(
            narrower.link.corridor.intersection(line((12, -2), (12, 2))).length, 1.2
        )
        for original, passage, changes in [
            fit(path=(link[0], corridor | {"access": "private"})),
            fit(path=(link[0], corridor | {"level": 2})),
            fit(target=(interior[0], walk)),
            fit(target=(interior[0], walk | {"indoor": 1, "level": 0})),
            fit(target=(line((16, -1), (16, 1)), interior[1])),
            fit(end=block(13, 20)),
            fit(end=replace(last, top=3)),
            fit(reserved=shapely.box(13, -1, 14, 1)),
            fit(window=shapely.box(-5, -8, 15, 8)),
        ]:
            self.assertIs(original, floor)
            self.assertIs(passage, hall)
            self.assertEqual(changes, {host.polygon: host})

    def test_ground_passage_retains_usable_profile_out_to_both_approaches(self):
        axis = line((0, -11), (0, 11))
        source = Survey(
            [
                ("building", self.block, HOUSE),
                ("transportation", axis, FOOTWAY | {"level": 0}),
                ("transportation", line((0, -14), (0, -11)), FOOTWAY),
                ("transportation", line((0, 11), (0, 14)), FOOTWAY),
            ]
        )
        world = assemble(source, 16)
        (passage,) = world.architecture.covered_walks
        self.assertEqual(passage.route, self.tunnel)
        self.assertTrue(world.architecture.entrance_luminaires)
        route = world.paved_walk_route(
            (0, -10),
            (0, 10),
            axis.buffer(2),
            width=0.8,
            maximum_grade=0.08,
            maximum_crossfall=0.02,
            maximum_traces=1,
        )
        self.assertIsNotNone(route)
        self.assertAlmostEqual(route.length, 20)
        xyz = np.asarray(route.coords)
        np.testing.assert_allclose(xyz[:, 2], source.height(xyz[:, :2]), atol=1e-6)

    def test_passage_guards_follow_exposed_edges_at_the_walks_elevation(self):
        def plane(bounds, z):
            xy = np.asarray(shapely.box(*bounds).exterior.coords)[:4]
            return Mesh(np.c_[xy, np.full(4, z)], np.array([[0, 1, 2], [0, 2, 3]]))

        footprint = shapely.box(-0.9, 0, 0.9, 12)
        floor = SimpleNamespace(
            surface=SurfaceSampler(plane(footprint.bounds, 2)),
            footprint=footprint,
            route=SimpleNamespace(
                sections=np.array([[[-0.9, 0], [0.9, 0]], [[-0.9, 12], [0.9, 12]]])
            ),
            side_openings=(),
            joined_edge=None,
        )
        meshes = MeshBuffers()
        for name, bounds, z in (
            ("ground", (-6, -1, 6, 13), 0),
            ("paving", (-6, -1, 6, 13), 5),
            ("paving", (-6, 7, 0, 13), 2),
        ):
            mesh = plane(bounds, z)
            meshes.add(name, mesh.vertices, mesh.triangles)
        for start, end, bottom in ((3, 5, 2), (5, 7, 4)):
            panel = np.array(
                [
                    [-0.9, start, bottom],
                    [-0.9, end, bottom],
                    [-0.9, end, 5],
                    [-0.9, start, 5],
                ]
            )
            meshes.add("wall", panel, np.array([[0, 1, 2], [0, 2, 3]]))
        draw_passage_guards(meshes, (floor,), shapely.box(-6, -1, 6, 13))
        rail = np.asarray(meshes["painted iron"][0])
        x, y = rail[:, :2].T
        left, right = x < -0.83, x > 0.83
        self.assertTrue(np.all(left | right))
        self.assertTrue((left & (y > 1) & (y < 2)).any())
        self.assertTrue((left & (y > 5.5) & (y < 6.5)).any())
        self.assertFalse((left & ((y > 7.4) | ((y > 3.1) & (y < 4.9)))).any())
        self.assertGreater(np.ptp(y[right]), 11.7)

    def test_platform_guards_follow_inner_drops_and_leave_access_open(self):
        extent = shapely.box(-8, -8, 8, 8)
        rim = shapely.box(-4, -3, 4, 3)
        footprint = extent.difference(rim)
        entry = line((-1, -3), (1, -3))
        lip = line((-2, 3), (2, 3))
        platform = SimpleNamespace(
            footprint=footprint,
            heights=lambda xy: 2 + 0.01 * xy[:, 0],
            boarding_edges=(lip,),
            landings=(SimpleNamespace(edge=entry.coords),),
        )
        xy = np.array(extent.exterior.coords)[:4]
        for height in (1.8, 0):
            meshes = MeshBuffers()
            meshes.add(
                "ground",
                np.c_[xy, np.full(4, height)],
                np.array([[0, 1, 2], [0, 2, 3]]),
            )
            draw_platform_opening_guards(meshes, (platform,), extent)
            if height:
                self.assertNotIn("painted iron", meshes)
                continue
            bars = np.asarray(meshes["painted iron"][0])
            vertices = shapely.points(bars[:, :2])
            self.assertLess(shapely.distance(vertices, rim.boundary).max(), 0.1)
            self.assertTrue((bars[:, 2] > 2.9).any())
            for point in ((-4, 0), (4, 0), (-3, -3), (3, 3)):
                self.assertTrue(
                    shapely.dwithin(vertices, shapely.Point(point), 0.4).any()
                )
            for point in ((0, -3), (0, 3)):
                self.assertFalse(
                    shapely.dwithin(vertices, shapely.Point(point), 0.9).any()
                )

    def test_platform_slot_guards_follow_both_sides_without_blocking_the_mouth(self):
        extent = shapely.box(-8, -8, 8, 8)
        slot = shapely.box(-1, -10, 1, 5)
        xy = np.array(extent.exterior.coords)[:4]
        meshes = MeshBuffers()
        meshes.add("ground", np.c_[xy, np.zeros(4)], np.array([[0, 1, 2], [0, 2, 3]]))
        platform = SimpleNamespace(
            footprint=extent.difference(slot),
            heights=lambda xy: np.full(len(xy), 2.0),
            boarding_edges=(),
            landings=(),
        )
        draw_platform_opening_guards(meshes, (platform,), extent)
        vertices, faces = map(np.asarray, meshes["painted iron"])
        panels = shapely.polygons(vertices[faces, :2])
        self.assertFalse(
            shapely.intersects(panels, shapely.box(-0.8, -8, 0.8, 4.8)).any()
        )
        for x, y in ((-1, -6), (1, -6), (0, 5), (-1, 3), (1, 3)):
            self.assertTrue(shapely.dwithin(panels, shapely.Point(x, y), 0.06).any())

    def test_platform_slot_reserves_boarding_tracks_but_not_buried_rails(self):
        extent = shapely.box(-8, -8, 8, 8)
        platform = SimpleNamespace(
            footprint=extent.difference(shapely.box(-1.7, -10, 1.7, 5)),
            heights=lambda xy: np.full(len(xy), 2.0),
            boarding_edges=(),
            landings=(),
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        for height in (1.2, -5):
            meshes = MeshBuffers()
            for name, area, z in (
                ("ground", extent, 0),
                ("rail head", shapely.box(0.7, -8, 0.8, 4), height),
            ):
                xy = np.asarray(area.exterior.coords)[:4]
                meshes.add(name, np.c_[xy, np.full(4, z)], faces)
            draw_platform_opening_guards(meshes, (platform,), extent)
            self.assertEqual("painted iron" in meshes, height < 0)

    def test_lower_crossing_is_selected_below_a_nearby_sloping_deck(self):
        deck = SimpleNamespace(
            lower_routes=shapely.box(-1, -5, 1, 5),
            height=lambda xy: 6.0 + 0.075 * xy[:, 1],
        )
        self.assertTrue(near_lower_deck([deck], (0.3, 4.0, 2.0), 38))
        self.assertFalse(near_lower_deck([deck], (0.3, 4.0, 5.4), 38))
        self.assertFalse(near_lower_deck([deck], (42.0, 4.0, 2.0), 38))

    def test_open_court_splits_the_light_run_and_short_portals_stay_clear(self):
        cut = shapely.box(-15, -1.2, 15, 1.2).difference(shapely.box(-5, -2, 10, 2))
        route = line((-15, 0), (15, 0))
        passage = BuildingPassage(route, cut, FOOTWAY, 0, 3)
        seats = list(passage_light_seats(passage, cut))
        self.assertEqual(len(seats), 2)
        for seat in seats:
            x, y, z = seat.ceiling_seat
            self.assertTrue(-15 < x < -5)
            self.assertEqual((y, z), (0, 3))
        self.assertAlmostEqual(np.mean([seat.ceiling_seat[0] for seat in seats]), -10)

    def test_covered_walk_connects_at_grade_approaches(self):
        features = [(self.block, HOUSE), *self.walks, (self.tunnel, TUNNEL)]
        source = Survey(
            [
                ("building" if props == HOUSE else "transportation", geom, props)
                for geom, props in features
            ]
        )
        meshes = assemble(source, 16)
        (passage,) = meshes.architecture.covered_walks
        self.assertLess(passage.floor_m, 0)
        lights = meshes.architecture.entrance_luminaires
        self.assertTrue(lights)
        for x, y, z in lights:
            lens = max(support_height(meshes[ENTRANCE_LIGHT_LENS], (x, y)))
            self.assertLess(z, lens)
            self.assertLess(lens, passage.crown_m)
            self.assertGreater(z - max(support_height(meshes["paving"], (x, y))), 2.9)
        for y in range(-8, 9):
            point = (0.0, y + 0.13)
            pavement = support_height(meshes["paving"], point)
            self.assertGreater(len(pavement), 0, point)
            if abs(point[1]) < 5:
                soffit = support_height(meshes["wall"], point)
                self.assertGreater(len(soffit), 0, point)
                self.assertGreater(max(soffit) - max(pavement), 2.9)
                self.assertLess(max(soffit) - max(pavement), 3.5)
                spring = max(support_height(meshes["wall"], (1.15, point[1])))
                self.assertLess(spring, max(soffit) - 0.4)
                self.assertGreater(spring, max(pavement) + 2)

        points, faces = meshes["wall"]
        walls = np.asarray(points)[faces]
        at_eye = walls[:, :, 2].max(axis=1) > 1.7
        at_eye &= walls[:, :, 2].min(axis=1) < 1.7
        mask = np.ptp(walls[:, :, 1], axis=1) < 1e-7
        blocked = (walls[:, :, 0].min(axis=1) < 0) & (walls[:, :, 0].max(axis=1) > 0)
        self.assertFalse((at_eye & mask & blocked).any())

    def test_stair_detour_preserves_bends_and_unblocked_routes(self):
        path = line((-5, 1), (0, 0), (30, 0), (35, 1))
        stair = SimpleNamespace(footprint=shapely.box(11, 0.2, 16, 2))
        revised = _clear_stairs(path, 2, (stair,))
        self.assertAlmostEqual(revised.distance(stair.footprint), 1, places=4)
        self.assertTrue(all(xy in revised.coords for xy in path.coords))
        reverse = _clear_stairs(path.reverse(), 2, (stair,))
        self.assertTrue(revised.equals_exact(reverse.reverse(), 1e-6))
        for obstacle in (
            shapely.box(11, 0.6, 16, 2),
            shapely.box(11, -1, 16, 2),
            shapely.box(1, 0.2, 3, 2),
        ):
            other = SimpleNamespace(footprint=obstacle)
            self.assertEqual(_clear_stairs(path, 2, (other,)), path)
        opposite = SimpleNamespace(footprint=shapely.box(10, -3, 13, -1.1))
        self.assertEqual(_clear_stairs(path, 2, (stair, opposite)), path)

    def test_lower_walk_follows_only_unambiguous_grounded_bridge_segments(self):
        bridge = FOOTWAY | {"brunnel": "bridge", "layer": 1}
        roof = {"class": "bridge", "brunnel": "bridge", "layer": 2}
        ground = SimpleNamespace(
            heights=lambda points: np.zeros(len(points)),
            end_breaks=lambda a, b: np.empty(0),
        )

        def solve(*segments):
            return tuple(
                covered_bridge_walks(
                    [
                        (shapely.box(-4, -7, 4, 7), roof),
                        (line((0, -17), (0, -5)), FOOTWAY),
                        *segments,
                        (line((0, 5), (0, 17)), FOOTWAY),
                    ],
                    {self.block: 10},
                    shapely.box(-20, -20, 20, 20),
                    lambda: ground,
                )
            )

        (complete,) = solve((self.tunnel, bridge))
        first = line((0, -5), (0, -1))
        middle = line((0, 2), (0, -1))
        last = line((0, 2), (0, 5))
        parts = [
            (piece, bridge | {"id": i}) for i, piece in enumerate((first, middle, last))
        ]
        for pieces in (parts, parts[::-1]):
            (walk,) = solve(*pieces)
            self.assertTrue(walk.floor.footprint.equals(complete.floor.footprint))
            self.assertTrue(all(id(piece) in walk.replaced for piece, _ in parts))
        directed = [(piece, tags | {"oneway": 1}) for piece, tags in parts]
        self.assertFalse(solve(*directed))
        directed[1] = (middle.reverse(), directed[1][1])
        for pieces in (directed, directed[::-1]):
            (walk,) = solve(*pieces)
            self.assertTrue(walk.floor.route.line.equals(complete.floor.route.line))
            self.assertEqual(walk.floor.route.line.coords[0], (0, -17))
        self.assertFalse(solve(*parts, (line((0, 2), (3, 2)), bridge)))
        self.assertFalse(solve(*parts[:2]))
        for tags in ({"level": 2}, {"indoor": 1}):
            self.assertFalse(solve((self.tunnel, bridge | tags)))
            self.assertFalse(solve(parts[0], (middle, bridge | tags), parts[2]))

    def test_covered_route_meets_graded_bank_and_keeps_its_roof(self):
        bridge = FOOTWAY | {"brunnel": "bridge", "layer": 1}
        roof = {"class": "bridge", "brunnel": "bridge", "layer": 2}
        transport = [
            (shapely.box(-4, -7, 4, 7), roof),
            (line((0, -17), (0, -5)), FOOTWAY),
            (self.tunnel, bridge),
            (line((0, 5), (0, 17)), FOOTWAY),
        ]
        ground = SimpleNamespace(
            heights=lambda points: np.zeros(len(points)),
            end_breaks=lambda a, b: np.empty(0),
        )
        walks = tuple(
            covered_bridge_walks(
                transport,
                {self.block: 10},
                shapely.box(-20, -20, 20, 20),
                lambda: ground,
            )
        )
        (walk,) = walks
        opening = walk.openings[0][1]
        points = np.array([[-3, 15], [3, 15], [3, 19], [-3, 19]])
        patch = SimpleNamespace(
            footprint=shapely.Polygon(points),
            mesh=Mesh(
                np.c_[points, 1 + points[:, 0] * 0.02], np.array([[0, 1, 2], [0, 2, 3]])
            ),
        )
        form = SimpleNamespace(polygon=self.block, top=10, passages=(opening,))
        (updated,), changes = seat_bridge_walks(walks, lambda: ground, [form], [patch])
        self.assertIs(changes[id(opening)].cover.floor, updated.floor.surface)
        ends = updated.floor.route.sections[-1]
        np.testing.assert_allclose(
            updated.floor.surface.partition_heights(ends), 1 + 0.02 * ends[:, 0]
        )
        form.top = opening.crown_m + 0.45
        (unchanged,), changes = seat_bridge_walks(
            walks, lambda: ground, [form], [patch]
        )
        self.assertIs(unchanged, walk)
        self.assertFalse(changes)

        raised_crown = updated.openings[0][1].crown_m
        for delta in (-0.01, 0.01):
            form.top = raised_crown + delta
            (_,), changes = seat_bridge_walks(
                walks, lambda: ground, [form], [patch], adjustable_roofs={self.block}
            )
            self.assertEqual(id(opening) in changes, delta > 0)

        original = building_form(
            self.block,
            0,
            raised_crown + 0.01,
            Survey([]),
            None,
            (opening,),
            "wall",
            None,
        )
        before = PassagePlan((original,), (opening,), tuple(walks))
        self.assertIs(before.seat_bridges(lambda: ground, [patch], set()), before)
        after = before.seat_bridges(lambda: ground, [patch], {self.block})
        fitted = after.forms[0]
        self.assertIs(after.bridges[0].openings[0][1], fitted.passages[0])
        self.assertIs(after.walks[0], fitted.passages[0])
        self.assertGreater(fitted.top, original.top)
        self.assertEqual(fitted.soffit, raised_crown)
        self.assertEqual(after.volumes, tuple(fitted.volumes(fitted.top)))
        self.assertIs(before.bridges[0], walk)
        self.assertIs(before.walks[0], opening)

    def test_lower_bridge_walk_opens_two_buildings_along_the_connected_route(self):
        for segments in (
            (self.tunnel,),
            (line((0, -5), (0, 1)), line((0, 5), (0, 1))),
        ):
            with self.subTest(segments=len(segments)):
                self._check_connected_walk(segments)

    def _check_connected_walk(self, segments):
        bridge = FOOTWAY | {"brunnel": "bridge", "layer": 1}
        roof = {"class": "bridge", "brunnel": "bridge", "layer": 2}
        world = assemble(
            Survey(
                [
                    ("building", self.block, HOUSE),
                    ("building", shapely.box(-4, 7, 4, 13), HOUSE),
                    ("transportation", shapely.box(-4, -7, 4, 16), roof),
                    ("transportation", line((0, -13), (0, -5)), FOOTWAY),
                    *(("transportation", part, bridge) for part in segments),
                    ("transportation", line((0, 5), (0, 11)), FOOTWAY),
                    ("transportation", line((0, 11), (0, 15)), bridge),
                ]
            ),
            20,
        )
        self.assertEqual(len(world.architecture.covered_walks), 2)
        route = indexed_surface_elevations(world["paving"])
        y, x = np.meshgrid(np.linspace(-12.9, 14.9, 279), [-0.75, 0, 0.75])
        z = route(np.c_[x.ravel(), y.ravel()]).reshape(y.shape)
        self.assertTrue(np.isfinite(z).all())
        self.assertLessEqual(np.max(abs(np.diff(z))) / 0.1, 0.08001)
        regions = list(passage_probe_regions(world.architecture.covered_walks, (0, 0)))
        for y in (-4.9, 0, 4.9, 7.1, 10, 12.9):
            floor = route([[0, y]])[0]
            ceiling = support_height(world["wall"], (0, y)).min()
            self.assertGreaterEqual(ceiling - floor, 2.5999)
            for x in (-0.9, 0.9):
                self.assertTrue(
                    any(
                        abs(x - cx) < width
                        and abs(y - cy) < length
                        and cz - height < floor < ceiling < cz + height
                        for (cx, cy, cz), (length, width, height), _ in regions
                    ),
                    (x, y),
                )
        self.assertFalse(any(5.8 < center[1] < 6.2 for center, _, _ in regions))

    def test_irradiance_region_covers_linked_sloping_walks(self):
        walks = []
        for x, floor, crown in ((0, -1, 3), (13, 1, 4.8), (100, 0, 3)):
            route = line((x, 0), (x + 9, 4))
            walks.append(
                BuildingPassage(
                    route, route.buffer(1.2, cap_style="flat"), {}, floor, crown
                )
            )
        ((center, radii, angle),) = passage_probe_regions(walks, (0, 0))
        self.assertAlmostEqual(center[2] - radii[2], -1.8)
        self.assertAlmostEqual(center[2] + radii[2], 7.1)
        planar_axes = np.array(
            [[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]]
        )
        for passage in walks[:2]:
            ring = passage.corridor.buffer(PORTAL_MARGIN_M, join_style="mitre").exterior
            projected = (np.array(ring.coords) - center[:2]) @ planar_axes
            self.assertTrue((abs(projected) <= np.asarray(radii[:2]) + 1e-6).all())
        self.assertEqual(list(passage_probe_regions(walks, (0, 100))), [])

    def test_unrepresented_wing_carries_a_walk_without_duplicating_its_neighbour(self):
        hidden = HOUSE | {"hide_3d": True, "colour": "#c68d94"}
        neighbour = shapely.box(2, -5, 4, 5)
        features = [
            ("building", self.block, hidden),
            ("building", neighbour, HOUSE),
            ("transportation", self.tunnel, TUNNEL),
            *(("transportation", g, t) for g, t in self.walks),
        ]
        meshes = assemble(Survey(features), 16)
        (passage,) = meshes.architecture.covered_walks
        self.assertTrue(passage.route.equals(self.tunnel))
        for x in (-0.75, 0, 0.75):
            for y in np.linspace(-5.5, 5.5, 45):
                floor = max(support_height(meshes["paving"], (x, y)))
                if abs(y) < 5:
                    ceiling = min(support_height(meshes["wall"], (x, y)))
                    self.assertGreater(ceiling - floor, 2.4)
        ((wing, tags),) = passage_wings(
            [(self.block, hidden), (neighbour, HOUSE)],
            [(self.tunnel, TUNNEL), *self.walks],
            shapely.box(-16, -16, 16, 16),
        )
        self.assertEqual(wing.intersection(neighbour).area, 0)
        self.assertEqual(tags["colour"], hidden["colour"])
        self.assertTrue(hidden["hide_3d"])

    def test_missing_parts_leave_one_walk_under_the_recovered_outline(self):
        features = [
            ("building", self.block, HOUSE | {"hide_3d": True}),
            ("transportation", self.tunnel, TUNNEL),
            *(("transportation", g, t) for g, t in self.walks),
        ]
        meshes = assemble(Survey(features), 16)
        (passage,) = meshes.architecture.covered_walks
        self.assertTrue(passage.route.equals(self.tunnel))
        floor = max(support_height(meshes["paving"], (0, 0)))
        ceiling = min(support_height(meshes["wall"], (0, 0)))
        self.assertGreater(ceiling - floor, 2.4)

    def test_hidden_outline_needs_an_unoccupied_complete_crossing(self):
        hidden = (self.block, HOUSE | {"hide_3d": True})
        extent = shapely.box(-16, -16, 16, 16)
        routes = [(self.tunnel, TUNNEL), *self.walks]
        for footprints, transport, window in (
            ([(self.block, hidden[1] | {"render_height": 3.2})], routes, extent),
            ([hidden], routes[:-1], extent),
            ([hidden], routes, self.block),
            ([hidden, (shapely.box(-1, -5, 1, 5), HOUSE)], routes, extent),
            ([hidden], [*routes, (line((-6, 0), (6, 0)), FOOTWAY)], extent),
        ):
            self.assertFalse(list(passage_wings(footprints, transport, window)))

    def test_tunnels_without_two_exposed_pedestrian_approaches_stay_buried(self):
        extent = shapely.box(-30, -30, 30, 30)
        independent = shapely.affinity.translate(self.tunnel, xoff=12)
        under_second_block = shapely.box(-4, 4, 4, 8)
        cases = [
            ([(self.tunnel, TUNNEL), self.walks[0]], [self.block]),
            ([(independent, TUNNEL), *self.walks], [self.block]),
            ([(self.tunnel, TUNNEL), *self.walks], [self.block, under_second_block]),
        ]
        for transport, footprints in cases:
            with self.subTest(transport=transport):
                self.assertFalse(
                    building_passages(transport, footprints, extent, Survey([]).height)
                )

    def test_stone_surround_follows_an_oblique_wall_without_narrowing_the_walk(self):
        features = [
            ("building", self.block, HOUSE),
            ("transportation", line((-1, -9), (-1, -5)), FOOTWAY),
            ("transportation", line((-1, -5), (1, 5)), TUNNEL),
            ("transportation", line((1, 5), (1, 9)), FOOTWAY),
        ]
        points, faces = assemble(Survey(features), 16)["portal stone"]
        points = np.asarray(points)
        self.assertLess(points[:, 1].min(), -5.08)
        self.assertGreater(points[:, 1].max(), 5.08)

        triangles = points[faces]
        at_eye = (triangles[:, :, 2].min(axis=1) <= 1.7) & (
            triangles[:, :, 2].max(axis=1) >= 1.7
        )
        axis = np.array([-5.0, 1.0]) / np.sqrt(26.0)
        spans = triangles[at_eye, :, :2] @ axis
        self.assertTrue(
            np.all(
                (spans.min(axis=1) >= PORTAL_WIDTH_M / 2 - 1e-7)
                | (spans.max(axis=1) <= -PORTAL_WIDTH_M / 2 + 1e-7)
            )
        )
