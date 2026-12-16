import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.buildings.platform_underpass import COVER_M, HEADROOM_M
from outshine.architecture.buildings.station_contacts import verified_portal_returns
from outshine.architecture.transport.bridges import cap_mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from outshine.world.view import support_height


def station(*, paired=True, two_platforms=True):
    tracks = tuple(shapely.LineString([(x, -43), (x, 43)]) for x in (-3, 3))
    enclosures = tuple(shapely.box(x - 1, -1, x + 1, 1) for x in (-3, 3))
    platforms = (shapely.box(-14, -35, -4.65, 35), shapely.box(4.65, -35, 14, 35))
    features = [
        *(("building", area, {"render_height": 5}) for area in enclosures),
        *(
            ("transportation", track, {"class": "rail", "subclass": "rail"})
            for track in tracks
        ),
        *(
            ("transportation", area, {"class": "path", "subclass": "platform"})
            for area in platforms[: 2 if two_platforms else 1]
        ),
        *(
            (
                "transportation",
                shapely.LineString(((x, 0), (x, side * 1.4))),
                {
                    "class": "path",
                    "subclass": "footway",
                    "indoor": 1,
                    "level": level,
                    "id": level + (100 if paired or x < 0 else 200),
                },
            )
            for x in (-3, 3)
            for side, level in ((-1, -2), (1, -1))
        ),
    ]
    return SimpleNamespace(
        surface_rail_lines=tracks,
        height=lambda xy: np.zeros(len(xy)),
        features=features,
    )


class PlatformUnderpassTest(unittest.TestCase):
    def assert_running_tracks(self, geometry):
        heads = indexed_surface_elevations(geometry["rail head"])
        for x in (-3.75, -2.25, 2.25, 3.75):
            ys = np.linspace(-4, 4, 161)
            self.assertTrue(np.isfinite(heads(np.c_[np.full(len(ys), x), ys])).all())

    def test_shared_passage_restores_two_tracks_and_joins_real_platforms(self):
        geometry = assemble(station(), 50)
        passage = geometry.architecture.platform_underpass
        self.assertIsNotNone(passage)
        self.assertNotIn("roof", geometry)
        self.assert_running_tracks(geometry)

        ceiling = geometry["bridge structural concrete"]
        ramp = geometry["station terrazzo"]
        for pt in shapely.line_interpolate_point(
            passage.axis, np.linspace(1, passage.axis.length - 1, 36)
        ):
            location = pt.coords[0]
            self.assertTrue(
                np.any(np.isclose(support_height(ramp, location), passage.floor))
            )
            levels = support_height(ceiling, location)
            self.assertTrue(np.any(np.isclose(levels, passage.floor + HEADROOM_M)))
            self.assertTrue(
                np.any(np.isclose(levels, passage.floor + HEADROOM_M + COVER_M))
            )

        for stair, portal in zip(passage.stairs, passage.portals, strict=True):
            self.assertEqual(stair.ports[0].elevation, passage.floor)
            self.assertTrue(
                verified_portal_returns(geometry["station wall panel"], stair, 0.1)
            )
            self.assertLess(
                shapely.LineString(stair.ports[0].edge).hausdorff_distance(
                    shapely.LineString(portal[0])
                ),
                2e-6,
            )
            for port in stair.ports:
                z = support_height(ramp, port.point)
                self.assertTrue(np.any(np.isclose(z, port.elevation, atol=2e-6)))
            self.assertTrue(geometry.support.transport_openings.covers(stair.footprint))
            core = shapely.Point(stair.ports[0].point).buffer(0.35)
            xyz, faces = cap_mesh(
                core, lambda xy: np.full(len(xy), passage.floor + 0.25)
            )
            portal_headroom = ClearanceCut(xyz[faces], 2.0)
            self.assertFalse(
                portal_headroom.intersects_surface(*geometry["station wall panel"])
            )

    def test_distant_platform_bend_does_not_rotate_access_stairs(self):
        straight = assemble(station(), 50).architecture.platform_underpass
        source = station()
        bend = shapely.Polygon([(4.65, -35), (14, -35), (18, 35), (9, 35), (4.65, 18)])
        source.features = [
            (kind, bend, tags)
            if tags.get("subclass") == "platform" and shape.centroid.x > 0
            else (kind, shape, tags)
            for kind, shape, tags in source.features
        ]
        curved = assemble(source, 50).architecture.platform_underpass
        for a, b in zip(straight.stairs, curved.stairs, strict=True):
            self.assertLess(a.footprint.hausdorff_distance(b.footprint), 1e-6)

    def test_missing_second_landing_preserves_tracks_without_dangling_stairs(self):
        geometry = assemble(station(two_platforms=False), 50)
        plan = geometry.architecture
        self.assertIsNone(plan.platform_underpass)
        self.assertEqual(len(plan.omitted_platform_access), 2)
        self.assertNotIn("roof", geometry)
        self.assert_running_tracks(geometry)

    def test_keeps_unrelated_enclosures_and_step_free_access(self):
        accessible = station()
        accessible.features.append(
            ("transportation", shapely.Point(-3, 0), {"subclass": "elevator"})
        )
        for source in (station(paired=False), accessible):
            geometry = assemble(source, 50)
            self.assertIsNone(geometry.architecture.platform_underpass)
            self.assertTrue(support_height(geometry["roof"], (-3, 0)).size)
            self.assertTrue(support_height(geometry["roof"], (3, 0)).size)
            self.assertFalse(geometry.architecture.omitted_platform_access)
            self.assertFalse(support_height(geometry["rail head"], (-2.25, 0)).size)
