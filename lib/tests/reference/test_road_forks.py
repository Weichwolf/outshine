import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.returning_road_forks import returning_road_fork
from outshine.architecture.transport.road_bridge_relays import RoadBridgeRelay
from outshine.architecture.transport.road_deck_connection import (
    FittedRoadConnection,
    RoadDeckContact,
    plan_deck_departure,
)
from outshine.architecture.transport.road_fork_inlets import road_fork_inlets
from outshine.architecture.transport.road_forks import (
    ForkCourse,
    RoadFork,
    RoadForkExit,
    ground_exit_continuations,
    mapped_linked_road_forks,
    mapped_road_forks,
    road_fork_exits,
)
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteFrontier,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_portals import RouteBridgeJoint, RoutePortal
from outshine.architecture.transport.route_tiles import geography, grid_point
from outshine.architecture.transport.surface import close_surface, slab_for_rendering
from outshine.architecture.transport.surface_rail import surface_rail_blockers
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import route_area
from outshine.terrain.lattice import terrain_grid
from outshine.world.geometry_products import (
    LocalGeometry,
    SupportProducts,
    UnfittedRouteSurface,
    ViaductSurface,
)
from outshine.world.road_connection_repairs import (
    RoadConnectionRepair,
    _clearance_floors,
    _retained_floors,
    accepts_road_connection,
    protected_road_cuts,
)
from outshine.world.road_departure_junctions import ground_departure_junctions
from outshine.world.road_fork_departures import fit_fork_departure
from outshine.world.road_fork_pavement import unbuilt_departure_sections
from outshine.world.road_fork_repairs import _fork_layout, _layouts, road_fork_repairs
from outshine.world.road_merge_approaches import separated_merge_exits
from shapely.ops import substring


def _path(way, coords, layer, direction=1):
    role = "bridge" if layer else ""
    domain = ("land", layer, role, "", False)
    return RoutePath(
        ((14, 8192, 8192), way),
        RouteAttributes(
            "motorway",
            domain,
            (direction,),
            frozenset({"motor"}),
            (("class", "motorway"),),
        ),
        tuple(RouteNode(grid_point(x / 111000, y / 111000), domain) for x, y in coords),
    )


def _project(lon, lat):
    return np.column_stack((lon, lat)) * 111000


def _linked_fork_graph():
    ground = _path(21, [(0, -170), (0, -80)], 0)
    stem = _path(22, [(0, -80), (0, -40)], 1)
    direct = _path(23, [(0, -40), (-70, 0)], 1)
    link = _path(24, [(0, -40), (55, 0), (100, 60)], 1)
    north = _path(25, [(100, 60), (100, 130)], 1)
    east = _path(26, [(100, 60), (170, 85)], 1)
    exits = (
        _path(27, [(-70, 0), (-150, 46)], 0),
        _path(28, [(100, 130), (100, 220)], 0),
        _path(29, [(170, 85), (250, 114)], 0),
    )
    drive = frozenset({"motor"})
    entry = RoutePortal(
        ground.nodes[-1],
        stem.nodes[0],
        ground.nodes[0].point,
        stem.nodes[1].point,
        drive,
        frozenset(),
    )
    portals = tuple(
        RoutePortal(
            route.nodes[0],
            branch.nodes[-1],
            route.nodes[1].point,
            branch.nodes[-2].point,
            frozenset(),
            drive,
        )
        for branch, route in zip((direct, north, east), exits, strict=True)
    )
    return RouteGraph(
        (ground, stem, direct, link, north, east, *exits), (), (), (), (entry, *portals)
    )


class RoadForkTest(unittest.TestCase):
    def test_pedestrian_crossing_does_not_reserve_a_lower_carriageway(self):
        ground = SimpleNamespace(
            features=(
                (
                    "transportation",
                    shapely.LineString([(0, -6), (0, 6)]),
                    {"class": "path", "subclass": "footway", "id": 5},
                ),
                (
                    "transportation",
                    shapely.LineString([(8, -6), (8, 6)]),
                    {"class": "service", "id": 6},
                ),
            )
        )
        layout = SimpleNamespace(
            cuts=shapely.box(-10, -3, 12, 3), ground_sources=frozenset()
        )
        cuts = protected_road_cuts(ground, layout)
        self.assertTrue(cuts.covers(shapely.Point(0, 0)))
        self.assertFalse(cuts.covers(shapely.Point(8, 0)))

    def test_fits_a_departure_without_replacing_the_through_pavement(self):
        from time import monotonic

        from outshine.architecture.transport.bridge_junctions import patch_mesh
        from outshine.architecture.transport.road_bridges import BridgeGround
        from outshine.terrain.ground_surface import indexed_surface_elevations

        def flat(xy):
            return np.zeros(len(xy))

        road = shapely.box(-45, -4, 220, 4)
        footprint = shapely.box(-45, -6, 220, 6).union(shapely.box(0, -6, 170, 38))
        deck = Viaduct(
            footprint,
            road,
            2,
            frozenset(),
            shapely.Polygon(),
            np.zeros(2),
            np.array([1, 0]),
            265.0,
            7.0,
            0.0,
            outline_id=41,
        )
        elevated = shapely.LineString([(0, 0), (25, 17), (100, 23), (205, 27)])
        terminal = shapely.LineString([(205, 27), (250, 27)])
        axis = shapely.LineString([*elevated.coords, terminal.coords[-1]])
        exit = RoadForkExit(
            ForkCourse(axis, ((43, 2, elevated), (44, 0, terminal)), ()), axis
        )
        through = replace(exit, deck=deck)
        fork = RoadFork(
            exit.course,
            exit.course,
            (exit.course, exit.course),
            (("class", "motorway"), ("layer", 2)),
        )
        fork = replace(
            fork, stem=replace(exit.course, axis=shapely.LineString([(-10, 0), (0, 0)]))
        )
        source = SimpleNamespace(
            features=(), height=flat, optimize_bridge_surfaces=False
        )
        ground = BridgeGround(source, *terrain_grid(source, 320))
        retained = patch_mesh(road, deck.height, np.zeros(2), 4.0)
        slab_top = patch_mesh(footprint, deck.height, np.zeros(2), 4.0)
        slab = close_surface(slab_top, 1.0)
        pavement = patch_mesh(route_area(terminal, 8), flat, np.zeros(2), 3.0)
        mesh = MeshBuffers()
        mesh.add("road", retained.vertices, retained.triangles)
        mesh.add("road", pavement.vertices, pavement.triangles)
        mesh.add("bridge deck", slab.vertices, slab.triangles)
        landing = SimpleNamespace(
            footprint=shapely.box(-63, -4, -40, 4),
            deck_pavement=shapely.box(-45, -4, -40, 4),
            joins=(shapely.LineString([(-40, -4), (-40, 4)]),),
        )
        built = replace(deck, shore_approaches=(landing,))
        record = ViaductSurface(
            built,
            {
                "road": slice(0, len(retained.triangles)),
                "bridge deck": slice(0, len(slab.triangles)),
            },
        )
        world = LocalGeometry(
            mesh,
            support=SupportProducts(
                raised_pavement_faces={"road": record.faces["road"]}
            ),
            viaduct_surfaces=(record,),
        )
        reserved = shapely.box(74, 15, 108, 33)
        plan = plan_deck_departure(deck, axis, 3.75, 45.0, reserved)
        self.assertIsNone(plan)
        repair = fit_fork_departure(
            source,
            world,
            fork,
            (through, exit),
            3.75,
            ((43, 2, elevated),),
            ground,
            pavement,
            indexed_surface_elevations((pavement.vertices, pavement.triangles)),
            shapely.Polygon(),
            retained=(),
            extent=shapely.box(-320, -320, 320, 320),
            deadline=monotonic() + 8.0,
            planning_decks=(deck,),
        )
        self.assertIsNotNone(repair)
        (parent,) = repair.replace_decks((deck,))
        self.assertTrue(parent.pavement.equals(road))
        self.assertTrue(parent.footprint.covers(landing.deck_pavement))
        self.assertLess(parent.footprint.area, footprint.area)
        self.assertTrue(repair.connections[0].contacts[0].matches_deck(parent))
        self.assertTrue(
            repair.keeps_clearance(
                replace(world, viaduct_surfaces=(replace(record, deck=parent),))
            )
        )
        self.assertFalse(
            repair.keeps_clearance(
                replace(
                    world,
                    viaduct_surfaces=(ViaductSurface(parent, {"road": slice(0, 1)}),),
                )
            )
        )

        terminal_path = _path(44, [(205, 27), (250, 27)], 0)
        junction = _project(*geography(terminal_path.nodes[-1].point))[0]
        tail = shapely.LineString([(205, 27), junction])
        full = shapely.LineString([*elevated.coords, junction])
        depart = replace(
            exit,
            axis=full,
            course=ForkCourse(
                full, ((43, 2, elevated), (44, 0, tail)), terminal_path.nodes
            ),
        )
        arms = []
        receiving = []
        for way, kind, width, tip in (
            (45, "secondary", 6.5, (332, 27)),
            (46, "tertiary", 6.0, (250, 98)),
            (47, "service", 3.4, (250, -45)),
        ):
            arm = _path(way, [(250, 27), tip], 0)
            arms.append(
                replace(
                    arm,
                    attributes=replace(
                        arm.attributes,
                        kind=kind,
                        tags=(("class", kind),),
                        directions=(1, -1),
                    ),
                )
            )
            course = shapely.LineString(
                _project(*np.asarray([geography(node.point) for node in arm.nodes]).T)
            )
            receiving.append(
                route_area(substring(course, 10, course.length), width + 1)
            )
        graph = RouteGraph((terminal_path, *arms), (), (), (), ())
        source.metric = _project
        driveway = shapely.LineString([(295, 21), (295, 34)])
        source.features = (
            *source.features,
            ("transportation", driveway, {"class": "service", "id": 48}),
        )
        receivers = patch_mesh(shapely.union_all(receiving), flat, np.zeros(2), 2.0)
        unopposed = next(ground_departure_junctions(depart, graph, _project, receivers))
        (unopposed_east,) = (arm for arm in unopposed if arm.source == 45)
        self.assertTrue(unopposed_east.course.interpolate(unopposed_east.tie_m).x > 295)
        joined = fit_fork_departure(
            source,
            world,
            fork,
            (through, depart),
            3.75,
            ((43, 2, elevated),),
            ground,
            receivers,
            indexed_surface_elevations((receivers.vertices, receivers.triangles)),
            shapely.Polygon(),
            retained=(),
            extent=shapely.box(-320, -320, 355, 320),
            deadline=monotonic() + 8.0,
            planning_decks=(deck,),
            graph=graph,
        )
        self.assertIsNotNone(joined)
        (connection,) = joined.connections
        self.assertEqual(len(connection.road.ground_anchors), 3)
        self.assertEqual({w for _, w in connection.road.road_widths}, {3.4, 6.0, 6.5})
        self.assertTrue(
            {45, 46, 47}.issubset(
                part.source for part in connection.road.ground_replacements
            )
        )
        (east,) = (
            part for part in connection.road.ground_replacements if part.source == 45
        )
        self.assertGreater(east.axis.length, unopposed_east.tie_m / 2)
        self.assertTrue(route_area(east.axis, 6.5).disjoint(route_area(driveway, 3.4)))

        paths = (
            (50, shapely.LineString([(268, 44), (279, 28)])),
            (51, shapely.LineString([(279, 28), (290, 44)])),
        )
        source.features = (
            *source.features,
            *(
                (
                    "transportation",
                    path,
                    {"class": "path", "subclass": "cycleway", "id": key, "oneway": 1},
                )
                for key, path in paths
            ),
        )
        original_paths = patch_mesh(
            shapely.union_all([route_area(path, 1.8) for _, path in paths]),
            flat,
            np.zeros(2),
            1.0,
        )
        mesh.add("sidewalk", original_paths.vertices, original_paths.triangles)
        world.support.ground_pavement_faces["sidewalk"] = (
            slice(0, len(original_paths.triangles)),
        )
        moved = fit_fork_departure(
            source,
            world,
            fork,
            (through, depart),
            3.75,
            ((43, 2, elevated),),
            ground,
            receivers,
            indexed_surface_elevations((receivers.vertices, receivers.triangles)),
            shapely.Polygon(),
            retained=(),
            extent=shapely.box(-320, -320, 355, 320),
            deadline=monotonic() + 8.0,
            planning_decks=(deck,),
            graph=graph,
        )
        self.assertIsNotNone(moved)
        (adjusted,) = moved.connections
        self.assertEqual(
            {walk.replacement.source for walk in adjusted.road.relocated_walks},
            {50, 51},
        )

    def test_unbuilt_departure_uses_emitted_pavement_on_its_own_level(self):
        deck = SimpleNamespace(
            outline_id=7, outline_layer=2, footprint=shapely.box(-10, -5, 110, 5)
        )
        lower = SimpleNamespace(outline_id=8, outline_layer=1, footprint=deck.footprint)
        branch = shapely.LineString([(0, 0), (100, 0)])
        ground = shapely.LineString([(100, 0), (120, 0)])
        axis = shapely.LineString([(0, 0), (100, 0), (120, 0)])
        exit = RoadForkExit(
            ForkCourse(axis, ((17, 2, branch), (18, 0, ground)), ()), axis
        )
        through = replace(exit, deck=deck)
        mesh = MeshBuffers()
        for material, start, end, z in (
            ("road", -10, 25, 10),
            ("road", 25, 110, 4),
            ("road", 25, 110, 10),
            ("bridge deck", -10, 110, 9),
        ):
            xy = np.asarray(shapely.box(start, -5, end, 5).exterior.coords)[:4]
            mesh.add(material, np.c_[xy, np.full(4, z)], [[0, 1, 2], [0, 2, 3]])
        records = (
            ViaductSurface(deck, {"road": slice(0, 2), "bridge deck": slice(0, 2)}),
            ViaductSurface(lower, {"road": slice(2, 4)}),
        )
        world = LocalGeometry(mesh, viaduct_surfaces=records)
        extent = shapely.box(-130, -130, 130, 130)

        def gaps(scene, bounds=extent):
            return unbuilt_departure_sections(
                scene, (0, 0), (through, exit), 3.75, bounds, set()
            )

        ((way, layer, missing),) = gaps(world)
        self.assertEqual((way, layer), (17, 2))
        self.assertAlmostEqual(missing.length, 75, delta=0.01)
        self.assertFalse(gaps(world, shapely.box(-25, -25, 28, 25)))
        self.assertFalse(gaps(replace(world, viaduct_surfaces=records[1:])))
        repaired = (*records, ViaductSurface(deck, {"road": slice(4, 6)}))
        self.assertFalse(gaps(replace(world, viaduct_surfaces=repaired)))

        short_ground = shapely.LineString([(29, 0), (49, 0)])
        short_axis = shapely.LineString([(0, 0), (25, 0), (27, 0), (29, 0), (49, 0)])
        split_course = replace(
            exit.course,
            axis=short_axis,
            sections=(
                (17, 2, shapely.LineString([(0, 0), (25, 0)])),
                (19, 2, shapely.LineString([(25, 0), (27, 0)])),
                (20, 2, shapely.LineString([(27, 0), (29, 0)])),
                (18, 0, short_ground),
            ),
        )
        gaps = unbuilt_departure_sections(
            world,
            (0, 0),
            (through, replace(exit, course=split_course, axis=short_axis)),
            3.75,
            extent,
            set(),
        )
        self.assertEqual([way for way, _, _ in gaps], [19, 20])

    def test_ground_exit_can_reach_the_next_mapped_junction(self):
        graph = _linked_fork_graph()
        received = graph.paths[-1]
        onward = _path(30, [(250, 114), (268, 120), (286, 125)], 0)
        beyond = _path(31, [(286, 125), (310, 130)], 0)
        local = _path(32, [(286, 125), (283, 150)], 0)
        local = replace(
            local,
            attributes=replace(
                local.attributes,
                kind="service",
                directions=(1, -1),
                tags=(("class", "service"),),
            ),
        )
        extended_graph = replace(graph, paths=(*graph.paths, onward, beyond, local))
        axis = shapely.LineString(
            _project(*np.asarray([geography(node.point) for node in received.nodes]).T)
        )
        exit = RoadForkExit(
            ForkCourse(axis, ((29, 0, axis),), received.nodes),
            axis,
        )
        retained = replace(exit, deck=SimpleNamespace())

        ((unchanged, continuation),) = tuple(
            ground_exit_continuations((retained, exit), extended_graph, _project)
        )
        self.assertIs(unchanged, retained)
        self.assertEqual([way for way, _, _ in continuation.course.sections], [29, 30])
        self.assertEqual(continuation.course.nodes[-1], onward.nodes[-1])
        self.assertEqual(continuation.ground_section_count, 2)
        self.assertGreater(continuation.axis.length, axis.length + 30)

        reverse = replace(
            onward, attributes=replace(onward.attributes, directions=(-1,))
        )
        reversed_graph = replace(
            extended_graph, paths=(*graph.paths, reverse, beyond, local)
        )
        self.assertFalse(
            tuple(ground_exit_continuations((exit,), reversed_graph, _project))
        )

    def test_realigns_crossing_approaches_to_the_same_directed_merge(self):
        incoming = _path(51, [(0, 0), (175, 0), (225, 0)], 1)
        other = _path(52, [(70, 9), (180, 9), (225, 0)], 1)
        landed = shapely.box(200, -6, 257, 14)
        deck = SimpleNamespace(outline_id=101, outline_layer=1, footprint=landed)
        raw = shapely.LineString(
            _project(*np.asarray([geography(node.point) for node in incoming.nodes]).T)
        )
        exit = RoadForkExit(ForkCourse(raw, ((51, 1, raw),), incoming.nodes), raw, deck)
        fitted = shapely.LineString([(70, 8), (100, -3), (125, -3), (153, 8), (201, 8)])
        footprint = route_area(fitted, 3.75)
        connection = FittedRoadConnection(
            SimpleNamespace(axes=(fitted,), footprint=footprint),
            (
                RoadDeckContact(
                    101, 1, landed, shapely.LineString([(201, 6), (201, 10)])
                ),
            ),
            ((52, 1, fitted),),
        )

        graph = RouteGraph((incoming, other), (), (), (), ())
        alternatives = tuple(
            separated_merge_exits((exit,), 3.75, (connection,), graph, _project)
        )
        self.assertTrue(alternatives)
        for (alternative,) in alternatives:
            self.assertEqual(alternative.axis.coords[0], raw.coords[0])
            self.assertEqual(alternative.axis.coords[-1], raw.coords[-1])
            self.assertIs(alternative.course, exit.course)
            self.assertLessEqual(
                route_area(alternative.axis, 3.75).intersection(footprint).area, 1e-10
            )

        reversed_path = replace(
            other, attributes=replace(other.attributes, directions=(-1,))
        )
        opposing = replace(graph, paths=(incoming, reversed_path))
        self.assertFalse(
            tuple(
                separated_merge_exits((exit,), 3.75, (connection,), opposing, _project)
            )
        )

    def setUp(self):
        entry = _path(1, [(0, -40), (0, 0)], 0)
        stem = _path(2, [(0, 0), (0, 15)], 1)
        west = _path(3, [(0, 15), (-28, 42)], 1)
        east = _path(4, [(0, 15), (30, 42)], 1)
        upper = _path(5, [(30, 42), (45, 80)], 3)
        unrelated = _path(6, [(0, 15), (0, 42)], 2)
        portal = RoutePortal(
            entry.nodes[-1],
            stem.nodes[0],
            entry.nodes[0].point,
            stem.nodes[1].point,
            frozenset({"motor"}),
            frozenset(),
        )
        joint = RouteBridgeJoint(
            east.nodes[-1], upper.nodes[0], east.nodes[0].point, True, False
        )
        self.graph = RouteGraph(
            (entry, stem, west, east, upper, unrelated),
            (),
            (),
            (),
            (portal,),
            bridge_joints=(joint,),
        )

    def test_fork_uses_the_preceding_ground_way_and_keeps_the_upstream_split(self):
        entry, *decks = self.graph.paths
        tip = _path(1, [(0, -5), (0, 0)], 0)
        approach = _path(7, [(0, -50), (0, -5)], 0)
        upstream = _path(8, [(0, -90), (0, -50)], 0)
        downstream_branch = _path(9, [(0, -50), (25, -50)], 0)
        (portal,) = self.graph.portals
        self.assertEqual(entry.nodes[-1], tip.nodes[-1])
        graph = replace(
            self.graph,
            paths=(upstream, downstream_branch, approach, tip, *decks),
            portals=(replace(portal, ground_next=tip.nodes[0].point),),
        )
        (fork,) = mapped_road_forks(graph, _project, shapely.box(-100, -100, 100, 100))
        self.assertEqual([way for way, _, _ in fork.inlet.sections], [7, 1])
        exits = []
        for index, branch in enumerate(fork.exits):
            end = np.asarray(branch.axis.coords[-1])
            area = shapely.Point(end).buffer(12)
            deck = Viaduct(
                area,
                area,
                branch.sections[-1][1],
                frozenset(),
                shapely.Polygon(),
                end,
                np.array([0, 1]),
                24.0,
                10.0,
                0.0,
                outline_id=index + 1,
            )
            exits.append(RoadForkExit(branch, branch.axis, deck))
        ground = Mesh(
            np.array([[-4, -50, 0], [4, -50, 0], [4, -15, 0], [-4, -15, 0]]),
            [(0, 1, 2), (0, 2, 3)],
        )
        layout, _ = next(_layouts(fork, (), tuple(exits), ground, 3.75, 0.07))
        self.assertEqual(layout.ground_sources, {1, 7})
        self.assertTrue(-50 < layout.axes[0].coords[0][1] < -15)
        self.assertFalse(layout.cuts.intersects(shapely.Point(0, -50)))

    def test_returning_fork_requires_one_crossing_and_two_retained_decks(self):
        extent = shapely.box(-100, -100, 100, 100)
        (fork,) = mapped_road_forks(self.graph, _project, extent)
        direct, loop = fork.exits
        crossing_axis = shapely.LineString(
            [loop.axis.coords[0], (25, 15), (25, -20), (-20, -20)]
        )
        deck = object()
        ends = (
            RoadForkExit(direct, direct.axis, deck),
            RoadForkExit(loop, crossing_axis, deck),
        )
        plan = returning_road_fork(fork, ends)
        self.assertIs(plan.returning, ends[1])
        self.assertIs(plan.direct, ends[0])
        self.assertAlmostEqual(plan.crossing.y, -20.0)
        self.assertIsNone(
            returning_road_fork(fork, (ends[0], replace(ends[1], deck=None)))
        )
        self.assertIsNone(
            returning_road_fork(fork, (replace(ends[0], axis=crossing_axis), ends[1]))
        )

    def test_fork_keeps_its_rendered_pavement_after_float32_edge_welding(self):
        edge, weld = 258.00002, 258.00003
        xy = [(x, y) for y in (0, 1) for x in (edge, weld, 260)]
        top = Mesh(
            np.c_[xy, np.full(6, 4.0)], [(0, 1, 3), (1, 4, 3), (1, 2, 4), (2, 5, 4)]
        )
        road = SimpleNamespace(
            top=top,
            solid=close_surface(top, 0.3),
            footprint=shapely.box(edge, 0, 260, 1),
            ground_anchors=(),
        )
        repair = RoadConnectionRepair(
            FittedRoadConnection(road, ()), shapely.Polygon(), ()
        )
        slab, count = slab_for_rendering(road.solid, len(top.triangles))
        self.assertLess(count, len(top.triangles))
        world = LocalGeometry(MeshBuffers(road=(slab.vertices, slab.triangles[:count])))
        world.architecture.bridge_networks = (road,)
        self.assertTrue(accepts_road_connection(world, repair))

        clipped = slab.vertices.copy()
        clipped[np.isclose(clipped[:, 0], np.float32(edge)), 0] += 0.01
        world.geometry["road"] = clipped, slab.triangles[:count]
        self.assertFalse(accepts_road_connection(world, repair))

    def test_fork_opens_the_full_clearance_of_a_retained_track(self):
        track = shapely.LineString([(-8, 0), (8, 0)])
        unbuilt = shapely.LineString([(-8, 5), (8, 5)])
        deck = shapely.box(-3, -6, 3, 6)
        half = BALLAST_WIDTH / 2
        ballast = deck.intersection(track.buffer(half - 0.01))
        source = SimpleNamespace(surface_rail_lines=(track, unbuilt))
        floors = (("rail ballast", None, ballast, 4.7),)
        ((_, reserved, _),) = _clearance_floors(source, floors, deck)
        old = SimpleNamespace(footprint=deck, lower_routes=ballast, supports=())
        new = SimpleNamespace(footprint=deck, lower_routes=reserved, supports=())

        old_blocker = surface_rail_blockers((), (old,)).buffer(half)
        new_blocker = surface_rail_blockers((), (new,)).buffer(half)
        self.assertTrue(track.intersects(old_blocker))
        self.assertFalse(track.intersects(new_blocker))
        self.assertTrue(unbuilt.intersects(new_blocker))

    def test_fork_retains_both_directed_exits_and_evidenced_layer_change(self):
        extent = shapely.box(-100, -100, 100, 100)
        graph = self.graph
        duplicate = replace(graph.paths[2], source=((14, 8191, 8192), 3))
        shuffled = replace(graph, paths=(duplicate, *graph.paths[::-1]))
        for observed in (graph, shuffled):
            (fork,) = mapped_road_forks(observed, _project, extent)
            self.assertEqual(
                [
                    [(way, level) for way, level, _ in part.sections]
                    for part in (fork.inlet, fork.stem, *fork.exits)
                ],
                [[(1, 0)], [(2, 1)], [(3, 1)], [(4, 1), (5, 3)]],
            )
            self.assertEqual(fork.inlet.axis.coords[-1], fork.stem.axis.coords[0])
            self.assertTrue(
                all(
                    branch.axis.coords[0] == fork.stem.axis.coords[-1]
                    for branch in fork.exits
                )
            )

    def test_reversed_exit_does_not_become_an_outbound_lane(self):
        east = self.graph.paths[3]
        wrong = replace(east, attributes=replace(east.attributes, directions=(-1,)))
        graph = replace(
            self.graph, paths=(*self.graph.paths[:3], wrong, *self.graph.paths[4:])
        )
        self.assertEqual(
            tuple(
                mapped_road_forks(graph, _project, shapely.box(-100, -100, 100, 100))
            ),
            (),
        )

    def test_linked_forks_report_external_inlets_and_tile_frontiers(self):
        graph = _linked_fork_graph()
        link, east = graph.paths[3], graph.paths[5]
        inlet = _path(30, [(85, -80), (55, 0)], 1)
        cut = RouteFrontier(east.source, east.nodes[-1], ((14, 8193, 8192),))
        graph = replace(
            graph,
            paths=(*graph.paths, inlet),
            frontiers=(cut,),
            portals=graph.portals[:-1],
        )
        forks = tuple(
            mapped_road_forks(graph, _project, shapely.box(-260, -260, 260, 260))
        )
        (linked,) = mapped_linked_road_forks(graph, _project, forks)
        self.assertEqual(linked.inlets, ((inlet.nodes[0], link.nodes[1]),))
        self.assertEqual(linked.frontiers, (cut,))
        self.assertEqual(
            [
                part.sections[0][0]
                for part in (linked.direct, linked.connector, *linked.branches)
            ],
            [23, 24, 25, 26],
        )

    def test_world_fits_linked_forks_only_with_all_four_ground_ports(self):
        graph = _linked_fork_graph()
        radius = 270
        source = SimpleNamespace(
            metric=_project,
            road_bridge_graph=graph,
            features=[],
            viaduct_context=(),
            height=lambda xy: np.zeros(len(xy)),
        )
        source.road_terrain = SimpleNamespace(
            grid=lambda radius: terrain_grid(source, radius)
        )
        mesh = MeshBuffers()
        for path in (graph.paths[0], *graph.paths[-3:]):
            axis = shapely.LineString(
                _project(*np.asarray([geography(node.point) for node in path.nodes]).T)
            )
            vertices = np.asarray(route_area(axis, 9.0).exterior.coords)[:4]
            mesh.add("road", np.c_[vertices, np.zeros(4)], [[0, 1, 2], [0, 2, 3]])
        world = LocalGeometry(
            mesh,
            support=SupportProducts(ground_pavement_faces={"road": (slice(0, 8),)}),
        )
        probes = np.array(
            [(0, -60), (-35, -20), (55, 0), (100, 60), (100, 95), (135, 72.5)]
        )
        for way, area in (
            (22, shapely.box(-3, -70, 3, -55)),
            (23, shapely.box(-42, -24, -28, -16)),
            (25, shapely.box(97, 80, 103, 110)),
        ):
            with self.subTest(unfitted_way=way):
                world = replace(
                    world,
                    unfitted_routes=(
                        UnfittedRouteSurface(way, area, "road", slice(0, 0)),
                    ),
                )
                repair = next(road_fork_repairs(source, world, radius))
                road = repair.connection.road
                self.assertEqual(len(road.ground_anchors), 4)
                self.assertEqual(
                    {
                        way
                        for way, layer, _ in repair.connection.replaced_source_sections
                        if layer
                    },
                    {22, 23, 24, 25, 26},
                )
                self.assertTrue(np.isfinite(road.height(probes)).all())
        unrelated = replace(world.unfitted_routes[0], footprint=shapely.box(0, 0, 3, 4))
        self.assertIsNone(
            next(
                road_fork_repairs(
                    source, replace(world, unfitted_routes=(unrelated,)), radius
                ),
                None,
            )
        )
        source.road_bridge_graph = replace(graph, portals=graph.portals[:-1])
        self.assertIsNone(next(road_fork_repairs(source, world, radius), None))

        onward = _path(30, [(250, 114), (286, 127)], 0)
        source.road_bridge_graph = replace(graph, paths=(*graph.paths, onward))
        vertices = np.asarray(mesh["road"][0])
        faces = np.asarray(mesh["road"][1])
        ground = MeshBuffers()
        ground.add("road", vertices[:12], faces[:6])
        axis = shapely.LineString(
            _project(*np.asarray([geography(node.point) for node in onward.nodes]).T)
        )
        vertices = np.asarray(route_area(axis, 9.0).exterior.coords)[:4]
        ground.add("road", np.c_[vertices, np.zeros(4)], [[0, 1, 2], [0, 2, 3]])
        extended = replace(world, geometry=ground)
        repair = next(road_fork_repairs(source, extended, 320), None)
        self.assertIsNotNone(repair)
        self.assertTrue(
            any(
                way == 30 and layer == 0
                for way, layer, _ in repair.connection.replaced_source_sections
            )
        )
        self.assertTrue(
            any(
                axis.distance(anchor.centroid) < 0.01
                for anchor in repair.connection.road.ground_anchors
            )
        )

    def test_road_fork_selects_owned_decks_and_directed_ground_exits(self):
        extent = shapely.box(-100, -100, 100, 100)
        (fork,) = mapped_road_forks(self.graph, _project, extent)
        decks = []
        for branch, key in zip(fork.exits, (11, 12), strict=True):
            _, layer, axis = branch.sections[-1]
            footprint = axis.buffer(5)
            deck = Viaduct(
                footprint,
                footprint,
                layer,
                frozenset({key}),
                shapely.Polygon(),
                np.zeros(2),
                np.array([0, 1]),
                axis.length,
                10.0,
                0.0,
                outline_id=key,
            )
            decks.append(deck)
        wrong = replace(decks[1], carriageways=frozenset({13}), outline_id=13)
        ways = {11: 3, 12: 5, 13: 4}
        seats = road_fork_exits(fork, self.graph, _project, (*decks, wrong), ways, 3.75)
        self.assertEqual([seat.deck.outline_id for seat in seats], [11, 12])
        self.assertTrue(
            all(
                seat.deck.pavement.covers(shapely.Point(seat.axis.coords[-1]))
                for seat in seats
            )
        )
        continued = replace(
            self.graph, paths=(*self.graph.paths, _path(15, [(45, 80), (81, 1300)], 3))
        )
        (long_fork,) = mapped_road_forks(continued, _project, extent)
        self.assertGreater(long_fork.exits[1].axis.length, 1200)
        long_seats = road_fork_exits(long_fork, continued, _project, decks, ways, 3.75)
        self.assertEqual(long_seats[1].deck.outline_id, 12)
        self.assertTrue(long_seats[1].axis.equals_exact(seats[1].axis, 1e-8))

        western_end = shapely.Point(fork.exits[0].axis.coords[-1]).buffer(15)
        west_deck = replace(decks[0], footprint=western_end, pavement=western_end)
        retained = west_deck, wrong
        self.assertEqual(
            road_fork_exits(fork, self.graph, _project, retained, ways, 3.75), ()
        )

        upper = self.graph.paths[4]
        ground = _path(7, [(45, 80), (51, 95), (55, 110)], 0)
        outlet = RoutePortal(
            ground.nodes[0],
            upper.nodes[-1],
            ground.nodes[1].point,
            upper.nodes[-2].point,
            frozenset(),
            frozenset({"motor"}),
        )
        graph = replace(
            self.graph,
            paths=(*self.graph.paths, ground),
            portals=(*self.graph.portals, outlet),
        )
        exits = road_fork_exits(fork, graph, _project, retained, ways, 3.75)
        self.assertIs(exits[0].deck, west_deck)
        self.assertIsNone(exits[1].deck)
        self.assertEqual([way for way, _, _ in exits[1].course.sections], [4, 5, 7])
        for swap in (False, True):
            layout, _ = _fork_layout(fork, 3.75, (10.0, 10.0), exits, (), swap=swap)
            self.assertEqual(len(layout.ground_edges), 2)
            self.assertEqual(len(layout.deck_joins), 1)
        blocked = replace(outlet, exit_modes=frozenset())
        graph = replace(graph, portals=(*self.graph.portals, blocked))
        self.assertEqual(
            road_fork_exits(fork, graph, _project, retained, ways, 3.75), ()
        )

    def test_ground_inlets_share_the_observed_suffix_and_keep_the_relay(self):
        bounds = shapely.box(-120, -120, 120, 120)
        graph = self.graph
        west = _path(3, [(0, 15), (-25, 35), (-50, 60), (-80, 90)], 1)
        north_ground = _path(10, [(10, 65), (-8, 65)], 0)
        north = _path(11, [(-8, 65), (-15, 55), (-25, 35)], 1)
        west_ground = _path(12, [(-58, 85), (-38, 65)], 0)
        relay = _path(13, [(-38, 65), (-35, 60)], 1)
        domain = ("land", 1, "", "", False)
        relay = replace(
            relay,
            attributes=replace(relay.attributes, domain=domain),
            nodes=tuple(replace(node, domain=domain) for node in relay.nodes),
        )
        lateral = _path(14, [(-35, 60), (-15, 55)], 1)
        portal = RoutePortal(
            north_ground.nodes[-1],
            north.nodes[0],
            north_ground.nodes[0].point,
            north.nodes[1].point,
            frozenset({"motor"}),
            frozenset(),
        )
        road_relay = RoadBridgeRelay(
            lateral.nodes[0],
            relay.nodes[::-1],
            west_ground.nodes[-1],
            (),
            frozenset({"motor"}),
            frozenset(),
        )
        graph = replace(
            graph,
            paths=(
                *graph.paths[:2],
                west,
                *graph.paths[3:],
                north_ground,
                north,
                west_ground,
                relay,
                lateral,
            ),
            portals=(*graph.portals, portal),
            road_bridge_relays=(road_relay,),
        )
        fork = next(
            fork
            for fork in mapped_road_forks(graph, _project, bounds)
            if fork.stem.sections[0][0] == 2
        )
        seats = []
        for branch in fork.exits:
            _, layer, section = branch.sections[-1]
            end = np.array(section.coords[-1])
            area = shapely.Point(end).buffer(12)
            deck = Viaduct(
                area,
                area,
                layer,
                frozenset(),
                shapely.Polygon(),
                end,
                np.array([0, 1]),
                24.0,
                10.0,
                0.0,
                outline_id=layer,
            )
            seats.append(RoadForkExit(branch, branch.axis, deck))
        primary, nested = road_fork_inlets(graph, fork, seats, _project)
        self.assertEqual(primary.receiver, 0)
        self.assertEqual(nested.receiver, 2)
        self.assertEqual([way for way, _, _ in primary.course.sections], [10, 11])
        self.assertEqual([way for way, _, _ in nested.course.sections], [12, 13, 14])
        self.assertEqual(nested.course.axis.coords[-1], primary.course.axis.coords[-2])
        for swap in (False, True):
            layout, _ = _fork_layout(
                fork, 3.75, (8.0, 8.0, 8.0), tuple(seats), (primary, nested), swap=swap
            )
            self.assertIsNotNone(layout)
            self.assertEqual(len(layout.ground_edges), 3)
            self.assertEqual(len(layout.deck_joins), 2)
            self.assertEqual(len(layout.axes), 4)

    def test_fork_clears_raw_caps_and_preserves_fitted_walkways(self):
        built = shapely.Polygon([(0, 0), (2, 0), (0, 2)])
        raw = shapely.Polygon([(4, 0), (6, 0), (4, 2)])
        mesh = MeshBuffers()
        for outline in (built, raw):
            mesh.add(
                "sidewalk",
                np.c_[np.asarray(outline.exterior.coords)[:3], np.zeros(3)],
                [[0, 1, 2]],
            )
        world = LocalGeometry(
            geometry=mesh,
            unfitted_routes=(UnfittedRouteSurface(13, raw, "sidewalk", slice(1, 2)),),
        )
        area = shapely.box(-1, -1, 7, 3)
        ((kind, floor, retained, _),) = _retained_floors(world, area, shapely.Polygon())
        self.assertEqual(kind, "sidewalk")
        self.assertEqual(len(floor.triangles), 1)
        self.assertTrue(retained.equals(built))
        ((_, _, clearance, _),) = _retained_floors(
            world, area, shapely.Polygon(), fitted_only=False
        )
        self.assertTrue(clearance.equals(built.union(raw)))
