import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.fords import FORD_DEPTH_M
from outshine.architecture.transport.route_graph import (
    RouteAttributes,
    RouteGraph,
    RouteNode,
    RoutePath,
)
from outshine.architecture.transport.route_tiles import WORLD_CELLS, geography
from outshine.rendering.water_transmission import aperture_geometry
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.water_surface import WaterBody
from outshine.world.mesh import assemble


class FordTest(unittest.TestCase):
    def test_wet_ford_carries_pavement_under_its_independent_water_surface(self):
        attributes = {"class": "path", "subclass": "footway", "surface": "paved"}
        features = [
            (
                "transportation",
                shapely.LineString([(a, 0), (b, 0)]),
                attributes | ({"brunnel": "ford"} if wet else {}),
            )
            for a, b, wet in (
                (-32, -14, False),
                (-14, 0, True),
                (0, 14, True),
                (14, 32, False),
            )
        ]
        domain = ("land", 0, "", "", False)
        nodes = {
            x: RouteNode((WORLD_CELLS // 2 + i, WORLD_CELLS // 2), domain)
            for i, x in enumerate((-32, -14, 0, 14, 32))
        }
        positions = {geography(node.point): (x, 0) for x, node in nodes.items()}
        paths = tuple(
            RoutePath(
                ((14, 8192, 8192), way),
                RouteAttributes(
                    "path", domain, (1, -1), frozenset({"walk"}), tuple(tags.items())
                ),
                tuple(nodes[x] for x, _ in line.coords),
            )
            for way, (_, line, tags) in enumerate(features, 1)
        )
        buffered_duplicate = (
            "transportation",
            shapely.LineString([(-14, 0), (2, 0.02)]),
            attributes | {"brunnel": "ford"},
        )
        source = SimpleNamespace(
            features=[*features, buffered_duplicate],
            transport_graph=RouteGraph(paths, (), (), (), ()),
            metric=lambda lon, lat: np.array(
                [positions[p] for p in zip(lon, lat, strict=True)]
            ),
            height=lambda xy: -0.32 * np.clip((14 - abs(xy[:, 0])) / 8, 0, 1),
            lat=0.0,
            lon=0.0,
            datum=0.0,
            metres=np.array([111319.49, 111132.0]),
        )
        body = WaterBody(shapely.box(-14, -8, 14, 8), 0.0, water_class="river")
        result = assemble(source, 34, water_plan=(body,))
        [ford] = result.architecture.fords
        self.assertAlmostEqual(ford.axis.length, 28)
        sample_at = np.linspace(-30, 30, 121)
        xyz = np.column_stack((sample_at, np.zeros(len(sample_at))))
        elevations = indexed_surface_elevations(result["sidewalk"])(xyz)
        self.assertTrue(np.isfinite(elevations).all())
        inner = abs(sample_at) < 13.5
        water = indexed_surface_elevations(result["water"])(xyz[inner])
        depth = water - elevations[inner]
        self.assertTrue(np.isfinite(depth).all())
        self.assertGreater(depth.max(), 0.08)
        self.assertLessEqual(depth.max(), FORD_DEPTH_M + 1e-5)
        self.assertNotIn("bridge deck", result)
        look = np.array([1.0, 0.0, -0.25])
        camera = SimpleNamespace(
            fords=result.architecture.fords,
            frame=source,
            aquatic=SimpleNamespace(water_beds=(), mapped_lagoons={}),
            water_optics={},
            rocky_habitats={},
            submerged=None,
            eye=np.array([-19.0, 0.0, 2.0]),
            sun=np.array([0.0, 0.0, 1.0]),
            look=look / np.linalg.norm(look),
            focal=650.0,
        )
        projected = list(aperture_geometry(camera, np.ones(3)))
        self.assertTrue(projected)
        for batch in projected:
            faces, receiver = batch.faces, batch.receiver
            self.assertGreater(len(faces), 0)
            self.assertTrue(np.isfinite(batch.clip).all())
            self.assertGreater(batch.light[:, 3].max(), 0)
            self.assertTrue((batch.beam[faces, :3] >= 0).all())
            self.assertIsNone(batch.bed)
            self.assertGreater(receiver[faces, 2].max(), 0)
            self.assertLessEqual(receiver[faces, 2].max(), FORD_DEPTH_M + 1e-5)
