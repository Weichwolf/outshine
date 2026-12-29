import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.rail_parameters import TRAM_BED_WIDTH_M
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_SPACING_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.architecture.transport.tram_walks import fit_tram_walks
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.lattice import lattice
from outshine.world.mesh import assemble
from outshine.world.view import CameraAnchor, camera_support


class TramWalkTests(unittest.TestCase):
    track = shapely.LineString([(-14, 0), (14, 0)])
    walk = shapely.LineString([(0, -14), (0, 14)])

    def setUp(self):
        self.tags = {"class": "path", "subclass": "footway", "surface": "paved"}

    def test_swept_walk_crosses_running_heads_in_both_directions(self):
        source = SimpleNamespace(
            height=lambda xy: 0.035 * xy[:, 0],
            street_tram_lines=(self.track,),
            features=[("transportation", self.walk, self.tags)],
        )
        world = assemble(source, 12)
        self.assertEqual(len(world.support.rail_walk_contacts), 1)
        self.assertTrue(len(world["rail head"][1]))
        self.assertTrue(len(world["tram flangeway"][1]))
        for sign in (-1, 1):
            trace = world.paved_walk_route(
                (0, -sign * 1.4),
                (0, sign * 1.4),
                shapely.box(-3, -3, 3, 3),
                width=0.8,
                maximum_grade=0.08,
                maximum_crossfall=0.02,
            )
            self.assertIsNotNone(trace)
            self.assertAlmostEqual(trace.length, 2.8)
            head = RAIL_HEAD_SPACING_M / 2
            groove = head - (RAIL_HEAD_WIDTH_M + FLANGEWAY_WIDTH_M) / 2
            for y in (head, groove):
                anchor = CameraAnchor((0, sign * y), 0, False, None)
                height, _ = camera_support(anchor, {"id": "walk"}, 1.7, world)
                self.assertAlmostEqual(height, 1.7)
                with self.assertRaisesRegex(ValueError, "no walkable surface"):
                    camera_support(anchor, {"id": "car", "support": "road"}, 1.7, world)

    def test_only_transverse_public_paths_open_a_contact_on_the_slab(self):
        vertices, quads = lattice((-15, 0, 15), (-15, 0, 15), np.zeros((3, 3)))
        faces = terrain_triangles(quads)
        slab = self.track.buffer(TRAM_BED_WIDTH_M / 2)
        roads = {"sidewalk": shapely.box(-14, -14, 14, 14), "road": shapely.Polygon()}

        def fit(paths):
            v, f, spans = fit_tram_walks(
                vertices, faces, [self.track], slab, paths, roads
            )
            self.assertIs(v, vertices)
            self.assertIs(f, faces)
            return spans

        invalid = [
            (self.walk, self.tags | props)
            for props in (
                {"brunnel": "tunnel", "layer": -1},
                {"brunnel": "bridge", "layer": 1},
                {"crossing": "no"},
                {"access": "private"},
                {"foot": "no"},
            )
        ]
        invalid.extend(
            [
                (self.track, self.tags),
                (shapely.LineString([(-2, 2), (-2, 0)]), self.tags),
            ]
        )
        self.assertFalse(fit(invalid))
        contacts = fit(
            [*invalid, (self.walk, self.tags), (self.walk.reverse(), self.tags)]
        )
        self.assertEqual(len(contacts), 1)
        mesh, _ = contacts[0]
        self.assertLessEqual(abs(mesh.vertices[:, 0]).max(), 0.9)
        self.assertLessEqual(abs(mesh.vertices[:, 1]).max(), TRAM_BED_WIDTH_M / 2)
