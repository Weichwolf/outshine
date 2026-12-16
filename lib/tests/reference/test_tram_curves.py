import unittest

import numpy as np
import shapely
from outshine.architecture.transport.elevated_rail_forks import _rail_head_sampler
from outshine.architecture.transport.rail_parameters import TRAM_BED_WIDTH_M
from outshine.architecture.transport.rail_plaza_tracks import (
    open_light_rail_courses,
    pedestrian_plazas,
    plaza_grading_axes,
    plaza_track_layout,
    unclaimed_plaza_tracks,
)
from outshine.architecture.transport.rail_routes import surface_rail_lines
from outshine.architecture.transport.rail_turnouts import TrackLayout, Turnout
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import WORLD_CELLS, geography
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.tram_curves import _keeps_crossing, tram_corners
from outshine.architecture.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.geometry.geodesy import local_metric
from outshine.world.road_terrain import RoadTerrain, metres_at
from outshine.world.sources import LocalScene

TILE = (14, 8192, 8191)
EXTENT = 4096
TRAM = {"class": "transit", "subclass": "tram"}
COURSE = [(970, 1000), (1020, 1000), (1050, 990), (1080, 970)]


def way(identifier, points, tags=TRAM):
    return {
        "id": identifier,
        "properties": tags,
        "geometry": {"type": "LineString", "coordinates": points},
    }


def project(longitude, latitude):
    return local_metric(longitude, latitude, (0, 0), metres_at(0))


def peak_turn(line):
    vectors = np.diff(np.asarray(line.coords), axis=0)
    angles = np.arctan2(vectors[:, 1], vectors[:, 0])
    return np.max(abs(np.diff(np.unwrap(angles))))


class TramCurveTest(unittest.TestCase):
    def test_open_light_rail_reaches_ground_tracks_without_claiming_street_trams(self):
        light = {"class": "transit", "subclass": "light_rail"}
        features = [
            way(1, [(970, 1000), (1080, 1000)], light),
            way(2, [(970, 1010), (1080, 1010)], light),
            way(3, [(970, 1020), (1080, 1020)]),
            way(4, [(970, 1030), (1080, 1030)], light | {"brunnel": "bridge"}),
            way(5, [(970, 1040), (1080, 1040)], light | {"brunnel": "tunnel"}),
        ]
        scene = LocalScene.__new__(LocalScene)
        scene.transport_graph = route_graph(
            {TILE: {"extent": EXTENT, "features": features}}
        )
        scene.metric = project
        scene.features = ()
        tracks = scene.surface_rail_lines
        self.assertEqual(len(tracks), 2)
        formations = plan_surface_rail(
            (),
            shapely.union_all(tracks).envelope.buffer(10),
            lambda xy: np.zeros(len(xy)),
            blocked=(),
            routes=tracks,
            courses=scene.surface_rail_courses,
            graph=scene.transport_graph,
            project=project,
        )
        sample = _rail_head_sampler(formations)
        for track in tracks:
            x0, y, x1, _ = track.bounds
            stations = np.linspace(x0 + 0.1, x1 - 0.1, 100)
            for side in (-1, 1):
                lateral = np.full_like(stations, y + side * RAIL_HEAD_SPACING_M / 2)
                self.assertTrue(np.isfinite(sample(np.c_[stations, lateral])).all())

    def test_keeps_the_whole_through_track_at_a_claimed_turnout(self):
        through = shapely.LineString([(0, 0), (60, 0)])
        branch = shapely.LineString([(0, 0), (20, 0), (60, 5)])
        switch = Turnout(frozenset({0, 1, 2}), through, branch)
        claimed = shapely.box(40, 4, 63, 6)
        fit = unclaimed_plaza_tracks(TrackLayout((), (switch,)), claimed)
        self.assertEqual(fit.axes, (through,))
        self.assertEqual(fit.turnouts, ())

    def test_only_ground_light_rail_in_pedestrian_outlines_uses_plaza_paving(self):
        light = {"class": "transit", "subclass": "light_rail"}
        straight = [(970, 1000), (1080, 1000)]
        features = [
            way(1, straight, light),
            way(
                2, [(970, 995), (1080, 995)], {**light, "layer": 1, "brunnel": "bridge"}
            ),
            way(3, [(970, 990), (1080, 990)]),
            way(4, [(970, 1040), (1080, 1040)], light),
        ]
        graph = route_graph({TILE: {"extent": EXTENT, "features": features}})
        ground = tuple(
            surface_rail_lines(graph, project, kind="transit", mode="light_rail")
        )
        axis = max(ground, key=lambda line: line.centroid.y)
        x0, y0, x1, _ = axis.bounds
        offered = shapely.box(x0 + 5, y0 - 9, x1 - 5, y0 + 9)
        pedestrian = {"class": "path", "subclass": "pedestrian"}
        areas = pedestrian_plazas(
            [(offered, pedestrian), (axis.buffer(20), {**pedestrian, "layer": 1})]
        )
        self.assertTrue(areas.equals(offered))
        ((_, free),) = open_light_rail_courses(
            graph, project, [("transportation", offered, pedestrian)]
        )
        self.assertFalse(free.intersects(areas))
        (running,) = plaza_track_layout(graph, project, areas).axes
        self.assertTrue(running.equals(axis))
        (graded,) = plaza_grading_axes(graph, project, areas)
        self.assertTrue(areas.covers(graded))
        self.assertAlmostEqual(graded.length, axis.length - 10)

    def axes(self, *features, bounds=None, course=COURSE):
        source = LocalScene.__new__(LocalScene)
        tile = {TILE: {"extent": EXTENT, "features": [way(1, course), *features]}}
        terrain = RoadTerrain(source, {TILE: {"transportation": tile[TILE]}})
        graph = route_graph(tile, bounds=bounds)
        raw = tuple(surface_rail_lines(graph, project, kind="transit", mode="tram"))
        return graph, raw, terrain.tram_lines(graph, project)

    def test_fits_bed_beside_a_wall_without_cutting_through_it(self):
        graph, (raw,), (preferred,) = self.axes(course=COURSE[:3])
        x, y = raw.coords[1]
        wall = shapely.box(x - 5, y + 1.22, x, y + 5)
        self.assertLess(preferred.distance(wall), TRAM_BED_WIDTH_M / 2)
        (turn,) = tram_corners(graph, project, [wall]).values()
        fitted = shapely.LineString([raw.coords[0], *turn, raw.coords[-1]])
        self.assertGreater(fitted.distance(wall), TRAM_BED_WIDTH_M / 2)
        self.assertLess(peak_turn(fitted), peak_turn(raw))
        closer = shapely.box(x - 5, y + 1.1, x, y + 5)
        self.assertFalse(tram_corners(graph, project, [closer]))

    def test_surface_turn_crosses_buried_tracks_but_avoids_portals(self):
        course = COURSE[:3]
        _, (raw,), (open_turn,) = self.axes(course=course)
        self.assertLess(peak_turn(open_turn), peak_turn(raw))
        for kind in (
            {"class": "rail"},
            TRAM,
            {"class": "transit", "subclass": "subway"},
        ):
            tunnel = kind | {"brunnel": "tunnel", "layer": -1}
            for start, tags, expected in (
                (900, tunnel, open_turn),
                (999, tunnel, raw),
                (900, tunnel | {"layer": 0}, raw),
            ):
                with self.subTest(start=start, tags=tags):
                    bore = way(2, [(1020, start), (1020, 1100)], tags)
                    _, _, (track,) = self.axes(bore, course=course)
                    np.testing.assert_array_equal(track.coords, expected.coords)

    def test_short_link_uses_one_circle_in_both_directions(self):
        course = [(970, 1000), (1000, 1000), (1005, 998), (1035, 970)]
        graph, (raw,), (axis,) = self.axes(course=course)
        self.assertLess(peak_turn(axis), np.deg2rad(2.1))
        self.assertLess(axis.hausdorff_distance(raw), 0.45)
        self.assertTrue(axis.is_simple)
        points = np.asarray(axis.coords)[1:-1]
        a, b = np.diff(points, axis=0)[:2]
        centre = points[0] + np.linalg.solve(
            np.stack([a, b]), [a @ a / 2, b @ b / 2 + a @ b]
        )
        np.testing.assert_allclose(
            np.linalg.norm(points - centre, axis=1), 12, atol=1e-5
        )
        _, _, (reverse,) = self.axes(course=course[::-1])
        if reverse.coords[0] != axis.coords[0]:
            reverse = reverse.reverse()
        np.testing.assert_allclose(axis.coords, reverse.coords, atol=1e-7)
        stride = WORLD_CELLS >> TILE[0]
        cell = stride // EXTENT
        x, y = TILE[1] * stride, TILE[2] * stride
        _, _, (cropped,) = self.axes(
            course=course,
            bounds=(x + 960 * cell, y + 960 * cell, x + 1002 * cell, y + 1010 * cell),
        )
        np.testing.assert_array_equal(cropped.coords, axis.coords)
        wall = shapely.Point(points[len(points) // 2]).buffer(0.2)
        self.assertFalse(
            any(len(key) == 4 for key in tram_corners(graph, project, [wall]))
        )

    def test_joint_bend_cannot_replace_a_fixed_street_contact(self):
        course = [(970, 1000), (1000, 1000), (1005, 998), (1035, 970)]
        street = way(2, [(1000, 960), course[1], (1000, 1040)], {"class": "secondary"})
        _, (raw,), (track,) = self.axes(street, course=course)
        self.assertTrue(track.covers(shapely.Point(raw.coords[1])))

    def test_same_rounded_geometry_for_a_tile_and_a_smaller_crop(self):
        _, (raw,), (full,) = self.axes()
        stride = WORLD_CELLS >> TILE[0]
        cell = stride // EXTENT
        x, y = TILE[1] * stride, TILE[2] * stride
        _, _, (cropped,) = self.axes(
            bounds=(x + 1015 * cell, y + 985 * cell, x + 1045 * cell, y + 1005 * cell)
        )
        np.testing.assert_array_equal(full.coords, cropped.coords)
        np.testing.assert_array_equal(full.coords[0], raw.coords[0])
        np.testing.assert_array_equal(full.coords[-1], raw.coords[-1])
        self.assertLess(full.hausdorff_distance(raw), 0.45)
        self.assertLess(peak_turn(full), peak_turn(raw) / 4)

    def test_shared_street_allows_a_bend_but_a_side_road_fixes_the_join(self):
        road = {"class": "secondary"}
        shared = way(2, COURSE[::-1], road)
        graph, (raw,), (curved,) = self.axes(shared)
        self.assertEqual(len(graph.contacts), 2)
        self.assertTrue(all(c.shared_alignment for c in graph.contacts))
        self.assertLess(peak_turn(curved), peak_turn(raw) / 4)
        self.assertLess(curved.hausdorff_distance(raw), 0.45)

        branch = way(3, [COURSE[1], (1020, 1040)], road)
        graph, (raw,), (joined,) = self.axes(shared, branch)
        self.assertEqual(sum(c.shared_alignment for c in graph.contacts), 1)
        self.assertEqual(joined.coords[1], raw.coords[1])

    def test_preserves_a_mapped_road_contact_and_the_diamond_approach(self):
        street = way(2, [(1020, 960), COURSE[1], (1020, 1040)], {"class": "secondary"})
        graph, (raw,), (curved,) = self.axes(street)
        [contact] = graph.contacts
        np.testing.assert_array_equal(curved.coords[1], raw.coords[1])
        point = shapely.Point(project(*geography(contact.rail.point))[0])
        self.assertTrue(curved.covers(point))
        self.assertLess(len(raw.coords), len(curved.coords))

        diamond = way(3, [(1020, 960), (1020, 1040)])
        _, inputs, outputs = self.axes(diamond)
        original_contact = inputs[0].intersection(inputs[1])
        self.assertTrue(original_contact.equals(outputs[0].intersection(outputs[1])))

    def test_crossing_survives_either_or_both_tracks_rounding(self):
        other = way(2, [(1021, 960), (1021, 1001), (1035, 1040)])
        _, raw, fitted = self.axes(other, course=COURSE[:3])
        contact = raw[0].intersection(raw[1])
        for before, after in zip(raw, fitted, strict=True):
            self.assertLess(peak_turn(after), peak_turn(before) / 4)
        for a in (raw[0], fitted[0]):
            for b in (raw[1], fitted[1]):
                self.assertTrue(a.crosses(b))
                hit = a.intersection(b)
                self.assertEqual(hit.geom_type, "Point")
                self.assertLess(hit.distance(contact), TRAM_BED_WIDTH_M / 2)

    def test_rejects_excess_combined_crossing_shift(self):
        a = shapely.LineString([(-4, 0), (-1, 0), (4, 0)])
        b = shapely.LineString([(-4, -2), (1, 0.5), (4, 2)])
        first = shapely.LineString([(-4, 0), (-1, 0.35), (2, 0.35), (4, 0)])
        second = shapely.LineString([(-4, -2), (-1, -0.85), (2, 0.65), (4, 2)])
        self.assertTrue(_keeps_crossing(a, first, b, {}))
        self.assertTrue(_keeps_crossing(b, second, a, {}))
        self.assertFalse(_keeps_crossing(a, first, b, {1: (second.coords, b)}))

    def test_rounds_a_bend_through_a_transverse_track_between_nodes(self):
        crossing = way(2, [(1021, 960), (1021, 1040)])
        _, raw, curved = self.axes(crossing)
        before = raw[0].intersection(raw[1])
        after = curved[0].intersection(curved[1])
        self.assertTrue(curved[0].crosses(curved[1]))
        self.assertEqual(after.geom_type, "Point")
        self.assertGreater(before.distance(after), 0)
        self.assertLess(before.distance(after), RAIL_HEAD_SPACING_M / 2)
        self.assertLess(peak_turn(curved[0]), peak_turn(raw[0]) / 4)
        self.assertEqual(raw[1], curved[1])

    def test_rounds_the_departure_only_after_a_real_crossing(self):
        through = way(2, [(1013, 960), (1013, 1040)])
        _, raw, curved = self.axes(through)
        self.assertEqual(raw[0].intersection(raw[1]), curved[0].intersection(curved[1]))
        self.assertLess(peak_turn(curved[0]), peak_turn(raw[0]) / 4)

        short = way(2, [(1013, 960), (1013, 999)])
        _, raw, retained = self.axes(short)
        self.assertTrue(raw[0].disjoint(raw[1]))
        self.assertEqual(retained[0].coords[1], raw[0].coords[1])

    def test_turnout_branch_rounds_before_leaving_the_through_track_envelope(self):
        main = [(970, 1000), (1000, 1000), (1040, 1000)]
        branch = [main[1], (1012, 998), (1030, 987), (1060, 963)]
        for points in (branch, branch[::-1]):
            _, _, axes = self.axes(way(2, points), course=main)
            self.assertEqual(len(axes), 2)
            self.assertEqual(axes[0].coords[0], axes[1].coords[0])
            self.assertNotEqual(axes[0].coords[-1], axes[1].coords[-1])
            self.assertLess(max(map(peak_turn, axes)), np.deg2rad(2))

    def test_extra_survey_knots_preserve_a_diverging_track_curve(self):
        neighbour = way(2, [(970, 999), (1050, 1003)])
        main = [COURSE[0], (1000, 1000), *COURSE[1:]]
        for course in (main, main[::-1]):
            _, raw, curved = self.axes(neighbour, course=course)
            before = raw[0].intersection(raw[1])
            self.assertEqual(before.geom_type, "Point")
            self.assertTrue(
                before.equals_exact(curved[0].intersection(curved[1]), 1e-7)
            )
            axis = max(curved, key=lambda line: len(line.coords))
            self.assertLess(peak_turn(axis), np.deg2rad(2))

    def test_shortens_tangents_where_two_tracks_diverge(self):
        neighbour = way(2, [(970, 1002), (1014, 1002), (1040, 1022)])
        _, raw, curved = self.axes(neighbour)
        self.assertTrue(curved[0].disjoint(curved[1]))
        self.assertGreaterEqual(
            curved[0].distance(curved[1]), raw[0].distance(raw[1]) - 1e-7
        )
        self.assertLess(peak_turn(curved[0]), peak_turn(raw[0]) / 4)
        np.testing.assert_array_equal(curved[0].coords[0], raw[0].coords[0])
        np.testing.assert_array_equal(curved[0].coords[-1], raw[0].coords[-1])

    def test_rounds_parallel_tracks_without_consuming_the_bed_clearance(self):
        for offset in (4, 5):
            with self.subTest(offset=offset):
                other = way(2, [(x, y + offset) for x, y in COURSE])
                _, before, after = self.axes(other)
                self.assertTrue(all(len(line.coords) > len(COURSE) for line in after))
                old_gap = before[0].distance(before[1])
                self.assertGreaterEqual(
                    after[0].distance(after[1]), min(old_gap, 2.04) - 1e-7
                )
