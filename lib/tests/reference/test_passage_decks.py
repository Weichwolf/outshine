import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.passage_decks import (
    _drainage_opening,
    passage_deck,
    passage_deck_piers,
)
from outshine.architecture.transport.passage_edges import (
    draw_passage_edges,
    passage_edges,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.drainage import added_ponding_depth
from outshine.terrain.wall_ground import WallGround


def patch(west, east, left, right):
    return Mesh(
        np.array(
            [[west, 0, left], [east, 0, right], [east, 2, right], [west, 2, left]]
        ),
        np.array([[0, 1, 2], [0, 2, 3]]),
    )


def plan():
    return SimpleNamespace(
        links=(),
        floor=patch(0, 6, 0, 0),
        footprint=shapely.box(0, 0, 6, 2),
        side_returns=(),
    )


def deck(ground):
    return passage_deck(plan(), ground, thickness_m=0.1, clearance_m=0.2)


class PassageDeckTest(unittest.TestCase):
    def test_sloping_bank_retains_only_the_lower_drainage_surface_under_the_span(self):
        result = deck(patch(-1, 7, -0.7, 0.1))
        np.testing.assert_allclose(result.opening.bounds, (0, 0, 3, 2), atol=1e-6)
        soffit = result.soffit
        panels = soffit.vertices[soffit.triangles]
        np.testing.assert_allclose(panels[:, :, 2], -0.1)
        normals = np.cross(panels[:, 1] - panels[:, 0], panels[:, 2] - panels[:, 0])
        self.assertTrue((normals[:, 2] < 0).all())
        surface = result.drainage_floor
        ground = WallGround.from_triangles(surface.vertices[surface.triangles])
        np.testing.assert_allclose(
            ground.heights(np.array([[1, 1], [5, 1], [6.5, 1]])), [-0.5, 0, 0.05]
        )

    def test_sealed_depression_and_narrow_crack_are_not_outlets(self):
        bowl = Mesh(
            np.vstack((patch(0, 6, 0, 0).vertices, [3, 1, -1])),
            np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]]),
        )
        self.assertIsNone(deck(bowl))
        self.assertIsNone(deck(patch(0, 6, -0.301, 0)))

    def test_drainage_corner_does_not_reopen_a_detached_crack(self):
        area = shapely.box(0, 0, 3, 3)
        channel = area.difference(shapely.box(1, 1, 3, 3))
        crack = shapely.box(1.0001, 1.0001, 1.02, 1.02)
        opening = _drainage_opening(channel.union(crack), area, clearance_m=0.2)
        self.assertTrue(opening.disjoint(crack))
        self.assertTrue(opening.covers(channel.buffer(-1e-6)))

    def test_upper_support_wins_when_pavement_overlaps_soil(self):
        low = patch(-1, 7, -1, -1)
        high = patch(2, 4, 0, 0)
        result = deck(
            Mesh(
                np.vstack((low.vertices, high.vertices)),
                np.vstack((low.triangles, high.triangles + 4)),
            )
        )
        self.assertTrue(result.opening.disjoint(shapely.box(2.01, 0, 3.99, 2)))
        self.assertEqual(len(shapely.get_parts(result.opening)), 2)

    def test_piers_seat_on_both_surfaces_and_respect_reservations(self):
        ground = patch(-1, 7, -1, -1)
        span = deck(ground)
        area = shapely.box(0, 0, 6, 2)

        def fit(reserved):
            return passage_deck_piers(
                span,
                area,
                ground,
                radius_m=0.06,
                spacing_m=1.5,
                inset_m=0.16,
                footing_m=0.2,
                reach_m=1.25,
                reserved=reserved,
            )

        piers = fit(shapely.Polygon())
        self.assertTrue(piers)
        for i, pier in enumerate(piers):
            np.testing.assert_allclose(pier.contact.lower_contact.vertices[:, 2], -1)
            np.testing.assert_allclose(pier.contact.upper_contact.vertices[:, 2], -0.1)
            self.assertTrue(
                all(pier.footprint.disjoint(other.footprint) for other in piers[:i])
            )
        self.assertIsNone(fit(area))

    def test_skew_retaining_wall_refines_only_within_the_sample_budget(self):
        def wall(xy):
            x, y = xy.T
            return np.where(x + 1.05 * y > 1e-8, 2, -0.14 * x - 0.26 * y)

        def depth(pitch, budget, trigger=None):
            return added_ponding_depth(
                lambda xy: np.zeros(len(xy)),
                wall,
                shapely.box(-1, -1, 1, 1),
                shapely.Polygon(),
                pitch_m=pitch,
                margin_m=1,
                max_samples=budget,
                added_barriers=shapely.Polygon(),
                refine_above_m=trigger,
            )

        coarse = depth(0.1, 10000)
        self.assertAlmostEqual(coarse, 0.014)
        self.assertAlmostEqual(depth(0.1, 1750, 0.01), coarse)
        self.assertAlmostEqual(depth(0.1, 10000, 0.01), depth(0.05, 10000))

    def test_new_barrier_cannot_hide_the_original_flow_path(self):
        def valley(xy):
            return np.abs(xy[:, 0]) + 0.05 * xy[:, 1]

        def depth(barrier):
            return added_ponding_depth(
                valley,
                valley,
                shapely.box(-1, -1, 1, 1),
                shapely.Polygon(),
                pitch_m=0.1,
                margin_m=1,
                max_samples=10000,
                added_barriers=barrier,
                refine_above_m=0.01,
            )

        self.assertEqual(depth(None), 0)
        # Water spills upstream at y=2, above the first free row at y=0.2.
        self.assertAlmostEqual(
            depth(shapely.box(-0.5, -0.1, 0.5, 0.1)), (2 - 0.2) * 0.05
        )

    def test_open_span_has_no_corner_footings_or_curtain_across_the_outlet(self):
        low = patch(-1, 7, -1, -1)
        ground = Mesh(low.vertices * [1, 2, 1] - [0, 1, 0], low.triangles)
        span = deck(ground)
        self.assertTrue(span.opening.equals(plan().footprint))
        edges = passage_edges(plan(), span, ground)
        self.assertEqual(len(edges.abutments[0]), 0)
        self.assertEqual(len(edges.retaining[0]), 0)
        meshes = MeshBuffers()
        draw_passage_edges(meshes, edges)
        self.assertEqual(set(meshes), {"bridge metal"})
        vertices, faces = meshes["bridge metal"]
        self.assertAlmostEqual(np.min(np.asarray(vertices)[faces, 2]), -0.1)

    def test_abutment_faces_the_open_span_at_the_change_to_solid_fill(self):
        slope = patch(-1, 7, -0.7, 0.1)
        ground = Mesh(slope.vertices * [1, 2, 1] - [0, 1, 0], slope.triangles)
        edges = passage_edges(plan(), deck(ground), ground)
        rim, seat = edges.abutments
        np.testing.assert_allclose(rim[:, :, 0], 3)
        np.testing.assert_allclose(rim[:, :, 2], -0.1)
        np.testing.assert_allclose(seat, -0.3)
        self.assertAlmostEqual((rim[:, 0, 1] - rim[:, 1, 1]).sum(), 2, places=5)
        self.assertGreaterEqual(edges.retaining[0][:, :, 0].min(), 3 - 1e-5)
        self.assertLessEqual(edges.fascia[0][:, :, 0].max(), 3 + 1e-5)

    def test_short_overhang_needs_no_piers_within_reach_of_solid_fill(self):
        ground = patch(-1, 7, -0.5, 0.3)
        span = deck(ground)
        self.assertAlmostEqual(span.opening.bounds[2], 1)
        self.assertEqual(
            passage_deck_piers(
                span,
                plan().footprint,
                ground,
                radius_m=0.06,
                spacing_m=1.5,
                inset_m=0.16,
                footing_m=0.2,
                reach_m=1.25,
                reserved=shapely.Polygon(),
            ),
            (),
        )
