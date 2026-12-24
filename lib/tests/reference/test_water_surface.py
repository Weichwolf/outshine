from dataclasses import replace
from itertools import pairwise
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.bridge_passages import (
    FLOOR_ABOVE_WATER_M,
    water_clearance,
)
from outshine.architecture.transport.bridges import WaterCrossing
from outshine.architecture.transport.walk_wall_guards import draw_bank_guards
from outshine.architecture.transport.water_span import WaterBridgeProfile, WaterSpan
from outshine.contracts import Mesh
from outshine.geometry.geodesy import (
    axes,
    ecef,
    local_geography,
    local_metric,
    metres_at,
)
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.materials.detail_coordinates import DetailFrame
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.bed_soundings import with_bed_soundings
from outshine.water.channel_stage import terrain_supported_channel_stages
from outshine.water.dry_channels import with_dry_channel_footprints
from outshine.water.geodetic import local_points
from outshine.water.inventory_footprints import inventory_water_features
from outshine.water.navigation import NavigationProfile
from outshine.water.optics import (
    BED_MATERIAL,
    DEFAULT_OPTICS,
    WaterOptics,
    body_optics,
    optics_profiles,
    water_contact,
)
from outshine.water.river_control import RiverControl, RiverProfile, control_surfaces
from outshine.water.river_crossings import fit_river_crossings
from outshine.water.sediment_relief import SedimentRelief
from outshine.water.shore_grade import (
    SHORE_REACH_M,
    ShoreProtection,
    bank_reservations,
    paved_revetments,
    shore_grade,
)
from outshine.water.shore_mesh import (
    RegionalBanks,
    shore_walls,
    water_stage_contacts,
    water_stage_walls,
)
from outshine.water.swash import ShoreSwash, SwashProfile
from outshine.water.water_bed import (
    BED_TEXEL_M,
    bed_contact_height,
    inferred_bed_surfaces,
    inferred_beds,
    inferred_depth,
    natural_depth,
    nearshore_bed,
)
from outshine.water.water_surface import (
    WaterBody,
    clipped_water,
    project_still_caps,
    water_bodies,
    water_footprints,
    with_still_water_beds,
)
from outshine.water.waves import (
    GRAVITY,
    WaveFetch,
    fetch_modes,
    fetch_wave_energy,
    fitted_fetch,
    water_waves,
    whitecap_parameters,
)
from outshine.world.mesh import assemble
from outshine.world.regional import RegionalTransport
from outshine.world.sources import LocalScene
from outshine.world.view import support_height
from outshine.world.waterway_sources import waterway_features
from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
    mapping,
)


class WaterSurfaceTests(TestCase):
    def test_single_basins_skip_union_and_parts_join_across_batch_boundary(self):
        features = [
            (box(4 * i, 0, 4 * i + 1, 1), {"class": "pond", "id": i})
            for i in range(511)
        ]
        tag = {"class": "lake", "id": 41}
        features.extend([(box(-4, 0, -3, 1), tag), (box(-3, 0, -2, 1), tag)])
        features.append((GeometryCollection([Point(3, 3), box(-3, 0, -1, 1)]), {"class": "river"}))
        with patch.object(shapely, "union_all", wraps=shapely.union_all) as union:
            entries = list(water_footprints(iter(features)))
        # One dissolve across tiles and one mask for the overlapping river.
        self.assertEqual(union.call_count, 2)
        self.assertEqual(len(entries), 513)
        self.assertEqual(entries[0][0], ("lake", "41"))
        self.assertTrue(entries[0][1].equals(box(-4, 0, -2, 1)))
        self.assertTrue(entries[-1][1].equals(box(-2, 0, -1, 1)))
        self.assertTrue(all(shape.exterior.is_ccw for _, shape in entries))

    def test_indexed_bank_search_keeps_islands_holes_and_long_roads(self):
        lake = shapely.segmentize(box(-300, -300, 300, 300) - box(-90, -90, 90, 90), 6)
        water = [lake, box(1800, 0, 1810, 10), box(5000, 4000, 5010, 4010)]
        roads = [
            box(400, 0, 1780, 5), box(120, 120, 125, 125), box(-4, -4, 4, 4),
            shapely.LineString([(1000, 10), (300, 10)]),
            shapely.Point(300 + 2 * SHORE_REACH_M, 0),
        ]
        roads.extend(box(x, -10, x + 0.5, -9) for x in range(-350, 350, 4))
        expected = bank_reservations(roads, water)
        actual = bank_reservations(roads, shapely.STRtree(water))
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(expected))
        self.assertEqual(list(actual[:4]), [roads[i] for i in (0, 1, 3, 4)])
        self.assertEqual(len(bank_reservations([Polygon()], shapely.STRtree(water))), 0)

    def test_bounded_protection_gaps_match_sediment_clearance(self):
        area = box(-30, -20, 30, 20).difference(box(-8, -8, 8, 8))
        xy = np.column_stack((np.arange(-50, 50, 0.125), np.zeros(800)))
        protection = ShoreProtection(area)
        expected = shapely.distance(area, shapely.points(xy))
        expected[expected > SHORE_REACH_M] = np.inf
        np.testing.assert_array_equal(protection.gaps(xy), expected)
        self.assertTrue(np.isinf(ShoreProtection(Polygon()).gaps(xy)).all())

    def test_clipped_basins_keep_source_order_and_discard_tangent_contacts(self):
        domain = box(0, 0, 10, 10).difference(box(4, -1, 6, 6))
        shapes = [
            box(-1, 1, 11, 4), box(-2, 4, 0, 7), box(10, 10, 11, 11),
            box(1, 6, 9, 9).difference(box(2, 7, 3, 8)),
            shapely.MultiPolygon([box(1, 2, 2, 3), box(4, 2, 5, 3), box(7, 0, 8, 1)]),
            box(20, 20, 22, 22),
        ]
        bodies = [WaterBody(shapes[i % len(shapes)], float(i)) for i in range(521)]
        expected = [(body, part) for body in bodies for _, part in clipped_water([body], domain)]
        actual = list(clipped_water(iter(bodies), domain))
        self.assertEqual([id(b) for b, _ in actual], [id(b) for b, _ in expected])
        np.testing.assert_array_equal(
            shapely.to_wkb([p for _, p in actual]), shapely.to_wkb([p for _, p in expected]),
        )

    def test_batch_projection_preserves_individual_stages_across_longitude_wrap(self):
        source = SimpleNamespace(lon=179.999, lat=30., metres=metres_at(30.), datum=58.)
        caps = []
        for i in range(32):
            xy = np.array([[0., i], [150., i], [160., i + 1], [12., i + 1]])[:3 + i % 2]
            caps.append(np.column_stack((xy, np.full(len(xy), i / 4 - 3))))
        expected = [
            WaterBody(Polygon(cap[:, :2]), cap[0, 2]).heights(source, cap[:, :2]) for cap in caps
        ]
        project_still_caps(source, caps)
        for cap, levels in zip(caps, expected, strict=True):
            # A batched projection may round differently at the last bit of the datum.
            np.testing.assert_allclose(cap[:, 2], levels, rtol=0., atol=np.spacing(source.datum) * 2)

    def test_water_frame_tracks_both_anchor_axes_and_live_heights(self):
        points = np.array([[179.999, -35.001], [-179.999, -34.999]])
        for i, anchor in enumerate([(180., -35.), (179., -35.), (180., -34.), (180., -35.)]):
            lon, lat = anchor
            levels = np.array([5., 6.]) + i
            expected = (ecef(points[:, 1], points[:, 0], levels) - ecef(lat, lon, 0)) @ axes(lat, lon).T
            np.testing.assert_array_equal(local_points(anchor, points, levels), expected)

    def test_indexed_profile_keeps_first_station_on_ties_and_projects_distant_points(self):
        # Two parallel reaches with a hairpin, a repeated vertex and a
        # shared endpoint. The height drops one metre per metre of axis.
        axis = LineString([(0, y) for y in range(21)] + [(0, 20)] + [(4, y) for y in range(20, -1, -1)])
        profile = RiverProfile(np.zeros(2), np.ones(2), axis, np.array([0., 44.]), np.array([0., -44.]))
        xy = np.tile([[2., 4.], [3., 4.], [0., 20.], [2., 19.], [4., -200.], [1., 160.]], (32, 1))
        expected = -shapely.line_locate_point(axis, shapely.points(xy))
        self.assertEqual(expected[0], -4.)
        np.testing.assert_array_equal(profile.offset(xy), expected)
        np.testing.assert_array_equal(profile.offset(xy[::-1]), expected[::-1])

    def test_water_profiles_cross_the_antimeridian_in_both_directions(self):
        for direction in (-1, 1):
            origin = direction * 179.999
            source = SimpleNamespace(lon=origin, lat=0., metres=metres_at(0.), datum=3.)
            axis = np.array([[origin, 0.], [-origin, 0.]])
            profile = RiverProfile.from_recipe({
                "downstream_centerline_lon_lat": axis,
                "station_km_and_adria_m": [[0., 10.], [0.22, 9.]],
            })
            self.assertAlmostEqual(profile.axis.length, 222.639, places=3)
            xy = np.zeros((5, 2))
            xy[:, 0] = direction * np.linspace(0, 0.002, 5) * source.metres[0]
            geographic = local_geography(xy, axis[0], source.metres)
            self.assertTrue((np.abs(geographic[:, 0]) <= 180).all())
            np.testing.assert_allclose(
                local_metric(*geographic.T, axis[0], source.metres), xy, atol=1e-8,
            )
            body = WaterBody(box(-250, -2, 250, 2), 7., profile)
            np.testing.assert_allclose(body.level_at(geographic), np.linspace(7, 6, 5))
            heights = body.heights(source, xy)
            self.assertTrue((np.diff(heights) < 0).all())
            np.testing.assert_allclose(heights, np.linspace(7, 6, 5), atol=0.004)

    def test_shared_river_stages_follow_the_axis_across_two_bridges(self):
        river = WaterBody(box(-5, 0, 5, 120), 40.0, water_class="river")
        axis = LineString([(0, 0), (0, 120)])
        channels = [(axis, {"class": "river"})]
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 111000.0),
            features=[
                (
                    "transportation",
                    LineString([(-10, y), (10, y)]),
                    {"brunnel": "bridge"},
                )
                for y in (24, 96)
            ],
        )

        def terrain(xy):
            return np.interp(
                xy[:, 1], [0, 24, 48, 72, 96, 120], [50, 49, 44, 46, 30, 29]
            )

        (fitted,) = fit_river_crossings(source, [river], channels, terrain)
        xy = np.array([[0, y] for y in range(0, 121, 24)])
        np.testing.assert_allclose(
            fitted.level_at(xy / source.metres), [50, 49, 45, 45, 30, 29]
        )
        for body in (
            fitted,
            replace(river, intermittent=True),
            replace(river, control=object()),
        ):
            self.assertIs(
                fit_river_crossings(source, [body], channels, terrain)[0], body
            )
        fork = channels + [(LineString([(3, 0), (3, 120)]), {"class": "river"})]
        self.assertIs(fit_river_crossings(source, [river], fork, terrain)[0], river)

    def test_axis_junction_matches_mesh_rims_and_preserves_distinct_reaches(self):
        trunk = LineString([(-20, 0), (0, 0), (20, 0)])
        inlet = LineString([(-6, 15), (0, 0)])
        crossing = LineString([(-10, -10), (-10, 10)])
        features = [
            ("waterway", axis, {"class": "stream", "id": index, "width": 2})
            for index, axis in enumerate((trunk, inlet, crossing), 1)
        ]
        frame = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )

        def terrain(xy):
            return np.where((xy[:, 1] > 2) & (xy[:, 0] > -8), 2.0, 4.0) - xy[:, 0] / 10

        def build(rows, extent):
            return {
                body.source_id: body
                for body in water_bodies(
                    rows,
                    extent,
                    np.empty((0, 2)),
                    terrain,
                    source=frame,
                )
            }

        wet = build(features, box(-25, -18, 25, 18))
        for source_id in ("1", "2"):
            body = wet[source_id]
            self.assertTrue((np.diff(body.profile.drops_m) <= 0).all())
            self.assertGreater(body.footprint.area, 0)
        probe = np.array([[0, 0], [0.3, 0.99], [0, 1]])
        np.testing.assert_allclose(
            wet["1"].heights(frame, probe), wet["2"].heights(frame, probe), atol=1e-9
        )
        independent = build(features[2:], box(-25, -18, 25, 18))
        np.testing.assert_array_equal(
            wet["3"].profile.drops_m, independent["3"].profile.drops_m
        )

        # The mesh is checked on shared rim vertices, including any subdivisions introduced by its panels.
        first, second = wet["1"], wet["2"]
        seam = first.footprint.intersection(second.footprint, grid_size=1e-6)
        self.assertGreater(seam.length, 0.5)
        for body in (first, second):
            vertices, _ = body.mesh(frame, body.footprint)
            on_seam = shapely.dwithin(shapely.points(vertices[:, :2]), seam, 2e-6)
            self.assertGreaterEqual(np.count_nonzero(on_seam), 2)
            np.testing.assert_allclose(
                vertices[on_seam, 2], first.heights(frame, probe[:1])[0], atol=1e-6
            )

        reordered = build(features[::-1], box(-15, -8, 17, 16))
        for source_id in wet:
            np.testing.assert_array_equal(
                wet[source_id].profile.drops_m, reordered[source_id].profile.drops_m
            )

        blocked = build(
            [*features, ("waterway", Point(0, 0), {"class": "weir"})],
            box(-25, -18, 25, 18),
        )
        self.assertGreater(
            max(body.heights(frame, probe[:1])[0] for body in blocked.values())
            - blocked["2"].heights(frame, probe[:1])[0],
            0.5,
        )

    def test_axis_only_stream_uses_coarse_profile_and_joins_the_mapped_lake(self):
        axis = LineString([(-40, 0), (-15, 0), (10, 0)])
        lake = box(0, -8, 20, 8)
        features = [
            ("waterway", axis, {"class": "stream", "id": 42, "width": "2 m"}),
            ("water", lake, {"class": "lake", "id": 7}),
        ]
        frame = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0,
        )
        terrain = lambda xy: np.full(len(xy), 2.0)
        coarse = lambda xy: 4.0 - xy[:, 0] / 10
        shore = np.array([[0, -0.8], [0, 0], [0, 0.8]])
        results = []
        for extent in (box(-30, -10, 5, 10), box(-10, -10, 15, 10)):
            basin, stream = water_bodies(
                features, extent, np.array([[4, 0]]), terrain, source=frame,
                coarse_height=coarse,
            )
            self.assertEqual(stream.source_id, "42")
            self.assertAlmostEqual(stream.footprint.area, 80.0)
            self.assertEqual(stream.footprint.intersection(basin.footprint).area, 0.0)
            np.testing.assert_array_equal(stream.heights(frame, shore), basin.heights(frame, shore))
            vertices, faces = stream.mesh(frame, stream.footprint)
            panels = shapely.polygons(vertices[faces][:, :, :2])
            self.assertTrue(shapely.union_all(panels).equals(stream.footprint))
            xs = np.linspace(-39.5, -0.5, 79)
            values = stream.heights(frame, np.column_stack((xs, np.zeros_like(xs))))
            self.assertGreater(values[0], 7.5)
            self.assertTrue(np.all(np.diff(values) < 0))
            results.append(values)
        np.testing.assert_array_equal(*results)

    def test_axis_channel_keeps_independent_reaches_across_a_mapped_dam(self):
        features = [
            ("waterway", LineString([(-20, 0), (20, 0)]), {"class": "stream", "id": 42}),
            ("landuse", box(-1, -2, 1, 2), {"class": "dam"}),
        ]
        frame = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0,
        )
        terrain = lambda xy: np.where(xy[:, 0] < 0, 6.0, 1.0)
        upstream, downstream = water_bodies(
            features, box(-25, -10, 25, 10), np.empty((0, 2)), terrain, source=frame,
        )
        self.assertAlmostEqual(upstream.level - downstream.level, 5.0)
        self.assertFalse(upstream.footprint.intersects(downstream.footprint))
        self.assertAlmostEqual(upstream.footprint.bounds[2], -1)
        self.assertAlmostEqual(downstream.footprint.bounds[0], 1)

    def test_river_tunnel_leaves_ground_free_between_open_reaches(self):
        tags = {"class": "river", "id": 42}
        upstream = box(-30, -6, -10, 6)
        downstream = box(10, -6, 30, 6)
        features = [
            ("water", upstream, tags),
            ("water", box(-10, -6, 10, 6), tags | {"brunnel": "tunnel"}),
            ("water", downstream, tags),
        ]
        bodies = water_bodies(
            features, box(-32, -10, 32, 10), np.empty((0, 2)), lambda xy: np.zeros(len(xy))
        )
        wet = shapely.union_all([body.footprint for body in bodies])
        self.assertTrue(wet.equals(upstream.union(downstream)))

    def test_axis_exclusions_keep_lake_areas_separate_from_culvert_axes(self):
        axis = LineString([(-30, 0), (30, 0)])
        lake = box(-5, -4, 5, 4)
        reserved = LineString([(-21, 0), (-17, 0)])
        frame = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        features = (
            ("waterway", axis, {"class": "stream", "id": 42}),
            ("water", lake, {"class": "lake", "id": 43}),
        )
        with patch(
            "outshine.water.water_surface.candidate_culvert_approaches",
            return_value=(reserved,),
        ):
            bodies = tuple(
                water_bodies(
                    features,
                    box(-32, -8, 32, 8),
                    np.empty((0, 2)),
                    lambda xy: np.full(len(xy), 1.0),
                    source=frame,
                )
            )
        wet = shapely.union_all(
            [body.footprint for body in bodies if not body.pending_culvert]
        )
        self.assertTrue(wet.covers(lake))
        self.assertAlmostEqual(axis.difference(wet).length, reserved.length)
        self.assertTrue(reserved.difference(wet).equals(axis.difference(wet)))
        (pending,) = (body for body in bodies if body.pending_culvert)
        self.assertEqual(pending.source_id, "42")
        self.assertTrue(pending.footprint.covers(reserved))

    def test_intermittent_axis_keeps_its_profile_and_source_identity(self):
        tags = {"class": "stream", "intermittent": 1}
        exposed = LineString([(-30, 0), (-10, 0), (0, 0)])
        covered = LineString([(0, 0), (8, 0)])
        downstream = LineString([(8, 0), (28, 0)])
        features = (
            ("waterway", exposed, tags | {"id": 42}),
            ("waterway", covered, tags | {"id": 43, "brunnel": "tunnel"}),
            ("waterway", downstream, {"class": "stream", "id": 44}),
            (
                "waterway",
                exposed,
                tags | {"id": 45, "width": 0.6, "layer": -1},
            ),
        )
        frame = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )

        def height(xy):
            return 2.0 - xy[:, 0] / 10

        result = tuple(
            water_bodies(
                features, box(-32, -3, 30, 3), np.empty((0, 2)), height, source=frame
            )
        )
        by_id = {body.source_id: body for body in result}
        self.assertEqual(set(by_id), {"42", "44"})
        self.assertTrue(by_id["42"].intermittent)
        self.assertFalse(by_id["44"].intermittent)
        self.assertTrue(by_id["42"].footprint.covers(exposed))
        self.assertTrue(by_id["44"].footprint.covers(downstream))
        self.assertFalse(
            any(body.footprint.intersects(covered.interpolate(4)) for body in result)
        )
        heights = by_id["42"].heights(frame, np.array([[-25, 0], [-15, 0], [-5, 0]]))
        self.assertTrue((np.diff(heights) < 0).all())

    def test_mapped_channel_keeps_its_directed_connection_across_tile_quantization(self):
        west, east = (14, 8942, 5683), (14, 8943, 5683)
        tags = {"class": "canal"}

        def layer(points, properties):
            return {
                "extent": 16,
                "features": [{
                    "id": 72,
                    "properties": properties,
                    "geometry": {"type": "LineString", "coordinates": points},
                }],
            }

        first = layer([(4, 4), (14, 4), (20, 5)], tags)
        points = [(-5, 4), (5, 5), (10, 5)]
        second = layer(points, tags)

        def project(lon, lat):
            return np.column_stack((lon, lat)) * 100_000

        rows = tuple(waterway_features({west: first, east: second}, project))
        self.assertEqual(rows, tuple(waterway_features({east: second, west: first}, project)))
        (_, left, observed), (_, right, _) = rows
        self.assertEqual(observed, tags | {"id": 72})
        self.assertEqual(left.coords[-1], right.coords[0])
        self.assertLess(left.coords[0][0], left.coords[-1][0])
        self.assertLess(right.coords[0][0], right.coords[-1][0])

        for separate in (layer(points[::-1], tags), layer(points, tags | {"layer": -1})):
            (_, left, _), (_, right, _) = waterway_features(
                {west: first, east: separate}, project
            )
            self.assertFalse(left.intersects(right))

    def test_evidenced_open_canal_joins_mapped_reaches_at_one_stage(self):
        domain = box(-1, -1, 51, 7)
        boundaries = (0, 10, 30, 40, 50)
        polygons = [box(left, 0, right, 6) for left, right in pairwise(boundaries)]
        source = [("water", body, {"class": "river", "id": i}) for i, body in enumerate(polygons)]
        axis = LineString([(1, 3), (39, 3)])
        samples = np.array([[5.0, 3], [20, 3], [35, 3], [45, 3]])

        def height(xy):
            return np.searchsorted(boundaries[1:-1], xy[:, 0]).astype(float)

        canal = ("waterway", axis, {"class": "canal"})
        terminal = tuple(water_bodies([*source, canal], domain, samples, height))
        self.assertEqual([body.level for body in terminal], [1.0, 1.0, 1.0, 1.0])
        regional = tuple(water_bodies(
            [*source, canal], domain, samples, height, lambda xy: height(xy) + 0.5,
        ))
        self.assertEqual([body.level for body in regional], [1.5, 1.5, 1.5, 1.5])
        tributary = ("waterway", LineString([(41, 3), (49, 3)]), {"class": "river"})
        bodies = tuple(water_bodies([*source, canal, tributary], domain, samples, height))
        self.assertEqual([body.level for body in bodies], [1.0, 1.0, 1.0, 3.0])
        self.assertTrue(all(
            body.footprint.equals(area) for body, area in zip(bodies, polygons, strict=True)
        ))
        self.assertNotIn(id(bodies[0]), water_stage_contacts(bodies))
        self.assertNotIn(id(bodies[1]), water_stage_contacts(bodies))
        locked = ("waterway", LineString([(30, 0), (30, 6)]), {"class": "lock_gate"})
        river = ("waterway", axis, {"class": "river"})
        for features in ([*source, canal, locked], [*source, river]):
            self.assertEqual(
                [body.level for body in water_bodies(features, domain, samples, height)],
                [0.0, 1.0, 2.0, 3.0],
            )

    def test_independent_water_stages_close_the_shared_cap_edge(self):
        source = SimpleNamespace(lon=16., lat=48., datum=150., metres=metres_at(48.))
        upper = WaterBody(box(0, 0, 40, 72), 0.3, water_class="ocean")
        lower = WaterBody(box(40, 0, 80, 72), 0.0, water_class="lake")
        same_level = WaterBody(box(-40, 0, 0, 72), 0.3, water_class="lake")
        point_contact = WaterBody(box(80, 72, 100, 90), -0.6, water_class="pond")
        contacts = water_stage_contacts((upper, lower, same_level, point_contact))
        self.assertEqual(set(contacts), {id(upper)})
        self.assertIs(contacts[id(upper)][0][0], lower)
        cap = upper.mesh(source, upper.footprint)
        walls = MeshBuffers()
        water_stage_walls(walls, source, cap, contacts[id(upper)])
        points, faces = map(np.asarray, walls[BED_MATERIAL])
        self.assertEqual(len(faces), 6)
        top = points.reshape(-1, 4, 3)[:, :2]
        bottom = points.reshape(-1, 4, 3)[:, 2:]
        cap_rim = cap[0][cap[0][:, 0] == 40.]
        np.testing.assert_array_equal(
            np.unique(top.reshape(-1, 3), axis=0), np.unique(cap_rim, axis=0),
        )
        np.testing.assert_array_equal(top[:, :, :2], bottom[:, :, :2])
        lower_z = lower.heights(source, top[:, :, :2].reshape(-1, 2))
        np.testing.assert_allclose(bottom[:, :, 2].ravel(), lower_z - 0.005)

    def test_upwind_fetch_stops_at_an_island_and_ignores_other_bodies(self):
        metres = metres_at(0)
        source = SimpleNamespace(
            metres=metres, metric=lambda lon, lat: local_metric(lon, lat, (0, 0), metres),
        )
        lake = shapely.box(0, 0, 60, 50).difference(shapely.box(26, 14, 34, 22))
        bodies = (
            WaterBody(shapely.box(0, 0, 90, 90), 0, water_class="lake", source_id="other"),
            WaterBody(lake, 0, water_class="lake", source_id="target"),
        )
        recipe = {
            "water_class": "lake", "source_id": "target",
            "station_lon_lat": np.array([30, 35]) / metres, "mean_depth_m": 1.05,
        }
        self.assertEqual(fitted_fetch(source, bodies, recipe, 0), WaveFetch(13, 1.05, 35 / metres[1]))
        self.assertEqual(fitted_fetch(source, bodies, recipe, 180).length_m, 15)
        self.assertIsNone(fitted_fetch(source, bodies[:1], recipe, 0))

    def test_finite_depth_growth_and_shared_wave_phase(self):
        fetch = WaveFetch(478, 1.05, -22.2)
        variance, peak = fetch_wave_energy(6.2, fetch)
        self.assertAlmostEqual(4 * np.sqrt(variance), 0.0664741, places=7)
        self.assertAlmostEqual(1 / peak, 1.0559989, places=7)
        short = fetch_wave_energy(6.2, replace(fetch, length_m=30))
        shallow = fetch_wave_energy(6.2, replace(fetch, mean_depth_m=0.08))
        self.assertLess(short[0], variance)
        self.assertGreater(short[1], peak)
        self.assertLess(shallow[0], variance)
        self.assertGreater(shallow[1], peak)
        vectors, omega, amplitudes = fetch_modes(fetch, 6.2, 353, 36)
        k = np.linalg.norm(vectors, axis=1)
        np.testing.assert_allclose(omega**2, GRAVITY * k * np.tanh(k * fetch.mean_depth_m))
        self.assertAlmostEqual(np.sum(amplitudes**2) / 2, variance)

        a = DetailFrame(np.array([100., -200., 0.]), np.ones(3))
        b = DetailFrame(np.array([150., -280., 0.]), np.ones(3))
        wind = {"speed_m_s": 6.2, "towards_deg": 353}
        first, moved = (
            water_waves(frame, 1484759293, 12, "clear", wind, fetch=fetch)
            for frame in (a, b)
        )
        self.assertEqual(first.shape, (60, 4))
        coverage, threshold, width = whitecap_parameters(first, 6.2)
        self.assertAlmostEqual(coverage, 0.00193369, places=8)
        self.assertGreater(threshold, width)
        np.testing.assert_array_equal(first[:, :2], moved[:, :2])
        np.testing.assert_allclose(
            np.sin(first[:, 2] + first[:, :2] @ (b.origin - a.origin)[:2]),
            np.sin(moved[:, 2]), atol=1e-11,
        )
        calm = water_waves(a, 1484759293, 12, "clear", {"speed_m_s": 0}, fetch=fetch)
        self.assertFalse(calm[:, 3].any())
        self.assertEqual(whitecap_parameters(calm, 0), (0.0, 0.0, 0.0))

    def test_shallow_lake_profile_keeps_water_contact_and_other_basins(self):
        main = WaterBody(box(0, 0, 80, 80), 1.5, water_class="lake", source_id="1")
        other = replace(main, source_id="2")
        profiled, unchanged = with_still_water_beds((main, other), ({
            "water_class": "lake", "source_id": "1", "shore_grade": 0.10,
            "max_depth_m": 1.7,
        },))
        self.assertIs(unchanged, other)
        self.assertEqual(profiled.level, main.level)
        self.assertEqual(profiled.footprint, main.footprint)
        depth = inferred_depth(profiled, np.array([0, 1, 6, 40]))
        self.assertEqual(depth[0], 0)
        self.assertAlmostEqual(depth[1], 0.10, delta=0.001)
        self.assertTrue((np.diff(depth) > 0).all())
        self.assertLessEqual(depth[-1], 1.7)
        self.assertEqual(inferred_depth(unchanged, np.array([40]))[0], 7.0)

    def test_sounding_bed_contacts_and_meshes_share_the_chart_datum(self):
        source = SimpleNamespace(lon=0, lat=0, datum=4, metres=np.array([1e5, 1e5]))
        water = WaterBody(box(0, 0, 80, 80), -3.65, water_class="ocean", source_id="1")
        records = ({
            "water_class": "ocean",
            "source_id": "1",
            "mean_sea_above_chart_datum_m": 0.81,
            "edge_fade_m": 12,
            "max_triangle_edge_m": 40,
            "soundings": [[0.00016, 0.00016, 2], [0.00032, 0.00016, 3],
                          [0.00016, 0.00032, 4]],
        },)
        body, other = with_bed_soundings(
            source, (water, replace(water, source_id="2")), records
        )
        self.assertIsNone(other.bed_soundings)
        self.assertEqual(body.level, water.level)
        xy = np.array([[16.0, 16.0], [18.5, 17.25]])
        contact = bed_contact_height(
            source, (body,), box(10, 10, 22, 22), lambda xy: np.full(len(xy), np.inf),
        )
        heights = contact(xy)
        self.assertAlmostEqual(body.heights(source, xy)[0] - heights[0], 3.16, places=7)
        for water_at_height in (body, replace(body, level=body.level + 0.8)):
            for extent in (box(0, 0, 26, 32), box(9.1, 4.7, 24.8, 40.1)):
                [(_, mesh)] = inferred_beds(source, (water_at_height,), extent)
                # Local ENU height has slight curvature between sampled vertices.
                np.testing.assert_allclose(
                    indexed_surface_elevations(mesh)(xy), heights, atol=1e-6, rtol=0,
                )

    def test_sounding_bed_fades_to_the_shore_and_stays_within_wet_support(self):
        source = SimpleNamespace(lon=0, lat=0, datum=0, metres=np.array([1e5, 1e5]))
        footprint = MultiPolygon([box(0, 0, 30, 30), box(32, 0, 62, 30)])
        water = WaterBody(footprint, 0, water_class="ocean", source_id="1")
        [body] = with_bed_soundings(source, (water,), ({
            "water_class": "ocean",
            "source_id": "1",
            "mean_sea_above_chart_datum_m": 0.81,
            "edge_fade_m": 14,
            "max_triangle_edge_m": 34,
            "soundings": [[0.00007, 0.00007, 2], [0.00023, 0.00007, 2],
                          [0.00023, 0.00024, 2], [0.0004, 0.00015, 5]],
        },))
        self.assertFalse(body.bed_soundings.support.intersects(box(32, 0, 62, 30)))
        xy = np.array([[16, 7], [16, 3.5], [16, 0], [37, 14], [55, 15]])
        distance = shapely.distance(shapely.points(xy), footprint.boundary)
        prior = inferred_depth(body, distance)
        depth = natural_depth(source, body, xy, distance, None, None, 0)
        self.assertAlmostEqual(depth[0], 2.81, places=7)
        self.assertGreater(depth[1], prior[1])
        self.assertLess(depth[1], depth[0])
        np.testing.assert_array_equal(depth[2:], prior[2:])

    def test_point_sounding_fixes_the_bed_elevation_without_crossing_banks(self):
        source = SimpleNamespace(lon=0, lat=0, datum=100, metres=np.array([1e5, 1e5]))
        footprint = MultiPolygon([box(0, 0, 30, 80), box(32, 0, 62, 80)])
        water = WaterBody(footprint, 1, water_class="lake", source_id="1")
        [body] = with_bed_soundings(source, (water,), ({
            "water_class": "lake", "source_id": "1",
            "reference_water_level_m": 101, "point_support_m": 32,
            "soundings": [[0.00016, 0.00016, 0.05], [0.00031, 0.00016, 4]],
        },))
        xy = np.array([[16, 16], [30, 16], [33, 16], [16, 58], [29.9, 16]])
        distance = shapely.distance(shapely.points(xy), footprint.boundary)
        prior = inferred_depth(body, distance)
        depth = natural_depth(source, body, xy, distance, None, None, 0)
        self.assertAlmostEqual(depth[0], 0.05, places=6)
        np.testing.assert_array_equal(depth[1:4], prior[1:4])
        self.assertAlmostEqual(depth[4], prior[4], delta=0.001)

        station = xy[:1]
        extent = box(10, 10, 22, 22)
        for stage in (1, 1.4):
            shifted = replace(body, level=stage)
            contact = bed_contact_height(
                source, (shifted,), extent, lambda points: np.full(len(points), np.inf),
            )
            [(owner, mesh)] = inferred_beds(source, (shifted,), extent)
            self.assertIs(owner, shifted)
            np.testing.assert_allclose(contact(station), [0.95], atol=0.0001, rtol=0)
            np.testing.assert_allclose(
                indexed_surface_elevations(mesh)(station), contact(station),
                atol=0.0001, rtol=0,
            )

    def test_sounding_shoreface_crosses_the_gap_to_the_waterline(self):
        source = SimpleNamespace(lon=0, lat=0, datum=0, metres=np.array([1e5, 1e5]))
        water = WaterBody(box(0, 0, 180, 120), 0, water_class="ocean", source_id="s")
        record = {
            "water_class": "ocean",
            "source_id": "s",
            "mean_sea_above_chart_datum_m": 0,
            "edge_fade_m": 80,
            "max_triangle_edge_m": 40,
            "join_to_shore": True,
            "soundings": [
                [0.0008, 0.00036, 0.9], [0.001, 0.00036, 0.9],
                [0.0008, 0.00052, 1.3], [0.001, 0.00052, 1.3],
            ],
        }
        [body] = with_bed_soundings(source, (water,), (record,))
        shore_distance = np.array([0.0, 6, 12, 24, 36, 44])
        xy = np.column_stack((np.full(len(shore_distance), 90), shore_distance))
        depth = natural_depth(source, body, xy, shore_distance, None, None, 0)
        np.testing.assert_allclose(depth, 0.025 * shore_distance, atol=1e-6, rtol=0)
        [(_, mesh)] = inferred_beds(source, (body,), box(60, 0, 120, 56))
        np.testing.assert_allclose(
            indexed_surface_elevations(mesh)(xy), body.heights(source, xy) - depth,
            atol=1e-6, rtol=0,
        )
        [narrow] = with_bed_soundings(source, (water,), (record | {"edge_fade_m": 20},))
        shore_distance = np.array([15.999, 16.0, 16.001])
        xy = np.column_stack((np.full(len(shore_distance), 90), shore_distance))
        depth = natural_depth(source, narrow, xy, shore_distance, None, None, 0)
        np.testing.assert_allclose(depth, inferred_depth(narrow, shore_distance), atol=1e-6)

    def test_inventory_fills_only_unmapped_water_and_uses_the_shared_height_solver(self):
        source = SimpleNamespace(metric=lambda lon, lat: np.column_stack((lon, lat)) * 1000)
        survey = {
            "source_id": "inventory:1",
            "source": "reference inventory",
            "water_class": "river",
            "geometry": mapping(box(0.0, 0.0, 0.1, 0.06)),
        }
        domain = box(-10, -10, 110, 80)
        mapped = box(0, 0, 62, 60)
        supplement = list(inventory_water_features(source, (survey,), domain, (mapped,)))
        [(_, footprint, _)] = supplement
        self.assertTrue(footprint.equals(box(62, 0, 100, 60)))
        bodies = tuple(water_bodies(
            [("water", mapped, {"class": "river", "id": "2"}), *supplement],
            domain, np.array([[20, 20], [90, 20]]), lambda points: np.full(len(points), 3.1),
            regional_height=lambda points: np.full(len(points), 3.5),
        ))
        self.assertEqual({(body.source_id, body.level) for body in bodies}, {
            ("2", 3.1), ("inventory:1", 3.5),
        })
        self.assertEqual(list(inventory_water_features(source, (survey,), box(200, 200, 300, 300), ())), [])

    def test_dry_capture_filters_only_the_selected_intermittent_basin(self):
        source = LocalScene.__new__(LocalScene)
        source.dry_intermittent_ids = frozenset(("14", "16", "17"))
        source.receipts = [{"kind": "vector", "tile": (14, 20, 20)}]
        source.metric = lambda lon, lat: np.column_stack((lon, lat))
        basin = box(1, 2, 3, 5)
        data = {
            "water": {
                "extent": 4096,
                "features": [
                    {
                        "id": 14,
                        "properties": {"class": "lake", "intermittent": 1},
                        "geometry": mapping(basin),
                    },
                    {"id": 15, "properties": {"class": "lake", "intermittent": 1}},
                    {"id": 16, "properties": {"class": "lake"}},
                    {"id": 17, "properties": {"class": "ocean", "intermittent": 1}},
                ]
            },
            "transportation": {"features": [{"id": 14}]},
        }
        with (
            patch("outshine.world.sources.decode_vector", return_value=data),
            patch(
                "outshine.world.sources.tile_geography",
                side_effect=lambda xy, extent, tile: xy.T[::-1],
            ),
        ):
            self.assertTrue(source.dry_basin_footprint.equals(basin))
            result = source.vector_layers(None)
        self.assertEqual([row["id"] for row in result["water"]["features"]], [15, 16, 17])
        self.assertEqual(result["transportation"]["features"], [{"id": 14}])

    def test_observed_dry_channel_section_preserves_wet_levels_and_other_water(self):
        source = SimpleNamespace(metric=lambda lon, lat: np.column_stack((lon, lat)) * 1000)
        intermittent = box(0, 0, 30, 100)
        perennial = box(40, 0, 55, 100)
        raw = (
            ("water", intermittent, {"class": "river", "id": 14, "intermittent": 1}),
            ("water", perennial, {"class": "river", "id": 16}),
        )
        first, second = water_bodies(
            raw, box(-5, -5, 60, 105), np.array([[20, 42], [47, 42]]),
            lambda xy: np.full(len(xy), 2.5),
        )
        profile = SimpleNamespace(name="fitted profile")
        first = replace(first, profile=profile)
        observation = {
            "source_id": 14,
            "water_class": "river",
            "source": "dated dry-reach survey",
            "geometry": mapping(box(-0.005, 0.03, 0.06, 0.07)),
        }
        companion = observation | {"source_id": 16}
        pieces = with_dry_channel_footprints(source, (first, second), (observation, companion))
        self.assertEqual(len(pieces), 3)
        self.assertIs(pieces[-1], second)
        self.assertTrue(shapely.union_all([body.footprint for body in pieces[:2]]).equals(
            intermittent.difference(box(-5, 30, 60, 70))
        ))
        for body in pieces[:2]:
            self.assertEqual((body.water_class, body.source_id, body.level), ("river", "14", 2.5))
            self.assertIs(body.profile, profile)
        self.assertFalse(list(clipped_water(pieces[:2], box(0, 35, 30, 65))))

    def test_fallback_channel_stage_cannot_cut_an_unrelated_hillslope(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=metres_at(0), datum=250.0)
        channel = WaterBody(
            box(-25, -45, 25, 45), 0.0, water_class="river",
            source_id="mapped-envelope", intermittent=True,
        )
        slope = lambda xy: 0.65 * xy[:, 0]
        perennial = replace(channel, intermittent=False)
        fitted = replace(channel, profile=SimpleNamespace())
        lake = replace(channel, water_class="lake")
        wet, *untouched = terrain_supported_channel_stages(
            source, (channel, perennial, fitted, lake), slope,
        )
        self.assertEqual(untouched, [perennial, fitted, lake])
        self.assertEqual(wet.source_id, channel.source_id)
        self.assertEqual(wet.level, channel.level)
        self.assertTrue(wet.footprint.covers(box(-24, -44, 0, 44)))
        self.assertAlmostEqual(wet.footprint.bounds[2], 1 / 0.65, places=3)
        self.assertTrue(channel.footprint.covers(wet.footprint))
        shore = shore_grade((wet,), box(-30, -50, 30, 50), Polygon())
        hillside = np.array([[19, 0], [22, 0], [25, 0]])
        existing = np.column_stack((hillside, slope(hillside)))
        np.testing.assert_array_equal(shore.deform(source, existing), existing)

        for height in (0.5, np.nan):
            kept, = terrain_supported_channel_stages(
                source, (channel,), lambda xy, level=height: np.full(len(xy), level),
            )
            self.assertIs(kept, channel)

        pieces = terrain_supported_channel_stages(
            source, (channel,), lambda xy: np.where(xy[:, 1] > 6, np.nan, slope(xy)),
        )
        partly_supported = shapely.union_all([piece.footprint for piece in pieces])
        self.assertTrue(partly_supported.covers(box(15, 18, 24, 44)))
        self.assertFalse(partly_supported.intersects(box(15, -44, 24, -18)))

    def test_fallback_stage_contour_keeps_geographic_stations_as_the_view_moves(self):
        origin = np.array([138.55, -31.34])
        metres = metres_at(origin[1])
        envelope = box(-25, -45, 25, 45)

        def fit(lon_lat):
            scale = metres_at(lon_lat[1])
            source = SimpleNamespace(lon=lon_lat[0], lat=lon_lat[1], metres=scale, datum=250.0)

            def original_frame(xy):
                return (xy / scale + (lon_lat - origin)) * metres

            def height(xy):
                x, y = original_frame(xy).T
                return 0.65 * x + 1.5 * np.sin(y / 5)

            footprint = shapely.transform(
                envelope, lambda xy: (xy / metres + (origin - lon_lat)) * scale,
            )
            body = WaterBody(footprint, 0.0, water_class="river", intermittent=True)
            wet, = terrain_supported_channel_stages(source, (body,), height)
            return shapely.transform(wet.footprint, original_frame)

        first = fit(origin)
        moved = fit(origin + np.array([-7, -9]) / metres)
        self.assertLess(first.symmetric_difference(moved).area, 1e-3)

    def test_charted_draft_fits_the_emitted_water_surface_and_retains_the_banks(self):
        axis = LineString([(1.1, -26), (1.1, 26)])
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
            features=[("waterway", axis, {"id": 82})],
            water_bridge_profiles={
                72: WaterBridgeProfile(navigation=NavigationProfile(8, 11.0, 2.44, 2.0))
            },
        )
        body = WaterBody(box(-8.7, -40, 8.7, 40), 1.0, water_class="river")
        extent = box(-10, -16, 10, 16)
        water, panels = body.mesh(source, extent.intersection(body.footprint))
        water[:, 2] -= 0.002
        ((_, mesh),) = inferred_beds(
            source, (body,), extent, water_surface=(water, panels)
        )
        bed = Mesh(*mesh)
        surface = Mesh(water, panels)
        xy, below, above = surface_overlay(bed, surface, axis.buffer(5.5))
        depth = face_height(surface, above, xy) - face_height(bed, below, xy)
        self.assertGreater(len(depth), 100)
        self.assertGreaterEqual(depth.min(), 2.0 - 1e-9)
        self.assertLess(depth.min(), 2.001)
        banks = np.isclose(abs(bed.vertices[:, 0]), 8.7)
        self.assertTrue(banks.any())
        np.testing.assert_allclose(
            bed.vertices[banks, 2], body.heights(source, bed.vertices[banks, :2])
        )
        lake = WaterBody(body.footprint, body.level, water_class="lake")
        water_input = {"water_surface": (water, panels)}
        ((_, original),) = inferred_beds(source, (lake,), extent, **water_input)
        ((_, refined),) = inferred_beds(
            source, (lake,), extent, sediment=SedimentRelief(Polygon()), **water_input,
        )
        for a, b in zip(original, refined, strict=True):
            np.testing.assert_array_equal(a, b)

    def test_paved_pond_bank_retains_only_the_short_dry_section(self):
        water = box(-12, -80, 12, 80)
        walk = {"class": "path", "subclass": "footway"}
        source = SimpleNamespace(
            features=[
                ("water", water, {"class": "pond"}),
                ("transportation", box(13.5, -24, 16, 24), walk),
                ("transportation", box(-24, -24, -22, 24), walk),
            ],
            lat=0.0, lon=0.0, metres=np.full(2, 111000.0), datum=0.0,
            height=lambda xy: np.full(len(xy), 3.5),
        )
        body = WaterBody(water, 0.0, water_class="pond")
        scene = assemble(source, 40, water_plan=[body])
        guard = np.asarray(scene["bridge metal"][0])
        facing = np.asarray(scene["bank sandstone"][0])
        self.assertGreaterEqual(facing[:, 0].min(), 11.89)
        self.assertLessEqual(facing[:, 0].max(), 12 + 1e-6)
        self.assertLess(facing[:, 2].max(), 3.5)
        self.assertLessEqual(guard[:, 0].max(), 12 + 1e-6)
        self.assertGreater(guard[:, 0].min(), 11.9)
        self.assertGreater(guard[:, 2].max(), 4.5)
        self.assertAlmostEqual(max(support_height(scene["sidewalk"], (14, 0))), 3.5)
        self.assertAlmostEqual(max(support_height(scene["ground"], (12.2, 0))), 3.5)
        self.assertLess(max(support_height(scene["ground"], (-12.2, 0))), 0.05)
        vertices, faces = scene["retaining wall"]
        triangles = np.asarray(vertices)[faces]
        np.testing.assert_allclose(triangles[..., 0], 12)
        self.assertLessEqual(triangles[..., 2].min(), 0)
        self.assertAlmostEqual(triangles[..., 2].max(), 3.5)
        self.assertTrue((np.abs(triangles[..., 1]) < 37).all())
        self.assertGreater(np.abs(triangles[..., 1]).max(), 24)
        a, b, c = triangles.transpose(1, 0, 2)
        self.assertTrue((np.linalg.norm(np.cross(b - a, c - a), axis=1) > 0).all())

    def test_paved_revetments_require_a_dry_connection_and_permanent_water(self):
        source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=0.)
        lake = WaterBody(box(-2, -50, 2, 50), 0., water_class="lake")
        paving = box(3, -12, 5, 12)

        def retained(body, elevation):
            shore = shore_grade((body,), box(-25, -25, 25, 25), paving)
            return paved_revetments(
                shore, source, (), paving, lambda xy: np.full(len(xy), elevation)
            )

        # Both shores are close enough for the grade test, only one is on dry land.
        wall = retained(lake, 4.0)
        self.assertEqual(wall.bounds[0], 2)
        self.assertIsNone(retained(lake, 0.2))
        self.assertIsNone(retained(replace(lake, intermittent=True), 4.0))
        self.assertIsNone(retained(replace(lake, water_class="river"), 4.0))
        self.assertIsNone(retained(replace(lake, water_class="ocean"), 4.0))

    def test_retaining_taper_follows_the_bank_without_lifting_the_other_side(self):
        source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=0.)
        water = WaterBody(box(-0.5, -50, 0.5, 50), 0., water_class="lake")
        paving = box(1.5, -12, 4, 12)
        shore = shore_grade((water,), box(-25, -25, 25, 25), paving)
        wall = paved_revetments(shore, source, (), paving, lambda xy: np.full(len(xy), 4.0))
        shore = replace(shore, revetments=wall)
        end = wall.bounds[3]
        samples = np.array([
            [0.5, 0, 4], [-0.5, 0, 4], [0.5, end + 1.5, 4], [0.5, end + 3, 4]
        ])
        level = water.heights(source, samples[:, :2])
        expected = level + (4 - level) * np.array([1, 0, 0.5, 0])
        np.testing.assert_allclose(shore.heights(source, samples), expected, atol=1e-9)
        edges = samples[:, None, :] + np.array([[0, -0.1, 0], [0, 0.1, 0]])
        np.testing.assert_array_equal(shore.revetment_edges(edges), [True, False, True, False])

    def test_walk_guard_uses_exposed_drop_and_leaves_bridge_access_open(self):
        walk = box(1, -10, 3, 10)
        land = box(0, -10, 10, 10)
        deck = SimpleNamespace(footprint=box(-5, -1, 5, 1))
        edges = np.array([
            [[0, -8, 2], [0, -4, 2]],
            [[0, -4, 2], [0, -2, 2]],
            [[0, -2, 2], [0, 2, 2]],
            [[0, 2, 2], [0, 5, 2]],
            [[0, 5, 2], [0, 8, 2]],
        ], dtype=float)
        level = np.zeros((5, 2))
        level[-1] = 1.7
        meshes = MeshBuffers()
        draw_bank_guards(meshes, [(edges, level)], walk, land, [deck])
        xyz = np.asarray(meshes["bridge metal"][0])
        self.assertTrue((xyz[:, 0] <= 0).all())
        self.assertTrue((np.abs(xyz[:, 1]) > 1).all())
        self.assertLessEqual(xyz[:, 1].max(), 5.01)
        self.assertTrue((xyz[:, 1] > 3).any())
        self.assertTrue((xyz[:, 1] < -3).any())
        for far, shallow in ((walk, level + 1.8), (box(6, -10, 8, 10), level)):
            meshes = MeshBuffers()
            draw_bank_guards(meshes, [(edges, shallow)], far, land, [])
            self.assertNotIn("bridge metal", meshes)

    def test_bank_walk_guard_stops_at_a_wall_and_resumes_in_the_opening(self):
        land = box(0, -10, 10, 10)
        walk = box(0, -10, 2, 10)
        edges = np.array([[[0, -4, 2], [0, 4, 2]]], dtype=float)
        meshes = MeshBuffers()
        for start, end, top in ((-4, -1, 4), (1, 4, 4), (-1, 1, 2.25)):
            meshes.add(
                "retaining wall",
                [
                    (-0.1, start, 0),
                    (-0.1, end, 0),
                    (-0.1, end, top),
                    (-0.1, start, top),
                ],
                [(0, 1, 2), (0, 2, 3)],
            )
        draw_bank_guards(meshes, [(edges, np.zeros((1, 2)))], walk, land, [])
        xyz = np.asarray(meshes["bridge metal"][0])
        np.testing.assert_allclose(
            [xyz[:, 1].min(), xyz[:, 1].max()], [-1, 1], atol=1e-5
        )
        self.assertTrue((xyz[:, 0] <= 0).all())

    def test_high_bank_guard_reaches_across_a_dry_verge_only(self):
        walk = box(4, -10, 6, 10)
        land = box(0, -10, 10, 10)
        edges = np.array([[[0, -4, 3], [0, 4, 3]]], dtype=float)
        for ground, stage, guarded in (
            (land, 0, True),
            (land, 1.5, False),
            (land.difference(box(1, -8, 2, 8)), 0, False),
        ):
            meshes = MeshBuffers()
            draw_bank_guards(meshes, [(edges, np.full((1, 2), stage))], walk, ground, [])
            self.assertEqual("bridge metal" in meshes, guarded)

    def test_narrow_bridge_bank_uses_a_retaining_face_below_the_paved_walk(self):
        water = box(-12, -80, 12, 80)
        outline = box(-14, -2, 14, 2)
        span = WaterSpan(np.array([-14, 0]), np.array([1, 0]), 28, 2, 0)
        bridge = WaterCrossing(outline, span, Polygon(), 1)
        footway = {"class": "path", "subclass": "footway"}
        source = SimpleNamespace(
            features=[
                ("water", water, {"class": "canal"}),
                ("transportation", box(13, 3, 15, 18), footway),
                ("transportation", LineString([(-40, 0), (-14, 0)]), footway),
                (
                    "transportation",
                    LineString([(-14, 0), (14, 0)]),
                    footway | {"brunnel": "bridge"},
                ),
                ("transportation", LineString([(14, 0), (40, 0)]), footway),
            ],
            lat=0.0,
            lon=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
            height=lambda xy: np.full(len(xy), 2.0),
        )
        scene = assemble(
            source, 40, crossings=[bridge], water_plan=[WaterBody(water, 0.0)]
        )
        self.assertAlmostEqual(max(support_height(scene["sidewalk"], (14, 8))), 2.0)
        self.assertAlmostEqual(max(support_height(scene["ground"], (12.2, 8))), 2.0)
        self.assertLess(max(support_height(scene["ground"], (-12.2, 8))), 0.05)
        vertices, faces = scene["retaining wall"]
        triangles = np.asarray(vertices)[faces]
        selected = np.all(np.isclose(triangles[..., 0], 12), axis=1)
        selected &= (triangles[..., 1].min(axis=1) <= 8) & (
            triangles[..., 1].max(axis=1) >= 8
        )
        self.assertGreater(np.count_nonzero(selected), 0)
        self.assertAlmostEqual(float(triangles[selected, :, 2].max()), 2.0)
        self.assertLessEqual(triangles[selected, :, 2].min(), 0)

    def test_ferry_route_leaves_open_water_between_landside_roads(self):
        water = box(-24, -35, 24, 35)
        road = {"class": "service"}
        source = SimpleNamespace(
            features=[
                ("water", water, {"class": "river"}),
                ("transportation", LineString([(-45, 0), (-25, 0)]), road),
                ("transportation", LineString([(25, 0), (45, 0)]), road),
                (
                    "transportation",
                    LineString([(-25, 0), (25, 0)]),
                    {"class": "ferry"},
                ),
            ],
            lat=0.0,
            lon=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
            height=lambda xy: np.ones(len(xy)),
        )
        meshes = assemble(source, 45, water_plan=[WaterBody(water, 0.0)])
        self.assertEqual(support_height(meshes["road"], (0, 0)).size, 0)
        self.assertGreater(support_height(meshes["water"], (0, 0)).size, 0)
        for x in (-35, 35):
            self.assertGreater(support_height(meshes["road"], (x, 0)).size, 0)

    def test_local_mesh_uses_only_water_within_its_elevation_coverage(self):
        def height(xy):
            self.assertTrue((np.abs(xy) <= 30).all())
            return 0.1 * xy[:, 0]

        water = MultiPolygon([box(-10, -8, 10, 8), box(45, -8, 55, 8)])
        source = SimpleNamespace(
            features=[("water", water, {"class": "river", "id": 17})],
            lat=0.0,
            lon=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
            height=height,
        )
        mesh = assemble(source, 30)["water"]
        self.assertAlmostEqual(support_height(mesh, (0, 0)).max(), 0.0, places=4)
        self.assertEqual(support_height(mesh, (50, 0)).size, 0)

    def test_owned_bridge_keeps_its_pier_across_the_terrain_crop_boundary(self):
        source = SimpleNamespace(
            lon=0.0,
            lat=0.0,
            metres=np.full(2, 111000.0),
            datum=0.0,
            features=[],
            height=lambda xy: np.full(len(xy), 6.0),
        )
        span = WaterSpan(np.array([-120, 0]), np.array([1, 0]), 240, 4, 0)
        deck = WaterCrossing(box(-120, -6, 120, 6), span, Polygon(), 1)
        water = [
            WaterBody(box(-28, -16, 28, 16), 0),
            WaterBody(box(66, -16, 112, 16), 0),
        ]
        pier = (np.linspace(-120, 120, 8)[6], 0)
        ((_, bed),) = inferred_beds(source, water, water[1].footprint)
        bed_height = support_height(bed, pier).max()
        footing_levels = []
        for radius in (50, 120):
            scene = assemble(source, radius, crossings=[deck], water_plan=water)
            footing_levels.append(support_height(scene["bridge deck"], pier).min())

        dem = SimpleNamespace(
            sample_with_zoom=lambda lat, lon, **_: (np.full(len(lat), 6.0), None)
        )
        region = RegionalTransport(
            [],
            dem,
            {},
            [],
            [deck],
            set(),
            shapely.union_all([b.footprint for b in water]),
        )
        region.build_bridges(source, water)
        footing_levels.append(support_height(region.bridges["bridge deck"], pier).min())
        np.testing.assert_allclose(footing_levels, footing_levels[0], atol=1e-9, rtol=0)
        self.assertLessEqual(footing_levels[0], bed_height - 2.99)

    def test_gate_splits_one_id_and_keeps_grade_across_tile_edges(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        control = RiverControl.from_recipe(
            {
                "water_class": "river",
                "water_id": 4,
                "plateaus_model_m": [161.0, 158.0],
                "overflow_run_m": 1.0,
                "section_lon_lat": [[16.3998, 48.2], [16.4002, 48.2]],
                "downstream_centerline_lon_lat": [[16.4, 48.2], [16.4, 48.19]],
                "station_km_and_adria_m": [[0.58, 157.9], [1.58, 157.5]],
            }
        )
        tags = {"class": "river", "id": 4}
        extent = box(-10, -1000, 10, 100)
        height = lambda xy: np.full(len(xy), -1.0)

        def solution(features):
            return tuple(
                water_bodies(
                    features,
                    extent,
                    np.array([[0, 0]]),
                    height,
                    height,
                    source=source,
                    controls=(control,),
                )
            )

        bodies = solution([("water", extent, tags)])
        self.assertEqual(len(bodies), 2)
        self.assertAlmostEqual(sum(body.footprint.area for body in bodies), extent.area)
        still = solution([("water", box(-10, -800, 10, -200), tags)])
        self.assertEqual(len(still), 1)
        low = next(body for body in bodies if body.profile is not None)
        near_xy = np.array([[0.0, -20], [0.0, -400], [0.0, -600]])
        z = low.heights(source, near_xy)
        self.assertTrue((np.diff(z) < 0).all())
        np.testing.assert_allclose(still[0].heights(source, near_xy[1:]), z[1:])

        ((_, north_patch),) = clipped_water(bodies, box(-10, -400, 10, -1))
        ((_, south_patch),) = clipped_water(bodies, box(-10, -800, 10, -400))
        a = support_height(low.mesh(source, north_patch), (0, -399.97)).max()
        b = support_height(low.mesh(source, south_patch), (0, -400.03)).max()
        self.assertLess(abs(a - b), 0.001)

        ((wall_material, wall, faces), (flow_material, spill, spill_faces)) = tuple(
            control_surfaces(source, bodies)
        )
        self.assertEqual(wall_material, "bridge deck")
        self.assertEqual(flow_material, "weir overflow")
        self.assertGreater(len(faces), 0)
        crest, toe = np.split(wall[:, 2], 2)
        np.testing.assert_allclose(crest - toe, 3.25, atol=1e-6)
        cascade = spill.reshape(-1, len(crest), 3)
        np.testing.assert_allclose(cascade[0], wall[: len(crest)], atol=1e-9)
        self.assertTrue((np.diff(cascade[:, :, 2], axis=0) < 0).all())
        self.assertTrue((np.diff(cascade[:, :, 1], axis=0) < 0).all())
        self.assertEqual(len(spill_faces), (len(cascade) - 1) * len(faces))
        np.testing.assert_allclose(
            cascade[-1, :, 2], low.heights(source, cascade[-1, :, :2]) - 0.08
        )
        floors = [(body.footprint, body) for body in bodies]
        lower = water_clearance(source, floors, np.array([[12, 5], [12, -100]]))
        self.assertAlmostEqual(lower[0], 1 + FLOOR_ABOVE_WATER_M)
        self.assertLess(lower[1], -2 + FLOOR_ABOVE_WATER_M)

    def test_bank_keeps_remote_paving_that_still_influences_the_grade(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0)
        body = WaterBody(box(-40, -20, 0, 20), 0.0)
        reach = SHORE_REACH_M
        paving = box(1.2 * reach, -2, 3 * reach, 2)
        inland = box(4 * reach, -2, 5 * reach, 2)
        roads = shapely.MultiPolygon([paving, inland])
        repair = shapely.GeometryCollection([
            shapely.GeometryCollection([roads, shapely.Point(6 * reach, 0)]),
            shapely.LineString([(5 * reach, 0), (6 * reach, 0)]),
        ])
        selected = bank_reservations([repair], [body.footprint])
        self.assertEqual(list(selected), [paving])
        extent = box(-20, -15, 6 * reach, 15)
        x = np.linspace(0, reach, 101)
        ground = np.column_stack((x, np.zeros_like(x), np.full_like(x, 3)))

        def heights(obstacles):
            return shore_grade((body,), extent, obstacles).heights(source, ground)

        expected = heights(roads)
        self.assertTrue(np.any(expected != heights(Polygon())))
        np.testing.assert_array_equal(heights(shapely.union_all(selected)), expected)

    def test_natural_shore_meets_water_and_preserves_pavement(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        body = WaterBody(box(-40, -20, 0, 20), 0.0)
        extent = box(-35, -15, 20, 15)
        east = np.linspace(0, SHORE_REACH_M + 1, 61)
        ground = np.column_stack((east, np.zeros(len(east)), np.full(len(east), 3.0)))
        grade = shore_grade((body,), extent, Polygon())
        z = grade.heights(source, ground)
        self.assertAlmostEqual(z[0], body.heights(source, ground[:1, :2])[0])
        self.assertTrue((np.diff(z) >= 0).all())
        self.assertLess(np.max(np.diff(z) / np.diff(east)), 0.35)
        self.assertEqual(z[-1], 3.0)

        paved = shore_grade((body,), extent, box(7, -2, 14, 2))
        pz = paved.heights(source, ground)
        self.assertAlmostEqual(pz[0], z[0])
        self.assertTrue((pz[east >= 7] == 3.0).all())

    def test_connected_channels_grade_the_divide_without_a_height_seam(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        extent = box(-15, -20, 15, 20)
        axes = (
            LineString([(-6, 20), (0, 0)]),
            LineString([(6, 20), (0, 0)]),
            LineString([(0, 0), (0, -20)]),
        )
        features = [
            ("waterway", axis, {"class": "stream", "id": i})
            for i, axis in enumerate(axes, 1)
        ]

        def terrain(xy):
            return xy[:, 0] * 0.3 + xy[:, 1] * 0.2

        wet = tuple(
            water_bodies(features, extent, np.empty((0, 2)), terrain, source=source)
        )
        probe = np.array([[-0.0001, 15], [0.0001, 15]])
        ground = np.c_[probe, terrain(probe)]
        fitted = shore_grade(wet, extent, Polygon())
        z = fitted.heights(source, ground)
        self.assertLess(abs(z[0] - z[1]), 0.001)

        separate = tuple(
            replace(body, profile=replace(body.profile, junction_group=None))
            for body in wet
        )
        z = shore_grade(separate, extent, Polygon()).heights(source, ground)
        self.assertGreater(abs(z[0] - z[1]), 1)

        for body, contact in zip(fitted.bodies, fitted.contacts, strict=True):
            rim = shapely.get_coordinates(
                shapely.line_interpolate_point(contact, 0.5, normalized=True)
            )
            np.testing.assert_allclose(
                fitted.heights(source, np.c_[rim, terrain(rim)]),
                body.heights(source, rim),
                atol=1e-6,
            )
        paved = shore_grade(wet, extent, box(-0.5, 14, 0.5, 16))
        np.testing.assert_array_equal(paved.heights(source, ground), ground[:, 2])

    def test_nearby_quays_keep_their_own_levels_and_edge_order(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0)
        ponds = (WaterBody(box(-4, -3, 0, 3), 1.0), WaterBody(box(1, -3, 6, 3), 2.0))
        shore = shore_grade(ponds, box(-8, -8, 8, 8), Polygon())
        banks = np.array([
            [[1., 0., 3.], [1., 2., 3.]],
            [[0., 2., 3.], [0., 0., 3.]],
            [[-1., 0., 3.], [1., 0., 3.]],
            [[0., 0., 3.], [0., -2., 3.]],
        ])
        meshes = MeshBuffers()
        shore_walls(meshes, "ground", source, shore, dry_banks=banks)
        vertices = np.asarray(meshes["ground"][0]).reshape(-1, 4, 3)
        np.testing.assert_array_equal(vertices[:, :2], banks[[1, 3, 0]])
        for body, wall in zip((ponds[0], ponds[0], ponds[1]), vertices, strict=True):
            np.testing.assert_allclose(wall[2:, 2], body.heights(source, wall[2:, :2]) - 0.005)

    def test_regional_ground_and_walls_share_heights_across_stages(self):
        source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=20.)
        upper = WaterBody(box(0, 0, 40, 72), 0.3)
        lower = WaterBody(box(40, 0, 80, 72), 0.)
        shore = shore_grade((upper, lower), box(-10, -10, 90, 82), box(-2, 0, 1, 72))
        edges = np.array([[[0., 0., 3.], [0., 1., 3.]], [[0., 1., 3.], [0., 2., 4.]]])
        ground = np.tile(edges.reshape(-1, 3), (300, 1))
        ground[::4, 2] += 2.
        cap = upper.mesh(source, upper.footprint)
        stages = water_stage_contacts((upper, lower))[id(upper)]
        expected = MeshBuffers()
        shore_walls(expected, "regional soil", source, shore, edges[:1], patch_ends=[1])
        water_stage_walls(expected, source, cap, stages)
        shore_walls(expected, "regional soil", source, shore, edges[1:], patch_ends=[1])
        actual = MeshBuffers()
        banks = RegionalBanks(actual, source, shore)
        banks.walls(edges[:1], [1])
        points = banks.ground(ground.copy())
        banks.stage(cap, stages)
        banks.walls(edges[1:], [1])
        with patch.object(type(shore), "heights", autospec=True, side_effect=type(shore).heights) as fit:
            banks.flush()
            banks.flush()
        fit.assert_called_once()
        np.testing.assert_array_equal(points, shore.deform(source, ground))
        self.assertEqual(list(actual), ["regional soil", BED_MATERIAL])
        for name in expected:
            for a, b in zip(actual[name], expected[name], strict=True):
                np.testing.assert_array_equal(a, b)

    def test_wet_patches_share_one_grade_pass_and_keep_profile_and_patch_order(self):
        source = SimpleNamespace(lon=179.99999, lat=30., metres=metres_at(30.), datum=58.)
        extent = box(-8, -8, 8, 8)
        profile = RiverProfile(
            np.array([source.lon, source.lat]), source.metres,
            LineString([(1, -3), (1, 3)]), np.array([0., 6.]), np.array([0., -1.]),
        )
        pond = WaterBody(box(-4, -3, 0, 3), 1.)
        reach = WaterBody(box(1, -3, 6, 3), 2., profile=profile)
        shore = shore_grade((pond, reach), extent, extent)
        edges = np.array([
            [[1., -2., 4.], [1., 0., 4.]],
            [[0., 0., 4.], [0., 2., 4.]],
            [[-1., 1., 4.], [1., 1., 4.]],  # Only the midpoint touches the pond rim.
            [[1., 0., 4.], [1., 2., 4.]],
        ])
        meshes = MeshBuffers()
        with patch.object(type(shore), "deform", autospec=True, side_effect=type(shore).deform) as fit:
            shore_walls(meshes, "ground", source, shore, edges, patch_ends=[1, 4])
        fit.assert_called_once()
        walls = np.asarray(meshes["ground"][0]).reshape(-1, 4, 3)
        np.testing.assert_array_equal(walls[:, :2], edges[[0, 1, 3], ::-1])
        for body, wall in zip((reach, pond, reach), walls, strict=True):
            expected = body.heights(source, wall[2:, :2]) - 0.005
            np.testing.assert_allclose(wall[2:, 2], expected, rtol=0, atol=1e-10)

    def test_adjacent_wet_patches_keep_separate_guard_crests(self):
        source = SimpleNamespace(lon=0., lat=0., metres=metres_at(0.), datum=0.)
        pond = WaterBody(box(-4, -3, 0, 3), 1., water_class="pond")
        extent = box(-8, -8, 8, 8)
        shore = shore_grade((pond,), extent, extent)
        shore = replace(shore, revetments=LineString([(0, -3), (0, 3)]))
        edges = np.array([
            [[0., -2., 3.], [0., 0., 3.]],
            [[0., 0., 3.], [0., 2., 3.]],
        ])
        crests = shore_walls(MeshBuffers(), "ground", source, shore, edges, patch_ends=[1, 2])
        self.assertEqual([len(top) for top, _ in crests], [1, 1])
        np.testing.assert_array_equal(np.concatenate([top for top, _ in crests]), edges[:, ::-1])

    def test_shore_wall_meets_the_emitted_quay_even_with_different_water_vertices(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        body = WaterBody(box(-40, -25, 0, 25), 0.0)
        shore = shore_grade((body,), box(-30, -20, 30, 20), Polygon())
        wet = np.array([[[0.0, -6.0, 0.0], [0.0, 6.0, 0.0]]])
        quay = np.array(
            [[[0.0, 6.0, 3.0], [0.0, 1.0, 2.5]], [[0.0, 1.0, 2.5], [0.0, -6.0, 2.0]]]
        )
        meshes = MeshBuffers()
        shore_walls(meshes, "ground", source, shore, wet, dry_banks=quay)
        vertices, faces = meshes["ground"]
        walls = np.asarray(vertices).reshape(-1, 4, 3)
        np.testing.assert_array_equal(walls[:, :2], quay)
        lower = walls[:, 2:].reshape(-1, 3)
        np.testing.assert_allclose(
            lower[:, 2], body.heights(source, lower[:, :2]) - 0.005
        )
        a, b, c = np.asarray(vertices)[faces].transpose(1, 0, 2)
        self.assertTrue(np.all(np.cross(b - a, c - a)[:, 0] < 0))

    def test_sloping_bank_wall_ends_where_the_bank_passes_underwater(self):
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        body = WaterBody(box(-10, -10, 0, 10), 0.0)
        shore = shore_grade((body,), box(-6, -6, 6, 6), Polygon())
        bank = np.array([[[0.0, 2.0, 1.0], [0.0, -2.0, -1.0]]])
        meshes = MeshBuffers()
        shore_walls(meshes, "ground", source, shore, dry_banks=bank)
        vertices, faces = meshes["ground"]
        points = np.asarray(vertices)[faces]
        self.assertEqual(len(points), 1)
        self.assertAlmostEqual(points[..., 1].min(), -0.01, places=5)
        self.assertAlmostEqual(points[..., 2].max(), 1.0)

    def test_surveyed_steep_shore_keeps_relief_and_meets_water(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        body = WaterBody(box(-40, -20, 0, 20), 0.0)
        extent = box(-35, -15, 20, 15)
        grade = shore_grade((body,), extent, Polygon())
        ground = np.array([[0, 0, 3], [4, -6, 3], [4, 0, 3], [4, 6, 3], [4, -6, 0.5]])
        broad = grade.heights(source, ground)
        source.surveyed_bank_weight = lambda xy: np.clip(0.5 - xy[:, 1] / 12, 0, 1)
        surveyed = grade.heights(source, ground)
        self.assertAlmostEqual(surveyed[0], body.heights(source, ground[:1, :2])[0])
        self.assertEqual(surveyed[1], 3)
        self.assertAlmostEqual(surveyed[2], (3 + broad[2]) / 2)
        np.testing.assert_allclose(surveyed[3:], broad[3:])

    def test_surveyed_shallow_bank_keeps_its_profile_beyond_the_rim_correction(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160,
        )
        body = WaterBody(box(-40, -20, 0, 20), 0.)
        grade = shore_grade((body,), box(-35, -15, 20, 15), box(0, 4, 5, 8))
        ground = np.array([
            [0., 0., 0.15], [1., 0., 0.195], [4., 0., 0.33],
            [4., 2., 0.33], [4., -2., 0.33], [1., 6., 0.195], [4., 3., -0.3], [4., 8.5, 0.33],
        ])
        broad = grade.heights(source, ground)
        source.surveyed_bank_weight = lambda xy: np.where(xy[:, 1] == 2., 0.5, 1.)
        source.covered_height = lambda xy: np.where(
            xy[:, 1] < 0., np.nan, 0.15 + np.where(xy[:, 1] > 8., xy[:, 0], 0.),
        )
        level = body.heights(source, ground[:, :2])
        fitted = grade.heights(source, ground)
        self.assertAlmostEqual(fitted[0], level[0])
        self.assertGreater(fitted[1], broad[1])
        self.assertLess(fitted[1], ground[1, 2])
        self.assertEqual(fitted[2], ground[2, 2])
        self.assertAlmostEqual(fitted[3], (ground[3, 2] + broad[3]) / 2)
        self.assertEqual(fitted[4], broad[4])
        self.assertEqual(fitted[5], ground[5, 2])
        self.assertEqual(fitted[6], broad[6])
        self.assertEqual(fitted[7], broad[7])

    def test_grade_excludes_water_to_water_reach_boundary(self):
        extent = box(-30, -30, 30, 30)
        west = WaterBody(box(-100, -100, 0, 100), 0.0)
        east = WaterBody(box(0, -100, 100, 100), 4.0)
        grade = shore_grade((west, east), extent, Polygon())
        self.assertEqual(grade.contacts, ())
        self.assertIsNone(nearshore_bed(grade, extent))

    def test_grade_ignores_water_tangent_to_the_sampling_neighborhood(self):
        extent = box(-10, -10, 10, 10)
        edge = 10 + SHORE_REACH_M + 1.0
        tangent = WaterBody(box(edge, -1, edge + 5, 1), 0.0)
        pond = WaterBody(box(-2, -2, 2, 2), 1.0)
        self.assertEqual(shore_grade((tangent,), extent, Polygon()).contacts, ())
        grade = shore_grade((tangent, pond), extent, Polygon())
        self.assertEqual(grade.bodies, (pond,))
        self.assertTrue(grade.contacts[0].equals(pond.footprint.boundary))

    def test_inferred_bed_fades_with_depth_and_leaves_quay_dark(self):
        water = (WaterBody(box(-40, -40, 0, 40), 0, water_class="lake"),)
        extent = box(-30, -30, 30, 30)
        grade = shore_grade(water, extent, box(-1, 10, 5, 20))
        bed = nearshore_bed(grade, extent)
        east, north, sx, sy = bed.transform
        h, w = bed.transmission.shape[:2]

        def texel(x, y):
            return bed.transmission[int(h * (y - north) * sy), int(w * (x - east) * sx)]

        bank = texel(-0.5, -10)
        channel = texel(-4.0, -10)
        self.assertTrue((bank > channel).all())
        self.assertLess(channel[0], channel[1])
        self.assertLess(channel[1], channel[2])
        np.testing.assert_array_equal(texel(-0.5, 15), [0, 0, 0])
        self.assertTrue((texel(-0.5, 29) < 0.08).all())

    def test_freshwater_sediment_uses_the_same_depth_in_transmission(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0)
        body = WaterBody(box(-100, -120, 0, 120), 1.2, water_class="lake")
        extent = box(-36, -30, 30, 30)
        shore = shore_grade((body,), extent, Polygon())
        relief = SedimentRelief(shore.protection)
        bed = nearshore_bed(shore, extent, source=source, sediment=relief, seed=73)
        original = nearshore_bed(shore, extent, source=source)
        h, w = bed.transmission.shape[:2]
        column, row = np.meshgrid(np.arange(w), np.arange(h))
        xy = np.column_stack((column.ravel(), row.ravel())) * BED_TEXEL_M
        xy += np.array(bed.origin) + BED_TEXEL_M / 2
        near = (abs(xy[:, 1]) < 10) & (xy[:, 0] < -2) & (xy[:, 0] > -6)
        contacts = bed_contact_height(
            source, (body,), extent, lambda points: np.full(len(points), np.nan),
            sediment=relief, seed=73,
        )
        depth = body.heights(source, xy[near]) - contacts(xy[near])
        extinction = np.asarray(body_optics(body, {}).extinction)
        expected = np.exp(-2.5 * depth[:, None] * extinction)
        np.testing.assert_allclose(bed.transmission.reshape(-1, 3)[near], expected)
        self.assertGreater(np.max(abs(bed.transmission - original.transmission)), 0.006)

    def test_surveyed_sandy_shoal_damps_waves_and_fades_before_deep_water(self):
        source = SimpleNamespace(lon=146.3, lat=-39, metres=np.array([86600, 111000]), datum=0)
        sea = WaterBody(box(-90, -90, 90, 0), 0, water_class="ocean", source_id="s")
        extent = box(-55, -44, 55, 25)
        pavement = box(2, -2, 7, 4)
        grade = shore_grade((sea,), extent, pavement)
        sand = LineString([(-12, 0), (12, 0)])
        survey = SimpleNamespace(
            key=("ocean", "s"),
            recipe={"swash": {"runup_m": 0.35, "reach_m": 11.0, "period_s": 9.0}},
            bottom=SimpleNamespace(sample=lambda _, xy: (
                np.where(xy[:, 1] > -12, 0.08, 0.80), np.ones(len(xy)),
            )),
        )
        swash = ShoreSwash(
            SwashProfile.from_recipe(survey.recipe["swash"]),
            sea, sand, box(-12, 0, 12, 11), lambda xy: 0.1 * xy[:, 1], 0,
        )
        bed = nearshore_bed(grade, extent, source=source, coastal_survey=survey, swashes=(swash,))
        baseline = nearshore_bed(grade, extent, source=source)
        self.assertIsNone(baseline.ripple_loss)
        self.assertFalse(baseline.packed[..., 3].any())
        packed = bed.packed

        def station(x, y):
            col, row = np.floor((np.array([x, y]) - bed.origin) / BED_TEXEL_M).astype(int)
            return packed[row, col, 3]

        self.assertGreater(station(-8, -5), 0.8)
        self.assertGreater(station(-8, -9), 0.8)
        self.assertEqual(station(-8, -14), 0)
        self.assertGreater(station(-8, 0.2), 0.95)
        self.assertEqual(station(-8, 3), 0)
        self.assertEqual(station(5, -0.5), 0)
        self.assertEqual(station(37, -5), 0)

    def test_lagoon_runup_damps_only_its_sandy_contact(self):
        source = SimpleNamespace(lon=-41.49, lat=-22.21, metres=np.array([103110, 110733]), datum=0)
        lagoon = WaterBody(box(-22, -32, 8, 0), 0, water_class="lake", source_id="1")
        pond = WaterBody(box(12, -23, 40, 0), 0, water_class="pond", source_id="2")
        lagoon, pond = with_still_water_beds((lagoon, pond), ({
            "water_class": "lake", "source_id": "1", "shore_grade": 0.10, "max_depth_m": 1.7,
        },))
        grade = shore_grade((lagoon, pond), box(-42, -42, 52, 12), Polygon())
        swash = ShoreSwash(
            SwashProfile(0.19, 3.2, 1.8, 4.1, 0.78), lagoon,
            LineString([(-18, 0), (3, 0)]), box(-18, 0, 3, 6), lambda xy: 0.1 * xy[:, 1], 0,
        )
        extent = box(-42, -42, 52, 12)
        bed = nearshore_bed(grade, extent, source=source, swashes=(swash,))
        baseline = nearshore_bed(grade, extent, source=source)
        np.testing.assert_array_equal(bed.transmission, baseline.transmission)

        def loss(x, y):
            col, row = np.floor((np.array([x, y]) - bed.origin) / BED_TEXEL_M).astype(int)
            return bed.ripple_loss[row, col]

        self.assertGreater(loss(-9, -1), 0.8)
        self.assertEqual(loss(-9, -8), 0)
        self.assertEqual(loss(20, -1), 0)

    def test_still_water_diffuse_attenuation_limits_sediment_tessellation(self):
        source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0)
        body = WaterBody(box(-100, -120, 0, 120), 1.2, water_class="lake", source_id="8")
        extent = box(-30, -30, 10, 30)
        key = body.water_class, body.source_id
        clear = WaterOptics((3.0, 2.5, 2.4), (0.01, 0.01, 0.01), (1.6, 1.6, 0.07))
        turbid = WaterOptics((3.0, 2.5, 2.4), (0.01, 0.01, 0.01), (1.6, 1.6, 1.6))
        relief = SedimentRelief(Polygon())
        inputs = {"sediment": relief, "seed": 73}
        ((_, bright),) = inferred_beds(source, (body,), extent, optics={key: clear}, **inputs)
        ((_, dark),) = inferred_beds(source, (body,), extent, optics={key: turbid}, **inputs)
        ((_, overlap),) = inferred_beds(
            source, (body,), box(-21, -12, 10, 16), optics={key: turbid}, **inputs,
        )
        self.assertLess(len(dark[1]), 0.55 * len(bright[1]))
        xp, yp = np.meshgrid(np.linspace(-2.0, -0.3, 15), np.linspace(-11.5, 11.5, 31))
        near = np.column_stack((xp.ravel(), yp.ravel()))
        bright_support, dark_support, overlap_support = map(
            indexed_surface_elevations, (bright, dark, overlap)
        )
        np.testing.assert_allclose(bright_support(near), dark_support(near), atol=1e-9)
        np.testing.assert_allclose(dark_support(near), overlap_support(near), atol=1e-9)
        far = np.column_stack((np.full(31, -17.0), np.linspace(-11.5, 11.5, 31)))
        np.testing.assert_allclose(dark_support(far), overlap_support(far), atol=1e-9)
        self.assertTrue(np.isfinite(dark_support(np.concatenate((near, far)))).all())

    def test_inferred_bed_covers_water_without_treating_tile_edge_as_bank(self):
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        footprint = box(-24, -12, 24, 12).difference(box(-10, -2, -6, 2))
        body = WaterBody(footprint, 0.0, water_class="pond")
        extent = box(-20, -12, 20, 12)
        _, vertices, faces = next(inferred_bed_surfaces(source, (body,), extent))
        triangles = shapely.polygons(vertices[faces, :2])
        self.assertAlmostEqual(
            float(shapely.area(triangles).sum()), footprint.intersection(extent).area
        )
        self.assertTrue(
            shapely.union_all(triangles).equals(footprint.intersection(extent))
        )
        xy = vertices[:, :2]
        depth = body.heights(source, xy) - vertices[:, 2]
        self.assertTrue(np.all(depth >= 0))
        real_bank = np.isclose(np.abs(xy[:, 1]), 12)
        np.testing.assert_allclose(depth[real_bank], 0, atol=1e-8)
        seam = np.isclose(xy[:, 0], 20) & np.isclose(xy[:, 1], 0)
        np.testing.assert_allclose(depth[seam], 1.2, atol=1e-8)
        self.assertTrue(seam.any())

    def test_indexed_camera_contact_preserves_rims_holes_and_stage_priority(self):
        source = SimpleNamespace(lat=0., lon=0., metres=metres_at(0.), datum=0.)
        first = WaterBody(box(-8, -8, 8, 8).difference(box(-2, -2, 2, 2)), 3.)
        second = WaterBody(box(4, -12, 16, 8), 3.)
        high = WaterBody(box(8, 0, 9, 1), 5.)
        bodies = (first, second, high)
        for xy, expected in (
            ((0., 0.), None), ((17., 0.), None), ((2., 0.), first),
            ((6., 0.), first), ((8., 0.), high), ((10., 0.), second),
        ):
            # Force the opposite traversal order, including both equal-height bodies.
            index = SimpleNamespace(query=lambda point: np.array([2, 1, 0]))
            hit = water_contact(source, bodies, xy, index=index)
            self.assertIs(hit[1] if hit else None, expected)
            self.assertEqual(hit, water_contact(source, bodies, xy))

    def test_camera_contact_and_water_clarity_use_the_mapped_body(self):
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        pond = WaterBody(
            box(-10, -10, 10, 10), 3.0, water_class="pond", source_id="6408131"
        )
        self.assertEqual(water_contact(source, (pond,), (0, 0)), (3.0, pond))
        self.assertIsNone(water_contact(source, (pond,), (20, 0)))
        profiles = optics_profiles(
            [{"water_class": "pond", "source_id": "6408131", "secchi_depth_m": 4.7}]
        )
        clear = body_optics(pond, profiles)
        self.assertAlmostEqual(clear.extinction[1], 1.7 / 4.7)
        self.assertTrue(
            np.all(np.asarray(clear.extinction) < DEFAULT_OPTICS.extinction)
        )
        self.assertIs(
            body_optics(WaterBody(pond.footprint, 3.0), profiles), DEFAULT_OPTICS
        )

    def test_bed_resolves_depth_when_a_stream_fits_inside_one_grid_column(self):
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        body = WaterBody(box(1, -20, 2, 20), 0.0, water_class="river")
        extent = box(-12, -12, 12, 12)
        _, vertices, faces = next(inferred_bed_surfaces(source, (body,), extent))
        depth = body.heights(source, vertices[:, :2]) - vertices[:, 2]
        self.assertAlmostEqual(float(depth.max()), 0.21)
        self.assertTrue((np.ptp(depth[faces], axis=1) > 0).all())

    def test_bed_continues_across_tiles_with_shore_outside_bank_grading_reach(self):
        source = SimpleNamespace(
            lat=0.0, lon=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        bodies = (WaterBody(box(-120, -120, 20, 120), 0.0),)
        west = box(-32, -12, 0, 12)
        east = box(0, -12, 32, 12)
        for extent in (west, east):
            _, vertices, _ = next(inferred_bed_surfaces(source, bodies, extent))
            seam = vertices[np.isclose(vertices[:, 0], 0)]
            self.assertGreater(len(seam), 0)
            level = bodies[0].heights(source, seam[:, :2])
            np.testing.assert_allclose(level - seam[:, 2], 6, atol=1e-8)

    def test_coarse_bed_keeps_its_planes_at_crops_and_recentered_views(self):
        metres = np.full(2, 111000.0)
        origin = SimpleNamespace(lon=0.0, lat=0.0, datum=100.0, metres=metres)
        delta = np.array([1.73, -2.46])
        lon, lat = delta / metres
        recentred = SimpleNamespace(lon=lon, lat=lat, datum=99.0, metres=metres)
        bank = Polygon([(-13, -12), (30, -14), (39, 1), (26, 22), (-5, 25), (-23, 9)])
        body = WaterBody(bank, 1.8, water_class="river")
        b = replace(body, footprint=shapely.transform(bank, lambda xy: xy - delta), level=2.8)
        extent = box(-10.2, -9.1, 21.9, 20.4)
        crop = shapely.transform(extent, lambda xy: xy - delta)
        ((_, full),) = inferred_beds(origin, (body,), box(-17, -15, 29, 26))
        ((_, submesh),) = inferred_beds(recentred, (b,), crop)

        x, y = np.meshgrid(np.arange(-10, 21.75, 0.25), np.arange(-9, 20.25, 0.25))
        xy = np.column_stack((x.ravel(), y.ravel()))
        xy = xy[shapely.contains_xy(bank, *xy.T)]
        before = indexed_surface_elevations(full)(xy) + origin.datum
        after = indexed_surface_elevations(submesh)(xy - delta) + recentred.datum
        self.assertTrue(np.isfinite(after).all())
        np.testing.assert_allclose(after, before, atol=2e-5, rtol=0)
        vertices, faces = submesh
        area = shapely.area(shapely.polygons(vertices[faces, :2])).sum()
        self.assertAlmostEqual(float(area), b.footprint.intersection(crop).area)

    def test_retained_shore_uses_dry_ground_and_ties_into_the_natural_bank(self):
        source = SimpleNamespace(
            lon=16.4,
            lat=48.2,
            metres=np.array([74300, 111180]),
            datum=160,
            height=lambda xy: np.full(len(xy), 2.5),
        )
        control = RiverControl.from_recipe(
            {
                "water_class": "river",
                "water_id": 4,
                "plateaus_model_m": [161.0, 158.0],
                "retaining_limits_m": [-10, 12],
                "section_lon_lat": [[16.3998, 48.2], [16.4002, 48.2]],
                "downstream_centerline_lon_lat": [[16.4, 48.2], [16.4, 48.19]],
                "station_km_and_adria_m": [[0.58, 157.9], [1.58, 157.5]],
            }
        )
        water = (WaterBody(box(-8, -35, 8, 35), -2.0, control=control),)
        extent = box(-30, -25, 30, 25)
        road = box(8, -3, 14, -1)
        shore = shore_grade(water, extent, road)
        sites = np.array([[8, 0, 0], [8, -20, 0], [9, -2, 4]])
        expected = water[0].heights(source, sites[:, :2])[1]
        np.testing.assert_allclose(shore.heights(source, sites), [2.5, expected, 4])

        regional = shore_grade(
            water, extent, road, retaining_height=lambda xy: np.full(len(xy), 3.5)
        )
        no_local_dem = SimpleNamespace(
            lon=source.lon, lat=source.lat, metres=source.metres, datum=source.datum
        )
        np.testing.assert_allclose(
            regional.deform(no_local_dem, sites)[:, 2], [3.5, expected, 4]
        )

        wet = np.array([[[8.0, -0.5, 0], [8.0, 0.0, 0]]])
        dry = np.array([[[8.0, 0.0, 3.8], [8.0, -0.5, 4.2]]])
        meshes = MeshBuffers()
        shore_walls(meshes, "ground", source, shore, wet, dry_banks=dry)
        wall_points, faces = meshes["retaining wall"]
        wall_points = np.asarray(wall_points)
        base = water[0].heights(source, dry[0, :, :2]) - 0.005
        for top, level in zip(dry[0], base, strict=True):
            z = wall_points[np.all(wall_points[:, :2] == top[:2], axis=1), 2]
            self.assertAlmostEqual(z.max(), top[2])
            self.assertAlmostEqual(z.min(), level)
        self.assertGreater(len(faces), 2)

    def test_line_fragments_do_not_disable_paved_shore_protection(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        water = (WaterBody(box(-40, -20, 0, 20), 0.0),)
        extent = box(-35, -15, 20, 15)
        road = box(7, -2, 14, 2)
        fragment = LineString([(2, 6), (9, 8)])
        mixed = shore_grade(water, extent, GeometryCollection([road, fragment]))
        paved = shore_grade(water, extent, road)
        sites = np.array([[6.99, 0, 3], [7, 0, 3], [7.01, 0, 3], [5.5, 7, 3]])
        z = mixed.heights(source, sites)
        np.testing.assert_allclose(z, paved.heights(source, sites))
        self.assertLess(abs(z[0] - z[1]), 0.001)
        self.assertEqual(z[2], 3)
        self.assertLess(z[3], 2)

    def test_oblique_bank_survives_clipping_at_a_patch_boundary(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        footprint = Polygon([(-80, -80), (80, -23), (80, 60), (-80, 97)])
        water = (WaterBody(footprint, 0.0),)
        near = shore_grade(water, box(-50, -80, 17.8, 80), Polygon())
        far = shore_grade(water, box(17.8, -80, 77, 80), Polygon())
        ground = np.array([[17.8, -48.0, 3.0]])
        a = near.heights(source, ground)
        b = far.heights(source, ground)
        self.assertLess(a[0], 1.0)
        np.testing.assert_allclose(a, b, atol=2e-6)

    def test_neighboring_grade_preserves_paved_contact_at_its_boundary(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        water = (WaterBody(box(-40, -60, 0, 60), 0.0),)
        near = shore_grade(water, box(-30, -30, 30, 0), box(4, -5, 9, 0))
        seam = LineString([(-30, 0), (30, 0)])
        far = shore_grade(
            water, box(-30, 0, 30, 30), Polygon(), neighbor=(near.protection, seam)
        )
        plain = shore_grade(water, box(-30, 0, 30, 30), Polygon())
        at_seam = np.array([[6.0, 0.0, 3.0]])
        np.testing.assert_allclose(
            far.heights(source, at_seam), near.heights(source, at_seam)
        )
        beyond = np.array([[6.0, SHORE_REACH_M + 1, 3.0]])
        np.testing.assert_allclose(
            far.heights(source, beyond), plain.heights(source, beyond)
        )

    def test_one_reach_shares_a_level_across_the_mesh_boundary(self):
        local = box(-250, -250, 250, 250)
        regional = box(250, -250, 750, 250)
        tags = {"class": "river", "id": 4}
        features = [
            ("water", box(50, -60, 300, 50), tags),
            ("water", box(200, -60, 550, 50), tags),
        ]
        samples = np.array([[100, 0], [200, 0]])
        height = lambda xy: np.full(len(xy), 2.0)
        far = lambda xy: np.full(len(xy), 6.0)
        bodies = tuple(water_bodies(features, local, samples, height, far))
        self.assertEqual(len(bodies), 1)
        self.assertEqual(bodies[0].level, 2.0)
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        ((body, left),) = clipped_water(bodies, local)
        ((_, right),) = clipped_water(bodies, regional)
        a, b = body.mesh(source, left), body.mesh(source, right)
        for y in np.linspace(-58, 48, 19):
            here = support_height(a, (249.98, y)).max()
            there = support_height(b, (250.02, y)).max()
            self.assertLess(abs(here - there), 0.0001)

    def test_bank_stations_refine_the_same_water_surface_used_for_clearance(self):
        source = SimpleNamespace(
            lon=16.4, lat=48.2, metres=np.array([74300, 111180]), datum=160
        )
        footprint = box(-65, -51, 65, 51)
        body = WaterBody(footprint, 2.0)
        rim = np.array([[-65, -4], [-65 - 5e-7, 2], [-4, 51], [4, 51 - 5e-7]])
        stations = shapely.MultiPoint([*rim, (0, 0)])
        base = Mesh(*body.mesh(source, footprint))
        refined = Mesh(*body.mesh(source, footprint, bank_stations=stations))

        for point in rim:
            self.assertTrue(np.any(np.all(refined.vertices[:, :2] == point, axis=1)))
        self.assertGreater(len(refined.triangles), len(base.triangles))
        self.assertFalse(np.any(np.all(refined.vertices[:, :2] == 0, axis=1)))
        a, b, c = refined.vertices[refined.triangles, :2].transpose(1, 0, 2)
        u, v = b - a, c - a
        self.assertGreater((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).min(), 0)
        xyz, first, second = surface_overlay(base, refined, footprint)
        np.testing.assert_allclose(
            face_height(base, first, xyz),
            face_height(refined, second, xyz),
            atol=1e-9,
            rtol=0,
        )

    def test_remote_levels_batch_samples_without_combining_basins(self):
        # Multiple detached parts may share one source ID. A narrow rim
        # contains no grid centre and needs its own representative point.
        features = [
            ("water", box(x, 0, x + 1, 1), {"class": "lake", "id": 1})
            for x in range(0, 520, 2)
        ]
        rim = box(600, 0, 601, 1) - box(600.001, .001, 600.999, .999)
        features.append(("water", rim, {"class": "pond", "id": 2}))
        features.append(("water", box(700, 0, 701, 1), {"class": "lake", "id": 3}))
        fixed = [{"water_class": "lake", "source_id": "3", "level_m": 82.}]
        calls = []

        def regional(xy):
            calls.append(xy)
            x, y = xy.T
            # Partial coverage inside and outside the local window and one
            # completely missing remote footprint.
            return np.where((x < .5) | ((x > 2) & (x < 3)) | ((x > 4) & (x < 4.5)), np.nan, x + y)

        def solve(batch):
            return list(water_bodies(
                features, box(-1, -1, 1, 2), np.array([[.5, .5]]),
                lambda xy: np.full(len(xy), -2.), regional,
                source=SimpleNamespace(datum=40.), still_water_levels=fixed,
                batch_regional=batch,
            ))

        expected = solve(False)
        calls.clear()
        actual = solve(True)
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 261)
        self.assertEqual(len(calls), 4)
        self.assertLessEqual(max(map(len, calls)), 128 * 24 * 24)
        self.assertTrue(all((xy[:, 0] < 700).all() for xy in calls))
        self.assertIn(-2., [body.level for body in actual])
        self.assertIn(42., [body.level for body in actual])
        self.assertEqual(sum(np.count_nonzero(xy[:, 0] >= 600) for xy in calls), 1)

    def test_still_water_level_uses_the_mapped_footprint_across_crops(self):
        basin = box(-40, -25, 40, 25)
        features = [("water", basin, {"class": "lake", "id": 1})]
        west = box(-60, -30, 0, 30)
        east = box(0, -30, 60, 30)
        height = lambda xy: np.where(xy[:, 0] < 0, 3.0, 7.0)
        missing_east = lambda xy: np.where(xy[:, 0] < 0, 3.0, np.nan)
        west_samples, east_samples = np.array([[-20, 0]]), np.array([[20, 0]])

        (a,) = water_bodies(features, west, west_samples, height, height)
        (b,) = water_bodies(features, east, east_samples, height, height)
        self.assertEqual(a.level, 5.0)
        self.assertEqual(b.level, a.level)
        self.assertTrue(a.footprint.equals(basin))

        (local,) = water_bodies(features, east, east_samples, height, missing_east)
        self.assertEqual(local.level, 7.0)

    def test_uniform_river_stage_uses_complete_coarse_coverage_across_crops(self):
        river = box(-40, -25, 40, 25)
        features = [("water", river, {"class": "river", "id": 1})]
        west = box(-60, -30, 0, 30)
        east = box(0, -30, 60, 30)
        terrain = lambda xy: np.where(xy[:, 0] < 0, 3.0, 7.0)
        missing_west = lambda xy: np.where(xy[:, 0] < 0, np.nan, 7.0)
        for view, sample in ((west, [-20, 0]), (east, [20, 0])):
            (body,) = water_bodies(
                features, view, np.array([sample]), terrain, coarse_height=terrain
            )
            self.assertEqual(body.level, 5.0)
            self.assertTrue(body.footprint.equals(river))
        (partial_body,) = water_bodies(
            features, east, np.array([[20, 0]]), terrain, coarse_height=missing_west
        )
        self.assertEqual(partial_body.level, 7.0)

    def test_fixed_lake_level_precedes_inlet_fit_and_replays_across_crops(self):
        basin = box(0, -30, 60, 30)
        features = [
            ("water", box(-60, -4, 0, 4), {"class": "river", "id": 1}),
            ("water", basin, {"class": "lake", "id": 2}),
            ("waterway", LineString([(-55, 0), (0, 0)]), {"class": "river", "id": 3}),
            ("waterway", LineString([(0, 0), (50, 0)]), {"class": "river", "id": 3}),
        ]
        levels = ({"water_class": "lake", "source_id": "2", "level_m": 62.25},)
        seam = np.array([[0, -4], [0, 0], [0, 4]])
        for datum, extent in ((60.0, box(-65, -35, 12, 35)), (65.0, box(12, -35, 65, 35))):
            source = SimpleNamespace(lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=datum)
            samples = np.array([[-3.0, 0], [30.0, 0]])
            height = lambda xy, datum=datum: np.where(xy[:, 0] < 0, 69.0, 60.0) - datum
            solved = {
                b.water_class: b for b in water_bodies(
                    features, extent, samples, height, height, source=source,
                    still_water_levels=levels,
                )
            }
            lake, river = solved["lake"], solved["river"]
            self.assertTrue(lake.footprint.equals(basin))
            self.assertEqual(lake.level + datum, 62.25)
            self.assertIsNotNone(river.profile)
            np.testing.assert_allclose(river.heights(source, seam), lake.heights(source, seam))

    def test_fixed_ocean_level_replays_in_different_source_datums(self):
        footprint = box(-40, -30, 40, 30)
        features = (("water", footprint, {"class": "ocean", "id": 1}),)
        levels = ({"water_class": "ocean", "source_id": "1", "level_m": 0},)
        for datum, x, local_m in ((25., -20., 0.), (80., 20., 1.5)):
            source = SimpleNamespace(datum=datum)
            (coast,) = water_bodies(
                features, box(x - 15, -25, x + 15, 25), np.array([[x, 0]]),
                lambda xy, level=local_m - datum: np.full(len(xy), level), source=source,
                still_water_levels=levels,
            )
            self.assertEqual(coast.level + datum, 0)
            self.assertTrue(coast.footprint.equals_exact(footprint, 0))

    def test_touching_mapped_reaches_keep_independent_levels(self):
        features = [
            ("water", box(0, 0, 10, 15), {"class": "river", "id": 1}),
            ("water", box(10, 0, 20, 15), {"class": "river", "id": 2}),
            ("water", box(0, 20, 10, 35), {"class": "river", "id": 1}),
            ("water", box(8, 3, 12, 12), {"class": "river", "id": 3}),
        ]
        domain = box(-1, -1, 21, 36)
        samples = np.array([[5, 6], [15, 6], [5, 26]])
        height = lambda xy: np.where(xy[:, 1] > 20, 8, np.where(xy[:, 0] < 10, 4, 1))
        bodies = tuple(water_bodies(features, domain, samples, height, height))
        self.assertEqual(len(bodies), 3)
        for x, y, level in [(9, 7, 4), (11, 7, 1), (5, 26, 8)]:
            self.assertEqual(
                [b.level for b in bodies if b.footprint.contains(Point(x, y))], [level]
            )

    def test_open_river_inlet_has_a_shared_shore_level(self):
        features = [
            ("water", box(-60, -4, 0, 4), {"class": "river", "id": 1}),
            ("water", box(0, -30, 60, 30), {"class": "lake", "id": 2}),
        ]
        tags = {"class": "river", "id": 3}
        west = LineString([(-55, 0), (0, 0)])
        east = LineString([(0, 0), (50, 0)])
        source = SimpleNamespace(
            lon=0.0, lat=0.0, metres=np.full(2, 111000.0), datum=0.0
        )
        samples = np.array([[-3, 0], [3, 0]])
        height = lambda xy: np.where(xy[:, 0] < 0, 6.0, 1.0)
        domain = box(-65, -35, 65, 35)

        def plan(lines):
            bodies = water_bodies(
                iter(features + lines), domain, samples, height, source=source
            )
            return {body.water_class: body for body in bodies}

        open_water = [("waterway", west, tags), ("waterway", east, tags)]
        solved = plan(open_water)
        river, lake = solved["river"], solved["lake"]
        seam = np.array([[0, -4], [0, 0], [0, 4]])
        np.testing.assert_allclose(
            river.heights(source, seam), lake.heights(source, seam)
        )
        upstream = river.heights(source, np.array([[-50, 0]]))[0]
        self.assertGreater(upstream, 1.0)
        self.assertLess(upstream, 1.051)
        river_surface = river.mesh(source, river.footprint)
        lake_surface = lake.mesh(source, lake.footprint)
        self.assertLess(
            abs(
                support_height(river_surface, (-0.02, 0)).max()
                - support_height(lake_surface, (0.02, 0)).max()
            ),
            0.001,
        )

        gated = (*open_water, ("landuse", box(-11, -4, -9, 4), {"class": "dam"}))
        reversed_way = [("waterway", LineString([(50, 0), (-55, 0)]), tags)]
        buried = [
            ("waterway", LineString([(-55, 0), (50, 0)]), tags | {"brunnel": "tunnel"})
        ]
        lock = [("waterway", LineString([(-55, 0), (50, 0)]), tags | {"lock": "yes"})]
        for lines in (open_water[:1], gated, reversed_way, buried, lock):
            separate = plan(list(lines))
            self.assertIsNone(separate["river"].profile)
            self.assertEqual(separate["river"].level, 6.0)
            self.assertEqual(separate["lake"].level, 1.0)
