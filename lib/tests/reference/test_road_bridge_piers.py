import unittest
from time import monotonic
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.building_clearances import (
    BuildingClearances,
    bridge_clearances,
)
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.construction import default_surface
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.road_bridge_bents import fit_road_bridge_bent
from outshine.architecture.transport.road_bridge_networks import (
    RoadBridgeNetwork,
    draw_road_bridge_network,
)
from outshine.architecture.transport.road_bridge_piers import fit_road_bridge_piers
from outshine.architecture.transport.road_bridges import PIER_INTERVAL_M
from outshine.architecture.transport.road_support_layout import (
    fit_road_support_layout,
    fit_road_support_run,
)
from outshine.architecture.transport.surface import close_surface
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import lattice, terrain_height
from outshine.world.road_deck_repairs import keeps_deck_headroom


class RoadBridgePierTest(unittest.TestCase):
    def test_support_run_spans_a_mesh_join_and_clears_the_road_below(self):
        def plane(area, z):
            return patch_mesh(area, lambda xy: np.full(len(xy), z), np.zeros(2), 4.0)

        axis = shapely.LineString([(0, 0), (150, 0)])
        area = shapely.box(0, -2, 150, 2)
        halves = (
            plane(shapely.box(0, -2, 75, 2), 11),
            plane(shapely.box(75, -2, 150, 2), 11),
        )
        first, second = halves
        top = Mesh(
            np.vstack((first.vertices, second.vertices)),
            np.vstack((first.triangles, second.triangles + len(first.vertices))),
        )
        obstacle = shapely.box(58, -3, 93, 3)
        result = fit_road_support_run(
            SimpleNamespace(top=top, footprint=area),
            axis,
            (0, 150),
            plane(shapely.box(-2, -10, 152, 10), 0),
            obstacle,
            shapely.Polygon(),
            ((plane(obstacle, 1), obstacle, 4.8),),
            monotonic() + 5,
        )
        self.assertIsNotNone(result)
        piers, bents = result
        self.assertTrue(bents)
        feet = (*piers, *(column for bent in bents for column in bent.columns))
        self.assertTrue(all(pier.footprint.disjoint(obstacle) for pier in feet))
        stations = sorted(
            [
                0,
                150,
                *(pier.footprint.centroid.x for pier in piers),
                *(bent.bearing_area.centroid.x for bent in bents),
            ]
        )
        self.assertLessEqual(float(np.max(np.diff(stations))), PIER_INTERVAL_M + 2e-6)

    def test_obstructing_columns_are_replaced_within_the_existing_span_limit(self):
        area = shapely.box(0, -2, 110, 2)
        extent = shapely.box(-2, -12, 112, 12)
        axis = shapely.LineString([(0, 0), (110, 0)])
        corridor = shapely.box(35, -3, 76, 3)
        empty = shapely.Polygon()

        def plane(shape, level):
            return patch_mesh(
                shape, lambda xy: np.full(len(xy), level), np.zeros(2), 4.0
            )

        deck = plane(area, 11.0)
        ground = plane(extent, 0.0)
        network = RoadBridgeNetwork(
            area,
            corridor,
            empty,
            2,
            frozenset(),
            None,
            deck,
            close_surface(deck, 1.0),
            (),
            (axis,),
        )
        old = tuple(foot for _, foot in network.supports)
        removed = tuple(foot for foot in old if corridor.intersects(foot))
        self.assertEqual(len(removed), 2)
        low = plane(corridor, 1.0)
        revised = fit_road_support_layout(
            network,
            removed,
            old,
            ground,
            corridor,
            empty,
            ((low, corridor, 4.8),),
            monotonic() + 5.0,
        )
        self.assertIsNotNone(revised)
        self.assertGreaterEqual(len(revised.bents), 1)
        self.assertIs(revised.top, network.top)
        self.assertIs(revised.solid, network.solid)
        self.assertTrue(all(foot.disjoint(corridor) for _, foot in revised.supports))
        retained = [foot for foot in old if foot not in removed]
        self.assertTrue(
            all(foot in [shape for _, shape in revised.supports] for foot in retained)
        )
        stations = sorted(
            [
                *(axis.project(foot.centroid) for foot in retained),
                *(axis.project(p.footprint.centroid) for p in revised.relocated_piers),
                *(axis.project(b.bearing_area.centroid) for b in revised.bents),
            ]
        )
        self.assertLessEqual(float(np.max(np.diff(stations))), PIER_INTERVAL_M + 2e-6)
        self.assertIsNone(
            fit_road_support_layout(
                network,
                removed,
                old,
                ground,
                corridor,
                extent,
                ((low, corridor, 4.8),),
                monotonic() + 5.0,
            )
        )

    def test_blocked_pier_run_uses_steel_beside_the_lane_only_when_crossings_fit(self):
        empty = shapely.Polygon()
        area = shapely.box(0, -2, 100, 2)
        extent = shapely.box(-3, -15, 103, 15)
        corridor = shapely.box(21, -11, 63, 11)
        axis = shapely.LineString([(0, 0), (100, 0)])

        def plane(shape, level):
            return patch_mesh(shape, lambda xy: np.full(len(xy), level), np.zeros(2), 4)

        top = plane(area, 11)
        ground = plane(extent, 0)
        network = RoadBridgeNetwork(
            area,
            corridor,
            empty,
            2,
            frozenset(),
            None,
            top,
            close_surface(top, 1),
            (),
            (axis,),
        )
        old = tuple(foot for _, foot in network.supports)
        removed = tuple(foot for foot in old if corridor.intersects(foot))
        self.assertEqual(len(removed), 1)

        def replace_support(clearance_floor):
            return fit_road_support_layout(
                network,
                removed,
                old,
                ground,
                corridor,
                empty,
                ((plane(corridor, clearance_floor), corridor, 4.8),),
                monotonic() + 5,
            )

        revised = replace_support(1.0)
        self.assertIsNotNone(revised)
        (truss,) = revised.through_trusses
        self.assertEqual(
            [foot for _, foot in revised.supports],
            [foot for foot in old if foot not in removed],
        )
        self.assertIs(revised.top, top)
        self.assertIsNone(replace_support(5.7))
        bearings = tuple(foot for _, foot in revised.supports)
        self.assertIsNone(
            fit_road_support_layout(
                revised,
                bearings[:1],
                bearings,
                ground,
                corridor,
                empty,
                ((plane(corridor, 1), corridor, 4.8),),
                monotonic() + 5,
            )
        )
        meshes = MeshBuffers()
        flat = lambda xy: np.zeros(len(xy))
        draw_road_bridge_network(
            meshes, revised, flat, flat, extent, water=empty, footing_height=flat
        )
        steel = default_surface("bridge.steel_truss", "truss")
        self.assertEqual(len(meshes[steel][1]), len(truss.mesh.triangles))

    def test_transverse_support_spans_a_retained_road(self):
        footprint = shapely.box(0, -2, 40, 2)
        corridor = shapely.box(0, -2.8, 40, 2.8)
        empty = shapely.Polygon()

        def surface(area, height):
            return patch_mesh(area, height, np.zeros(2), 4.0)

        def deck_height(xy):
            return 10 + 0.03 * xy[:, 1]

        def ground_height(xy):
            return xy[:, 1] * 0.06

        ground = surface(shapely.box(-2, -8, 42, 8), ground_height)
        deck = surface(footprint, deck_height)
        underside = Mesh(deck.vertices - [0, 0, 1.0], deck.triangles)
        lower = surface(corridor, lambda xy: np.full(len(xy), 2.0))
        parameters = {
            "pier_radius_m": 0.8,
            "bearing_radius_m": 0.65,
            "beam_depth_m": 1.0,
            "bearing_depth_m": 0.12,
            "footing_depth_m": 1.0,
            "minimum_exposed_m": 0.25,
            "maximum_span_m": 12.0,
            "reserved": corridor,
            "blocked": empty,
        }

        def fit(required, feet=((18, -5), (18, 5)), **overrides):
            return fit_road_bridge_bent(
                ground,
                underside,
                (18, 0),
                feet,
                clearances=((lower, corridor, required),),
                **(parameters | overrides),
            )

        bent = fit(4.8)
        self.assertIsNotNone(bent)
        cap_top = bent.crosshead.vertices[:, 2].max()
        cap_bottom = bent.crosshead.vertices[:, 2].min()
        self.assertAlmostEqual(cap_top, 9 - 0.06 - 0.12)
        self.assertAlmostEqual(cap_top - cap_bottom, 1)
        for column in bent.columns:
            bottom, top = column.contact.lower_contact, column.contact.upper_contact
            self.assertTrue(column.footprint.disjoint(corridor))
            np.testing.assert_allclose(
                bottom.vertices[:, 2], ground_height(bottom.vertices)
            )
            np.testing.assert_allclose(top.vertices[:, 2], cap_bottom)
        bearing_top = bent.bearing.upper_contact.vertices
        np.testing.assert_allclose(bearing_top[:, 2], deck_height(bearing_top) - 1)
        np.testing.assert_allclose(bent.bearing.lower_contact.vertices[:, 2], cap_top)
        self.assertIsNone(fit(6.0))
        self.assertIsNone(fit(4.8, feet=((18, -2.9), (18, 5))))
        self.assertIsNone(fit(4.8, maximum_span_m=8.0))
        self.assertIsNone(fit(4.8, blocked=shapely.box(17, 4, 19, 6)))

        network = RoadBridgeNetwork(
            footprint,
            corridor,
            corridor,
            2,
            frozenset(),
            None,
            deck,
            close_surface(deck, 1.0),
            (footprint.boundary,),
            (shapely.LineString([(0, 0), (40, 0)]),),
            bents=(bent,),
        )
        extent = shapely.box(-2, -8, 42, 8)
        meshes = MeshBuffers()
        supports = draw_road_bridge_network(
            meshes,
            network,
            ground_height,
            ground_height,
            extent,
            water=empty,
            footing_height=ground_height,
        )
        feet = tuple(column.footprint for column in bent.columns)
        self.assertEqual(supports, feet)
        self.assertEqual(tuple(pier for _, pier in network.supports), feet)
        self.assertTrue(all(corridor.disjoint(foot) for foot in supports))
        vertices = np.array(meshes["bridge deck"][0])
        self.assertTrue(np.any((vertices[:, 1] > 5) & (vertices[:, 2] == cap_top)))
        raised = Mesh(lower.vertices + [0, 0, 1.5], lower.triangles)
        self.assertTrue(
            keeps_deck_headroom(meshes, SimpleNamespace(top=lower), corridor)
        )
        self.assertFalse(
            keeps_deck_headroom(meshes, SimpleNamespace(top=raised), corridor)
        )
        _, reservations, _ = bridge_clearances(
            SimpleNamespace(height=ground_height),
            (),
            (network,),
            (),
            extent,
            ground_height,
            ground_height,
            empty,
        )
        cap = next(res for res in reservations if res.geometry.equals(bent.footprint))
        self.assertAlmostEqual(cap.heights.lower_m, cap_bottom)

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
            source,
            (),
            (network,),
            (),
            footprint.buffer(2).envelope,
            relief,
            relief,
            empty,
        )
        pier = piers[0].footprint
        x, y = pier.centroid.coords[0]
        house = shapely.box(x - 3, y - 3, x + 3, y + 3)
        form = building_form(house, 0, 2.1, source, None, (), "wall", None)
        clearances = BuildingClearances(
            source,
            (),
            (),
            lambda _: (0, 0),
            decks,
            supports,
            attachments,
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
