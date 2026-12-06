import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.covered_waterways import (
    FALL,
    HEADROOM_M,
    ROAD_COVER_M,
    WATER_DEPTH_M,
    WIDTH_M,
    CoveredJunction,
    CoveredWaterway,
    _fit_open_reaches,
)
from outshine.architecture.transport.road_bridge_networks import (
    face_height,
    surface_overlay,
)
from outshine.architecture.transport.waterway_shore import draw_bank
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.channel_bank import CHANNEL_BANK, MOISTURE_HEIGHT_M
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.optics import BED_MATERIAL
from outshine.world.mesh import assemble
from outshine.world.scene import SceneView
from outshine.world.view import support_height
from shapely.geometry import LineString


def stream(start, end, **tags):
    return "waterway", LineString([start, end]), {"class": "stream", **tags}


def crossing(*streams, grade=0.02, roads=(0,), route=None, height=None):
    tags = route if route is not None else {"class": "service"}
    routes = [("transportation", LineString([(x, -19), (x, 19)]), tags) for x in roads]
    return assemble(
        SimpleNamespace(
            height=height if height is not None else lambda xy: -grade * xy[:, 0],
            features=[*routes, *streams],
        ),
        20,
    )


class CoveredWaterwayTest(unittest.TestCase):
    def test_tapered_bank_retains_the_vertical_transition_at_a_portal(self):
        toe = np.array([[0, 0, -1], [4, 0, -1]], dtype=float)
        crest = np.array([[0, 0, 0], [4, 2, 0]], dtype=float)
        ground = SimpleNamespace(heights=lambda xy: np.zeros(len(xy)))
        meshes = MeshBuffers()
        draw_bank(meshes, [(toe, crest)], reverse=False, ground=ground, depth=0.12)
        vertices, faces = map(np.asarray, meshes["ground"])
        triangles = vertices[faces]
        normals = np.cross(
            triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0]
        )
        vertical = normals[abs(normals[:, 2]) < 1e-10]
        self.assertAlmostEqual(np.linalg.norm(vertical, axis=1).sum(), np.hypot(4, 2))

    def test_connected_water_below_an_uncut_road(self):
        before = stream((-18, 0), (-3, 0))
        after = stream((3, 0), (19, 0))
        baseline = crossing(before, after)
        world = crossing(before, stream((-3, 0), (3, 0), brunnel="tunnel", id=7), after)

        (waterway,) = world.architecture.covered_waterways
        self.assertEqual([barrel.source_id for barrel in waterway.barrels], [7])
        self.assertTrue(waterway.wet)
        centre = waterway.bed.mean(axis=1)
        run = np.linalg.norm(np.diff(centre[:, :2], axis=0), axis=1)
        self.assertTrue(np.all(-np.diff(centre[:, 2]) >= FALL * run - 1e-6))

        road, roof = (
            Mesh(*map(np.asarray, world[name])) for name in ("road", "bridge deck")
        )
        xy, road_face, roof_face = surface_overlay(road, roof, waterway.footprint)
        self.assertGreater(len(xy), 0)
        cover = face_height(road, road_face, xy) - face_height(roof, roof_face, xy)
        self.assertGreaterEqual(float(cover.min()), ROAD_COVER_M - 1e-6)
        points = [(x, y) for x in (-1.5, 0.0, 1.5) for y in np.linspace(-8, 8, 17)]
        actual = indexed_surface_elevations(world["road"])(points)
        original = indexed_surface_elevations(baseline["road"])(points)
        self.assertTrue(np.isfinite(actual).all())
        np.testing.assert_allclose(actual, original, atol=1e-6)

    def test_requires_unique_open_reaches_at_both_ports(self):
        before = stream((-18, 0), (-3, 0))
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        ambiguous = stream((-18, 1), (-3, 0))
        after = stream((3, 0), (19, 0))
        self.assertEqual(crossing(before, bore).architecture.covered_waterways, ())
        self.assertEqual(
            crossing(before, ambiguous, bore, after).architecture.covered_waterways, ()
        )

    def test_skips_an_open_reach_wholly_inside_the_carriageway(self):
        before = stream((-1, 0), (0, 0))
        bore = stream((0, 0), (3, 0), brunnel="tunnel", id=7)
        after = stream((3, 0), (19, 0))
        self.assertEqual(
            crossing(before, bore, after).architecture.covered_waterways, ()
        )

    def test_only_a_fitted_culvert_takes_ownership_of_its_open_approaches(self):
        before = stream((-18, 0), (-3, 0), id=42)
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        after = stream((3, 0), (19, 0), id=43)
        road = "transportation", LineString([(0, -19), (0, 19)]), {"class": "service"}

        def world(grade, radius=20):
            return assemble(
                SimpleNamespace(
                    lon=0.0,
                    lat=0.0,
                    metres=np.full(2, 111000.0),
                    datum=0.0,
                    height=lambda xy: -grade * xy[:, 0],
                    features=[road, before, bore, after],
                ),
                radius,
            )

        rejected = world(-0.7)
        self.assertEqual(rejected.architecture.covered_waterways, ())
        published = rejected.channel_approaches
        self.assertEqual({body.source_id for body in published}, {"42", "43"})
        self.assertTrue(all(not body.pending_culvert for body in published))
        water = Mesh(*map(np.asarray, rejected["water"]))
        wet = shapely.union_all(shapely.polygons(water.vertices[water.triangles, :2]))
        self.assertTrue(wet.covers(before[1]))
        self.assertTrue(wet.covers(after[1]))
        self.assertEqual(wet.intersection(bore[1]).length, 0)
        self.assertTrue(wet.disjoint(rejected.support.road_footprint))

        narrow = world(-0.7, radius=14)
        self.assertEqual(narrow.architecture.covered_waterways, ())
        continuation = shapely.union_all(
            [body.footprint for body in narrow.channel_approaches]
        )
        self.assertTrue(continuation.covers(before[1]))
        self.assertTrue(continuation.covers(after[1]))

        fitted = world(0.5)
        (culvert,) = fitted.architecture.covered_waterways
        self.assertEqual(culvert.barrels[0].source_id, 7)
        self.assertFalse(fitted.channel_approaches)

    def test_steep_chute_preserves_clearance_inclined_with_the_hillside(self):
        before = stream((-18, 0), (-3, 0))
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        after = stream((3, 0), (19, 0))
        world = crossing(before, bore, after, grade=0.7)

        (waterway,) = world.architecture.covered_waterways
        (barrel,) = waterway.barrels
        inlet, outlet = waterway.bed[[barrel.first, barrel.last]].mean(axis=1)
        np.testing.assert_allclose(inlet[2] - outlet[2], 0.7 * (outlet[0] - inlet[0]))
        road, roof = (
            Mesh(*map(np.asarray, world[name])) for name in ("road", "bridge deck")
        )
        xy, road_face, roof_face = surface_overlay(road, roof, waterway.footprint)
        self.assertGreater(len(xy), 0)
        cover = face_height(road, road_face, xy) - face_height(roof, roof_face, xy)
        self.assertGreaterEqual(float(cover.min()), ROAD_COVER_M - 1e-6)
        # Intersect the closed roof with a vertical line on the known centreline.
        underside = support_height(world["bridge deck"], (0.0, 0.0)).min()
        floor = support_height(world[BED_MATERIAL], (0.0, 0.0)).max()
        self.assertGreaterEqual(
            (underside - floor) / np.hypot(1.0, 0.7), HEADROOM_M - 1e-6
        )

        self.assertEqual(
            crossing(before, bore, after, grade=-0.7).architecture.covered_waterways, ()
        )

    def test_upstream_depression_lowers_a_chute_without_moving_the_road(self):
        before = stream((-18, 0), (-3, 0))
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        after = stream((3, 0), (19, 0))

        def terrain(xy):
            x = xy[:, 0]
            return -0.5 * x - 2.7 * np.maximum(0, 1 - abs(x + 5) / 0.7)

        world = crossing(before, bore, after, height=terrain)
        without_bore = crossing(before, after, height=terrain)
        undipped = crossing(before, bore, after, grade=0.5)
        (waterway,) = world.architecture.covered_waterways
        (barrel,) = waterway.barrels
        self.assertEqual(barrel.source_id, 7)
        (reference,) = undipped.architecture.covered_waterways
        centre = waterway.bed.mean(axis=1)
        self.assertLess(
            centre[barrel.first, 2],
            reference.bed[reference.barrels[0].first, :, 2].mean(),
        )
        stations = np.linalg.norm(np.diff(centre[:, :2], axis=0), axis=1)
        self.assertTrue(np.all(-np.diff(centre[:, 2]) >= FALL * stations - 1e-6))
        road_xy = np.stack(
            np.meshgrid(np.linspace(-1.5, 1.5, 13), np.linspace(-8, 8, 33)), axis=-1
        ).reshape(-1, 2)
        actual, expected = (
            indexed_surface_elevations(roads["road"])(road_xy)
            for roads in (world, without_bore)
        )
        self.assertTrue(np.isfinite(actual).all())
        np.testing.assert_allclose(actual, expected, atol=1e-6, rtol=0)
        pavement, roof = (
            Mesh(*map(np.asarray, world[name])) for name in ("road", "bridge deck")
        )
        xy, road_faces, roof_faces = surface_overlay(pavement, roof, waterway.footprint)
        self.assertGreater(len(xy), 0)
        depth = face_height(pavement, road_faces, xy) - face_height(
            roof, roof_faces, xy
        )
        self.assertGreaterEqual(depth.min(), ROAD_COVER_M - 1e-6)

    def test_neighboring_road_crossings_share_one_downhill_open_reach(self):
        streams = [
            stream((-18, 0), (-3, 0)),
            stream((-3, 0), (3, 0), brunnel="tunnel", id=7),
            stream((3, 0), (7, 0)),
            stream((7, 0), (13, 0), brunnel="tunnel", id=8),
            stream((13, 0), (19, 0)),
        ]
        world = crossing(*reversed(streams), roads=(0, 10))
        (waterway,) = world.architecture.covered_waterways
        upper, lower = waterway.barrels
        self.assertEqual([upper.source_id, lower.source_id], [7, 8])
        centre = waterway.bed[upper.last : lower.first + 1].mean(axis=1)
        grade = -np.diff(centre[:, 2]) / np.linalg.norm(
            np.diff(centre[:, :2], axis=0), axis=1
        )
        self.assertGreaterEqual(float(grade.min()), FALL - 1e-6)
        for xy in ((3, 0), (5, 0), (7, 0)):
            self.assertEqual(
                len(np.unique(support_height(world[BED_MATERIAL], xy).round(6))), 1
            )
        self.assertFalse(len(support_height(world["road"], (5, 0))))
        self.assertTrue(
            all(len(support_height(world["road"], (x, 0))) for x in (0, 10))
        )

    def test_two_covered_inlets_join_one_open_outlet_without_a_floor_step(self):
        streams = [
            stream((-18, -10), (-4, -4)),
            stream((-18, 10), (-4, 4)),
            stream((-4, -4), (3, 0), brunnel="tunnel", id=7),
            stream((-4, 4), (3, 0), brunnel="tunnel", id=8),
            stream((3, 0), (19, 0)),
        ]
        world = crossing(*reversed(streams), grade=0.2)
        (junction,) = (
            item
            for item in world.architecture.covered_waterways
            if isinstance(item, CoveredJunction)
        )
        paths = [
            item
            for item in world.architecture.covered_waterways
            if isinstance(item, CoveredWaterway)
        ]
        stems = [path for path in paths if path.barrels]
        (outlet,) = (path for path in paths if not path.barrels)
        self.assertEqual(
            {barrel.source_id for path in stems for barrel in path.barrels}, {7, 8}
        )
        bed = junction.bed.vertices
        for port in (bed[:2], bed[2:4]):
            self.assertTrue(any(np.array_equal(path.bed[-1], port) for path in stems))
        np.testing.assert_array_equal(outlet.bed[0], bed[4:6])
        for xy in bed[:, :2]:
            levels = np.unique(support_height(world[BED_MATERIAL], xy).round(6))
            self.assertEqual(len(levels), 1)
        self.assertTrue(np.all(bed[:4, 2] > bed[-1, 2]))
        self.assertGreater(bed[-1, 2], bed[4, 2])
        road, roof = (
            Mesh(*map(np.asarray, world[name])) for name in ("road", "bridge deck")
        )
        xy, rf, cf = surface_overlay(road, roof, junction.footprint)
        self.assertGreater(len(xy), 0)
        self.assertGreaterEqual(
            float(np.min(face_height(road, rf, xy) - face_height(roof, cf, xy))),
            ROAD_COVER_M - 1e-6,
        )

    def test_open_water_reaches_both_sloping_banks_at_the_surface_height(self):
        world = crossing(
            stream((-18, 0), (-3, 0)),
            stream((-3, 0), (3, 0), brunnel="tunnel", id=7),
            stream((3, 0), (19, 0)),
        )
        vertices, faces = map(np.asarray, world["water"])
        surface = shapely.union_all(shapely.polygons(vertices[faces, :2]))
        transverse = surface.intersection(LineString([(-8, -6), (-8, 6)]))
        self.assertEqual(transverse.geom_type, "LineString")
        self.assertGreater(transverse.length, WIDTH_M)
        for xy in (transverse.coords[0], transverse.coords[-1]):
            water = support_height(world["water"], xy)
            bank = support_height(world[CHANNEL_BANK], xy)
            self.assertTrue(len(water) and len(bank))
            self.assertLess(float(np.min(abs(bank - water[0]))), 1e-6)

    def test_bank_moisture_uses_the_local_running_water_level(self):
        reaches = (
            stream((-18, 0), (-3, 0)),
            stream((3, 0), (19, 0)),
        )
        wet = crossing(*reaches, stream((-3, 0), (3, 0), brunnel="tunnel"))
        dry = crossing(
            *reaches, stream((-3, 0), (3, 0), brunnel="tunnel", intermittent=1)
        )
        self.assertNotIn(CHANNEL_BANK, dry)
        self.assertNotIn("water", dry)
        points = np.asarray(wet[CHANNEL_BANK][0])
        moisture = SceneView.ground_blend(
            SimpleNamespace(local=wet), CHANNEL_BANK, points
        )
        invert = wet.architecture.covered_waterways[0].bed.mean(axis=1)
        level = np.interp(points[:, 0], invert[:, 0], invert[:, 2]) + WATER_DEPTH_M
        np.testing.assert_allclose(
            moisture,
            1 - (points[:, 2] - level) / MOISTURE_HEIGHT_M,
            atol=1e-6,
        )
        self.assertTrue((moisture >= 1).any())
        self.assertTrue((moisture <= 0).any())

    def test_open_bed_follows_terrain_without_spilling_or_steepening(self):
        distance = np.arange(6.0)
        sections = np.stack(
            (np.c_[distance, np.zeros(6)], np.c_[distance, np.ones(6)]), axis=1
        )
        heights = [2.0, 2.0, 0.48, 0.8, 0.37, 0.8, -0.1]
        stations = [0.0, 1.0, 2.0, 3.0, 3.5, 4.0, 5.0]
        ground = SimpleNamespace(
            heights=lambda xy: np.interp(xy[:, 0], stations, heights),
            end_breaks=lambda left, _: np.array([0.5]) if left[0] == 3 else np.empty(0),
        )
        bed = np.array([1.55, 0.0, 0.0, 0.0, 0.0, -0.5])

        self.assertTrue(_fit_open_reaches(bed, distance, sections, [(0, 5)], ground))
        np.testing.assert_array_equal(bed[[0, -1]], [1.55, -0.5])
        self.assertGreater(bed[4], 0.1)
        fall = -np.diff(bed)
        self.assertGreaterEqual(float(fall.min()), FALL - 1e-6)
        original_grade = 1.14 - (0.48 - WATER_DEPTH_M - 1e-6)
        self.assertLessEqual(float(fall.max()), original_grade + 1e-9)
        self.assertLessEqual((bed[3] + bed[4]) / 2 + WATER_DEPTH_M, 0.37)

    def test_flat_trail_retains_its_full_width_over_the_culvert(self):
        before = stream((-18, 0), (-3, 0))
        after = stream((3, 0), (19, 0))
        bore = stream((-3, 0), (3, 0), brunnel="tunnel", id=7)
        trail = {"class": "path", "subclass": "path", "surface": "ground"}

        def terrain(xy):
            x = xy[:, 0]
            return -0.02 * x - 0.90 * np.exp(-0.5 * ((x + 8.0) / 1.5) ** 2)

        baseline = crossing(before, after, route=trail, height=terrain)
        world = crossing(before, bore, after, route=trail, height=terrain)
        (waterway,) = world.architecture.covered_waterways
        self.assertEqual([barrel.source_id for barrel in waterway.barrels], [7])
        old_height = indexed_surface_elevations(baseline["unpaved path"])
        new_height = indexed_surface_elevations(world["unpaved path"])
        points = [(x, y) for x in (-0.85, 0.0, 0.85) for y in np.linspace(-5, 5, 21)]
        self.assertTrue(np.isfinite(new_height(points)).all())
        np.testing.assert_allclose(old_height(points), new_height(points), atol=1e-6)
        self.assertLessEqual(
            support_height(world["water"], (-8, 0)).max(),
            support_height(baseline["ground"], (-8, 0)).max() + 1e-6,
        )
        path, roof = (
            Mesh(*map(np.asarray, world[name]))
            for name in ("unpaved path", "bridge deck")
        )
        xy, pf, rf = surface_overlay(path, roof, waterway.footprint)
        self.assertGreater(len(xy), 0)
        self.assertGreaterEqual(
            float(np.min(face_height(path, pf, xy) - face_height(roof, rf, xy))),
            ROAD_COVER_M - 1e-6,
        )
