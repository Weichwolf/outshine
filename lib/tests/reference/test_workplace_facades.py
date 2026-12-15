import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_use import frontage_tags, workplace_uses
from outshine.architecture.buildings.facade import (
    OFFICE,
    PORTRAIT,
    SCHOOL,
    FacadeView,
    draw_facade,
    window_proportions,
)
from outshine.geometry.mesh_buffers import MeshBuffers


def occupant(x, kind, role=None):
    return "poi", shapely.Point(x, 5), {"class": kind, "subclass": role}


class WorkplaceFacades(unittest.TestCase):
    def test_infer_at_outline_only_where_occupants_agree(self):
        site = shapely.box(0, 0, 20, 10)
        wing = shapely.box(0, 0, 10, 10)
        buildings = ((site, {}), (wing, {}))
        office = occupant(5, "office")
        school = occupant(6, "school")
        for tenants, use in (
            ([school], "school"),
            ([occupant(3, "office", "government")], "office"),
            ([office, occupant(9, "office")], "office"),
            ([office, office], None),
            ([school, occupant(8, "shop")], None),
            ([occupant(0, "school")], None),
        ):
            with self.subTest(tenants=tenants):
                self.assertEqual(
                    workplace_uses(buildings, {1: 0}, tenants),
                    {site: use} if use else {},
                )
        self.assertFalse(workplace_uses(buildings, {}, [school]))

    def test_respect_mapped_use_and_period(self):
        for tags in (
            {"building": "apartments"},
            {"historic": "yes"},
            {"shop": "bakery"},
        ):
            self.assertIs(frontage_tags(tags, "office"), tags)
        self.assertEqual(
            window_proportions({"building": "school", "historic": "yes"}), PORTRAIT
        )

    def test_classrooms_share_heads_while_each_office_bay_has_a_pier(self):
        def piers(use):
            meshes = MeshBuffers()
            windows = window_proportions(frontage_tags({}, use))
            self.assertFalse(windows.curtains)
            draw_facade(
                meshes,
                np.zeros(2),
                np.array([20.4, 0]),
                0,
                6.4,
                FacadeView((10, -10)),
                grounded=False,
                bays=True,
                windows=windows,
            )
            self.assertIn("painted iron", meshes)
            return len(meshes["street trim"][0])

        self.assertGreater(SCHOOL.width, OFFICE.width)
        self.assertGreater(piers("office"), piers("school"))

    def test_office_piers_reach_sloping_grade_and_leave_the_door_clear(self):
        meshes = MeshBuffers()
        draw_facade(
            meshes,
            np.zeros(2),
            np.array([10.2, 0]),
            0,
            5,
            FacadeView((5, -10)),
            grounded=True,
            bays=True,
            windows=OFFICE,
            buried=shapely.Polygon([(0, 0), (10.2, 0), (0, 0.25)]),
            wall_opening=shapely.box(2.8, 0, 4, 2.1),
        )
        meshes.pack()
        piers = meshes["street trim"][0]
        self.assertEqual(piers[piers[:, 0] < 0.5, 2].min(), 0)
        self.assertFalse(
            ((piers[:, 0] > 2.8) & (piers[:, 0] < 4) & (piers[:, 2] < 2.1)).any()
        )
