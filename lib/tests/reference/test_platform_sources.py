import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.rail_station import surface_platform_index
from outshine.architecture.transport.platform_sources import (
    join_platform_outlines,
    platform_ground_parts,
    resolve_platform_levels,
)
from outshine.terrain.ground_surface import at_grade_width


def tracks(layer):
    tags = {"class": "rail", "subclass": "rail"}
    if layer:
        tags.update(layer=layer, brunnel="tunnel")
    lines = [((-60, y), (60, y)) for y in (-5, 5)]
    return "transportation", shapely.MultiLineString(lines), tags


class PlatformSourcesTest(unittest.TestCase):
    def test_buffered_tile_halves_close_an_island_and_keep_its_access_line(self):
        left = [(110, 40), (50, 40), (50, 60), (110, 60)]
        right = [(-10, 40), (50, 40), (50, 60), (-10, 60)]
        access = [(20, 50), (50, 50)]

        def layer(lines):
            return {
                "extent": 100,
                "features": [
                    {
                        "id": self.tags["id"],
                        "properties": self.tags,
                        "geometry": {"type": "MultiLineString", "coordinates": lines},
                    }
                ],
            }

        tiles = {(2, 1, 1): layer([left, access]), (2, 2, 1): layer([right])}
        features = [
            ("transportation", shapely.MultiLineString(lines), self.tags)
            for lines in ([left, access], [right])
        ]
        joined = join_platform_outlines(
            features, tiles, lambda x, y: np.column_stack((x, y))
        )
        [(name, geometry, tags)] = joined
        self.assertEqual((name, tags), ("transportation", self.tags))
        island, path = platform_ground_parts(geometry)
        self.assertEqual(island.geom_type, "Polygon")
        self.assertEqual(path.geom_type, "LineString")
        self.assertTrue(island.touches(path))

    def setUp(self):
        self.island = shapely.box(-50, -3, 50, 3)
        self.tags = {"class": "path", "subclass": "platform", "id": 45}
        self.platform = ("transportation", self.island, self.tags)

    def test_tunnel_platform_is_kept_off_the_street(self):
        crossing = (
            "transportation",
            shapely.LineString([(-60, 0), (60, 0)]),
            {"class": "transit", "subclass": "tram"},
        )
        for outline in (self.island, shapely.LineString(self.island.exterior)):
            features = [("transportation", outline, self.tags), tracks(-3), crossing]
            resolved = resolve_platform_levels(features)
            self.assertEqual(
                resolved[0][2], self.tags | {"layer": -3, "brunnel": "tunnel"}
            )
            self.assertNotIn("layer", self.tags)
            self.assertIsNone(at_grade_width(resolved[0][2]))
            self.assertEqual(len(surface_platform_index(resolved).geometries), 0)
            self.assertEqual(resolve_platform_levels(resolved), resolved)

    def test_surface_platform_over_crossing_tunnel(self):
        name, _, tags = tracks(-2)
        crossing = name, shapely.LineString([(0, -50), (0, 50)]), tags
        resolved = resolve_platform_levels([self.platform, crossing, tracks(0)])
        self.assertEqual(len(surface_platform_index(resolved).geometries), 1)

    def test_ambiguous_levels_and_duplicate_edges_do_not_decide(self):
        name, _, tags = tracks(-2)
        side = name, shapely.LineString([(-60, 5), (60, 5)]), tags
        for nearby in ((tracks(-2), tracks(0)), (tracks(-2), tracks(-3)), (side, side)):
            features = [self.platform, *nearby]
            self.assertEqual(resolve_platform_levels(features), features)

    def test_explicit_location_and_open_access_are_preserved(self):
        for key, value in (
            ("level", 0),
            ("layer", 1),
            ("location", "surface"),
            ("brunnel", "bridge"),
        ):
            features = [
                ("transportation", self.island, self.tags | {key: value}),
                tracks(-2),
            ]
            self.assertEqual(resolve_platform_levels(features), features)
        mixed = shapely.MultiLineString([self.island.exterior, [(50, 0), (55, 0)]])
        features = [("transportation", mixed, self.tags), tracks(-2)]
        self.assertEqual(resolve_platform_levels(features), features)

    def test_disconnected_rings_need_the_same_layer(self):
        other = shapely.box(-50, 17, 50, 23)
        rings = shapely.MultiLineString([self.island.exterior, other.exterior])
        name, _, tags = tracks(-3)
        second = shapely.MultiLineString([((-60, y), (60, y)) for y in (15, 25)])
        features = [(name, rings, self.tags), tracks(-2), (name, second, tags)]
        self.assertEqual(resolve_platform_levels(features), features)
        features[-1] = name, second, tags | {"layer": -2}
        self.assertEqual(resolve_platform_levels(features)[0][2]["layer"], -2)
