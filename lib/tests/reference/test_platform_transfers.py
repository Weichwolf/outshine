import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.surface_platforms import SurfacePlatform
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from lib.experiments.transport.platform_transfers import (
    Transfer,
    candidates,
    edge_errors,
    paired_plan,
    review,
    seated_deck,
    shared_floor,
    trial,
)
from lib.experiments.transport.street_landings import street_plan


def sloping(platform, x):
    return SurfacePlatform(
        footprint=platform.footprint,
        origin=np.array([x, 0]),
        along=np.array([0, 1]),
        across=np.array([1, 0]),
        stations=np.array([-25, 25]),
        elevation=np.array([1.25, 1.25]),
        crossfall=0.02,
    )


def platform(x, width=3):
    hole = shapely.box(x - width / 2, 3, x + width / 2, 13)
    return SimpleNamespace(
        boarding_edges=(),
        footprint=shapely.box(x - 4, 1, x + 4, 18).difference(hole),
        heights=lambda xy: np.full(len(xy), 1.25),
    )


def route(kind, line, **tags):
    return (
        "transportation",
        shapely.LineString(line),
        {"class": "path", "subclass": kind, **tags},
    )


class PlatformTransfers(unittest.TestCase):
    def setUp(self):
        self.islands = [platform(0), platform(20)]
        self.gallery = route("corridor", [(-2, 0), (22, 0)], layer=-1)
        self.stairs = (
            "transportation",
            shapely.MultiLineString([[(0, 13), (0, 3)], [(20, 3), (20, 13)]]),
            {"class": "path", "subclass": "steps", "level": 0, "layer": "0"},
        )
        self.first = route("corridor", [(0, 3), (0, 0)], layer=-1)
        self.last = route("corridor", [(20, 3), (20, 0)], layer=-1)

    def test_street_stair_around_a_corner_links_both_islands_on_its_storey(self):
        branch = route("corridor", [(-2, -8), (-2, 0)], layer=-1)
        right = route("corridor", [(22, -8), (22, 0)], layer=-1)
        features = [self.gallery, self.first, self.stairs, self.last, branch, right]
        [(level, passage, entries)] = candidates(features, self.islands)
        results = [
            trial(slot, line, self.islands[i], -3, passage) for i, slot, line in entries
        ]
        floor, links = shared_floor(passage, results)
        transfer = Transfer(
            "mapped", level, -3, floor, passage, entries, results, links
        )
        profile = shapely.LineString(
            [(-2.9, -8, -3.6), (-2, -8, -3.58), (-1.1, -8, -3.61)]
        )
        profiles = {
            "a": (np.array([-2.0, -8.0]), profile),
            "b": (
                np.array([22.0, -8.0]),
                shapely.transform(
                    profile, lambda xyz: xyz + [24, 0, 0], include_z=True
                ),
            ),
        }
        floor, selected = street_plan(
            transfer, features, profiles | {"duplicate": profiles["a"]}
        )
        self.assertEqual(set(selected), {"a", "b"})
        self.assertEqual(selected["b"][1], [0, 1])
        entry, destinations = selected["a"]
        stair, apron = entry.stair, entry.triangles
        for candidate, _ in selected.values():
            self.assertLess(floor.intersection(candidate.apron).area, 1e-6)
            self.assertLess(floor.intersection(candidate.stair.footprint).area, 1e-6)
        self.assertEqual(destinations, [0, 1])
        self.assertAlmostEqual(stair.heights[0], -3)
        self.assertAlmostEqual(stair.heights[-1], -3.595)
        for vertex in profile.coords:
            self.assertTrue(np.any(np.all(apron == vertex, axis=2)))
        other = route("corridor", [(-2, -8), (-2, 0)], layer=-2)
        self.assertFalse(street_plan(transfer, [other], profiles)[1])
        short = route("corridor", [(-2, -8), (-2, -5)], layer=-1)
        self.assertFalse(street_plan(transfer, [short], profiles)[1])

    def test_opposed_stair_directions_share_one_lower_floor(self):
        features = [self.gallery, self.first, self.stairs, self.last]
        [(level, passage, entries)] = candidates(features, self.islands)
        self.assertEqual(level, -1)
        self.assertEqual({i for i, _, _ in entries}, {0, 1})
        for i, slot, line in entries:
            stair, lower, upper = trial(slot, line, self.islands[i], -3, passage)
            self.assertTrue(slot.covers(stair.footprint))
            self.assertEqual([p.elevation for p in stair.ports], [-3, 1.25])
            self.assertTrue(lower.intersects(passage))
            self.assertTrue(self.islands[i].footprint.covers(upper))
            self.assertIsNone(trial(slot, line, self.islands[i], -30, passage))

    def test_report_distinguishes_stair_fit_from_landing_work(self):
        class Local(dict):
            architecture = SimpleNamespace(
                surface_platforms=[
                    sloping(p, 20 * i) for i, p in enumerate(self.islands)
                ]
            )

        local = Local()
        local["rail ballast"] = (
            np.array([[7.0, -2.0, 0.0], [12.0, -2.0, 0.0], [10.0, 2.0, 0.0]]),
            np.array([[0, 1, 2]]),
        )
        source = SimpleNamespace(
            features=[self.gallery, self.first, self.stairs, self.last]
        )
        rows = list(review(SimpleNamespace(local=local, source=source)))
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertGreater(row["risers"], 0)
            self.assertEqual(row["linked_platforms"], [1 - row["platform"]])
            self.assertEqual(row["upper_infill_m2"], 0)
            self.assertAlmostEqual(row["unseated_edge_error_m"], 0.018)
            self.assertLess(row["seated_edge_error_m"], CONTACT_TOLERANCE_M)
            self.assertGreater(row["lower_extension_m2"], 0)

    def test_inaccessible_or_disconnected_branches_do_not_join(self):
        for override in ({"layer": -2}, {"foot": "no"}, {"access": "private"}):
            last = (*self.last[:2], self.last[2] | override)
            self.assertFalse(
                list(
                    candidates(
                        [self.gallery, self.first, self.stairs, last], self.islands
                    )
                )
            )

    def test_constricted_link_cannot_connect_wide_landings(self):
        features = [self.gallery, self.first, self.stairs, self.last]
        [(_, passage, entries)] = candidates(features, self.islands)
        fits = [
            trial(slot, line, self.islands[i], -3, passage) for i, slot, line in entries
        ]
        reduced = passage.difference(shapely.box(8, 0.75, 12, 2))
        self.assertEqual(reduced.geom_type, "Polygon")
        _, links = shared_floor(reduced, fits)
        self.assertEqual(links, {0: [], 1: []})

    def test_added_turning_space_must_clear_the_track_bed(self):
        p = self.islands[0]
        slot = shapely.Polygon(p.footprint.interiors[0])
        line = self.stairs[1].geoms[0].reverse()
        passage = self.first[1].buffer(0.9)
        obstacle = shapely.box(0.93, 1.6, 1, 1.8)
        self.assertTrue(passage.disjoint(obstacle))
        bed = SimpleNamespace(
            minimum=lambda area: -1 if area.intersects(obstacle) else 0
        )
        self.assertIsNone(trial(slot, line, p, -3, passage, bed=bed))

    def test_top_landing_cannot_use_warning_strip(self):
        p = self.islands[0]
        p.boarding_edges = (shapely.LineString([(1, 13), (1, 15)]),)
        slot = shapely.Polygon(p.footprint.interiors[0])
        self.assertIsNone(
            trial(
                slot, self.stairs[1].geoms[0].reverse(), p, -3, self.first[1].buffer(1)
            )
        )

    def test_no_fit_through_a_narrow_opening(self):
        p = platform(0, 1)
        slot = shapely.Polygon(p.footprint.interiors[0])
        self.assertIsNone(
            trial(
                slot, self.stairs[1].geoms[0].reverse(), p, -3, self.first[1].buffer(1)
            )
        )


class PairedTransfers(unittest.TestCase):
    def setUp(self):
        self.islands = []
        self.steps = []
        for x in (0, 16):
            outline = shapely.box(x - 4, -25, x + 4, 25)
            for side in (-1, 1):
                a, b = side * 15, side * 21
                outline = outline.difference(
                    shapely.box(x - 1.5, min(a, b), x + 1.5, max(a, b))
                )
                self.steps.append(route("steps", [(x, a), (x, b)], indoor=1, level=-1))
            self.islands.append(
                SimpleNamespace(
                    footprint=outline,
                    boarding_edges=(),
                    heights=lambda xy: np.ones(len(xy)),
                )
            )

    def test_each_row_gets_room_for_a_rest_and_a_continuous_bypass(self):
        rows = list(paired_plan(self.steps, self.islands))
        self.assertEqual(len(rows), 2)
        for _, passage, entries in rows:
            fits = []
            for i, slot, line in entries:
                self.assertTrue(passage.disjoint(slot))
                self.assertIsNone(trial(slot, line, self.islands[i], -3, passage))
                fit = trial(slot, line, self.islands[i], -3, passage, extend=True)
                self.assertGreater(fit[0].footprint.difference(slot).area, 0)
                fits.append(fit)
            self.assertEqual(shared_floor(passage, fits)[1], {0: [1], 1: [0]})

    def test_both_flights_share_a_sloping_deck_but_cannot_overlap(self):
        island = sloping(self.islands[0], 0)
        openings = []
        for _, passage, entries in paired_plan(self.steps, self.islands):
            i, slot, line = entries[0]
            self.assertEqual(i, 0)
            stair, _, _ = trial(slot, line, island, -3, passage, extend=True)
            openings.append((slot, stair))
        self.assertEqual(len(openings), 2)
        mesh = seated_deck(island, openings)
        self.assertLess(max(edge_errors(mesh, openings)), CONTACT_TOLERANCE_M)
        self.assertIsNone(seated_deck(island, openings * 2))

    def test_no_inference_from_restricted_or_deeper_flights(self):
        for tags in (
            {"level": -2},
            {"access": "private"},
            {"foot": "no"},
            {"indoor": 0},
        ):
            first = self.steps[0]
            changed = (*first[:2], first[2] | tags)
            self.assertFalse(
                list(paired_plan([changed, *self.steps[1:]], self.islands))
            )

    def test_unrelated_opening_blocks_only_the_crossing_row(self):
        self.islands[0].footprint = self.islands[0].footprint.difference(
            shapely.box(-1, 9, 1, 11)
        )
        [(_, passage, entries)] = paired_plan(self.steps, self.islands)
        self.assertLess(passage.centroid.y, 0)
        self.assertEqual(len(entries), 2)

    def test_extension_rejected_on_narrow_island(self):
        _, passage, entries = next(paired_plan(self.steps, self.islands))
        i, slot, line = entries[0]
        island = self.islands[i]
        x = slot.centroid.x
        island.footprint = island.footprint.intersection(
            shapely.box(x - 1.8, -25, x + 1.8, 25)
        )
        self.assertIsNone(trial(slot, line, island, -3, passage, extend=True))
