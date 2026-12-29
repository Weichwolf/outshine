import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import building_form
from outshine.architecture.buildings.building_passages import BuildingPassage
from outshine.architecture.buildings.concourse_ramps import connect_concourses
from outshine.architecture.buildings.hall_concourses import HallConcourse
from outshine.architecture.covered_access import PassagePlan
from outshine.architecture.transport.bridge_approach import earthwork_meshes
from outshine.architecture.transport.stair_hall_grades import (
    _HallWalk,
    grade_hall_floors,
)


class ConcourseRampTest(unittest.TestCase):
    def setUp(self):
        self.aisle = shapely.LineString([(-2, 0.1), (34, 0.1)])
        self.tags = {"level": 1, "indoor": 1, "class": "path", "subclass": "footway"}
        self.main = shapely.box(26, 5, 34, 10)

    def plan(self, *, sill=-1, crown=3, sole=-3, barriers=(), **tags):
        entry = shapely.LineString([(0, -4), (0, 0)])
        exit = shapely.LineString([(30, 7), (30, 0)])

        def passage(axis, floor):
            strip = axis.buffer(0.9, cap_style="square")
            return BuildingPassage(
                axis,
                strip,
                self.tags,
                floor,
                crown,
                vault=False,
                ground_branches=(axis,),
            )

        head, link = passage(entry, 0), passage(exit, sill)
        hall = HallConcourse(
            self.main,
            shapely.LineString([(26, 6), (26, 9)]),
            sill,
            self.main,
            11,
            1,
            exit,
            crown,
            link=link,
        )
        block = building_form(
            shapely.box(-4, -6, 34, 14),
            0,
            8,
            None,
            SimpleNamespace(seat_m=0, sole_m=sole),
            (head, link),
            "wall",
            None,
        )
        side = _HallWalk(
            entry,
            np.array([0, -4]),
            np.array([0, 1]),
            1.8,
            1,
            2,
            (0, 0),
            indoor_floor=head.corridor,
        )
        return connect_concourses(
            PassagePlan((block,), (head, link), halls=(hall,)),
            [(None, side)],
            [(self.aisle, self.tags | tags)],
            shapely.STRtree([block.polygon]),
            shapely.STRtree([hall.footprint, *barriers]),
        )

    def test_both_directions_join_level_pads_without_an_internal_wall(self):
        for sill in (-1, 1):
            self.aisle = self.aisle.reverse()
            plan, [(_, side, ramp)] = self.plan(sill=sill, crown=4)
            _, link, aisle = plan.walks
            (block,) = plan.forms
            self.assertEqual(ramp.levels, (0, sill))
            self.assertTrue(block.corridor.covers(ramp.indoor_floor))
            self.assertFalse(any(p.intersects(aisle.route) for p in block.piers))
            self.assertEqual(aisle.corridor.intersection(link.corridor).area, 0)
            self.assertEqual(aisle.corridor.intersection(side.indoor_floor).area, 0)
            points = np.array([[x, 0, 5.0] for x in (0.89, 15, 29.1)])
            rim = points.copy()
            rim[:, 0] = (29.1, 30, 30.5)
            faces = np.array([[0, 1, 2]])
            fitted, edge = grade_hall_floors(
                [("sidewalk", points, faces), ("rim", rim, faces)],
                [(side, ramp)],
                {},
                {"rim": (plan.halls[0],)},
            )
            np.testing.assert_allclose(fitted[1][:, 2], (0, sill / 2, sill))
            np.testing.assert_allclose(edge[1][:, 2], sill)

    def test_foundation_retains_the_aisle_but_the_open_rim_still_needs_a_wall(self):
        plan, _ = self.plan()
        (hall,) = plan.halls
        # Two edges alongside the covered link and one exposed end of the hall.
        ground = np.array(
            [
                [29.1, 2, 0],
                [30.9, 2, 0],
                [30.9, 5, 0],
                [29.1, 5, 0],
                [29.1, 10, 0],
                [30.9, 10, 0],
            ]
        )
        faces = np.array([[0, 1, 2], [2, 3, 0], [3, 2, 5], [3, 5, 4]])
        walls = []
        list(
            earthwork_meshes(
                ground,
                faces,
                hall,
                "paving",
                wall_sections=walls,
                shared_rims=plan.hall_rims()[id(hall)],
            )
        )
        [(tread, crest)] = walls
        self.assertEqual(len(tread), 1)
        np.testing.assert_allclose(tread[:, :, 1], 10)
        np.testing.assert_allclose(tread[:, :, 2], hall.elevation)
        np.testing.assert_allclose(crest[:, :, 2], 0)

    def test_reject_unsafe_connections_before_cutting_either_passage(self):
        for changes in (
            {"level": 0},
            {"access": "private"},
            {"brunnel": "tunnel"},
            {"sill": -2.8},
            {"sole": -0.5},
            {"crown": 2.4},
            {"barriers": [shapely.box(13, -2, 16, 0.3)]},
        ):
            with self.subTest(**changes):
                self.assert_disconnected(**changes)
        self.aisle = shapely.LineString([(0, 0), (20, 8), (30, 0)])
        self.assert_disconnected()

    def assert_disconnected(self, **changes):
        plan, [grades] = self.plan(**changes)
        self.assertEqual(len(grades), 2)
        self.assertEqual(len(plan.walks), 2)
        self.assertFalse(plan.forms[0].corridor.covers(shapely.Point(15, 0)))
