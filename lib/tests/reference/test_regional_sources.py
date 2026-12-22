import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import shapely
from outshine.geometry.geodesy import metres_at
from outshine.sources.tiles import covering_tiles, tile_geography
from outshine.sources.vector_geometry import metric_tile_features, tile_shapes
from outshine.vegetation.canopy_light import CanopyLight, StandGroundLight
from outshine.vegetation.landscape_cover import open_ground_optics
from outshine.vegetation.open_ground import OpenGroundHabitat
from outshine.world import regional
from outshine.world.rail_tunnel_elevation import load_elevation_samples
from outshine.world.sources import LocalScene
from shapely.geometry import LineString, MultiLineString, Polygon, box, mapping, shape


class RegionalSourcesTest(unittest.TestCase):
    def test_mixed_tile_shapes_keep_holes_open_rings_and_part_order(self):
        shell = [(0, 0), (70, 0), (70, 70), (0, 70)]
        hole = [(1, 1), (1, 6), (6, 6), (1, 1)]
        second = [(110, 10), (150, 10), (120, 50)]
        raw = [
            {"type": "MultiPolygon", "coordinates": [[shell, hole], [second]]},
            {"type": "LineString", "coordinates": shell},
            {"type": "Polygon", "coordinates": [second]},
            {"type": "MultiLineString", "coordinates": [second, shell]},
            {"type": "Point", "coordinates": (-1, 3)},
            {"type": "Polygon", "coordinates": [shell, hole]},
            {"type": "MultiPolygon", "coordinates": [[second], [shell, hole]]},
        ]
        expected = [shape(item).wkb for item in raw]
        self.assertEqual(shapely.to_wkb(tile_shapes(raw)).tolist(), expected)
        self.assert_projected_shapes(raw)
        for empty in ({"type": "Polygon", "coordinates": []}, {"type": "Polygon", "coordinates": [[]]}):
            actual = tile_shapes([empty, *raw])
            self.assertEqual(shapely.to_wkb(actual).tolist(), [shape(empty).wkb, *expected])
            self.assert_projected_shapes([empty, *raw])

    def assert_projected_shapes(self, raw):
        def project(xy):
            return xy * [1.25, -3.0] + [-45, 21]

        expected = shapely.transform([shape(item) for item in raw], project)
        actual = tile_shapes(raw, project=project)
        np.testing.assert_array_equal(shapely.to_wkb(actual), shapely.to_wkb(expected))

    def test_projection_preserves_mixed_dimensions_and_empty_points(self):
        raw = [
            {"type": "Point", "coordinates": []},
            {"type": "LineString", "coordinates": [(0, 1), (2, 3)]},
            {"type": "Point", "coordinates": [2, 4, 6]},
            {"type": "LineString", "coordinates": [(0, 1, 2), (3, 4, 5)]},
            {"type": "Point", "coordinates": [8, 9]},
        ]
        self.assert_projected_shapes(raw)
        self.assertEqual(shapely.to_wkb(tile_shapes(raw)).tolist(), [shape(g).wkb for g in raw])

    def test_tile_projection_keeps_original_feature_identity_across_batches(self):
        features = [
            {"geometry": mapping(LineString([(i, 15), (i + 2, 0)])), "properties": {}}
            for i in range(513)
        ]
        nw, se = np.array([-1.2, 51.7]), np.array([2.5, 7.1])
        actual = list(metric_tile_features(features, 512, nw, se))
        for (line, original), feature in zip(actual, features, strict=True):
            self.assertIs(original, feature)
            expected = shapely.transform(shape(feature["geometry"]), lambda xy: nw + xy / 512 * (se - nw))
            self.assertEqual(line.wkb, expected.wkb)

    def test_building_foundations_see_both_fragments_from_either_side_of_a_tile_edge(
        self,
    ):
        scene = LocalScene.__new__(LocalScene)
        scene._radius = 30
        west, east = (14, 8192, 8191), (14, 8193, 8191)
        latitude, longitude = tile_geography(np.array([[4096, 2010]]), 4096, west)
        scene.lat, scene.lon = latitude[0], longitude[0]
        scene.metres = metres_at(scene.lat)
        tags = {"render_height": 12}
        vectors = {
            tile: {
                "building": {
                    "extent": 4096,
                    "features": [
                        {
                            "id": 41,
                            "properties": tags,
                            "geometry": mapping(geometry),
                        }
                    ],
                }
            }
            for tile, geometry in (
                (west, box(4070, 2000, 4106, 2020)),
                (east, box(-5, 2000, 29, 2020)),
            )
        }
        scene.road_terrain = SimpleNamespace(vectors=vectors)
        footprints = []
        for tile, view in ((west, box(-14, -4, -8, 4)), (east, box(10, -4, 14, 4))):
            scene.features = list(
                scene.metric_features({"tile": tile}, ("building",), vectors[tile])
            )
            [footprint] = scene.buildings_in(view)
            self.assertEqual(len(scene.building_observations(view)), 2)
            footprints.append(footprint)
        self.assertTrue(footprints[0].equals(footprints[1]))
        self.assertTrue(footprints[0].covers(box(-14, -4, 14, 4)))

    def test_regional_stems_match_overlay_across_built_and_wet_edges(self):
        source = SimpleNamespace(
            lat=48., lon=16., metres=metres_at(48.), datum=0., development_land_cover=True,
        )
        tile = covering_tiles(source.lat, source.lon, 10, 14)[0]
        extent = box(-140, -140, 140, 140)
        inputs = regional.StandSources(
            140, extent, [{"kind": "vector", "tile": tile, "url": str(tile)}],
            [
                ("water", box(-120, -40, 20, -20), {}),
                ("building", box(-100, -50, -50, 80), {}),
                ("transportation", LineString([(0, -140), (0, 140)]), {"class": "primary"}),
            ],
        )

        def stand():
            return regional.regional_stands(
                source, 277, inputs, woodland_prior=extent,
                woodland_openings=box(25, 25, 70, 70),
            ).woodland

        expected = stand()
        self.assertGreater(len(expected[0]), 10)
        source.development_land_cover = False
        with patch("outshine.vegetation.woodland_placement.habitat", side_effect=AssertionError):
            actual = stand()
        for rows, reference in zip(actual, expected, strict=True):
            np.testing.assert_array_equal(rows, reference)

    def test_complete_tiles_keep_canopy_and_light_fixed_across_view_origins(self):
        latitude = 64.5
        tiles = covering_tiles(latitude, 179.999, 670, 14)
        receipts = [{"kind": "vector", "tile": tile, "url": str(tile)} for tile in tiles]
        transport = SimpleNamespace(receipts=receipts, nearby={row["url"]: {} for row in receipts})
        ground = np.array([[179.999, latitude], [-179.999, latitude + 0.0003]])
        results = []

        def density(xy):
            return np.ones(len(xy))

        for longitude, origin_lat, draw_reach in (
            (179.999, latitude, 250.0), (-179.999, latitude + 0.002, 800.0),
        ):
            source = SimpleNamespace(
                lat=origin_lat, lon=longitude, metres=metres_at(origin_lat), datum=0.0,
                receipts=(), metric_features=lambda *_: (),
            )
            inputs = regional.stand_sources(source, transport, draw_reach, complete_tiles=True)
            self.assertGreater(inputs.reach, draw_reach)
            roots, marks = regional.regional_stands(
                source, 277, inputs, woodland_prior=inputs.extent,
                woodland_establishment=lambda xy, rank: rank < density(xy),
            ).woodland
            self.assertGreater(len(roots), 100)
            samples = ground - [source.lon, source.lat]
            samples[:, 0] = (samples[:, 0] + 180) % 360 - 180
            samples *= source.metres
            light = StandGroundLight(
                CanopyLight(((roots, 2.75 * marks[:, 2], 7.56 * marks[:, 2], 1.8),), frame=source),
                inputs.extent, density, 0.45,
            )
            actual = light(samples)
            np.testing.assert_allclose(actual, light.crowns(samples), atol=1e-12)
            self.assertTrue(np.all(actual < 1))
            floor = OpenGroundHabitat(
                source, lambda xy: np.full(len(xy), 110.0), Polygon(), 277, 7.0,
                canopy_light=light,
            )
            absolute_roots = roots / source.metres + [source.lon, source.lat]
            absolute_roots[:, 0] = (absolute_roots[:, 0] + 180) % 360 - 180
            results.append((marks, absolute_roots, actual, open_ground_optics(floor.sample(samples))))
        np.testing.assert_array_equal(results[0][0], results[1][0])
        for first, second in zip(results[0][1:], results[1][1:], strict=True):
            np.testing.assert_allclose(first, second, rtol=0, atol=1e-8)

    def test_regional_sources_keep_canopy_context_outside_the_view_sector(self):
        source = SimpleNamespace(lat=0.002, lon=0.002, metres=metres_at(0.002))
        back = (14, (1 << 13) - 1, 1 << 13)
        front = (14, 1 << 13, (1 << 13) - 1)
        place = {"heading_deg": 45}
        with (
            patch.object(regional, "covering_tiles", return_value=(front, back)),
            patch.object(regional, "acquire", side_effect=lambda spec, _cache, **_: spec),
        ):
            view = regional.regional_sources(source, place, "sample", None, 54)
            canopy = regional.regional_sources(source, place, "sample", None, 54, canopy_context_m=2700)
            pinned = regional.regional_sources(
                source, place, "sample", None, 54, canopy_context_m=2700,
                pins={spec[2]: "known" for spec in view},
            )
        self.assertNotIn(back, [tile for role, tile, _ in view if role == "vector"])
        self.assertIn(back, [tile for role, tile, _ in canopy if role == "vector"])
        self.assertEqual(pinned, view)

    @unittest.skipUnless(importlib.util.find_spec("mapbox_vector_tile"), "places extra required")
    def test_regional_water_keeps_controls_and_local_access_keeps_every_poi(self):
        import mapbox_vector_tile

        source = LocalScene.__new__(LocalScene)
        source.dry_intermittent_ids = frozenset()
        tags = [{"class": "shop"}, {"lock": True}, {"barrier": "dam"}, {"waterway": "weir"}]
        data = mapbox_vector_tile.encode({
            "name": "poi",
            "features": [
                {"id": i, "properties": props, "geometry": {"type": "Point", "coordinates": [i, 23]}}
                for i, props in enumerate(tags)
            ],
        })
        with patch("outshine.sources.tiles.receipt_bytes", return_value=data):
            row = {"kind": "vector"}
            local = source.vector_layers(row)["poi"]["features"]
            water = source.vector_layers(row, water_controls_only=True)["poi"]["features"]
        self.assertEqual([item["properties"] for item in local], tags)
        self.assertEqual(water, local[1:])

    def test_regional_fit_shares_only_matching_surveyed_layers(self):
        source = LocalScene.__new__(LocalScene)
        source.dry_intermittent_ids = frozenset()
        surveyed = {"transportation": {"features": [{"id": 7}]}, "building": {"features": []}}
        source._regional_road_layers = {("tile", "a"): surveyed}
        waterway = {"waterway": {"features": []}}
        with patch("outshine.world.sources.decode_vector", return_value=waterway) as decode:
            for url, digest in (("other", "a"), ("tile", "changed")):
                row = {"url": url, "sha256": digest}
                self.assertEqual(source.vector_layers(row, water_controls_only=True), waterway)
                self.assertIn("transportation", decode.call_args.kwargs["layers"])
            row = {"url": "tile", "sha256": "a"}
            self.assertEqual(source.vector_layers(row), waterway)
            self.assertEqual(source.vector_layers(row, water_controls_only=True), surveyed | waterway)
            self.assertEqual(decode.call_args.kwargs["layers"], ("waterway", "landuse", "poi"))
            self.assertFalse(source._regional_road_layers)

    def test_stands_only_reuse_water_layers_from_the_same_tile_and_payload(self):
        receipt = {"tile": (14, 8192, 8192), "url": "tile", "kind": "vector", "sha256": "a"}
        seen = []

        def features(row, names, data):
            seen.append(data)
            return ()

        source = SimpleNamespace(development_land_cover=False, receipts=(), metric_features=features)
        transport = regional.RegionalTransport([receipt], None, {}, [], [], set(), Polygon())
        control = {"landuse": {"features": [{"properties": {"class": "dam"}}]}}
        original = control | {"water": {"features": []}, "waterway": {"features": []}}
        transport.water_layers["tile", "a"] = original
        built = {"building": {"features": []}}
        with (
            patch.object(regional, "tile_rect", return_value=np.array([[0., 0.], [50., -50.]])),
            patch.object(regional, "decode_vector", return_value=built) as decode,
        ):
            regional.stand_sources(source, transport, 100)
            decode.assert_called_once_with(
                receipt, layers=("building", "transportation"), compact_paths=True, packed_polygons=("building",),
            )
            self.assertEqual(seen[-1], original | built)
            self.assertEqual(transport.surface_layers["a"], control | built)
            self.assertFalse(transport.water_layers)
            for url, digest in (("other", "a"), ("tile", "changed")):
                transport.water_layers["tile", "a"] = original
                receipt.update(url=url, sha256=digest)
                regional.stand_sources(source, transport, 100)
                self.assertIn("waterway", decode.call_args.kwargs["layers"])
                self.assertEqual(seen[-1], built)

    def test_distant_mesh_consumes_matching_stand_layers_once_and_reloads_changed_bytes(self):
        receipt = {"tile": (14, 8192, 8192), "url": "tile", "kind": "vector", "sha256": "first"}
        source = SimpleNamespace(
            development_land_cover=False, receipts=(), metric_features=lambda *_: (),
        )
        transport = regional.RegionalTransport([receipt], None, {}, [], [], set(), Polygon())
        first = {"building": {"features": []}, "water": {"features": []}}
        changed = {"transportation": {"features": []}}
        tile = box(0, -50, 50, 0)

        def draw():
            list(regional.regional_meshes(source, transport, 100, 10, (), seed=7))

        with (
            patch.object(regional, "tile_rect", return_value=np.array([[0., 0.], [50., -50.]])),
            patch.object(regional, "decode_vector", return_value=first) as decode,
            patch.object(regional, "tile_surface", return_value=([], tile)) as surface,
            patch.object(regional, "join_regional_tiles", return_value=[]),
            patch.object(source, "vector_layers", create=True, return_value=changed) as reload,
        ):
            regional.stand_sources(source, transport, 100)
            self.assertNotIn("landcover", decode.call_args.kwargs["layers"])
            draw()
            reload.assert_not_called()
            self.assertEqual(surface.call_args.args[5], {"building": first["building"]})
            self.assertFalse(transport.surface_layers)
            regional.stand_sources(source, transport, 100)
            receipt["sha256"] = "second"
            draw()
            reload.assert_called_once_with(receipt, layers=regional.SURFACE_LAYERS)
            self.assertIs(surface.call_args.args[5], changed)

    def test_batched_projection_preserves_multipart_ids_and_layer_extents(self):
        source = LocalScene.__new__(LocalScene)
        source.lat, source.lon = 0., 179.999
        source.metres = metres_at(source.lat)
        source.dry_intermittent_ids = frozenset()
        receipt = {"tile": (14, 16383, 8191)}
        multi = MultiLineString([[(3000, 4), (4100, 9)], [(4100, 9), (4200, 11)]])
        roads = [
            {"geometry": mapping(multi), "properties": {"rank": i}, "id": i + 1}
            for i in range(513)
        ]
        data = {
            "transportation": {"features": roads, "extent": 4096},
            "building": {"features": [{"geometry": mapping(box(2, 3, 31, 67)), "properties": {}}], "extent": 256},
        }
        with patch.object(source, "metric", wraps=source.metric) as project:
            actual = list(source.metric_features(receipt, tuple(data), data))
            self.assertEqual(project.call_count, 4)
        self.assertEqual([tags["id"] for _, _, tags in actual[:-1]], list(range(1, 514)))
        self.assertTrue(all("id" not in road["properties"] for road in roads))
        for i, name in ((0, "transportation"), (256, "transportation"), (512, "transportation"), (513, "building")):
            layer = data[name]
            single = {name: layer | {"features": [layer["features"][i if i < 513 else 0]]}}
            expected, = source.metric_features(receipt, (name,), single)
            self.assertEqual(actual[i], expected)

    def test_ordinary_natural_cover_ignores_mapped_land_classes(self):
        scene = LocalScene.__new__(LocalScene)
        scene.dry_intermittent_ids = frozenset()
        water = {"features": []}
        building = {"features": []}
        ordinary = {"water": water, "building": building}
        dam = {"id": 7, "properties": {"class": "dam"}}
        farm = {"properties": {"class": "farmland"}}
        for index, feature in enumerate((dam, farm)):
            feature["geometry"] = {
                "type": "LineString", "coordinates": [(7, index), (12, index)]
            }
        landuse = {"extent": 4096, "features": [dam, farm]}
        meadow = farm | {"properties": {"class": "grass"}}
        classified = ordinary | {
            "landcover": {"extent": 4096, "features": [meadow]}, "landuse": landuse,
        }
        with patch("outshine.world.sources.decode_vector", return_value=classified) as decode:
            self.assertEqual(
                scene.vector_layers({}), ordinary | {"landuse": landuse | {"features": [dam]}}
            )
        self.assertNotIn("landcover", decode.call_args.kwargs["layers"])
        self.assertIn("landcover", classified)
        self.assertEqual(classified["landuse"]["features"], [dam, farm])
        receipt = {"tile": (14, 8192, 8192)}
        records = list(
            scene.metric_features(
                receipt, ("landcover", "landuse"), classified,
                project=lambda lon, lat: np.column_stack((lon, lat)),
            )
        )
        self.assertEqual([tags for _, _, tags in records], [{"class": "dam", "id": 7}])

    def test_rail_corridor_loads_only_its_dem_tiles_and_used_bilinear_neighbours(self):
        core = (12, 120, 150)
        lat, lon = tile_geography([[255.75, 145], [60, 200]], 256, core)
        elevation = SimpleNamespace(receipts={}, raster=lambda _: np.empty((256, 256)))
        requested = []

        def read(tile):
            requested.append(tile)
            return {"tile": tile}

        load_elevation_samples(elevation, lat, lon, read)
        load_elevation_samples(elevation, lat, lon, read)
        self.assertEqual(requested, [core, (12, 121, 150)])

    def test_rail_context_reads_only_declared_source_pins(self):
        scene = LocalScene.__new__(LocalScene)
        scene._snapshot, scene._cache = "sample", None
        scene._tunnel_receipts, scene.receipts = {}, []
        url = "https://tiles.openfreemap.org/planet/sample/14/21/20.pbf"
        scene._pins = {url: "known"}
        with patch(
            "outshine.world.sources.acquire", return_value={"sha256": "changed"}
        ) as read:
            self.assertIsNone(scene._tunnel_source("vector", (14, 22, 20)))
            read.assert_not_called()
            with self.assertRaisesRegex(ValueError, "Changed tunnel source"):
                scene._tunnel_source("vector", (14, 21, 20))
        self.assertFalse(scene.receipts)

    def test_local_sources_use_the_square_terrain_extent(self):
        scene = LocalScene.__new__(LocalScene)
        scene.features = []
        lake = box(7.5, 7.5, 9.5, 9.5)
        building = box(-9.5, -9.5, -8, -8)
        path = LineString([(-13, 9), (-8, 9)])
        outside = box(10.5, 7.5, 13, 9.5)
        with patch.object(
            scene,
            "metric_features",
            return_value=[
                ("water", lake, {"class": "lake"}),
                ("building", building, {}),
                ("transportation", path, {"class": "path"}),
                ("water", outside, {"class": "lake"}),
            ],
        ):
            scene.add_features({}, box(-10, -10, 10, 10))
        self.assertEqual(
            [name for name, _, _ in scene.features],
            ["water", "building", "transportation"],
        )

    def test_road_bridge_parts_keep_directed_ends_and_shared_source_id(self):
        scene = LocalScene.__new__(LocalScene)
        scene.features = []
        bridge = MultiLineString(
            [
                [(-15, 0), (0, 0)],
                [(0, 0), (15, 0)],
                [(6, 4), (-6, 4)],
                [(20, 3), (24, 3)],
            ]
        )
        tags = {
            "id": 19,
            "class": "secondary",
            "brunnel": "bridge",
            "layer": 1,
            "oneway": 1,
        }
        with patch.object(
            scene, "metric_features", return_value=[("transportation", bridge, tags)]
        ):
            scene.add_features({}, box(-10, -10, 10, 10))
        self.assertCountEqual(
            [(tuple(axis.coords), props) for _, axis, props in scene.features],
            [(((-15, 0), (0, 0), (15, 0)), tags), (((6, 4), (-6, 4)), tags)],
        )

    def test_skyline_uses_distinct_tiles_and_requires_their_pins(self):
        existing, skyline, behind = (14, 20, 20), (14, 21, 20), (14, 22, 20)
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        place = {"heading_deg": 90, "skyline_range_m": 16000}
        url = "https://tiles.openfreemap.org/planet/sample/14/21/20.pbf"
        bounds = {
            existing: np.array([[7000.0, 800.0], [8000.0, -800.0]]),
            skyline: np.array([[9000.0, 800.0], [10000.0, -800.0]]),
            behind: np.array([[-9000.0, 800.0], [-8000.0, -800.0]]),
        }
        region = [{"kind": "vector", "tile": list(existing), "url": "regional"}]
        with (
            patch.object(
                regional, "covering_tiles", return_value=[existing, skyline, behind]
            ),
            patch.object(regional, "tile_rect", side_effect=lambda _, t: bounds[t]),
            patch.object(regional, "acquire") as load,
        ):
            specs = regional.skyline_source_specs(source, place, "sample", 700, region)
            self.assertEqual([u for kind, _, u in specs if kind == "vector"], [url])
            with self.assertRaisesRegex(ValueError, "Unpinned skyline source"):
                regional.skyline_sources(source, place, "sample", None, 700, region, {})
            load.assert_not_called()

    def test_bridgehead_added_at_dem_border_loads_the_neighbour(self):
        tile = (14, 8, 11)
        vector = "https://tiles.openfreemap.org/planet/sample/14/8/11.pbf"
        existing = "https://tiles.mapterhorn.com/12/2/2.webp"
        adjacent = "https://tiles.mapterhorn.com/12/2/3.webp"
        pins = {url: str(i) for i, url in enumerate((vector, existing, adjacent))}
        source = SimpleNamespace(lon=0, lat=0, metres=np.ones(2))
        span = SimpleNamespace(origin=np.zeros(2), length=20, direction=np.ones(2))

        def receipt(request, _cache, *, fetch):
            kind, index, url = request
            return {"kind": kind, "tile": index, "url": url, "sha256": pins[url]}

        with (
            patch.object(regional, "covering_tiles", return_value=[tile]),
            patch.object(regional, "acquire", side_effect=receipt) as load,
        ):
            extra = regional.bridgehead_sources(
                source, [(None, span)], [{"url": existing}], "sample", None, pins
            )
        self.assertEqual(load.call_count, 2)
        self.assertEqual({r["url"] for r in extra}, {adjacent, vector})
