import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.facade_layout import RELIEF_M
from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.transport.ground_crosswalks import GroundCrosswalk
from outshine.architecture.transport.hillside_walks import (
    TurningSpace,
    departure_apron,
    hillside_course,
    turning_floor,
    walk_axes,
)
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_link_layouts import (
    LINK_WIDTH_M,
    PavementLinkLayout,
    pavement_link_layouts,
    receiving_walk_turns,
)
from outshine.architecture.transport.pavement_links import fit_pavement_link
from outshine.architecture.transport.pavement_shoulders import fit_walk_shoulders
from outshine.architecture.transport.road_grades import SHOULDER_GRADE
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    surface_elevations,
)
from outshine.world.crossing_contacts import (
    _install_crossing_links,
    stage_crossing_link,
)
from scipy.spatial import Delaunay


def _empty_surfaces():
    return {
        name: (np.empty((0, 3)), np.empty((0, 3), int))
        for name in (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    }


def _panels(*boxes):
    xy = np.vstack([shapely.get_coordinates(shapely.box(*b))[:4] for b in boxes])
    faces = np.array([[0, 1, 2], [0, 2, 3]])
    return np.c_[xy, np.zeros(len(xy))], np.vstack(
        [faces + 4 * i for i in range(len(boxes))]
    )


def _sloping_receiver(receiver, crossfall):
    def panels(area, grade):
        xy = shapely.get_coordinates(area)[:-1]
        return np.c_[xy, grade * (xy[:, 0] - 8)]

    faces = np.array([[0, 1, 2], [0, 2, 3]])
    surfaces = _empty_surfaces()
    surfaces["sidewalk"] = panels(shapely.box(-1, -1, 1, 1), 0), faces
    surfaces["paving"] = panels(receiver, crossfall), faces
    west, south, east, north = receiver.bounds
    approach = panels(shapely.box(1, south, west, north), crossfall)
    approach[approach[:, 0] == 1, 2] = 0
    verge = panels(shapely.box(east, south, east + 2, north), crossfall)
    surfaces["ground"] = np.vstack([approach, verge]), np.vstack([faces, faces + 4])
    return surfaces


class HillsideWalkTest(unittest.TestCase):
    def test_walk_blends_into_the_bank_and_keeps_a_wall_next_to_a_foundation(self):
        ground = _empty_surfaces()
        ground["grass"] = _panels((-1, -2, 2, 0), (2, -2, 5, 0))
        ground["ground"] = _panels((-1, 0, 2, 2), (2, 0, 5, 2))
        for vertices, _ in ground.values():
            vertices[:, 2] = 0.24 + 0.02 * vertices[:, 0]
        vertices, faces = _panels((0, -0.5, 4, 0.5))
        vertices[:, 2] = 0.02 * vertices[:, 0]
        walk = Mesh(vertices, faces)
        area = shapely.box(0, -1.3, 4, 0.6)
        patches, (edges, levels), graded = fit_walk_shoulders(walk, area, ground, ground)
        self.assertTrue(graded.equals(area))
        # Grass has space to meet the path. On the other side only 10 cm
        # separate the pavement from a fixed foundation.
        samples = np.array([[2, -1.4], [2, -1.3], [2, -0.5], [2, 0], [2, 0.5], [2, 0.6]])
        grass = surface_elevations(patches["grass"], samples)
        soil = surface_elevations(patches["ground"], samples)
        np.testing.assert_allclose(grass[:3], [0.28, 0.28, 0.04])
        np.testing.assert_allclose(soil[-2:], [0.28 - 0.1 * SHOULDER_GRADE, 0.28])
        self.assertFalse(np.isfinite(grass[3:]).any() or np.isfinite(soil[:4]).any())
        self.assertAlmostEqual(surface_elevations(patches["sidewalk"], samples[3:4])[0], 0.04)
        at = np.linalg.norm(edges[:, :, :2] - samples[4], axis=2) < 1e-7
        self.assertTrue(at.any())
        np.testing.assert_allclose(levels[at], soil[4])

    def test_bent_walk_meets_an_oblique_pavement_edge_without_sliver_faces(self):
        grid = np.arange(-1, 6, 0.25)
        xy = np.stack(np.meshgrid(grid, grid), axis=-1).reshape(-1, 2)
        surfaces = _empty_surfaces()
        surfaces["sidewalk"] = np.c_[xy, xy @ [0.005, 0.012]], Delaunay(xy).simplices
        angle = np.deg2rad(2)
        along = np.array([np.cos(angle), np.sin(angle)])
        across = along[::-1] * [-1, 1]
        points = np.array([[0, 0], [1, 0], [3, 1], [3.7, 1]]) @ [along, across]
        course = shapely.LineString(points)
        area = course.buffer(LINK_WIDTH_M / 2, quad_segs=16, cap_style="flat")
        deck = fit_pavement_link(course, area, LINK_WIDTH_M, surfaces, maximum_change_m=0.5)
        self.assertIsNotNone(deck)
        for port in points[[0, -1]]:
            seam = shapely.LineString(port + np.array([[-0.5], [0.5]]) * LINK_WIDTH_M * across)
            at = shapely.dwithin(shapely.points(deck.vertices[:, :2]), seam, 2e-6)
            self.assertGreaterEqual(at.sum(), 2)
            self.assertFalse(at[deck.triangles].all(axis=1).any())

    def test_link_replaces_the_steep_shoulder_at_a_rounded_crossing_end(self):
        surfaces = _empty_surfaces()
        # The fitted crossing ends a fraction of a micron before the design port.
        end = 2 - 3e-7
        surfaces["road"] = _panels((-1, -4, 1, 4))
        walk, faces = _panels(
            (-3, -1, -1, 1), (1, -1, end, 1), (end, -1, 2.1, 1), (7, -1, 10, 1)
        )
        walk[8:12, 2] = 0.12 * (walk[8:12, 0] - end)
        surfaces["sidewalk"] = walk, faces
        ground, faces = _panels((2.1, -1, 7, 1))
        ground[:, 2] = 0.12 * (2.1 - end) * (7 - ground[:, 0]) / (7 - 2.1)
        surfaces["ground"] = ground, faces
        crossing = SimpleNamespace(
            course=shapely.LineString([(-2, 0), (2, 0)]),
            span=shapely.LineString([(-1, 0), (1, 0)]),
            footprint=shapely.box(-2, -1, 2, 1),
            connected_course=None,
        )
        plans = pavement_link_layouts(
            crossing, surfaces, shapely.box(-4, -4, 11, 4), shapely.Polygon()
        )
        self.assertTrue(
            any(
                stage_crossing_link(crossing, p, surfaces, lambda *_: True)
                for p in plans
            )
        )

    def test_two_crossings_share_a_walk_around_a_facade_in_either_order(self):
        def crossing(x):
            course = shapely.LineString([(x - 2, 0), (x + 2, 0)])
            span = shapely.LineString([(x - 1, 0), (x + 1, 0)])
            return GroundCrosswalk(
                100, 10, course, span, 1.8, span.buffer(0.9, cap_style="flat"),
                shapely.force_3d(course), "mapped", (),
            )

        surfaces = _empty_surfaces()
        surfaces["road"] = _panels((-1, -4, 1, 4), (10, -4, 12, 4))
        surfaces["sidewalk"] = _panels(
            (-3, -1, -1, 1), (1, -1, 2.2, 1), (7, -1, 10, 1), (12, -1, 14, 1)
        )
        surfaces["ground"] = _panels((2.2, -3, 7, 3))
        house = shapely.box(4, -0.5, 5, 0.5)
        form = SimpleNamespace(polygon=house, foundation=None)
        plinths = PlinthGradeContacts([form], [house], (), shapely.Polygon())
        for order in ((0, 11), (11, 0)):
            built = [crossing(x) for x in order]
            revised, _ = _install_crossing_links(
                built, (0, 1), surfaces, shapely.box(-4, -4, 15, 4),
                house, MeshBuffers(), plinths, lambda *_: True, routes=(), pavement=(),
            )
            self.assertIs(revised["road"], surfaces["road"])
            self.assertIsNotNone(built[0].connected_course)
            route = built[1].connected_course
            self.assertIsNotNone(route)
            self.assertEqual({route.coords[0], route.coords[-1]}, {(-2, 0), (13, 0)})
            self.assertGreaterEqual(route.distance(house), RELIEF_M + LINK_WIDTH_M / 2)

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

    def test_sloping_walk_has_room_to_turn_after_the_crossing_link(self):
        course = shapely.LineString([(0, 0), (8 + LINK_WIDTH_M / 2, 0)])
        receiver = shapely.box(6.8, -9, 9.2, 9)
        link = PavementLinkLayout(
            course,
            shapely.LineString([(-0.5, 0), (0, 0), (8, 0)]),
            course.buffer(LINK_WIDTH_M / 2, cap_style="flat"),
            receiver,
        )
        flat = _sloping_receiver(receiver, 0.01)
        self.assertIsNone(next(receiving_walk_turns(link, flat)).landing)
        narrow = shapely.box(7.3, -9, 8.7, 9)
        turns = receiving_walk_turns(
            replace(link, receiving_area=narrow), _sloping_receiver(narrow, 0.12)
        )
        self.assertFalse(any(turn.landing for turn in turns))

        crossing = SimpleNamespace(
            span=shapely.LineString([(-0.5, 0), (0, 0)]),
            footprint=shapely.box(-1, -1, 1, 1),
            connected_course=None,
        )
        for grade in (-0.12, 0.12):
            surfaces = _sloping_receiver(receiver, grade)
            turn = next(receiving_walk_turns(link, surfaces))
            self.assertIsNotNone(turn.landing)
            self.assertTrue(receiver.covers(turn.landing.floor))
            built = stage_crossing_link(crossing, turn, surfaces, lambda *_: True)
            self.assertIsNotNone(built)
            self.assertTrue(
                np.isfinite(surface_elevations(built.patches["paving"], [[4, 0]])[0])
            )
            wall, bottom = built.walls
            middle = shapely.points(wall[:, :, :2].mean(axis=1))
            inside = shapely.contains(receiver.buffer(-0.001), middle)
            self.assertLess(
                np.max(abs(wall[inside, :, 2] - bottom[inside]), initial=0), 0.001
            )
            end = turn.course.coords[-1]
            for side in (-0.34, 0.34):
                path = find_paved_walk(
                    built.mesh,
                    turn.footprint,
                    (0.5, 0),
                    (end[0] + side, end[1]),
                    width=0.8,
                    maximum_grade=0.08,
                    maximum_crossfall=0.02,
                    maximum_sites=1024,
                    maximum_traces=128,
                    verified_guides=(turn.course,),
                )
                self.assertIsNotNone(path)

    def test_turn_is_level_across_the_sloping_receiver(self):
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
        surfaces = _sloping_receiver(receiver, 0.065)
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
