import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RailRecipe
from outshine.architecture.transport.rail_itineraries import route_train
from outshine.architecture.transport.rail_parameters import BALLAST_DEPTH
from outshine.architecture.transport.rail_vehicle import passenger_clearance
from outshine.architecture.transport.route_graph import RouteNode
from outshine.architecture.transport.surface_rail import plan_surface_rail

_STANDARD = RailRecipe().gauge_m


def _station(*, blocked=(), gauge=_STANDARD):
    def node(point):
        return RouteNode(point, ("rail", 0, "", "", False))

    courses, decks = [], []
    for sign in (-1, 1):
        stem = (-35, sign * 2), (0, sign * 2)
        courses.append((tuple(map(node, stem)), shapely.LineString(stem)))
        tracks = []
        for y in (4, 8):
            port = (60, sign * y)
            start = (0, sign * (2 if y == 8 else -2))
            courses.append(
                ((node(start), node(port)), shapely.LineString([start, port]))
            )
            tracks.append(shapely.LineString([port, (90, sign * y)]))
        decks.append(
            SimpleNamespace(
                mode="rail",
                tracks=tuple(tracks),
                footprint=shapely.box(60, sign * 6 - 4, 90, sign * 6 + 4),
                height=lambda xy, h=1 + sign * 0.5: h,
                track_recipe=lambda track: RailRecipe(
                    gauge_m=gauge if track.coords[0][1] == 4 else _STANDARD
                ),
            )
        )
    lines = tuple(line for _, line in courses)
    return plan_surface_rail(
        tuple(("transportation", line, {"class": "rail"}) for line in lines),
        shapely.box(-50, -25, 105, 25),
        lambda xy: np.zeros(len(xy)),
        blocked=blocked,
        courses=courses,
        routes=lines,
        decks=decks,
    )


class PairedRailTurnoutTest(unittest.TestCase):
    def test_both_stems_reach_both_nearby_deck_tracks_at_their_own_level(self):
        beds = _station()
        self.assertEqual(len(beds), 2)
        sweeps = []
        for sign in (-1, 1):
            paths = []
            for y in (4, 8):
                start, end = (-30, sign * 2), (60, sign * y)
                for origin, destination in ((start, end), (end, start)):
                    axis, posed = route_train(beds, origin, destination)
                    paths.append(axis)
                    (bed,) = [
                        b for b, _ in posed if b.footprint.covers(shapely.Point(end))
                    ]
                    self.assertAlmostEqual(
                        bed.heights(np.array([end]))[0],
                        1 + sign * 0.5 + BALLAST_DEPTH,
                        places=5,
                    )
            sweeps.append(
                passenger_clearance(shapely.box(-30, -20, 60, 20), paths, step=0.1)
            )
        self.assertTrue(sweeps[0].disjoint(sweeps[1]))

    def test_incompatible_gauge_or_obstruction_preserves_independent_planning(self):
        for beds in (
            _station(gauge=1.0),
            _station(blocked=(shapely.box(28, 1, 32, 4),)),
        ):
            self.assertTrue(beds)
            self.assertFalse(any(b.layout and b.layout.turnouts for b, _ in beds))

    def test_platform_fork_and_portal_share_a_graded_station_entrance(self):
        for side in (1, -1):
            with self.subTest(side=side):
                self._drive_station_entrance(side)

    def _drive_station_entrance(self, side):
        def course(*points):
            line = shapely.LineString([(x, side * y) for x, y in points])
            nodes = tuple(
                RouteNode(line.coords[i], ("rail", 0, "", "", False)) for i in (0, -1)
            )
            return nodes, line

        courses = (
            course((-24, 0), (0, 0)),
            course((0, 0), (80, 0)),
            course((340, -30), (0, 0)),
            course((80, 0), (112, 1.6), (260, 18)),
            course((80, 0), (112, -1), (260, -13)),
        )
        mouth = courses[2][0][0]
        portal = SimpleNamespace(
            structure=RouteNode(mouth.point, ("rail", -1, "tunnel", "", False)),
            ground=mouth,
            enter_modes=("rail",),
            exit_modes=("rail",),
        )
        beds = plan_surface_rail(
            (),
            shapely.box(-7, -50, 360, 50),
            lambda xy: np.clip(xy[:, 0] - 80, -20, 60) * 0.05,
            blocked=(),
            routes=[a for _, a in courses],
            courses=courses,
            graph=SimpleNamespace(rail_geometry=None, rail_paths=(), portals=(portal,)),
        )
        start = (-5, 0)
        for end in (mouth.point, courses[3][1].coords[-1], courses[4][1].coords[-1]):
            path, _ = route_train(beds, start, end)
            back, _ = route_train(beds, end, start)
            self.assertTrue(path.equals_exact(back.reverse(), 1e-5))
