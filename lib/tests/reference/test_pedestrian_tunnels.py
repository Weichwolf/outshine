import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.masonry_balustrade import MasonryBalustrade
from outshine.architecture.transport.masonry_vaults import VaultProfile
from outshine.architecture.transport.pedestrian_tunnels import (
    HEADROOM,
    draw_pedestrian_tunnel,
)
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import WORLD_CELLS, grid_point
from outshine.architecture.transport.tunnel_lighting import PEDESTRIAN_LUMINAIRE_CD
from outshine.architecture.transport.walk_landings import LANDING_CROSSFALL
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.architecture_lights import architecture_spotlights
from outshine.world.mesh import assemble
from outshine.world.view import support_height

from lib.tests.reference.test_route_graph import WEST, layer, way


def metric(longitude, latitude):
    tile_size = WORLD_CELLS >> WEST[0]
    origin = (np.array(WEST[1:]) + 0.5) * tile_size
    points = np.array(
        [grid_point(lon, lat) for lon, lat in zip(longitude, latitude, strict=True)]
    )
    return (points - origin) * (128 / tile_size) * [1, -1]


class PedestrianTunnelTest(unittest.TestCase):
    def test_unlevelled_indoor_corridors_do_not_make_surface_shortcuts(self):
        foot = {"class": "path", "subclass": "footway"}
        corridor = foot | {"subclass": "corridor"}
        ways = [
            way(1, [(10, 64), (47, 64)], foot),
            way(2, [(47, 64), (81, 64)], corridor | {"brunnel": "tunnel"}),
            way(3, [(81, 64), (118, 64)], foot),
            way(4, [(64, 42), (64, 86)], corridor),
            way(5, [(64, 42), (64, 86)], corridor | {"level": 0}),
            way(6, [(64, 42), (64, 86)], corridor | {"level": -1}),
        ]
        graph = route_graph({WEST: layer(*ways, extent=128)})
        self.assertFalse(graph.portals)
        paths = {path.source[1]: path for path in graph.paths}
        self.assertEqual({paths[i].attributes.domain[3:] for i in (2, 4)}, {("", True)})
        self.assertEqual(paths[2].attributes.public_modes, {"walk"})
        self.assertEqual(paths[5].attributes.domain[3:], ("0", True))
        self.assertEqual(paths[6].attributes.domain[3:], ("-1", True))
        edges = set(graph.connections("walk"))
        self.assertFalse(any(node in paths[2].nodes for edge in edges for node in edge))
        for i in (5, 6):
            self.assertIn(tuple(paths[i].nodes), edges)
        self.assertFalse(any(a.domain != b.domain for a, b in edges))
        scene = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            metric=metric,
            transport_graph=graph,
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
        world = assemble(scene, 58)
        self.assertFalse(world.architecture.pedestrian_tunnels)
        self.assertEqual(len(support_height(world["sidewalk"], (0, 5))), 0)
        self.assertGreater(len(support_height(world["sidewalk"], (-25, 0))), 0)

    def test_layered_path_and_bridge_share_a_crossing_with_separate_floors(self):
        for lower_layer in (-1, -6):
            with self.subTest(lower_layer=lower_layer):
                self._check_layered_foot_crossing(lower_layer)

    def _check_layered_foot_crossing(self, lower_layer):
        foot = {"class": "path", "subclass": "footway", "surface": "paved"}
        ways = [
            way(1, [(20, 64), (50, 64)], foot),
            way(2, [(50, 64), (78, 64)], foot | {"brunnel": "bridge"}),
            way(3, [(78, 64), (108, 64)], foot),
            way(4, [(64, 6), (64, 63)], foot),
            way(5, [(64, 63), (64, 65)], foot | {"layer": lower_layer}),
            way(6, [(64, 65), (64, 122)], foot),
        ]

        def source():
            return SimpleNamespace(
                height=lambda xy: np.zeros(len(xy)),
                metric=metric,
                transport_graph=route_graph({WEST: layer(*ways, extent=128)}),
                features=[
                    (
                        "transportation",
                        shapely.LineString(
                            (np.asarray(entry["geometry"]["coordinates"]) - 64)
                            * [1, -1]
                        ),
                        entry["properties"],
                    )
                    for entry in ways
                ],
            )

        scene = source()
        portals = scene.transport_graph.portals
        self.assertEqual(len(portals), 4)
        self.assertEqual(sum(port.structure.domain[1] == lower_layer for port in portals), 2)
        self.assertTrue(
            all(port.enter_modes == port.exit_modes == {"walk"} for port in portals)
        )
        world = assemble(scene, 60)
        (crossing,) = world.architecture.pedestrian_tunnels
        self.assertGreater(len(world["bridge metal"][1]), 0)
        self.assertEqual(crossing.bridge.lower_layer, lower_layer)
        for xy in ((0, 0), (0.5, 0), (-0.5, 0)):
            walkways = support_height(world["sidewalk"], xy)
            self.assertEqual(len(np.unique(walkways.round(6))), 2)
            roof = support_height(world["bridge deck"], xy).min()
            self.assertAlmostEqual(roof - walkways.min(), HEADROOM)
            self.assertAlmostEqual(walkways.max(), 0.0)
        for flight in crossing.stairs:
            self.assertAlmostEqual(flight.heights[0], 0.0)
            self.assertAlmostEqual(flight.heights[-1], -2.4 - 0.3)

        scene.features[1] = (*scene.features[1][:2], ways[1]["properties"] | {"id": 2})
        balustrade = MasonryBalustrade(2.45, 1.05, 9)
        scene.masonry_vaults = {2: VaultProfile(9.0, 15.0, 3.0, balustrade=balustrade)}
        scene.height = lambda xy: (
            0.04 * xy[:, 1] * np.clip((abs(xy[:, 0]) - 4.5) / 8.0, 0, 1)
        )
        stone_world = assemble(scene, 60)
        (stone_crossing,) = stone_world.architecture.pedestrian_tunnels
        vault = stone_crossing.vault
        self.assertIsNotNone(vault)
        self.assertFalse(stone_crossing.stairs)
        plaza = (vault.roof.vertices, vault.roof.triangles)
        pier, _, _, _ = balustrade.layout(-14.0, 14.0)
        for x, height in ((pier[1], 1.02), (np.mean(pier[:2]), 0.87)):
            base = support_height(plaza, (x, -7.5)).max()
            top = support_height(stone_world["arch sandstone"], (x, -7.36)).max()
            self.assertAlmostEqual(top - base, height, delta=0.002)
        self.assertEqual(len(vault.landings), 2)
        route = shapely.box(-16.0, -0.9, 16.0, 0.9)
        for surface in (vault.roof, *(landing.mesh for landing in vault.landings)):
            points, faces = surface.vertices, surface.triangles
            walking = (
                shapely.area(
                    shapely.intersection(shapely.polygons(points[faces, :2]), route)
                )
                > 1e-8
            )
            self.assertTrue(walking.any())
            slopes = _face_gradients(points[:, :2], faces[walking], points[:, 2])
            self.assertLessEqual(abs(slopes[:, 1]).max(), LANDING_CROSSFALL + 1e-7)
        for side in (-1, 1):
            for y in (-6.2, -2.0, 1.75, 6.2):
                indoor = support_height(plaza, (side * (14 - 0.0001), y))
                lawn = support_height(stone_world["ground"], (side * (14 + 0.0001), y))
                self.assertTrue(len(indoor) and len(lawn))
                np.testing.assert_allclose(indoor, indoor[0], atol=1e-7)
                np.testing.assert_allclose(lawn, lawn[0], atol=1e-7)
                self.assertAlmostEqual(indoor[0], lawn[0], places=5)
        lower = vault.floor.vertices[0, 2]
        self.assertAlmostEqual(
            support_height(stone_world["vault brick"], (0, 0)).min() - lower, 3.0
        )
        points = np.array(
            [
                [-0.89, -7.49, lower + 1e-5],
                [0.89, -7.49, lower + 1e-5],
                [0.89, 7.49, lower + 1e-5],
                [-0.89, 7.49, lower + 1e-5],
            ]
        )
        sweep = ClearanceCut(points[[[0, 1, 2], [0, 2, 3]]], 2.4)
        for name in ("arch sandstone", "vault brick", "ground", "sidewalk"):
            self.assertFalse(sweep.intersects_surface(*stone_world[name]), name)
        side_points = points + [3.45, 0.0, 0.0]
        side_sweep = ClearanceCut(side_points[[[0, 1, 2], [0, 2, 3]]], 2.4)
        self.assertTrue(side_sweep.intersects_surface(*stone_world["vault brick"]))
        for approach in vault.approaches:
            mesh = approach.surface.mesh
            vertices, triangles = mesh.vertices, mesh.triangles
            grades = _face_gradients(vertices[:, :2], triangles, vertices[:, 2])
            self.assertLessEqual(np.linalg.norm(grades, axis=1).max(), 0.080001)
            np.testing.assert_allclose(
                vertices.reshape(-1, 3, 3)[[0, -1], :, 2],
                [[lower] * 3, [0.0] * 3],
                atol=1e-7,
            )

        ways[4]["properties"]["wheelchair"] = "yes"
        (ramped,) = assemble(source(), 60).architecture.pedestrian_tunnels
        self.assertFalse(ramped.stairs)
        sections = ramped.bore.points.mean(axis=1)
        grades = np.diff(sections[:, 2]) / np.linalg.norm(
            np.diff(sections[:, :2], axis=0), axis=1
        )
        self.assertLessEqual(np.max(np.abs(grades)), 0.08001)
        ways[4]["properties"].pop("layer")
        self.assertFalse(assemble(source(), 60).architecture.pedestrian_tunnels)

    def test_mapped_approaches_form_a_stair_accessed_rail_underpass(self):
        foot = {"class": "path", "subclass": "footway"}
        rail = {"class": "rail", "subclass": "rail"}
        ways = [
            way(1, [(10, 64), (47, 64)], foot),
            way(2, [(47, 64), (81, 64)], foot | {"brunnel": "tunnel"}),
            way(3, [(81, 64), (118, 64)], foot),
            way(4, [(64, 25), (64, 103)], rail),
        ]

        def source():
            return SimpleNamespace(
                height=lambda xy: np.zeros(len(xy)),
                metric=metric,
                transport_graph=route_graph({WEST: layer(*ways, extent=128)}),
                features=[
                    (
                        "transportation",
                        shapely.LineString(
                            (np.asarray(entry["geometry"]["coordinates"]) - 64)
                            * [1, -1]
                        ),
                        entry["properties"],
                    )
                    for entry in ways
                ],
            )

        meshes = assemble(source(), 58)
        [passage] = meshes.architecture.pedestrian_tunnels
        self.assertAlmostEqual(passage.bore.clearance, HEADROOM)
        self.assertAlmostEqual(
            passage.openings.intersection(shapely.box(-1.65, -40, 1.65, 40)).area, 0
        )
        floor = support_height(meshes["sidewalk"], (0, 0)).min()
        roof = support_height(meshes["bridge deck"], (0, 0)).min()
        self.assertAlmostEqual(roof - floor, HEADROOM)
        self.assertGreater(support_height(meshes["rail ballast"], (0, 0)).max(), roof)
        self.assertTrue(passage.luminaires)
        vertices, faces = meshes[TUNNEL_LIGHT_LENS]
        self.assertEqual(len(faces), 2 * len(passage.luminaires))
        under_lens = indexed_surface_elevations(passage.bore.lining_floor())(
            vertices[:, :2]
        )
        np.testing.assert_allclose(
            vertices[:, 2] - under_lens, HEADROOM - 0.002, atol=1e-7
        )
        frame = SimpleNamespace(lon=0, lat=0, datum=0, metres=(111000, 111000))
        lights = architecture_spotlights(frame, meshes.architecture)
        self.assertEqual(len(lights), len(passage.luminaires))
        self.assertTrue(
            all(light.intensity_cd == PEDESTRIAN_LUMINAIRE_CD for light in lights)
        )
        ways[1]["properties"]["lit"] = "no"
        [unlit] = assemble(source(), 58).architecture.pedestrian_tunnels
        self.assertFalse(unlit.luminaires)
        del ways[1]["properties"]["lit"]
        for flight, landing in zip(passage.stairs, passage.landings, strict=True):
            rise = np.abs(np.diff(flight.heights))
            self.assertGreater(np.count_nonzero(rise > 0), 0)
            self.assertLessEqual(rise.max(), 0.20)
            self.assertAlmostEqual(flight.heights[-1], floor)
            self.assertTrue(np.isclose(landing.vertices[:, 2], 0).all())

        hillside = source()
        hillside.height = lambda xy: -2.23 * np.clip((-xy[:, 0] - 3) / 10, 0, 1)
        on_hill = assemble(hillside, 58)
        [mixed] = on_hill.architecture.pedestrian_tunnels
        [ramp] = mixed.ramps
        [stair] = mixed.stairs
        self.assertGreater(stair.ports[0].point[0], 0)
        self.assertLess(ramp.route.line.coords[0][0], 0)
        ground = ramp.surface.mesh
        gradients = _face_gradients(
            ground.vertices[:, :2], ground.triangles, ground.vertices[:, 2]
        )
        self.assertLessEqual(np.abs(gradients[:, 0]).max(), 0.080001)
        for point in ramp.route.sections[-1]:
            np.testing.assert_allclose(
                support_height(on_hill["sidewalk"], tuple(point)),
                mixed.bore.points[0, 0, 2],
                atol=2e-6,
            )

        ways[3] = way(4, [(64, 25), (64, 69), (64, 103)], rail)
        ways.append(way(5, [(64, 69), (73, 103)], rail))
        joined = source()
        joined.surface_rail_courses = tuple(
            surface_rail_courses(joined.transport_graph, joined.metric)
        )
        joined.surface_rail_lines = tuple(
            line for _, line in joined.surface_rail_courses
        )
        combined = assemble(joined, 58)
        self.assertEqual(len(combined.architecture.pedestrian_tunnels), 1)
        self.assertGreater(
            support_height(combined["rail ballast"], (7, -32)).max(),
            roof,
        )
        self.assertGreater(
            support_height(combined["rail ballast"], (0, -32)).max(),
            roof,
        )
        ways[1]["properties"] |= {"wheelchair": "yes"}
        self.assertFalse(assemble(source(), 58).architecture.pedestrian_tunnels)

    def test_parallel_mapped_footway_uses_a_continuous_grade_below_tracks(self):
        foot = {"class": "path", "subclass": "footway"}
        tunnel = {"brunnel": "tunnel", "layer": -1}
        ways = [
            way(1, [(1, 68), (34, 68)], foot),
            way(2, [(34, 68), (94, 68)], foot | tunnel),
            way(3, [(94, 68), (127, 68)], foot),
            way(4, [(34, 63), (94, 63)], {"class": "secondary"} | tunnel),
            way(5, [(64, 26), (64, 103)], {"class": "rail", "subclass": "rail"}),
        ]
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            metric=metric,
            transport_graph=route_graph({WEST: layer(*ways, extent=128)}),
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
        meshes = assemble(source, 63)
        [passage] = meshes.architecture.pedestrian_tunnels
        self.assertFalse(passage.stairs)
        self.assertEqual(len(shapely.get_parts(passage.openings)), 2)
        cuts = meshes.support.transport_openings
        self.assertTrue(cuts.covers(passage.openings))
        self.assertFalse(cuts.intersects(shapely.Point(0, -4)))
        lining = MeshBuffers()
        draw_pedestrian_tunnel(lining, passage, source.height)
        guards = np.asarray(lining["painted iron"][0])
        self.assertTrue(np.any(guards[:, 0] < 0))
        self.assertTrue(np.any(guards[:, 0] > 0))
        self.assertTrue(np.any(guards[:, 2] >= 0.96))
        self.assertFalse(
            shapely.intersects_xy(passage.bore.footprint, *guards[:, :2].T).any()
        )
        first, last = passage.bore.covered
        entry, exit = passage.bore.points[[first, last], :, 0].mean(axis=1)
        self.assertFalse(np.any((guards[:, 0] > entry) & (guards[:, 0] < exit)))
        for y in (-4.7, -4.0, -3.3):
            floor = [
                support_height(meshes["sidewalk"], (x, y)).min()
                for x in np.linspace(-62.5, 62.5, 251)
            ]
            self.assertLessEqual(np.max(abs(np.diff(floor))) / 0.5, 0.08001)
            self.assertAlmostEqual(floor[0], 0.0)
            self.assertAlmostEqual(floor[-1], 0.0)
            ceiling = support_height(meshes["bridge deck"], (0, y)).min()
            self.assertAlmostEqual(ceiling - floor[125], HEADROOM)
            self.assertGreater(
                support_height(meshes["rail ballast"], (0, y)).max(), ceiling
            )
