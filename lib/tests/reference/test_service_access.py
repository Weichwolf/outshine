import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.service_access import PavementSurface, _fit_site, _pavement
from outshine.architecture.transport.service_maneuver import service_maneuver
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area


class ServiceAccessTest(unittest.TestCase):
    def test_street_contact_nodes_the_height_break_and_rejects_a_step(self):
        edge = shapely.LineString([(0, -1), (0, 1)])
        points = np.array([[-4, 0, 0], [4, 0, 0], [0, 3, 0.6], [0, -3, 0.0]])
        faces = np.array([[0, 1, 2], [1, 0, 3]])
        xy, z = PavementSurface((points, faces)).contact(edge)
        np.testing.assert_allclose(xy, [[0, -1], [0, 0], [0, 1]])
        np.testing.assert_allclose(z, [0, 0, 0.2])

        points = np.r_[points, points[:2] + [0, 0, 0.2]]
        faces[1, :2] = [5, 4]
        self.assertIsNone(PavementSurface((points, faces)).contact(edge))

    def test_apron_flattens_at_the_portal_and_rejects_excess_grade(self):
        xy = np.array([[-3.25, 0], [0, 0], [3.25, 0]])
        contact = xy, np.array([0.0, 0.02, 0.04])
        portal = np.array([[-2.1, 8], [2.1, 8]])
        ground = lambda xy: np.full(len(xy), 0.5)
        fitted = _pavement(contact, portal, 0.5, ground)
        sample = indexed_surface_elevations((fitted.vertices, fitted.triangles))
        np.testing.assert_allclose(sample(xy), contact[1])
        np.testing.assert_allclose(sample(portal), 0.5)
        self.assertIsNone(_pavement(contact, portal, 1.5, ground))

    def test_compact_van_needs_clear_width_through_the_whole_turn(self):
        street_axis = shapely.LineString([(-25, 0), (25, 0)])
        street = route_area(street_axis, 5.5)
        mouth = np.array([0.0, 2.71])
        port = np.array([[-2.1, 11.0], [2.1, 11.0]])
        bay = shapely.box(-2.1, 11, 2.1, 17.25)
        apron = shapely.Polygon([(-3.25, 2.71), (3.25, 2.71), *port[::-1]])
        self.assertIsNotNone(
            service_maneuver(street_axis, 5.5, port, mouth, street, apron, bay, bay)
        )

        pinch = shapely.box(-4, 6, 4, 7).difference(shapely.box(-0.8, 5, 0.8, 8))
        self.assertIsNone(
            service_maneuver(
                street_axis, 5.5, port, mouth, street, apron.difference(pinch), bay, bay
            )
        )

    def test_terminal_relocation_retains_a_platform_behind_the_loading_bay(self):
        host = shapely.box(-15, 12, 15, 27)
        form = SimpleNamespace(polygon=host, bottom=-1, top=8)
        original = shapely.LineString([(4, -7), (0, 12.25)])
        hit = original.intersection(host.boundary)
        site = 7, original, None, form, hit
        axis = shapely.LineString([(-30, 0), (30, 0)])
        width = 5.5
        street = route_area(axis, width)
        xy = np.asarray(street.exterior.coords)[:-1]
        pavement = PavementSurface((np.c_[xy, xy[:, 0] * 0.02], [[0, 1, 2], [0, 2, 3]]))
        platform = shapely.box(-15, 15.1, 15, 17)
        extent = shapely.box(-35, -35, 35, 35)
        ground = lambda xy: xy[:, 0] * 0.02
        plan = _fit_site(
            site,
            [(hit.distance(axis), 9, axis, width)],
            pavement,
            ground,
            extent,
            platform,
            street,
        )
        self.assertIsNotNone(plan)
        self.assertEqual(plan.feeder, 9)
        self.assertFalse(plan.bay.intersects(platform))
        self.assertTrue(
            plan.parking.covers(shapely.Polygon(plan.maneuver.corners()[-1]))
        )
