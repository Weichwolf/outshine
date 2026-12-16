import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.building_use import building_uses, frontage_tags
from outshine.architecture.buildings.facade import draw_facade
from outshine.architecture.buildings.facade_layout import (
    HALL,
    OFFICE,
    PORTRAIT,
    SCHOOL,
    FacadeView,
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
                    building_uses(buildings, {1: 0}, tenants),
                    {site: use} if use else {},
                )
        self.assertFalse(building_uses(buildings, {}, [school]))

    def test_station_hall_can_host_shops_without_becoming_a_storehouse(self):
        hall = shapely.box(0, 0, 80, 40)
        buildings = [(hall, {})]
        station = occupant(6, "railway", "station")
        tenants = [station, occupant(12, "shop")]
        uses = building_uses(buildings, {}, tenants)
        self.assertEqual(uses, {hall: "train_station"})
        tags = frontage_tags({"render_height": 5}, uses[hall])
        self.assertEqual(window_proportions(tags, hall), HALL)
        explicit = {"building:use": "warehouse"}
        self.assertIs(frontage_tags(explicit, uses[hall]), explicit)
        for conflicts in ({"level": -1}, {"layer": 1}, {"subclass": "tram_stop"}):
            other = (*station[:2], station[2] | conflicts)
            self.assertFalse(building_uses(buildings, {}, [other]))
        self.assertFalse(
            building_uses([*buildings, (shapely.box(3, 0, 8, 10), {})], {}, tenants)
        )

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

    def test_workplace_piers_align_from_footing_to_roof(self):
        from outshine.architecture.buildings.building_form import building_walls
        from outshine.architecture.buildings.building_foundations import (
            BuildingFoundation,
        )

        site = shapely.box(0, 0, 20.4, 12)
        foundation = BuildingFoundation(site, 0, -0.3, 6)
        for windows, count in ((OFFICE, 7), (SCHOOL, 3)):
            meshes = MeshBuffers()
            building_walls(
                meshes, site, foundation.seat_m, 10, FacadeView((10, -7)), [], foundation,
                grounded=True, wall="wall", windows=windows,
            )
            meshes.pack()
            trim = meshes["street trim"][0]
            foot = meshes["foundation"][0]
            axes = np.unique(trim[(trim[:, 1] < -0.15) & (trim[:, 2] == 10), 0])
            self.assertEqual(len(axes), 2 * count)
            for part, level in (
                (trim, foundation.seat_m),
                (foot, foundation.seat_m),
                (foot, foundation.sole_m),
            ):
                edge = (part[:, 1] < -0.15) & np.isclose(part[:, 2], level)
                np.testing.assert_allclose(np.unique(part[edge, 0]), axes)

    def test_office_footings_leave_entry_canopy_and_service_opening_clear(self):
        from outshine.architecture.buildings.entrances import Frontage
        from outshine.architecture.buildings.street_facade import draw_street_storey

        meshes = MeshBuffers()
        draw_street_storey(
            meshes, np.zeros(2), np.array([13.6, 0]), 0, 3.35,
            "wall", FacadeView((6, -7)), None,
            Frontage(0, 4.2, 0, shapely.box(3, -2, 5, 0), False),
            windows=OFFICE, reserved=shapely.box(6, 0, 7, 2), plinth=0.8,
        )
        meshes.pack()
        for name in ("foundation", "street trim"):
            vertices = meshes[name][0]
            x = vertices[vertices[:, 1] < -0.15, 0]
            self.assertTrue(np.any(np.abs(x - 10.2) < 0.2))
            self.assertFalse(np.any((x > 3) & (x < 7.1)))

    def test_retained_office_piers_flank_the_basement_windows(self):
        from types import SimpleNamespace

        from outshine.architecture.buildings.building_form import building_walls
        from outshine.architecture.buildings.building_foundations import (
            BuildingFoundation,
        )
        from outshine.architecture.buildings.hillside import BASEMENT_WINDOWS

        site = shapely.box(0, 0, 10.2, 8)
        foundation = BuildingFoundation(site, 0, -3.5, 0)
        ground = SimpleNamespace(
            minimum=lambda edge: -2.5,
            height_range=lambda edge: (-2.5, -2.5),
            buried=lambda *args: None,
        )
        meshes = MeshBuffers()
        building_walls(
            meshes, site, foundation.seat_m, 5.5, FacadeView((5, -7)), [], foundation,
            grounded=True, wall="wall", windows=OFFICE, wall_ground=ground,
        )
        meshes.pack()
        foot = meshes["foundation"][0]
        edge = (foot[:, 1] < -0.15) & np.isclose(foot[:, 2], foundation.sole_m)
        spans = np.unique(foot[edge, 0]).reshape(-1, 2)
        self.assertEqual(len(spans), 4)
        for centre in (1.7, 5.1, 8.5):
            half = 1.7 * BASEMENT_WINDOWS.width
            self.assertTrue(np.all((spans[:, 1] < centre - half) | (spans[:, 0] > centre + half)))
