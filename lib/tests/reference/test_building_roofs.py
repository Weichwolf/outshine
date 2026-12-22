import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.attic_rooflights import draw_pitched_surface
from outshine.architecture.buildings.building_envelope import BuildingVolume
from outshine.architecture.buildings.building_form import building_form, draw_building
from outshine.architecture.buildings.building_roofs import (
    compile_gable,
    gable_plan,
    plan_roofs,
)
from outshine.architecture.buildings.facade_layout import (
    HALL,
    OFFICE,
    STANDARD,
    FacadeView,
)
from outshine.architecture.buildings.gable_windows import draw_gable_window
from outshine.architecture.buildings.roof_edges import (
    FASCIA_DEPTH_M,
    GABLE_OVERHANG_M,
    draw_flat_roof,
    draw_gable_overhang,
    draw_roof_edge,
)
from outshine.architecture.buildings.roof_services import draw_roof_services
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.glazing import WINDOW_GLAZING
from outshine.world.mesh import assemble


class BuildingRoofTest(unittest.TestCase):
    def test_regional_gables_skip_mesh_work_below_scale_or_inside_neighbours(self):
        lots = [shapely.box(x, 0, x + 20, 8) for x in (0, 30, 60, 70)]
        tags = [{"roof:shape": "gabled", "roof:height": 2.0}] * 4
        with patch(
            "outshine.architecture.buildings.building_roofs.compile_gable", wraps=compile_gable
        ) as compile_mesh:
            eaves, roofs = plan_roofs(
                lots, [0] * 4, [10] * 4, tags, [True, True, True, False],
                minimum_rise=[2.0, 2.001, 1.0, 1.0], infer_hip=False,
            )
        compile_mesh.assert_called_once()
        self.assertEqual([i for i, _ in roofs], [0])
        np.testing.assert_array_equal(eaves, [8, 10, 10, 10])

    def test_shell_only_keeps_attic_clearances_without_building_the_rim(self):
        lots = [shapely.box(0, 0, 20, 12), shapely.box(20.25, 0, 24, 12)]
        args = lots, [0., 0.], [12., 12.], [{"roof:shape": "gabled", "roof:height": 4.}, {}], [True, False]
        eaves, [(_, full)] = plan_roofs(*args, infer_hip=False)
        with patch("outshine.architecture.buildings.building_roofs.extended_gable", side_effect=AssertionError):
            actual, [(_, shell)] = plan_roofs(*args, infer_hip=False, overhangs=False)
        self.assertIsNotNone(full.overhang)
        self.assertIsNone(shell.overhang)
        self.assertEqual(len(shell.windows), 1)
        self.assertEqual(shell.windows[0].opening, full.windows[0].opening)
        np.testing.assert_array_equal(actual, eaves)
        np.testing.assert_array_equal(shell.surface, full.surface)
        np.testing.assert_array_equal(shell.ends, full.ends)

    def test_mixed_regional_roofs_keep_source_axes_and_heights_after_filtering(self):
        tags = [
            {"building": "garage"},
            {"roof:orientation": "across", "roof:height": "3"},
            {"roof:shape": "flat"},
            {"roof_shape": "gable", "roof:direction": "210", "roof:height": 2.25},
            {},
            {"roof:shape": "gabled", "roof:height": None, "roof:direction": "unknown"},
            {"roof:shape": "hipped", "roof:height": 2.5},
        ]
        lots = [shapely.box(30 * i, 0, 30 * i + 20, 8) for i in range(len(tags))]
        lots[4] = lots[4].difference(shapely.box(124, 2, 132, 6))
        low = np.arange(len(tags), dtype=float)
        high = low + 12
        eaves, roofs = plan_roofs(lots, low, high, tags, np.ones(len(tags), bool), infer_hip=False)
        self.assertEqual([i for i, _ in roofs], [1, 3, 5, 6])
        np.testing.assert_array_equal(eaves[[0, 2, 4]], high[[0, 2, 4]])
        np.testing.assert_array_equal(eaves[[1, 3, 6]], high[[1, 3, 6]] - [3, 2.25, 2.5])
        for i, roof in roofs:
            single, [(_, expected)] = plan_roofs(
                [lots[i]], [low[i]], [high[i]], [tags[i]], [True], infer_hip=False,
            )
            self.assertEqual(eaves[i], single[0])
            np.testing.assert_array_equal(roof.surface, expected.surface)
            np.testing.assert_array_equal(roof.ends, expected.ends)
            self.assertEqual([w.opening for w in roof.windows], [w.opening for w in expected.windows])
        self.assertEqual(gable_plan(lots[1], low[1], high[1], tags[1]).section.axis_xy, (1., 0.))
        np.testing.assert_allclose(
            gable_plan(lots[3], low[3], high[3], tags[3]).section.axis_xy, (0.5, np.sqrt(3) / 2),
        )

    def test_narrow_attic_window_clearance_matches_padded_opening_at_contact(self):
        lot = shapely.box(0, 0, 20, 8)
        opening = shapely.box(3.55, 0.8, 4.45, 1.35).buffer(0.22, join_style="mitre")
        for offset in (-1e-7, 0, 1e-7):
            rise = 1.57 / (1 - 0.67 / 4) + offset
            plan = gable_plan(lot, 0, 10, {"roof:shape": "gabled", "roof:height": rise})
            windows = []
            compile_gable(lot, plan, windows)
            face = shapely.Polygon([(0, 0), (8, 0), (4, 10 - plan.eave)])
            self.assertEqual(len(windows), 2 if face.covers(opening) else 0)

    def test_rooms_and_halls_fit_below_the_deck_with_a_closed_outer_rim(self):
        for use, windows, field in (
            ("apartments", STANDARD, "roof ballast"),
            ("office", OFFICE, "roof ballast"),
            ("warehouse", HALL, "roof membrane"),
        ):
            with self.subTest(use=use):
                form = building_form(
                    shapely.box(0, 0, 36, 18),
                    0,
                    9,
                    SimpleNamespace(height=lambda xy: [0.0]),
                    None,
                    (),
                    "wall",
                    None,
                    windows=windows,
                )
                mesh = MeshBuffers()
                draw_building(
                    mesh,
                    form,
                    form.top,
                    None,
                    FacadeView((-4, -6), 700, 13),
                    (),
                    tags={"building": use},
                )
                deck = np.asarray(mesh[field][0])[:, 2].min()
                ceiling = np.asarray(mesh["interior plaster"][0])[:, 2].max()
                self.assertGreater(ceiling, deck - 0.5)
                self.assertLess(ceiling, deck)
                vertices, faces = map(np.asarray, mesh["wall"])
                triangles = vertices[faces]
                front = triangles[(triangles[:, :, 1] == 0).all(axis=1)]
                area = shapely.union_all(shapely.polygons(front[:, :, [0, 2]]))
                self.assertTrue(area.covers(shapely.box(0, deck, 36, form.top)))

    def test_office_roof_shares_the_deck_between_cooling_and_solar(self):
        footprint = shapely.affinity.rotate(shapely.box(0, 0, 25, 14), 32)
        form = building_form(
            footprint,
            0,
            9,
            SimpleNamespace(height=lambda xy: [0.0]),
            None,
            (),
            "wall",
            None,
            windows=OFFICE,
        )
        mesh = MeshBuffers()
        draw_building(
            mesh,
            form,
            form.top,
            None,
            FacadeView(elevation=21),
            (),
            tags={"building": "office", "solar": "yes"},
        )
        equipment = np.asarray(mesh["street trim"][0])
        casing = shapely.MultiPoint(
            equipment[equipment[:, 2] > form.top, :2]
        ).convex_hull
        self.assertGreater(casing.area, 2)
        self.assertGreater(casing.distance(footprint.boundary), 1)
        panels, faces = map(np.asarray, mesh["solar glass"])
        array = shapely.union_all(shapely.polygons(panels[faces, :2]))
        self.assertGreater(casing.distance(array), 1)

    def test_detached_roofs_with_one_feature_id_retain_distinct_arrays(self):
        def street(offset):
            source = SimpleNamespace(
                lon=12 + offset / 80000, lat=47, metres=(80000, 110000)
            )
            counts = []
            for x in range(-120, 121, 30):
                mesh = MeshBuffers()
                draw_flat_roof(
                    mesh,
                    shapely.box(x - offset, 0, x - offset + 22, 18),
                    12,
                    {"id": 42},
                    source=source,
                    view=FacadeView(elevation=20),
                )
                counts.append(
                    len(mesh["solar glass"][0]) if "solar glass" in mesh else 0
                )
            return counts

        counts = street(0)
        self.assertEqual(counts, street(40))
        self.assertGreater(len(set(counts) - {0}), 1)

    def test_large_solar_fields_leave_cross_aisles(self):
        mesh = MeshBuffers()
        draw_roof_services(mesh, shapely.box(0, 0, 60, 40), 12, {"solar": "yes"}, True)
        panels = np.asarray(mesh["solar glass"][0]).reshape(-1, 8, 3)
        for axis in (0, 1):
            start = panels[:, :, axis].min(axis=1)
            end = panels[:, :, axis].max(axis=1)
            order = start.argsort()
            gaps = start[order[1:]] - np.maximum.accumulate(end[order])[:-1]
            self.assertGreater(gaps.max(), 1.5)
            self.assertGreater(np.ptp(start), 30)

    def test_short_solar_rows_wrap_a_light_well(self):
        bed = shapely.box(0, 0, 18, 12).difference(shapely.box(6, 4, 10, 8))
        mesh = MeshBuffers()
        draw_roof_services(
            mesh,
            bed,
            12,
            {"solar": "yes", "air_conditioning": "yes"},
            True,
            walkable=bed.buffer(0.65, join_style="mitre"),
        )
        panels = np.asarray(mesh["solar glass"][0]).reshape(-1, 8, 3)
        # Eight full bays, one reserved for access, and eight shorter pairs.
        self.assertEqual(len(panels), 2 * (7 * 3 + 8))
        sizes = np.ptp(panels[:, :, :2], axis=1)
        self.assertTrue((sizes[:, 1] > sizes[:, 0]).all())
        footprints = shapely.polygons(panels[:, :4, :2])
        self.assertTrue(shapely.covers(bed, footprints).all())
        self.assertAlmostEqual(
            shapely.area(footprints).sum(), shapely.union_all(footprints).area
        )

    def test_small_rotated_roof_keeps_a_landing_between_hatch_and_plant(self):
        roof = shapely.affinity.rotate(shapely.box(0, 0, 8, 6), 28)
        mesh = MeshBuffers()
        deck = draw_flat_roof(
            mesh,
            roof,
            12,
            {"solar": "yes", "air_conditioning": "yes"},
            view=FacadeView(elevation=19),
        )

        def outline(name):
            points = np.asarray(mesh[name][0])
            self.assertTrue((points[:, 2] >= deck).all())
            shape = shapely.MultiPoint(points[:, :2]).convex_hull
            self.assertTrue(roof.buffer(-0.88).covers(shape))
            return shape

        hatch = outline("painted iron")
        landing = outline("roof terrace")
        unit = outline("street trim")
        panels = outline("solar glass")
        self.assertGreater(landing.area, 1.6)
        self.assertLess(hatch.distance(landing), 0.05)
        self.assertGreater(unit.distance(landing), 0)
        self.assertGreater(unit.distance(hatch), 0.8)
        self.assertGreater(unit.distance(panels), 0.6)
        self.assertLess(unit.area, 1.2)

    def test_equipment_tags_override_inferred_use(self):
        for solar, cooling in (("no", "yes"), ("yes", "no"), ("no", "no")):
            mesh = MeshBuffers()
            draw_flat_roof(
                mesh,
                shapely.box(0, 0, 24, 14),
                12,
                {"solar": solar, "air_conditioning": cooling},
                view=FacadeView(elevation=19),
                workplace=True,
            )
            self.assertEqual("solar glass" in mesh, solar == "yes")
            self.assertEqual("street trim" in mesh, cooling == "yes")

    def test_flat_roof_wraps_the_court_without_sealing_it(self):
        roof = shapely.box(0, 0, 48, 32).difference(shapely.box(12, 8, 36, 24))
        mesh = MeshBuffers()
        draw_flat_roof(mesh, roof, 17, {})
        surfaces = []
        for material in ("roof coping", "roof", "roof ballast"):
            xyz, faces = map(np.asarray, mesh[material])
            self.assertTrue(
                np.allclose(xyz[:, 2], 17 if material == "roof coping" else 16.73)
            )
            surfaces.append(shapely.union_all(shapely.polygons(xyz[faces, :2])))
        self.assertTrue(surfaces[0].covers(roof.boundary))
        self.assertAlmostEqual(sum(s.area for s in surfaces), roof.area)
        self.assertTrue(shapely.union_all(surfaces).equals(roof))
        self.assertAlmostEqual(surfaces[2].distance(roof.boundary), 0.89)

    def test_explicit_roof_finish_overrides_warehouse_default(self):
        for material, expected in (
            (None, "roof membrane"),
            ("gravel", "roof ballast"),
            ("bitumen", "roof"),
            ("roof_tiles", "roof tile"),
        ):
            mesh = MeshBuffers()
            draw_flat_roof(
                mesh,
                shapely.box(0, 0, 40, 30),
                12,
                {"building": "warehouse", "roof:material": material},
            )
            xyz, faces = map(np.asarray, mesh[expected])
            self.assertTrue(
                shapely.union_all(shapely.polygons(xyz[faces, :2])).contains(
                    shapely.Point(20, 15)
                )
            )

    def test_flat_capping_returns_into_court_and_stops_at_adjoining_wing(self):
        court = shapely.box(5, 5, 15, 15)
        footprint = shapely.box(0, 0, 20, 20).difference(court)
        wing = shapely.box(20, -1, 30, 21)
        form = SimpleNamespace(polygon=footprint, top=8, windows=STANDARD)
        mesh = MeshBuffers()
        draw_roof_edge(mesh, form, FacadeView(), [(BuildingVolume(wing, 0, 12), False)])
        vertices, faces = map(np.asarray, mesh["street trim"])
        triangles = vertices[faces]
        top = triangles[(triangles[:, :, 2] == form.top).all(axis=1)]
        rim = shapely.union_all(shapely.polygons(top[:, :, :2]))
        self.assertTrue(rim.contains(shapely.Point(5.04, 10)))
        self.assertTrue(rim.contains(shapely.Point(-0.04, -0.04)))
        self.assertEqual(rim.intersection(wing).area, 0)
        self.assertEqual(rim.intersection(footprint).area, 0)
        self.assertEqual(vertices[:, 2].max(), form.top)
        self.assertGreater(
            np.asarray(mesh["frame"][0])[:, 0].min(), vertices[:, 0].min()
        )

    def test_no_trim_under_a_stacked_floor_or_below_detail_scale(self):
        footprint = shapely.box(0, 0, 20, 20)
        form = SimpleNamespace(polygon=footprint, top=8, windows=STANDARD)
        mesh = MeshBuffers()
        draw_roof_edge(
            mesh, form, FacadeView(), [(BuildingVolume(footprint, 8, 12), True)]
        )
        draw_roof_edge(mesh, form, FacadeView((900, 0)), [])
        self.assertNotIn("street trim", mesh)
        self.assertNotIn("frame", mesh)

    def test_attic_glazing_replaces_tiles_and_seats_frames_on_both_slopes(self):
        lot = shapely.box(-10, -5, 10, 5)
        _, roofs = plan_roofs([lot], [0], [12], [{"roof:height": 3}], [True])
        roof = roofs[0][1]
        mesh = MeshBuffers()
        draw_pitched_surface(mesh, roof, {}, FacadeView(elevation=20))

        def projected(material):
            vertices, faces = map(np.asarray, mesh[material])
            triangles = shapely.polygons(vertices[faces][:, :, :2])
            return shapely.union_all(triangles[shapely.area(triangles) > 1e-9])

        panes = projected(WINDOW_GLAZING)
        frames = projected("frame")
        tiles = projected("roof tile")
        self.assertGreater(panes.area, 0)
        self.assertAlmostEqual((panes & tiles).area, 0)
        self.assertLess((panes | frames | tiles).symmetric_difference(lot).area, 1e-7)
        points = np.asarray(mesh["frame"][0])
        rise = points[:, 2] - (12 - 0.6 * abs(points[:, 1]))
        self.assertAlmostEqual(rise.min(), 0)
        self.assertAlmostEqual(rise.max(), 0.12)
        self.assertGreater(abs(points[:, 1]).min(), 0.45)
        self.assertAlmostEqual(points[:, 1].min(), -points[:, 1].max())

        street = MeshBuffers()
        draw_pitched_surface(street, roof, {}, FacadeView((0, -30)))
        self.assertTrue((np.asarray(street[WINDOW_GLAZING][0])[:, 1] < 0).all())
        for tags in ({"historic": "yes"}, {"roof:levels": "0"}, {"roof:windows": "no"}):
            plain = MeshBuffers()
            draw_pitched_surface(plain, roof, tags, FacadeView(elevation=20))
            self.assertNotIn(WINDOW_GLAZING, plain)
            np.testing.assert_array_equal(plain["roof tile"][0], roof.surface)

    def test_overhang_continues_both_slopes_and_closes_every_outer_edge(self):
        lot = shapely.affinity.rotate(shapely.box(0, 0, 20, 10), 31)
        _, roofs = plan_roofs([lot], [0], [12], [{"roof:height": 3}], [True])
        roof = roofs[0][1]
        mesh = MeshBuffers()
        draw_gable_overhang(mesh, roof.overhang, FacadeView())
        upper, faces = map(np.asarray, mesh["roof tile"])
        plan = shapely.union_all(shapely.polygons(upper[faces][:, :, :2]))
        outer = lot.buffer(GABLE_OVERHANG_M, join_style="mitre")
        self.assertLess(plan.symmetric_difference(outer - lot).area, 1e-7)
        axis = np.array(roof.overhang.section.axis_xy)
        run = upper[:, :2] @ axis - roof.overhang.section.knots[1][0]
        np.testing.assert_allclose(upper[:, 2], 12 - 0.6 * abs(run))
        lower, underside = map(np.asarray, mesh["timber louvre"])
        np.testing.assert_allclose(lower, upper - [0, 0, FASCIA_DEPTH_M])
        np.testing.assert_array_equal(underside, faces[:, ::-1])
        for material in ("roof coping", "painted iron"):
            points = np.asarray(mesh[material][0]).reshape(-1, 4, 3)
            rim = shapely.union_all(shapely.linestrings(points[:, :2, :2]))
            self.assertAlmostEqual(rim.length, outer.length)
            self.assertLess(rim.hausdorff_distance(outer.boundary), 1e-7)

    def test_nearby_building_keeps_its_window_without_an_overlapping_verge(self):
        lot = shapely.box(0, 0, 20, 10)
        other = shapely.box(20.5, 0, 40.5, 10)
        _, roofs = plan_roofs([lot, other], [0, 0], [12, 12], [{}, {}], [True, True])
        self.assertEqual(len(roofs), 2)
        strips = []
        for i, roof in roofs:
            self.assertTrue(roof.windows)
            mesh = MeshBuffers()
            draw_gable_overhang(mesh, roof.overhang, FacadeView())
            vertices, faces = map(np.asarray, mesh["roof tile"])
            strip = shapely.union_all(shapely.polygons(vertices[faces][:, :, :2]))
            footprint = (lot, other)[i]
            self.assertTrue(strip.covers(shapely.Point(footprint.centroid.x, -0.2)))
            self.assertTrue(strip.disjoint((other, lot)[i]))
            strips.append(strip)
        self.assertTrue(strips[0].disjoint(strips[1]))

    def test_cross_wings_split_the_eaves_and_close_the_cut_ends(self):
        building = shapely.box(0, 0, 20, 10)
        wings = [shapely.box(8, -6, 12, 0), shapely.box(8, 10, 12, 16)]
        _, roofs = plan_roofs(
            [building, *wings],
            [0] * 3,
            [12, 14, 14],
            [{}, {}, {}],
            [True, False, False],
        )
        mesh = MeshBuffers()
        draw_gable_overhang(mesh, roofs[0][1].overhang, FacadeView())
        tiles, faces = map(np.asarray, mesh["roof tile"])
        strip = shapely.union_all(shapely.polygons(tiles[faces][:, :, :2]))
        self.assertEqual(len(strip.geoms), 2)
        self.assertTrue(all(strip.disjoint(p) for p in wings))
        for material in ("roof coping", "painted iron"):
            segments = np.asarray(mesh[material][0]).reshape(-1, 4, 3)[:, :2, :2]
            rim = shapely.union_all(shapely.linestrings(segments))
            expected = strip.boundary.difference(building.boundary)
            self.assertLess(rim.symmetric_difference(expected).length, 1e-7)

    def test_rotated_row_keeps_supported_eaves_after_clipping(self):
        def rotate(lot):
            return shapely.affinity.rotate(lot, 31, origin=(0, 0))

        building = rotate(shapely.box(0, 0, 20, 10))
        neighbour = rotate(shapely.box(5, 10, 14, 20))
        _, roofs = plan_roofs(
            [building, neighbour], [0, 0], [12, 16], [{}, {}], [True, False]
        )
        mesh = MeshBuffers()
        draw_gable_overhang(mesh, roofs[0][1].overhang, FacadeView())
        tiles, faces = map(np.asarray, mesh["roof tile"])
        plan = shapely.union_all(shapely.polygons(tiles[faces][:, :, :2]))
        self.assertTrue(plan.covers(rotate(shapely.Point(2, 10.2))))
        self.assertTrue(plan.covers(rotate(shapely.Point(17, 10.2))))
        self.assertTrue(plan.disjoint(neighbour))

    def test_gable_closes_ends_within_mapped_height(self):
        footprint = shapely.box(0, 0, 20, 8)
        plan = gable_plan(
            footprint, 0.5, 12.5, {"roof:shape": "gabled", "roof:height": 2.5}
        )
        roof, ends = compile_gable(footprint, plan)
        self.assertAlmostEqual(float(roof[:, 2].max()), 12.5)
        self.assertAlmostEqual(float(ends[:, 2].min()), 10)
        self.assertAlmostEqual(float(ends[:, 2].max()), 12.5)
        projected = shapely.polygons(roof.reshape(-1, 3, 3)[:, :, :2])
        self.assertLess(
            shapely.union_all(projected).symmetric_difference(footprint).area, 1e-8
        )
        self.assertIsNone(gable_plan(footprint, 0, 12, {"roof:shape": "flat"}))
        self.assertIsNone(
            gable_plan(footprint.difference(shapely.box(1, 1, 4, 4)), 0, 12, {})
        )

    def test_attic_room_fits_both_slopes_and_the_window_is_cut_from_the_end(self):
        plan = shapely.box(0, 0, 20, 12)
        _, roofs = plan_roofs(
            [plan], [0], [12], [{"roof:shape": "gabled", "roof:height": 4}], [True]
        )
        roof = roofs[0][1]
        self.assertEqual(len(roof.windows), 2)
        windows = [window for window in roof.windows if window.a[0] == 0]
        (window,) = windows
        opening = shapely.box(*window.opening)
        triangles = roof.ends.reshape(-1, 3, 3)
        side = triangles[(triangles[:, :, 0] == 0).all(axis=1)]
        wall = shapely.union_all(shapely.polygons(side[:, :, 1:] - [0, roof.eave]))
        self.assertAlmostEqual(wall.area + opening.area, 12 * 4 / 2)
        self.assertAlmostEqual(wall.intersection(opening).area, 0)
        mesh = MeshBuffers()
        draw_gable_window(mesh, window, roof.eave, FacadeView((-10, 6)))
        self.assertIn(WINDOW_GLAZING, mesh)
        plaster = np.asarray(mesh["interior plaster"][0])
        self.assertTrue(np.all(plaster[:, 2] < 12 - abs(plaster[:, 1] - 6) * 4 / 6))
        self.assertGreater(np.ptp(plaster[:, 0]), 1.5)

    def test_shallow_gables_and_party_walls_do_not_get_attic_rooms(self):
        lot = shapely.box(0, 0, 20, 10)
        tag = {"roof:shape": "gabled", "roof:height": 2.2}
        _, roofs = plan_roofs([lot], [0], [9], [tag], [True])
        windows = roofs[0][1].windows
        self.assertEqual(len(windows), 2)
        self.assertTrue(all(w.room_plan is None for w in windows))
        _, roofs = plan_roofs(
            [lot, shapely.box(20, 0, 30, 10)],
            [0, 0],
            [9, 12],
            [tag, {"roof:shape": "flat"}],
            [True, True],
        )
        (exposed,) = roofs[0][1].windows
        self.assertEqual(exposed.a[0], 0)

    def test_lower_wing_can_clear_the_window_but_reach_the_soffit(self):
        main = shapely.box(0, 0, 20, 12)
        wing = shapely.box(20, 0, 30, 12)
        for top, glazing, trim in [
            (5, True, True),
            (7.45, True, False),
            (10, False, False),
        ]:
            with self.subTest(top=top):
                _, roofs = plan_roofs(
                    [main, wing],
                    [0, 0],
                    [12, top],
                    [{"roof:height": 4.5}, {"roof:shape": "flat"}],
                    [True, False],
                )
                roof = roofs[0][1]
                self.assertEqual(any(w.a[0] == 20 for w in roof.windows), glazing)
                mesh = MeshBuffers()
                draw_gable_overhang(mesh, roof.overhang, FacadeView())
                soffit = np.asarray(mesh["timber louvre"][0])
                over_wing = soffit[soffit[:, 0] > 20]
                self.assertEqual(bool(len(over_wing)), trim)
                if trim:
                    self.assertGreater(over_wing[:, 2].min(), top)

    def test_partial_party_wall_leaves_room_for_narrower_attic_glazing(self):
        lot = shapely.box(0, 0, 20, 12)
        wing = shapely.box(20, 7.6, 30, 12)
        _, roofs = plan_roofs(
            [lot, wing],
            [0, 0],
            [12, 14],
            [{"roof:shape": "gabled", "roof:height": 4.5}, {}],
            [True, False],
        )
        by_end = {w.a[0]: w.opening for w in roofs[0][1].windows}
        self.assertEqual(len(by_end), 2)
        self.assertLess(by_end[20][2], 7.6 - 0.25)
        self.assertLess(by_end[20][2], by_end[0][2])

    def test_adjacent_parts_share_a_ridge_and_eave(self):
        a, b = shapely.box(0, 0, 20, 8), shapely.box(20, 0, 38, 8)

        def build(*parts):
            return assemble(
                SimpleNamespace(
                    features=[("building", p, {"render_height": 12}) for p in parts],
                    height=lambda xy: np.zeros(len(xy)),
                ),
                45,
            )

        attached = build(a, b)
        roof = np.asarray(attached["roof tile"][0])
        self.assertNotIn("roof", attached)
        self.assertAlmostEqual(float(roof[:, 2].max()), 12.5)
        projected = shapely.polygons(roof.reshape(-1, 3, 3)[:, :, :2])
        self.assertLess(
            shapely.union_all(projected)
            .symmetric_difference((a | b).buffer(GABLE_OVERHANG_M, join_style="mitre"))
            .area,
            1e-8,
        )
        eaves, roofs = plan_roofs(
            [a, b], [0.5, 0.5], [12.5, 12.5], [{}, {}], [True, True]
        )
        self.assertEqual(len(roofs), 1)
        self.assertEqual(eaves[0], eaves[1])
        self.assertEqual({w.a[0] for w in roofs[0][1].windows}, {0, 38})
        self.assertFalse(np.isclose(roofs[0][1].ends[:, 0], 20).any())

    def test_hip_over_a_courtyard_leaves_its_eaves_and_open_sky(self):
        courtyard = shapely.box(8, 8, 28, 34)
        footprint = shapely.box(0, 0, 36, 42).difference(courtyard)
        eaves, roofs = plan_roofs([footprint], [0], [15], [{}], [True])
        self.assertEqual(len(roofs), 1)
        roof = roofs[0][1].surface
        projection = shapely.union_all(
            shapely.polygons(roof.reshape(-1, 3, 3)[:, :, :2])
        )
        self.assertLess(projection.symmetric_difference(footprint).area, 1e-8)
        self.assertLess(projection.intersection(courtyard).area, 1e-8)
        self.assertAlmostEqual(float(roof[:, 2].max()), 15)
        boundary = shapely.dwithin(
            shapely.points(roof[:, :2]), courtyard.boundary, 1e-7
        )
        self.assertTrue(boundary.any())
        self.assertTrue(np.allclose(roof[boundary, 2], eaves[0]))

    def test_incompatible_parts_keep_the_flat_part_and_existing_partition(self):
        a, b = shapely.box(0, 0, 20, 8), shapely.box(20, 0, 38, 8)
        eaves, roofs = plan_roofs(
            [a, b], [0, 0], [12, 12], [{}, {"roof:shape": "flat"}], [True, True]
        )
        self.assertEqual(len(roofs), 1)
        self.assertEqual(eaves[1], 12)
        self.assertLessEqual(float(roofs[0][1].surface[:, 0].max()), 20)

    def test_tall_facade_projection_does_not_flatten_the_main_roof(self):
        wing = shapely.box(0, 0, 26, 10)
        projection = shapely.box(10, -1, 16, 0.1)
        eaves, roofs = plan_roofs(
            [wing, projection], [0, 0], [15, 18], [{}, {}], [True, True]
        )
        self.assertEqual([index for index, _ in roofs], [0])
        self.assertLess(eaves[0], 15)
        self.assertEqual(eaves[1], 18)
