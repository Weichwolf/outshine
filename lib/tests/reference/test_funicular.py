import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble


class FunicularTest(unittest.TestCase):
    def test_steep_alignment_shares_tracks_across_bridge_and_tunnel_mouths(self):
        def terrain(xy):
            x = xy[:, 0]
            ravine = 7.0 * np.maximum(0, 1 - np.abs(x) / 14)
            hill = 6.0 * np.minimum(1, np.maximum(0, (x - 21) / 10))
            return 0.19 * x - ravine + hill

        funicular = {"class": "rail", "subclass": "funicular"}
        mapped = [
            (a, b, funicular | tags)
            for a, b, tags in (
                (-45, -20, {}),
                (-20, 20, {"brunnel": "bridge", "layer": 1}),
                (20, 21, {}),
                (21, 45, {"brunnel": "tunnel", "layer": -1}),
            )
        ]
        crossing = shapely.LineString([(0, -18), (0, 18)])
        scene = SimpleNamespace(
            height=terrain,
            features=[
                *(
                    ("transportation", shapely.LineString([(a, 0), (b, 0)]), tags)
                    for a, b, tags in mapped
                ),
                ("transportation", crossing, {"class": "path", "subclass": "footway"}),
            ],
        )
        world = assemble(scene, 48)
        (route,) = world.architecture.funiculars
        (bore,) = route.tunnels
        xy = np.array([[-20, 0], [20, 0], [21, 0]])
        deck = indexed_surface_elevations(world["rail ballast"])
        np.testing.assert_allclose(deck(xy), route.height(xy), atol=2e-6)
        centre = np.array([[0.0, 0.0]])
        clearance = deck(centre)[0] - SLAB_DEPTH - terrain(centre)[0]
        self.assertGreaterEqual(clearance, LOWER_CLEARANCE["path"])
        self.assertTrue(
            any(
                role == "bridge" and area.covers(shapely.Point(0, 0))
                for role, _, area in route.panels
            )
        )
        self.assertGreater(bore.clearance - RAIL_TOP_ABOVE_BED, 3.0)
        for positions, _ in world.values():
            self.assertTrue(np.isfinite(positions).all())
        self.assertGreater(len(world["rail head"][1]), 0)
