import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.landing_junction import _walk_rows, crossing_turns
from outshine.architecture.transport.pavement_crossing_fit import CROSSING_CROSSFALL
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_landing_grades import (
    PAVEMENT_EDGE_MARGIN_M,
    WalkGrade,
    _approach_bounds,
)
from outshine.architecture.transport.street_landing_benches import landing_bench
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.terrain.lattice import lattice


class LandingJunctionTest(unittest.TestCase):
    def setUp(self):
        x = np.arange(-48, 126, 1.5)
        self.ground = BridgeGround(
            SimpleNamespace(), *lattice(x, x, lambda xy: xy[:, 1] * 0.19)
        )
        self.landing = SimpleNamespace(
            rim=np.array([0.0, -2.75]), direction=np.array([0.0, 1.0])
        )
        self.roads = [
            (shapely.LineString([(-30, 0), (42, 0), (55, 1)]), 5.5, 0.16, None),
            (shapely.LineString([(55, 1), (98, 1)]), 6.5, 0.12, None),
            (shapely.LineString([(55, 1), (55, 54)]), 6.5, 0.12, None),
        ]
        self.cross = shapely.LineString([(61, -3), (61, 5)])
        self.walks = [
            self.cross,
            *(shapely.LineString([(46, y), (89, y)]) for y in (-3, 5)),
        ]

    def fit(self, fixed=()):
        pavement = shapely.union_all([route_area(q, w) for q, w, *_ in self.roads])
        surfaces = tuple(route_area(q, 1.8) for q in self.walks)
        return landing_bench(
            self.ground,
            self.landing,
            self.roads,
            pavement.buffer(PAVEMENT_EDGE_MARGIN_M),
            shapely.STRtree([*fixed, *surfaces]),
            (),
            self.ground.extent,
            context=(shapely.STRtree(fixed), [(q, 1.8) for q in self.walks], surfaces),
        )

    def test_shared_grade_holds_the_entrance_and_the_entire_crossing(self):
        for _ in range(2):
            patch = self.fit()
            mesh = patch.mesh
            sample = indexed_surface_elevations((mesh.vertices, mesh.triangles))
            np.testing.assert_allclose(sample(self.landing.rim[None]), [-0.5225])
            centre = np.linspace(*self.cross.coords, 81)
            grid = centre[:, None] + np.linspace([-0.89, 0], [0.89, 0], 21)
            z = sample(grid.reshape(-1, 2)).reshape(81, 21)
            self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.1, 0.080001)
            self.assertLessEqual(
                np.max(abs(np.diff(z, axis=1))) / 0.089, CROSSING_CROSSFALL + 1e-6
            )
            # Follow each sidewalk well beyond the landing on both sides.
            for sidewalk in self.walks[1:]:
                y = sidewalk.coords[0][1]
                for start in (51, 66):
                    xy = np.stack(
                        np.meshgrid(
                            np.linspace(start, start + 5, 51),
                            y + np.linspace(-0.89, 0.89, 21),
                        ),
                        axis=-1,
                    )
                    z = sample(xy.reshape(-1, 2)).reshape(21, 51)
                    self.assertLessEqual(
                        np.max(abs(np.diff(z, axis=1))) / 0.1, 0.080001
                    )
                    self.assertLessEqual(
                        np.max(abs(np.diff(z, axis=0))) / 0.089,
                        CROSSING_CROSSFALL + 1e-6,
                    )
            self.roads = [(line.reverse(), *row) for line, *row in self.roads]

    def test_offset_end_reaches_the_sidewalk_axis_with_crossing_crossfall(self):
        self.walks[0] = shapely.LineString([(61, -3), (61, 4.35)])
        for _ in range(2):
            mesh = self.fit().mesh
            sample = indexed_surface_elevations((mesh.vertices, mesh.triangles))
            # Traverse the gap left by a crossing ending inside the sidewalk.
            x = np.linspace(60.26, 61.74, 75)
            y = np.linspace(4.35, 5, 66)
            grid = np.stack(np.meshgrid(x, y), axis=-1)
            z = sample(grid.reshape(-1, 2)).reshape(len(y), len(x))
            self.assertLessEqual(
                np.max(abs(np.diff(z, axis=1))) / 0.02, CROSSING_CROSSFALL + 1e-6
            )
            self.assertLessEqual(np.max(abs(np.diff(z, axis=0))) / 0.01, 0.080001)
            triangles = mesh.vertices[mesh.triangles]
            faces = shapely.polygons(triangles[:, :, :2])
            normals = np.cross(
                triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
            )
            for pivot in ((61, -3), (61, 4.35), (61, 5)):
                hit = shapely.dwithin(faces, shapely.Point(pivot), 0.75 - 1e-6)
                self.assertTrue(hit.any())
                slopes = np.linalg.norm(normals[hit, :2], axis=1) / abs(normals[hit, 2])
                self.assertLessEqual(slopes.max(), CROSSING_CROSSFALL + 1e-6)
            self.walks = [line.reverse() for line in self.walks]

    def test_turn_leaves_room_for_a_fixed_edge_beside_the_landing(self):
        self.walks[0] = shapely.LineString([(61, -3), (61, 4.35)])
        street, width, *_ = self.roads[1]
        rows = _walk_rows(
            [(q, 1.8) for q in self.walks], street, width, self.ground.extent
        )
        fixed = shapely.box(57, 4.1, 59.4, 5.9)
        area = self.ground.extent.difference(fixed)
        fitted = crossing_turns(rows, area)
        turn = shapely.union_all(
            [bed for _, _, _, bed, mode in fitted if mode is WalkGrade.TURN]
        )
        self.assertTrue(turn.covers(shapely.box(60.31, 4.36, 61.69, 5.74)))
        self.assertTrue(turn.disjoint(fixed))
        self.assertTrue(
            any(
                mode is WalkGrade.LANDING and bed.covers(shapely.Point(59.8, 5))
                for _, _, _, bed, mode in fitted
            )
        )
        blocked = area.difference(shapely.box(60.9, 4.55, 61.1, 4.75))
        self.assertIsNone(crossing_turns(rows, blocked))

    def test_steep_relief_cannot_migrate_to_the_far_end_of_a_sidewalk(self):
        panels = shapely.box([0, 4, 9], 0, [1, 5, 10], 1)
        boundary = shapely.box(0, -4, 10, 4).boundary
        crossing = shapely.LineString([(1, 0), (1, 6)])
        prior = np.array([[0.04, 0.10], [0.31, 0.28], [0.03, 0.04]])
        bounds = _approach_bounds(prior, 0.08, 0.08, 1.8, panels, boundary, crossing)
        np.testing.assert_allclose(bounds, [[0.24, 0.10], [0.08, 0.02], [0.08, 0.08]])
        adjacent = _approach_bounds(prior, 0.08, 0.08, 1.8, panels, boundary, None)
        np.testing.assert_allclose(adjacent[:, 1], [0.10, 0.28, 0.08])

    def test_preserve_the_earlier_fit_when_the_crossing_is_blocked_or_disconnected(
        self,
    ):
        obstacle = shapely.box(60.5, 0, 61.5, 1)
        self.assertTrue(self.fit([obstacle]).footprint.disjoint(obstacle))
        self.walks.pop()
        self.assertTrue(self.fit().footprint.disjoint(obstacle))
