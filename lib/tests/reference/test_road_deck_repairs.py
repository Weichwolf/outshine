import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import shapely
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.world import ground_deck_repairs, mesh, road_deck_repairs


class RoadDeckRepairTest(unittest.TestCase):
    def test_deck_join_checks_the_lane_across_a_segmented_seam(self):
        axis = shapely.LineString([(-20, 0), (0, 0)])
        road = SimpleNamespace(axes=(axis,), height=lambda xy: np.zeros(len(xy)))
        seam = shapely.MultiLineString(
            [[(0, -2), (0, 0)], [(0, 0), (0, 2)], [(0, -2), (3, -2)]]
        )

        def pavement(xy, *, ceiling):
            return np.where(xy[:, 0] > 0, 0.0, -np.inf)

        step = ground_deck_repairs._joint_step
        self.assertEqual(step(road, seam, (0, 0), 4.0, pavement), 0.0)
        broken = seam.difference(shapely.box(-1, 1, 1, 3))
        self.assertEqual(step(road, broken, (0, 0), 4.0, pavement), np.inf)

    def test_retiring_a_terminal_cannot_erase_the_path_beyond_the_new_span(self):
        class World(dict):
            def __init__(self, architecture, **surfaces):
                super().__init__(surfaces)
                self.architecture = architecture

        road = SimpleNamespace(footprint=shapely.box(0, 0, 10, 4))
        transition = SimpleNamespace(
            connection=SimpleNamespace(road=road),
            width=4.5,
            terminals=(SimpleNamespace(retired=shapely.box(10, 0, 20, 4)),),
        )
        sidewalk = (
            np.array([[12, 1, 0], [16, 1, 0], [12, 3, 0]]),
            np.array([[0, 1, 2]]),
        )
        before = World(ArchitecturePlan(), sidewalk=sidewalk)
        after = World(ArchitecturePlan(bridge_networks=(road,)))
        with patch.object(road_deck_repairs, "measure_deck_transition"):
            self.assertFalse(
                road_deck_repairs.accepts_deck_transition(transition, before, after)
            )
            after["sidewalk"] = sidewalk
            self.assertTrue(
                road_deck_repairs.accepts_deck_transition(transition, before, after)
            )

    def test_mounted_repair_publishes_the_transition(self):
        baseline = SimpleNamespace(architecture=ArchitecturePlan())
        mounted = SimpleNamespace(architecture=ArchitecturePlan())
        transition = Mock()
        transition.replace_decks.return_value = ("new decks",)
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, mounted)
            ) as assemble,
            patch.object(mesh, "road_overpass_replacements", return_value=iter(())),
            patch.object(
                mesh, "motorway_deck_repair", return_value=(transition, ("new mouths",))
            ),
            patch.object(mesh, "accepts_deck_transition", return_value=True),
        ):
            self.assertIs(mesh.assemble(None, 250, ("old decks",)), mounted)
        self.assertEqual(mounted.architecture.road_deck_transitions, (transition,))
        self.assertEqual(assemble.call_args.args[2:], (("new decks",), ("new mouths",)))

    def test_a_repair_that_breaks_the_previous_overpass_is_rolled_back(self):
        baseline, draft, previous, mounted = (object() for _ in range(4))
        replacement, repaired, transition = Mock(), Mock(), Mock()
        replacement.rejoin.return_value = repaired
        repaired.accepts.side_effect = (True, False)
        with (
            patch.object(
                mesh, "_assemble", side_effect=(baseline, draft, previous, mounted)
            ) as assemble,
            patch.object(
                mesh, "road_overpass_replacements", return_value=iter((replacement,))
            ),
            patch.object(mesh, "motorway_deck_repair", return_value=(transition, ())),
            patch.object(mesh, "accepts_deck_transition", return_value=True),
        ):
            self.assertIs(mesh.assemble(None, 250), previous)
        self.assertEqual(
            assemble.call_args.kwargs["planned_road_connections"],
            (repaired.connection, transition.connection),
        )
