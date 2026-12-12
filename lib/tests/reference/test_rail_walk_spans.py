import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.elevated_rail import (
    ElevatedRailDeck,
    draw_elevated_rail,
)
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH
from outshine.architecture.transport.rail_walk_spans import bridge_walk_gaps
from outshine.architecture.transport.route_graph import RouteNode
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


class RailWalkSpanTest(unittest.TestCase):
    def test_journey_includes_the_span_fitted_over_the_walk(self):
        approach = shapely.LineString([(0, 0), (60, 0)])
        nodes = tuple(RouteNode((i, 0), ("rail", 0, "", "", False)) for i in range(2))
        source = SimpleNamespace(
            height=lambda xy: np.zeros(len(xy)),
            surface_rail_lines=(approach,),
            surface_rail_courses=((nodes, approach),),
            features=[
                (
                    "transportation",
                    shapely.LineString([(-20, 0), (0, 0)]),
                    {"class": "rail", "brunnel": "bridge"},
                ),
                ("transportation", approach, {"class": "rail"}),
                (
                    "transportation",
                    shapely.LineString([(-10, -15), (-10, 15)]),
                    {"class": "minor"},
                ),
                (
                    "transportation",
                    shapely.LineString([(0, -15), (0, 15)]),
                    {"class": "path", "subclass": "footway", "surface": "paved"},
                ),
            ],
        )
        stops = ((-10, 0), (10, 0))
        for journey in (stops, stops[::-1]):
            source.rail_route = journey
            world = assemble(source, 45)
            heads = indexed_surface_elevations(world["rail head"])
            x = np.linspace(-10, 10, 401)
            for side in (-1, 1):
                z = heads(np.c_[x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)])
                self.assertTrue(np.isfinite(z).all())

    def crossing(self, *, walk_z=0.0, rail_z=5.0, obstacle=None, reverse=False):
        track = shapely.LineString([(-20, 0), (0, 0)])
        if reverse:
            track = track.reverse()
        deck = ElevatedRailDeck(
            shapely.box(-20, -2, 0, 2),
            (track,),
            (),
            (),
            np.array([1.0, 0.0]),
            5.0,
            "rail",
            (),
        )
        line = shapely.LineString([(0, 0), (25, 0)])
        nodes = tuple(RouteNode((i, 0), ("rail", 0, "", "", False)) for i in range(2))
        walk = shapely.box(-1, -8, 1, 8)
        vertices = np.c_[np.asarray(walk.exterior.coords)[:4], np.full(4, walk_z)]
        pavement = vertices, np.array([[0, 1, 2], [2, 3, 0]])
        beds = plan_surface_rail(
            (),
            shapely.box(-30, -10, 30, 10),
            lambda xy: np.full(len(xy), rail_z),
            blocked=(walk,),
            routes=(line,),
        )
        self.assertEqual(len(beds), 1)
        meshes = MeshBuffers()
        joins = {}
        bridge_walk_gaps(
            meshes,
            (deck,),
            joins,
            (line,),
            ((nodes, line),),
            beds,
            (pavement,),
            () if obstacle is None else (obstacle,),
        )
        draw_elevated_rail(meshes, deck, lambda xy: np.zeros(len(xy)), joins, {})
        for _, products in beds:
            for part in products:
                meshes.add(*part)
        meshes.pack()
        return joins, meshes

    def test_both_heads_cross_walk_in_either_deck_direction(self):
        for reverse in (False, True):
            joins, mesh = self.crossing(reverse=reverse)
            self.assertEqual(len(joins), 1)
            sample = indexed_surface_elevations(mesh["rail head"])
            x = np.arange(-1.01, 5, 0.02)
            for side in (-1, 1):
                xy = np.c_[x, np.full_like(x, side * RAIL_HEAD_SPACING_M / 2)]
                levels = sample(xy)
                self.assertTrue(np.all(levels > 5 + BALLAST_DEPTH))
                self.assertLess(np.ptp(levels), 1e-6)

    def test_occupied_or_incompatible_gap_stays_open(self):
        for params in (
            {"walk_z": 2.0},
            {"rail_z": 0.0},
            {"obstacle": shapely.box(0.5, -2, 1, 2)},
        ):
            joins, _ = self.crossing(**params)
            self.assertFalse(joins)
