import unittest
from dataclasses import replace

import numpy as np
import shapely
from outshine.architecture.transport.hillside_walks import (
    TurningSpace,
    departure_apron,
    hillside_course,
    turning_floor,
    walk_axes,
)
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_link_layouts import LINK_WIDTH_M
from outshine.architecture.transport.pavement_links import fit_pavement_link
from outshine.terrain.ground_surface import PAVED_WALK_MATERIALS


class HillsideWalkTest(unittest.TestCase):
    def test_departure_joins_both_sides_of_a_split_crossing_landing(self):
        course = shapely.LineString([(0, 0), (3, 0), (6, -1)])
        site = shapely.box(-2, -2, 8, 2)
        pieces = np.array(
            [
                shapely.Polygon([(-0.1, -0.9), (1, 0.9), (-0.1, 0.9)]),
                shapely.Polygon([(-0.1, -0.9000001), (1, -0.9), (1, 0.8999999)]),
            ]
        )
        expected = shapely.box(0, -0.9, 1, 0.9)
        for parts in (pieces, pieces[::-1]):
            apron, seam = departure_apron(course, parts, site, 1.8)
            self.assertTrue(apron.equals(expected))
            self.assertTrue(seam.equals(shapely.LineString([(0, -0.9), (0, 0.9)])))

        blocked = site.difference(shapely.box(0.2, -1, 1.2, -0.6))
        self.assertIsNone(departure_apron(course, pieces, blocked, 1.8))
        through = np.array([shapely.box(-0.1, -10, 1, 10)])
        self.assertIsNone(departure_apron(course, through, site, 1.8))

    def test_contour_follows_the_higher_bank_and_stays_out_of_obstacles(self):
        source, approach, centre = np.array([[0, 0], [1, 0], [17, 0]], dtype=float)
        site = shapely.box(-1, -6, 18, 6)
        for sign in (-1, 1):

            def height(xy, slope=sign * 0.16):
                valley = np.maximum(0, 1 - abs(xy[:, 0] - 9) / 8)
                return slope * xy[:, 1] - 0.4 * valley

            path, level = hillside_course(source, approach, centre, height, site, 12)
            self.assertGreater(sign * path.coords[2][1], 0)
            self.assertEqual(level, 0)
            blocked = site.difference(shapely.box(8, -6, 10, 6))
            self.assertIsNone(
                hillside_course(source, approach, centre, height, blocked, 12)
            )

    def test_turn_is_level_across_the_sloping_receiver(self):
        def panels(area, grade):
            xy = shapely.get_coordinates(area)[:-1]
            return np.c_[xy, grade * (xy[:, 0] - 8)]

        entry = shapely.box(-1, -1, 1, 1)
        receiver = shapely.box(7.1, -4, 8.9, 4)
        host = shapely.LineString([(8, -4), (8, 4)])
        paths = [(host, {"class": "path", "subclass": "pedestrian"})]
        axes = walk_axes(paths, receiver)
        centre, floor, apron = turning_floor(axes, (8.2, 0), receiver)
        self.assertIsNone(turning_floor(axes, (12, 0), receiver))
        private = walk_axes([(host, paths[0][1] | {"foot": "no"})], receiver)
        self.assertIsNone(turning_floor(private, (8.2, 0), receiver))
        self.assertIsNone(turning_floor(axes, (8, 3.9), receiver))
        self.assertIsNone(turning_floor(axes, (8, 0), receiver.buffer(-0.4)))
        course = shapely.LineString([(0, 0), centre])
        strip = course.buffer(LINK_WIDTH_M / 2, cap_style="flat")
        landing = TurningSpace(floor, apron.boundary.difference(strip), 0)
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        surfaces = {
            name: (np.empty((0, 3)), faces[:0]) for name in PAVED_WALK_MATERIALS
        }
        surfaces["sidewalk"] = (
            np.vstack([panels(entry, 0), panels(receiver, 0.065)]),
            np.vstack([faces, faces + 4]),
        )
        surfaces["ground"] = (panels(shapely.box(1, -2, 7.1, 2), 0), faces)
        area = strip.union(apron)

        def fit(turn):
            return fit_pavement_link(
                course, area, LINK_WIDTH_M, surfaces, maximum_change_m=0.5, landing=turn
            )

        self.assertIsNone(fit(replace(landing, level=1)))
        built = fit(landing)
        self.assertIsNotNone(built)
        # A different window moves the origin by a non-integral grid step.
        shift = np.array([12.0718294, -8.4613304, 0])

        def moved(shape):
            return shapely.transform(shape, lambda xy: xy + shift[:2])

        shifted = fit_pavement_link(
            moved(course),
            moved(area),
            LINK_WIDTH_M,
            {name: (v + shift, f) for name, (v, f) in surfaces.items()},
            maximum_change_m=0.5,
            landing=TurningSpace(moved(floor), moved(landing.rim), landing.level),
        )
        self.assertIsNotNone(shifted)
        self.assertLess(
            shapely.hausdorff_distance(
                shapely.multipoints(shifted.vertices[:, :2] - shift[:2]),
                shapely.multipoints(built.vertices[:, :2]),
            ),
            1e-9,
        )
        for side in (-1, 1):
            path = find_paved_walk(
                built,
                area,
                (0.5, 0),
                (8, side * 0.35),
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
                maximum_sites=1024,
                maximum_traces=128,
                verified_guides=(shapely.LineString([(0.5, 0), (8, 0)]),),
            )
            self.assertIsNotNone(path)
