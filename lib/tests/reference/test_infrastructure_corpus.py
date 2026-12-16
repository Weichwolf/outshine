import json
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.entrances import Frontage
from outshine.architecture.transport.rail_hardware import RAIL_SECTION_HEIGHT
from outshine.architecture.transport.stairs import (
    draw_suspended_stair,
    fit_counted_stairway,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.terrain.support_products import DeckFaces, SuspendedRouteDeck
from outshine.world.geometry_products import LocalGeometry

from lib.tests.fixtures.infrastructure.bridge_review import (
    covered_walk_grades,
    outline_review,
)
from lib.tests.fixtures.infrastructure.catalog import (
    CONTINENTS,
    case_tiles,
    load_survey,
)
from lib.tests.fixtures.infrastructure.pedestrian_crossing_review import (
    _check_entrance_walk,
    _entrance_steps,
)
from lib.tests.fixtures.infrastructure.rail_journeys import distinct_exits
from lib.tests.fixtures.infrastructure.rail_vehicle import body_clearance
from lib.tests.fixtures.infrastructure.route_review import (
    _bridge_probe,
    _observed_traces,
    _route_support,
    _source_axes,
    _support,
)
from lib.tests.fixtures.infrastructure.stair_review import _bank_link, stair_profile

HERE = Path(__file__).resolve().parent.parent / "fixtures" / "infrastructure"


class InfrastructureCorpusTest(unittest.TestCase):
    def test_bank_ride_keeps_overhead_walk_out_of_support_and_checks_seams(self):
        axis = shapely.LineString([(0, 0), (3, 0)])
        world = LocalGeometry()
        for start, end, z in ((0, 1, 0), (1, 2, 0.03), (0, 3, 2.4)):
            world.geometry.add(
                "sidewalk",
                [[start, -1, z], [end, -1, z], [end, 1, z], [start, 1, z]],
                [[0, 1, 2], [0, 2, 3]],
            )
        world.geometry.pack()
        world.support.ground_pavement_faces = {"sidewalk": (slice(0, 4),)}
        report = _bank_link(world, axis, ("sidewalk",), None, width=1, height=2.6)
        self.assertFalse(report["matching_contacts"])
        self.assertAlmostEqual(report["uncovered_m2"], 1.0)
        self.assertEqual(report["obstructions"], ["sidewalk"])

    def test_upper_walk_cannot_supply_a_missing_bore_panel(self):
        world = LocalGeometry()
        for a, b, z in [(0, 1, 0), (1, 3, 2.5), (1, 2, 0)]:
            world.geometry.add(
                "sidewalk",
                [[a, -1, z], [b, -1, z], [b, 1, z], [a, 1, z]],
                [[0, 1, 2], [0, 2, 3]],
            )
        world.geometry.pack()
        world.support.ground_pavement_faces = {"sidewalk": (slice(0, 4),)}
        ride = SimpleNamespace(
            material="sidewalk",
            bore=SimpleNamespace(footprint=shapely.box(1, -1, 3, 1)),
            bore_faces=slice(4, 6),
        )
        report = _bank_link(
            world,
            shapely.LineString([(0, 0), (3, 0)]),
            ("sidewalk",),
            None,
            width=1,
            height=2.6,
            ride=ride,
        )
        self.assertAlmostEqual(report["uncovered_m2"], 1)
        self.assertEqual(report["obstructions"], ["sidewalk"])

    def test_river_stair_approach_ignores_lower_floor_and_detects_overhang(self):
        axis = shapely.LineString([(0, 0), (3, 0)])
        world = LocalGeometry()
        for start, end, z, material in (
            (0, 3, -3, "sidewalk"),
            (0, 1, 0, "sidewalk"),
            (1.1, 3, 0, "sidewalk"),
            (2, 2.1, 2, "road"),
        ):
            world.geometry.add(
                material,
                [[start, -1, z], [end, -1, z], [end, 1, z], [start, 1, z]],
                [[0, 1, 2], [0, 2, 3]],
            )
        world.geometry.pack()
        report = _bank_link(world, axis, ("sidewalk",), 0)
        self.assertAlmostEqual(report["uncovered_m2"], 0.08)
        self.assertEqual(report["obstructions"], ["road"])

    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads((HERE / "cases.json").read_text())

    def test_every_continent_has_40_development_cases_and_10_reserved_cases(self):
        rows = self.catalog["cases"]
        self.assertEqual(len({row["id"] for row in rows}), 300)
        self.assertEqual(len({tuple(row["at"]) for row in rows}), 300)
        self.assertEqual(
            Counter((row["continent"], row["split"]) for row in rows),
            {
                (c, s): n
                for c in CONTINENTS
                for s, n in (("development", 40), ("holdout", 10))
            },
        )
        expected = {
            f"{window.continent.lower()}-{window.area}-{serial}": window.split
            for window in load_survey()
            for serial in (1, 2)
        }
        self.assertEqual({row["id"]: row["split"] for row in rows}, expected)
        holdout = {row["family"] for row in rows if row["split"] == "holdout"}
        self.assertEqual(holdout, set(self.catalog["checks"]))

    def test_every_case_has_observed_source_evidence_and_two_distinct_views(self):
        receipts = {
            "/".join(map(str, item["tile"]))
            for layer in self.catalog["sources"].values()
            for item in layer
            if len(item["sha256"]) == 64 and item["bytes"] > 0
        }
        for row in self.catalog["cases"]:
            with self.subTest(case=row["id"]):
                actual = set(row["tiles"])
                required = {
                    "/".join(map(str, key))
                    for zoom in (12, 14)
                    for key in case_tiles(row, zoom)
                }
                self.assertTrue(row["evidence"])
                self.assertTrue(
                    required | {item[0] for item in row["evidence"]} <= actual
                )
                self.assertTrue(actual <= receipts)
                self.assertEqual(row["checks"], row["family"])
                self.assertEqual(len({tuple(view["at"]) for view in row["views"]}), 2)
                if row["family"] == "crossing":
                    self.assertEqual(
                        Counter(link[0] for link in row["links"]),
                        {"road": 2, "rail": 2},
                    )
                if row["family"] == "turnout":
                    self.assertGreaterEqual(len(row["links"]), 3)

    def test_turnout_requires_two_exits_even_if_both_journeys_have_support(self):
        stock = shapely.LineString([(-30, 0), (30, 0)])
        for station in (29.97, 32):
            same_track = shapely.LineString([(-30, 0), (station, 0)])
            self.assertFalse(distinct_exits(stock, same_track))
        diverging = shapely.LineString([(-30, 0), (0, 0), (30, 1)])
        self.assertTrue(distinct_exits(stock, diverging))

    def test_train_follows_grade_below_deck_and_detects_low_beam_and_side_wall(self):
        axis = shapely.LineString([(0, 0), (24, 0)])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        track = np.array([[0, -1, 0], [24, -1, 0.72], [24, 1, 0.72], [0, 1, 0]])
        deck = np.array([[18, -4, 4.3], [19, -4, 4.3], [19, 4, 4.3], [18, 4, 4.3]])
        wall = np.array([[7, 1.25, 0], [9, 1.25, 0], [9, 1.25, 5], [7, 1.25, 5]])
        world = {
            "rail head": (track, faces),
            "bridge deck": (deck, faces),
            "wall": (wall, faces),
        }
        heads = indexed_surface_elevations(world["rail head"])
        poses, hits = body_clearance(world, axis, False, heads)
        self.assertGreater(poses, 0)
        self.assertEqual(hits, ["wall"])
        self.assertEqual(body_clearance(world, axis, True, heads)[1], [])
        world["beam"] = (deck - [0, 0, 0.1], faces)
        self.assertEqual(body_clearance(world, axis, False, heads)[1], ["beam", "wall"])

    def test_rail_foot_is_part_of_the_same_track_but_a_lower_line_is_ambiguous(self):
        axis = shapely.LineString([(0, 0), (20, 0)])
        track = np.array([[0, -1, 0], [20, -1, 0], [20, 1, 0], [0, 1, 0]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])

        def check(depth):
            mesh = (
                np.vstack((track, track - [0, 0, depth])),
                np.vstack((faces, faces + 4)),
            )
            return body_clearance(
                {"rail head": mesh}, axis, False, indexed_surface_elevations(mesh)
            )

        self.assertEqual(check(RAIL_SECTION_HEIGHT)[1], [])
        with self.assertRaisesRegex(ValueError, "stacked tracks"):
            check(6.0)

    def test_bridge_probe_uses_only_selected_deck_and_checks_full_width(self):
        world = LocalGeometry()
        mesh = world.geometry
        xy = np.array([[0.0, -1], [2.0, -1], [2.0, 1], [0.0, 1]])
        faces = [[0, 1, 2], [0, 2, 3]]
        for layer in (0, 1, 2):
            starts = DeckFaces.starts(mesh)
            mesh.add(
                "sidewalk",
                np.column_stack((xy, 5 * layer + xy[:, 0] * 0.04 * layer)),
                faces,
            )
            if layer:
                DeckFaces.record(
                    world.support.deck_faces,
                    mesh,
                    starts,
                    layer,
                    shapely.box(0, -1, 2, 1),
                )
        mesh.add("post", [[1, 0.3, 5.1], [1, 0.3, 7], [1, 0.6, 7]], [[0, 1, 2]])
        mesh.pack()
        trace = shapely.LineString([(0, 0), (1, 0), (2, 0.1)])
        case = {"evidence": [("", "transportation", 23, {"class": "path"})]}
        result = _bridge_probe(world, case, trace, 23, "path", 0)
        self.assertEqual(result["deck_layer"], 1)
        self.assertAlmostEqual(result["max_sampled_grade"], 0.04)
        self.assertEqual(result["strip"]["obstructions"], ["post"])
        self.assertEqual(result["samples"], result["supported_samples"])
        world.support.deck_faces.pop(0)
        missing = _bridge_probe(world, case, trace, 23, "path", 0)
        self.assertEqual(missing["supported_samples"], 0)
        self.assertIsNone(missing["strip"]["obstructions"])
        self.assertIsNone(missing["max_sampled_grade"])

    def test_stair_regrading_preserves_deck_faces_between_ground_batches(self):
        support = LocalGeometry().support
        support.ground_pavement_faces["sidewalk"] = (slice(1, 4), slice(6, 10))
        area = shapely.box(0, 0, 1, 1)
        support.deck_faces.extend(
            [
                DeckFaces(1, area, {"sidewalk": slice(4, 6)}),
                DeckFaces(2, area, {"sidewalk": slice(10, 12), "road": slice(8, 9)}),
            ]
        )
        support.suspended_route_decks = (
            SuspendedRouteDeck("sidewalk", slice(10, 12), area, 4.0, ()),
        )
        support.move_raised_faces_first("sidewalk")
        first, second = support.deck_faces
        self.assertEqual(first.faces["sidewalk"], slice(1, 3))
        self.assertEqual(second.faces["sidewalk"], slice(3, 5))
        self.assertEqual(second.faces["road"], slice(8, 9))
        self.assertEqual(support.suspended_route_decks[0].faces, slice(3, 5))

    def test_covered_walk_measures_slope_in_each_leg_frame(self):
        world = LocalGeometry()
        xy = np.array([[-1, -1], [3, -1], [3, 3], [-1, 3]])
        world.geometry.add(
            "sidewalk", np.c_[xy, xy @ [0.06, -0.03]], [[0, 1, 2], [0, 2, 3]]
        )
        world.geometry.pack()
        world.support.deck_faces.append(
            DeckFaces(1, shapely.box(-1, -1, 3, 3), {"sidewalk": slice(0, 2)})
        )
        trace = shapely.LineString([(0, 0), (2, 0)])
        bend = shapely.LineString([(0, 0), (2, 0), (2, 2)])
        self.assertEqual(
            covered_walk_grades(world, trace, 1, ("sidewalk",)),
            {"max_grade": 0.06, "max_crossfall": 0.03},
        )
        self.assertEqual(
            covered_walk_grades(world, bend.reverse(), 1, ("sidewalk",)),
            {"max_grade": 0.06, "max_crossfall": 0.06},
        )
        self.assertFalse(covered_walk_grades(world, bend, 2, ("sidewalk",)))

    def test_bridge_strip_detects_gap_between_profile_samples(self):
        world = LocalGeometry()
        xy = np.array([[0.0, -1], [2.0, -1], [2.0, 1], [0.0, 1]])
        world.geometry.add(
            "sidewalk", np.column_stack((xy, np.zeros(4))), [[0, 1, 2], [0, 2, 3]]
        )
        world.geometry.pack()
        bounds = shapely.box(0, -1, 2, 1)
        footprint = bounds.difference(shapely.box(0.01, -2, 0.02, 2))
        world.support.deck_faces.append(
            DeckFaces(1, footprint, {"sidewalk": slice(0, 2)})
        )
        case = {"radius_m": 2, "evidence": [("", "transportation", 23, {"layer": 1})]}
        trace = shapely.LineString([(0, 0), (2, 0)])
        result = _bridge_probe(world, case, trace, 23, "path", 1)
        self.assertEqual(result["samples"], result["supported_samples"])
        self.assertAlmostEqual(result["strip"]["uncovered_m2"], 0.008)
        report = outline_review(case, [("transportation", bounds, {"id": 23})], world)
        self.assertEqual(report["status"], "no route leg")
        self.assertEqual(report["outlines"][0]["travel_area_m2"], {"sidewalk": 3.98})

    def test_route_review_samples_the_observed_bend_at_the_selected_layer(self):
        bend = shapely.LineString([(0, 0), (0, 12), (9, 12)])
        chord = shapely.LineString([(0, 0), (9, 12)])
        tags = {"class": "minor", "id": 44}
        axes = _source_axes(
            {"evidence": [["14/0/0", "transportation", 44, {}]]},
            [
                ("transportation", bend, tags),
                ("transportation", chord, tags | {"layer": 1}),
            ],
        )
        [(kind, way, trace, axis)] = _observed_traces(
            axes, "road", 0, shapely.Point(0, 0), shapely.Point(9, 12)
        )
        self.assertEqual((kind, way, trace.length), ("road", 44, 21))
        self.assertTrue(axis.equals(bend))
        pavement = bend.buffer(1)

        def elevations(xy):
            return np.where(shapely.intersects_xy(pavement, *xy.T), 0, -np.inf)

        report = _support(trace, elevations)
        self.assertEqual(report["supported_samples"], report["samples"])
        self.assertEqual(report["longest_support_gap_m"], 0)
        self.assertGreater(_support(chord, elevations)["longest_support_gap_m"], 10)

    def test_door_sweep_needs_the_full_apron_riser_and_overhead_space(self):
        case = {
            "door_enu_m": [0, 0],
            "entrance_enu_m": [[3, 0], [1.5, 0]],
            "width_m": 0.8,
            "risers": 1,
            "maximum_grade": 0.08,
            "maximum_crossfall": 0.02,
            "headroom_m": 2.1,
        }

        def build(*, gap=0, lip=0.6, beam=None):
            world = LocalGeometry()
            world.architecture.building_entrances[1] = Frontage(
                0,
                0,
                0,
                shapely.box(0, -1, 2, 1),
                False,
                stairs=shapely.box(0, -0.6, 0.75, 0.6),
            )

            def panel(name, start, end, half=0.6):
                x, z = start
                y, h = end
                world.geometry.add(
                    name,
                    [[x, -half, z], [y, -half, h], [y, half, h], [x, half, z]],
                    [[0, 1, 2], [0, 2, 3]],
                )

            panel("entrance door", (0, 0.15), (0, 2.4))
            panel("foundation", (0, 0.15), (0.75, 0.15))
            panel("portal stone", (0.75, 0.15), (0.75, 0), lip)
            # A short missing strip between two former sampling stations.
            panel("sidewalk", (0.75, 0), (0.76, 0))
            panel("sidewalk", (0.76 + gap, 0), (4, 0))
            world.support.ground_pavement_faces["sidewalk"] = [slice(0, 4)]
            if beam is not None:
                panel("beam", (beam, 2.2), (beam + 0.02, 2.2))
            world.geometry.pack()
            return world

        world = build(beam=1.1)
        self.assertEqual(_entrance_steps(world, case)["risers"], 1)
        trace = shapely.LineString([(3, 0, 0), (1.5, 0, 0)])
        _check_entrance_walk(world, trace, case)
        with self.assertRaises(AssertionError):
            _check_entrance_walk(
                world, shapely.LineString([(3, 0, 0), (1.51, 0, 0)]), case
            )
        with self.assertRaises(AssertionError):
            _check_entrance_walk(
                world, shapely.LineString([(3, 0, 0), (1.5, 0, 0.1)]), case
            )
        for defect in ({"gap": 0.005}, {"lip": 0.39}, {"beam": 0.5}):
            with self.subTest(**defect), self.assertRaises(AssertionError):
                _entrance_steps(build(**defect), case)

    def test_stair_screen_needs_full_treads_closed_risers_and_rest_landings(self):
        def check(count, width=1.6, omit=None):
            axis = shapely.LineString([(0, 0), (10, 0)])
            stair = fit_counted_stairway(axis, width, [0, 0.16 * count], count)
            mesh = MeshBuffers()
            draw_suspended_stair(mesh, stair, 0.2)
            if omit is not None:
                del mesh["sidewalk"][1][omit]
            return stair_profile(mesh, axis, ("sidewalk",))["status"]

        self.assertEqual(check(16), "treads and risers verified")
        self.assertEqual(check(17), "missing rest landing")
        self.assertEqual(check(4, width=0.7), "missing level tread coverage")
        self.assertEqual(check(4, omit=2), "missing level tread coverage")
        self.assertEqual(check(4, omit=-1), "open riser")

    def test_stair_sweep_detects_a_beam_only_above_the_higher_tread(self):
        axis = shapely.LineString([(0, 0), (4, 0)])
        stair = fit_counted_stairway(axis, 1.6, [0, 0.16], 1)
        mesh = MeshBuffers()
        draw_suspended_stair(mesh, stair, 0.2)
        for name, x, y, z in (
            ("beam", 2.5, 0.35, 2.2),
            ("above lower tread", 0.5, 0.35, 2.2),
            ("outside strip", 2.5, 0.41, 0.8),
            ("above head", 2.5, 0.35, 2.27),
        ):
            mesh.add(name, [[x, y, z], [x + 0.2, y, z], [x, y + 0.2, z]], [[0, 1, 2]])
        result = stair_profile(mesh, axis, ("sidewalk",))
        self.assertEqual(result["obstructions"], ["beam"])

    def test_flight_can_pass_while_the_receiving_pavement_misses_the_edge(self):
        axis = shapely.LineString([(0, 0), (10, 0)])
        stair = fit_counted_stairway(axis, 1.6, [0, 0.8], 5)
        mesh = MeshBuffers()
        draw_suspended_stair(mesh, stair, 0.2)
        mesh.add(
            "paving",
            np.array([[-1, -1, -0.1], [0, -1, -0.1], [0, 1, 0.1], [-1, 1, 0.1]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        result = stair_profile(mesh, axis, ("sidewalk", "paving"))
        self.assertEqual(result["status"], "treads and risers verified")
        self.assertEqual(result["port_offsets_m"], [0.04, None])
        self.assertEqual(result["port_grades"], [{"along": 0.0, "across": 0.1}, None])
        # A flush seam can still lead directly onto a steep slope.
        mesh.add(
            "paving",
            np.array([[10, -1, 0.8], [11, -1, 1.1], [11, 1, 1.1], [10, 1, 0.8]]),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )
        result = stair_profile(mesh, axis, ("sidewalk", "paving"))
        self.assertEqual(result["port_offsets_m"][1], 0.0)
        self.assertEqual(result["port_grades"][1], {"along": 0.3, "across": 0.0})

    def test_light_rail_changes_from_ballast_to_embedded_tracks(self):
        line = shapely.LineString([(0, 0), (3, 0)])
        tags = {"class": "transit", "subclass": "light_rail", "id": 42}
        axes = _source_axes(
            {"evidence": [["14/0/0", "transportation", 42, {}]]},
            [("transportation", line, tags)],
        )
        [(kind, surface, _, _)] = axes
        self.assertEqual((kind, surface), ("rail", "light_rail"))

        def support(materials, xy, *, ceiling=None):
            x, y = xy.T
            if "rail ballast" in materials:
                return np.where(x == 0, 0.2, -np.inf)
            if "paving" in materials:
                return np.where(x > 0, 0, -np.inf)
            if "rail head" in materials:
                return np.where(
                    x == 0,
                    0.552,
                    np.where((x == 1) | ((x == 2) & (y > 0)), 0.007, -np.inf),
                )
            return np.full(len(x), -np.inf)

        xy = np.c_[np.arange(4), np.zeros(4)]
        levels = _route_support(support, surface, xy)
        np.testing.assert_array_equal(levels, [0.2, 0, -np.inf, -np.inf])

    def test_tram_slabs_and_pavement_require_both_heads_at_their_level(self):
        xy = np.c_[np.arange(8), np.zeros(8)]

        def surfaces(materials, points, *, ceiling=None):
            station = points[:, 0]
            if "road" in materials:
                return np.where(station < 4, 0, 3)
            if materials == ("tram slab",):
                return np.where(station >= 4, 0, -np.inf)
            if materials == ("rail head",):
                lower = (points[:, 1] < 0) | (station % 4 < 2)
                upper = (station == 1) | (station == 5)
                return np.where(
                    upper & (4.007 <= ceiling),
                    4.007,
                    np.where(lower & (0.007 <= ceiling), 0.007, -np.inf),
                )
            return np.full(len(points), -np.inf)

        observed = _route_support(surfaces, "tram", xy)
        np.testing.assert_array_equal(observed, [0, 0, -np.inf, -np.inf] * 2)

    def test_rail_requires_both_running_heads_across_walk_road_and_ballast(self):
        xy = np.column_stack((np.arange(7), np.zeros(7)))

        def surfaces(materials, points, *, ceiling=None):
            station, side = points.T
            if "rail ballast" in materials:
                return np.where(station < 2, -0.352, -np.inf)
            if "road" in materials:
                return np.where((station >= 2) & (station < 4), 0, -np.inf)
            if "sidewalk" in materials:
                return np.where(station >= 4, 0, -np.inf)
            self.assertEqual(materials, ("rail head",))
            self.assertTrue(np.allclose(abs(side), 0.7535))
            level = np.where((station % 2 == 1) & (side < 0), -np.inf, 0)
            return np.where((station == 6) | (level > ceiling), -np.inf, level)

        levels = _route_support(surfaces, "rail", xy)
        np.testing.assert_array_equal(
            levels, [-0.352, -np.inf, 0, -np.inf, 0, -np.inf, -np.inf]
        )

    def test_crossing_support_needs_flush_metal_between_paved_approaches(self):
        xy = np.column_stack((np.arange(10), np.zeros(10)))

        def samples(materials, points, *, ceiling=None):
            x = points[:, 0]
            if "road" in materials or "sidewalk" in materials:
                return np.where(x % 2 == 0, 1.0, -np.inf)
            if "rail head" in materials:
                z = np.where(
                    x == 3, -np.inf, np.where(x == 5, 2.0, np.where(x == 7, 0.0, 1.0))
                )
            else:
                z = np.where(x == 3, 0.971, -np.inf)
            return np.where(z <= ceiling, z, -np.inf)

        for surface in ("road", "path"):
            levels = _route_support(samples, surface, xy)
            np.testing.assert_allclose(
                levels, [1, 1, 1, 1, 1, -np.inf, 1, -np.inf, 1, -np.inf]
            )
