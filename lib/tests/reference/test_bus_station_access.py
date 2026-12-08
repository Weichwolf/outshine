import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.station_enclosures import station_enclosure_aliases
from outshine.architecture.transport.boarding_lifts import _gallery
from outshine.architecture.transport.bus_station_access import plan_bus_concourses
from outshine.architecture.transport.bus_station_entry import (
    draw_bus_station_entry,
    plan_bus_station_entry,
)
from outshine.architecture.transport.bus_station_lighting import (
    StairPostLuminaire,
    station_luminaires,
)
from outshine.architecture.transport.pedestrian_apron import fit_pedestrian_apron
from outshine.architecture.transport.road_grade_contacts import surface_index
from outshine.architecture.transport.viaducts import Viaduct
from outshine.contracts import Mesh
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.palette import TUNNEL_LIGHT_LENS
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


def _walk(geometry, way, layer, subclass="footway"):
    return (
        "transportation",
        geometry,
        {
            "class": "path",
            "subclass": subclass,
            "id": way,
            "layer": layer,
        },
    )


def _station():
    deck = Viaduct(
        shapely.box(-25, -12, 25, 12),
        shapely.box(-25, -2, 25, 2),
        1,
        frozenset(),
        shapely.Polygon(),
        np.zeros(2),
        np.array([1.0, 0.0]),
        50.0,
        11.0,
        0.0,
        outline_id=10,
        carriageway_uses=frozenset({("busway", 1)}),
    )
    features = [
        _walk(shapely.box(-23, -10, -16, 10), 1, 2, "pedestrian"),
        _walk(shapely.LineString([(-19, -7), (-19, 7)]), 2, 2),
    ]
    for i, y in enumerate((-7, 7)):
        features += [
            _walk(shapely.LineString([(-19, y), (-1, y)]), 3 + i, 3, "steps"),
            _walk(shapely.LineString([(-1, y), (24, y)]), 5 + i, 3),
            ("poi", shapely.Point(15, y), {"class": "bus", "subclass": "bus_stop"}),
        ]
    return deck, SimpleNamespace(features=features, height=lambda xy: np.zeros(len(xy)))


class BusStationAccessTest(unittest.TestCase):
    def test_sloped_lift_gallery_stays_level_at_the_entry_and_turns(self):
        entry = SimpleNamespace(
            floor=SimpleNamespace(footprint=shapely.box(-4, -2, 0, 2), elevation=5)
        )
        axis = shapely.LineString([(-3, 0), (12, 0), (12, 9), (26, 9)])
        gallery, _ = _gallery(axis, entry, 4)
        sample = indexed_surface_elevations((gallery.vertices, gallery.triangles))
        np.testing.assert_allclose(sample([[0, -0.8], [0, 0], [0, 0.8]]), 5)
        for x, y in ((12, 0), (12, 9)):
            xy = np.array([[x, y], [x - 0.55, y + 0.50], [x + 0.55, y - 0.50]])
            height = sample(xy)
            self.assertTrue(np.isfinite(height).all())
            np.testing.assert_allclose(height, height[0], atol=1e-9)
        np.testing.assert_allclose(sample([[26, 8.20], [26, 9.80]]), 4)

    def test_station_reuses_only_the_evidenced_untyped_enclosure(self):
        deck, _ = _station()
        concourse = SimpleNamespace(
            footprint=shapely.box(-20, -8, -18, 8),
            upper_walks=(shapely.box(-19, -8, 23, -6), shapely.box(-19, 6, 23, 8)),
        )
        entry = SimpleNamespace(
            floor=SimpleNamespace(footprint=shapely.box(-21, -6, -17, 6), elevation=5)
        )
        form = SimpleNamespace(
            polygon=shapely.box(-24, -11, 24, 11),
            top=4.9,
            minimum_height=0,
            passages=(),
            station=None,
        )
        independent = SimpleNamespace(
            **(vars(form) | {"polygon": shapely.box(-24, -11, 24, 11.3)})
        )
        annex = SimpleNamespace(
            **(vars(form) | {"polygon": shapely.box(-33, -11, 24, 11)})
        )
        stations = [(deck, concourse, entry)]
        observations = [
            (
                "transportation",
                deck.footprint,
                {"class": "bridge", "layer": deck.outline_layer, "id": deck.outline_id},
            )
        ]
        tags = [{"id": 15}, {"id": 16, "building": "office"}, {"id": 17}]
        forms = (form, independent, annex)
        aliases = station_enclosure_aliases(forms, tags, stations, observations)
        (alias,) = aliases.values()
        self.assertEqual(alias.observation.source_id, "building:15")
        self.assertEqual(alias.covering, deck.footprint)
        self.assertEqual(station_enclosure_aliases(forms, tags, stations, []), {})

    def test_skewed_station_apron_welds_the_full_street_edge(self):
        xy = np.array([[1.6, -1], [4.0, -1], [4.0, 3.0], [1.6, 3.0]])
        sidewalk = Mesh(np.c_[xy, xy @ [0.035, 0.02]], np.array([[0, 1, 2], [0, 2, 3]]))
        height = indexed_surface_elevations((sidewalk.vertices, sidewalk.triangles))
        doorway = np.array([[0.0, 0.0], [0.0, 1.6]])
        street = np.array([[3.0, 0.0], [2.1, 1.6]])
        footprint = shapely.Polygon(np.vstack((doorway, street[::-1])))
        apron = fit_pedestrian_apron(
            footprint, doorway, street, 0.02, sidewalk, surface_index(sidewalk), height
        )
        self.assertIsNotNone(apron)
        vertex = apron.vertices
        seam = shapely.dwithin(
            shapely.points(vertex[:, :2]), shapely.LineString(street), 2e-6
        )
        self.assertGreater(seam.sum(), 2)
        np.testing.assert_allclose(
            vertex[seam, 2], height(vertex[seam, :2]), atol=1e-6, rtol=0
        )

    def test_station_lights_mount_to_drawn_soffits_with_pedestrian_clearance(self):
        deck, source = _station()
        world = assemble(source, 37, (deck,))
        (concourse,) = world.architecture.bus_concourses
        lights = world.architecture.bus_station_luminaires
        self.assertGreaterEqual(len(lights), 2)
        self.assertEqual(len(world[TUNNEL_LIGHT_LENS][1]), 2 * len(lights))
        ceiling_lights = [light for light in lights if light.pitch_deg == -90]
        self.assertGreaterEqual(len(ceiling_lights), 2)
        roof = np.asarray([light.fixture.roof_seat for light in ceiling_lights])
        np.testing.assert_allclose(roof[..., 2], deck.soffit(roof[..., :2]), atol=1e-6)
        for light in ceiling_lights:
            self.assertGreaterEqual(
                light.fixture.position[2] - concourse.elevation, 2.7
            )
            self.assertGreater(light.intensity_cd, 0.0)
        self.assertEqual(station_luminaires((concourse,), np.empty((0, 3, 3))), ())

    def test_exposed_stair_lights_use_guard_posts_and_leave_the_aisle_clear(self):
        deck, source = _station()
        world = assemble(source, 37, (deck,))
        (concourse,) = world.architecture.bus_concourses
        lights = [
            light
            for light in world.architecture.bus_station_luminaires
            if isinstance(light.fixture, StairPostLuminaire)
        ]
        self.assertTrue(lights)
        centres = shapely.MultiLineString(
            [stair.sections.mean(axis=1) for stair in concourse.stairs]
        )
        rail_points, _ = world["painted iron"]
        for light in lights:
            fixture = light.fixture
            self.assertLessEqual(light.pitch_deg + light.beam_deg / 2, 0)
            self.assertGreater(
                centres.distance(shapely.Point(fixture.position[:2])), 0.6
            )
            self.assertTrue(
                np.any(
                    np.linalg.norm(rail_points[:, :2] - fixture.mount[:2], axis=1)
                    < 0.07
                )
            )

    def test_cross_concourse_joins_two_bus_sides_on_the_emitted_surfaces(self):
        deck, source = _station()
        world = assemble(source, 37, (deck,))
        (concourse,) = world.architecture.bus_concourses
        self.assertEqual(len(concourse.stairs), 2)
        self.assertEqual(concourse.openings.intersection(deck.pavement).area, 0)
        self.assertEqual(len(concourse.supports), 2)
        self.assertFalse(any(route.source_id == 1 for route in world.unfitted_routes))
        floor = indexed_surface_elevations(world["station terrazzo"])
        aisle = np.c_[np.full(13, -19), np.linspace(-6, 6, 13)]
        np.testing.assert_allclose(floor(aisle), concourse.elevation, atol=1e-6)
        for stair, landing in zip(concourse.stairs, concourse.landings, strict=True):
            self.assertAlmostEqual(stair.ports[0].elevation, concourse.elevation)
            self.assertAlmostEqual(stair.ports[-1].elevation, deck.elevation)
            self.assertGreater(len(stair.heights), 10)
            self.assertLessEqual(np.diff(stair.heights).max(), 0.20 + 1e-9)
            centres = landing.vertices[landing.triangles].mean(axis=1)
            np.testing.assert_allclose(floor(centres[:, :2]), centres[:, 2], atol=1e-6)

        obstruction = replace(deck, pavement=shapely.box(-25, -8, 25, 8))
        self.assertEqual(
            plan_bus_concourses(
                obstruction,
                world.architecture.bus_platforms,
                source.features,
                source.height,
                shapely.Polygon(),
            ),
            (),
        )

    def test_lower_level_joins_the_upper_walk_and_a_public_sidewalk(self):
        deck, source = _station()
        world = assemble(source, 37, (deck,))
        (upper,) = world.architecture.bus_concourses
        features = [
            *source.features,
            _walk(shapely.box(-22, -10, 24, 10), 18, 1, "pedestrian"),
            _walk(shapely.LineString([(-7, -3), (-7, 3)]), 19, 1),
            _walk(
                shapely.LineString([(24, -7), (16, -7), (-6, -7), (-7, -4.5)]), 20, 1
            ),
            _walk(shapely.LineString([(-7, -3), (-19, -3)]), 21, 2, "steps"),
            _walk(shapely.LineString([(-7, 3), (-19, 3)]), 22, 2, "steps"),
            _walk(shapely.LineString([(25, -7), (25, -20)]), 23, 0),
        ]

        sidewalk = Mesh(
            np.array(
                [[24.5, -20, 4.22], [27, -20, 4.22], [27, -5, 4.22], [24.5, -5, 4.22]]
            ),
            np.array([[0, 1, 2], [0, 2, 3]]),
        )

        entry = plan_bus_station_entry(
            features, deck, upper, source.height, sidewalk, shapely.Polygon()
        )
        self.assertIsNotNone(entry)
        self.assertEqual(len(entry.upper_contacts), 2)
        self.assertTrue(
            any(way == 18 and layer == 1 for way, layer, _ in entry.floor.claims)
        )
        for mouth in entry.upper_contacts:
            self.assertTrue(upper.footprint.boundary.buffer(2e-6).covers(mouth))
        self.assertGreaterEqual(upper.elevation - 0.30 - entry.floor.elevation, 2.7)
        products = MeshBuffers()
        draw_bus_station_entry(products, entry)
        sample = indexed_surface_elevations(products["station terrazzo"])
        vertices = entry.apron.vertices
        tip = shapely.dwithin(shapely.points(vertices[:, :2]), entry.street_seam, 2e-6)
        self.assertGreaterEqual(tip.sum(), 2)
        np.testing.assert_allclose(vertices[tip, 2], 4.22, atol=1e-6)
        inside = vertices[tip, :2] + 1e-4 * (
            np.asarray(entry.doorway.centroid.coords[0])
            - np.asarray(entry.street_seam.centroid.coords[0])
        )
        np.testing.assert_allclose(sample(inside), 4.22, atol=1e-4)
        crossing = shapely.box(24.1, -10, 26, -5)
        self.assertIsNone(
            plan_bus_station_entry(
                features, deck, upper, source.height, sidewalk, crossing
            )
        )
