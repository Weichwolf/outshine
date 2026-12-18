import unittest
from functools import partial
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_walls
from outshine.architecture.buildings.facade_layout import HALL, FacadeView
from outshine.architecture.buildings.loading_gate import draw_loading_gate
from outshine.architecture.service_access import (
    PavementSurface,
    _fit_site,
    draw_service_access,
    service_opening_bands,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import route_area


class HallServiceTest(unittest.TestCase):
    def test_loading_lane_preserves_the_shared_hall(self):
        host = shapely.box(-20.4, 12, 20.4, 32.4)
        form = SimpleNamespace(polygon=host, bottom=0.0, top=5.0)
        original = shapely.LineString([(0, -7), (0, 12.25)])
        hit = original.intersection(host.boundary)
        axis = shapely.LineString([(-30, 0), (30, 0)])
        street = route_area(axis, 5.5)
        xy = np.asarray(street.exterior.coords)[:-1]
        road = (np.c_[xy, xy[:, 0] * 0], [[0, 1, 2], [0, 2, 3]])
        plan = _fit_site(
            (7, original, None, form, hit),
            [(hit.distance(axis), 9, axis, 5.5)],
            PavementSurface(road),
            lambda xy: np.zeros(len(xy)),
            shapely.box(-35, -35, 35, 35),
            shapely.Polygon(),
            street,
        )
        m = MeshBuffers()
        building_walls(
            m,
            host,
            0,
            5,
            FacadeView((3, -1)),
            [],
            wall="wall",
            grounded=True,
            windows=HALL,
            blocked_openings=partial(service_opening_bands, [plan]),
            service_bays=plan.bay,
        )
        m.pack()
        cut = plan.opening()
        self.assertIn("window glazing", m)
        points, faces = m["interior floor"]
        area = shapely.area(shapely.polygons(points[faces, :2])).sum()
        self.assertAlmostEqual(area, host.area - plan.bay.area)
        posts, faces = m["painted iron"]
        self.assertFalse(cut.intersects_surface(posts, faces))
        low = posts[posts[:, 2] < 2.8]
        self.assertFalse(shapely.contains_xy(plan.bay.buffer(3), *low[:, :2].T).any())
        loading = MeshBuffers()
        loading.add("road", *road)
        packed = MeshBuffers(road=tuple(map(np.asarray, road)))
        draw_service_access(packed, [plan])
        packed.pack()
        draw_service_access(loading, [plan])
        loading.pack()
        for expected, actual in zip(loading["road"], packed["road"], strict=True):
            np.testing.assert_array_equal(expected, actual, strict=True)
        leaf, faces = loading["painted bridge steel"]
        self.assertGreater(leaf[:, 1].min(), plan.bay.bounds[3])
        self.assertFalse(cut.intersects_surface(leaf, faces))
        self.assertFalse(
            draw_loading_gate(MeshBuffers(), plan.bay, plan.bay, 0, 2.8, "wall")
        )
