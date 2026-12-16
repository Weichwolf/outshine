import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import (
    building_form,
    passage_ceilings,
)
from outshine.architecture.buildings.vehicle_passages import open_vehicle_passages
from outshine.architecture.transport.service_maneuver import vehicle_sweep
from outshine.geometry.mesh_buffers import MeshBuffers


class VehiclePassageTest(unittest.TestCase):
    def setUp(self):
        tags = {"class": "service", "oneway": 1}
        self.transport = [
            (shapely.LineString([(-12, -6), (5, -6)]), tags | {"brunnel": "tunnel"}),
            (
                shapely.LineString(
                    [(5, -6), (6, -2), (6, 5), (-6, 5), (-6, -3), (0, -4)]
                ),
                tags,
            ),
            (shapely.LineString([(0, -4), (0, -9)]), tags | {"brunnel": "bridge"}),
            (shapely.LineString([(0, -9), (0, -16)]), tags),
        ]
        self.outline = shapely.box(-10, -12, 10, 10).difference(
            shapely.box(-2, -2, 2, 2)
        )
        self.form = building_form(
            self.outline,
            0,
            5,
            None,
            SimpleNamespace(seat_m=0, sole_m=-1),
            (),
            "wall",
            None,
        )
        self.extent = shapely.box(-20, -20, 20, 20)

    def fitted(self, form, water=None):
        forms = [form]
        open_vehicle_passages(
            forms, self.transport, self.extent, water, lambda area: (-0.1, 0.1)
        )
        return forms[0]

    def test_foundation_and_piers_leave_the_entire_turn_clear(self):
        form = self.fitted(self.form)
        (passage,) = form.passages
        sweep = shapely.union_all(vehicle_sweep(passage.route, [1], 0))
        self.assertFalse(passage.at_ground)
        self.assertFalse(passage.vault)
        self.assertGreater(form.soffit, 3)
        self.assertTrue(shapely.union_all(form.piers).disjoint(sweep))
        self.assertLess(
            self.outline.symmetric_difference(
                shapely.union_all([*form.piers, form.corridor])
            ).area,
            1e-8,
        )
        self.assertTrue(form.corridor.covers(shapely.Point(0, -12)))
        self.assertTrue(form.corridor.covers(shapely.Point(-10, -6)))

    def test_ceiling_lights_follow_the_turn_and_stay_over_the_drive(self):
        form = self.fitted(self.form)
        seats = []
        passage_ceilings(
            MeshBuffers(),
            form.polygon,
            form.passages,
            form.corridor,
            form.soffit,
            None,
            form.wall,
            lights=seats,
        )
        self.assertGreater(len(seats), 1)
        for seat in seats:
            self.assertAlmostEqual(np.linalg.norm(seat.along_wall), 1)
            self.assertTrue(form.corridor.covers(shapely.Point(seat.ceiling_seat[:2])))
            self.assertEqual(seat.ceiling_seat[2], form.soffit)
        self.assertGreater(np.linalg.matrix_rank([s.along_wall for s in seats]), 1)

    def test_portal_apron_follows_mapped_width_and_preserves_overpass(self):
        self.transport[0][1]["width"] = 4.5
        aprons = open_vehicle_passages(
            [self.form], self.transport, self.extent, None, lambda area: (0, 0)
        )
        surface = shapely.union_all([area for area, _ in aprons])
        self.assertTrue(surface.covers(shapely.Point(-9, -4)))
        self.assertFalse(surface.covers(shapely.Point(-9, -3)))
        self.assertFalse(surface.covers(shapely.Point(0, -6)))
        self.assertTrue(surface.covers(shapely.Point(2, -6)))

    def test_protect_existing_openings_water_low_roofs_and_unrelated_buildings(self):
        for form in (
            replace(self.form, top=3),
            replace(self.form, passages=(object(),)),
            replace(self.form, polygon=shapely.box(-10, -12, 10, 10)),
            replace(self.form, station=object()),
            replace(self.form, foundation=None),
        ):
            self.assertIs(self.fitted(form), form)
        self.assertIs(self.fitted(self.form, shapely.box(4, -5, 6, 0)), self.form)
