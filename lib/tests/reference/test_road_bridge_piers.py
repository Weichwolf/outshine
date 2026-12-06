import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.building_clearances import (
    BuildingClearances,
    bridge_clearances,
)
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.road_bridge_networks import (
    RoadBridgeNetwork,
    draw_road_bridge_network,
)
from outshine.architecture.transport.road_bridge_piers import fit_road_bridge_piers
from outshine.architecture.transport.surface import close_surface
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import lattice, terrain_height


class RoadBridgePierTest(unittest.TestCase):
    def test_supports_fit_the_ground_and_leave_the_lower_road_open(self):
        def relief(xy):
            return np.interp(xy[:, 0], [0, 2, 6, 34, 38, 40], [5, 5, 0, 0, 5, 5])

        vertices, quads = lattice([0, 2, 6, 34, 38, 40], [-4, 0, 4], relief)
        ground = Mesh(vertices, terrain_triangles(quads))
        deck = patch_mesh(
            shapely.box(0, -2, 40, 2),
            lambda xy: np.full(len(xy), 6.0),
            np.zeros(2),
            4.0,
        )
        axis = shapely.LineString([(0, 0), (40, 0)])
        crossing = shapely.union_all(
            [shapely.box(17, -4, 23, 4), shapely.box(-1, -4, 1, 4)]
        )
        recipe = {
            "slab_depth_m": 1.0,
            "radius_m": 0.8,
            "span_m": 14.0,
            "footing_depth_m": 1.0,
            "minimum_exposed_m": 0.25,
        }
        piers = fit_road_bridge_piers(deck, (axis,), ground, crossing, **recipe)
        self.assertIsNotNone(piers)
        self.assertEqual(len(piers), 2)
        for pier in piers:
            self.assertTrue(crossing.disjoint(pier.footprint))
            bottom = pier.contact.lower_contact.vertices
            top = pier.contact.upper_contact.vertices
            np.testing.assert_allclose(
                bottom[:, 2], terrain_height(vertices, bottom[:, :2]), rtol=0, atol=1e-7
            )
            np.testing.assert_allclose(top[:, 2], 5.0, rtol=0, atol=1e-7)
            self.assertAlmostEqual(
                pier.foundation.vertices[:, 2].min(), bottom[:, 2].min() - 1
            )

        footprint = shapely.box(0, -2, 40, 2)
        empty = shapely.Polygon()
        solid = close_surface(deck, recipe["slab_depth_m"])
        network = RoadBridgeNetwork(
            footprint,
            crossing,
            empty,
            1,
            frozenset(),
            None,
            deck,
            solid,
            (footprint.boundary,),
            (axis,),
            piers=piers,
        )
        meshes = MeshBuffers()
        draw_road_bridge_network(
            meshes,
            network,
            relief,
            relief,
            footprint.buffer(2).envelope,
            water=empty,
            footing_height=relief,
        )
        self.assertEqual(
            len(meshes["bridge deck"][1]),
            len(solid.triangles)
            - len(deck.triangles)
            + sum(
                len(part.triangles)
                for pier in piers
                for part in (pier.contact.body, pier.foundation)
            ),
        )
        source = SimpleNamespace(height=relief)
        decks, supports, attachments = bridge_clearances(
            source, (), (network,), (), footprint.buffer(2).envelope, relief, relief, empty,
        )
        pier = piers[0].footprint
        x, y = pier.centroid.coords[0]
        house = shapely.box(x - 3, y - 3, x + 3, y + 3)
        form = building_form(house, 0, 2.1, source, None, (), "wall", None)
        clearances = BuildingClearances(
            source, (), (), lambda _: (0, 0), decks, supports, attachments,
        )
        change = clearances.adjustment(form, {"id": 77})
        (part,) = change.adjusted
        self.assertTrue(change.reason.startswith("bridge support"))
        self.assertAlmostEqual(house.area - part.geometry.area, pier.area, places=5)
        self.assertIsNone(
            fit_road_bridge_piers(
                deck, (axis,), ground, shapely.box(3, -4, 37, 4), **recipe
            )
        )

        vertices[vertices[:, 0] >= 34, 2] = 0
        elevated_end = Mesh(vertices, terrain_triangles(quads))
        bearing = shapely.LineString([(40, -2), (40, 2)])
        self.assertIsNone(
            fit_road_bridge_piers(deck, (axis,), elevated_end, crossing, **recipe)
        )
        single = fit_road_bridge_piers(
            deck, (axis,), elevated_end, crossing, bearings=bearing, **recipe
        )
        self.assertIsNotNone(single)
        shared = fit_road_bridge_piers(
            deck, (axis, axis), elevated_end, crossing, bearings=bearing, **recipe
        )
        self.assertEqual(
            [pier.footprint for pier in single], [pier.footprint for pier in shared]
        )
