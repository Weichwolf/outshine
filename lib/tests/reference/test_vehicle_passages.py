import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.building_form import (
    building_form,
    passage_ceilings,
)
from outshine.architecture.buildings.garage import draw_deck, fit_garage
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

    def test_indoor_exit_connects_to_open_or_enclosed_deck(self):
        road = (
            np.array([[-14, -9, 0], [-9, -9, 0], [-9, -3, 0], [-14, -3, 0]]),
            np.array([[0, 1, 2], [2, 3, 0]]),
        )
        self.assertIsNone(fit_garage(self.fitted(self.form), road))
        lot = self.outline.union(shapely.box(-10, -19, 10, -10))
        self.transport[1] = (
            shapely.LineString([(5, -6), (6, -2), (6, 7), (-6, 7), (-6, -3), (0, -4)]),
            self.transport[1][1],
        )
        for top, open_air in [(5, True), (12, False)]:
            form = self.fitted(replace(self.form, polygon=lot, top=top))
            self.assertIsNone(fit_garage(form, None))
            garage = fit_garage(form, road)
            self.assertIsNotNone(garage)
            self.assertEqual(garage.ceiling is None, open_air)
            self.assertGreater(garage.level, form.bottom)
            # A narrow raised strip touches only the last panel before the turn.
            strip = np.array([[3.4, -8, 0.06], [3.8, -8, 0.06], [3.4, -7, 0.06]])
            raised = fit_garage(form, road, [(strip, np.array([[0, 1, 2]]))])
            self.assertAlmostEqual(raised.level - garage.level, 0.06)
            self.assertTrue(
                shapely.union_all(garage.piers).intersection(garage.slab.well).area
                < 1e-9
            )
            guards = shapely.union_all(garage.guards)
            self.assertAlmostEqual(guards.intersection(garage.slab.well).area, 0)
            self.assertAlmostEqual(
                garage.slab.well.boundary.difference(guards.buffer(1e-6)).length,
                garage.lip.length,
                delta=1e-5,
            )
            meshes = MeshBuffers()
            draw_deck(meshes, form, garage, [])
            self.assertEqual(len(meshes["road"][1]), garage.slab.surface_faces)
            volumes = replace(form, garage=garage).volumes(top)
            self.assertTrue(any(v.footprint.equals(garage.slab.deck) for v in volumes))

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

    def test_diagonal_portal_covers_the_full_seam_just_behind_the_mouth(self):
        portal, tags = self.transport[0]
        approach = shapely.LineString([(-12, -6.5), *portal.coords[1:]])
        self.transport[0] = (approach, tags)
        aprons = open_vehicle_passages(
            [self.form], self.transport, self.extent, None, lambda area: (0, 0)
        )
        footprint = shapely.union_all([area for area, _ in aprons])
        start, end = np.asarray(approach.coords)
        tangent = (end - start) / approach.length
        lateral = tangent[::-1] * [-1, 1]
        seam = shapely.LineString(
            [start - 0.05 * tangent + d * lateral for d in (-1.7, 1.7)]
        )
        self.assertTrue(footprint.covers(seam))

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
