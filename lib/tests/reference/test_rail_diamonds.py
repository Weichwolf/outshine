import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.transport.elevated_rail import BALLAST_WIDTH
from outshine.transport.rail_approaches import MAXIMUM_RAIL_GRADE
from outshine.transport.rail_routes import surface_rail_courses
from outshine.transport.rail_switch_hardware import plan_switch_hardware
from outshine.transport.rail_turnouts import TrackLayout, rail_diamonds
from outshine.transport.route_graph import route_graph
from outshine.transport.shared_rail import ALIGNMENT_ALLOWANCE_M
from outshine.transport.tram_rails import RAIL_HEAD_SPACING_M
from outshine.world.mesh import assemble

from lib.tests.reference.test_pedestrian_tunnels import metric
from lib.tests.reference.test_route_graph import WEST, layer, way


class RailDiamondTest(unittest.TestCase):
    def _fixture(self, *, segmented=False, perpendicular=False):
        across = (
            [(64, 9), (64, 64), (64, 119)]
            if perpendicular
            else [(9, 85), (64, 64), (119, 43)]
        )
        tracks = ([(9, 64), (64, 64), (119, 64)], across)
        if segmented:
            tracks = tuple(part for track in tracks for part in (track[:2], track[1:]))
        tags = {"class": "rail", "subclass": "rail"}
        ways = [way(i, track, tags) for i, track in enumerate(tracks, 1)]
        graph = route_graph({WEST: layer(*ways, extent=128)})
        courses = tuple(surface_rail_courses(graph, metric))
        return graph, courses, tags, tracks

    def test_fixed_crossing_keeps_the_two_mapped_paths_and_open_flangeways(self):
        graph, courses, tags, tracks = self._fixture()
        [diamond] = rail_diamonds(courses, graph.paths, ALIGNMENT_ALLOWANCE_M)
        axes = diamond.axes
        self.assertTrue(axes[0].crosses(axes[1]))
        outline = shapely.union_all(
            shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat")
        )
        hardware = plan_switch_hardware(TrackLayout((), (), (diamond,)), axes, outline)
        self.assertIsNotNone(hardware)
        self.assertFalse(hardware.heads.intersects(hardware.flangeways))
        for axis in axes:
            for offset in (-RAIL_HEAD_SPACING_M / 2, RAIL_HEAD_SPACING_M / 2):
                running = shapely.offset_curve(axis, offset)
                gaps = [
                    part
                    for part in shapely.get_parts(running.difference(hardware.heads))
                    if part.length > 1e-4
                ]
                self.assertEqual(len(gaps), 2)
                self.assertTrue(
                    all(hardware.flangeways.buffer(1e-5).covers(gap) for gap in gaps)
                )

        source = SimpleNamespace(
            height=lambda xy: 0.015 * xy[:, 0],
            metric=metric,
            transport_graph=graph,
            surface_rail_courses=courses,
            surface_rail_lines=tuple(line for _, line in courses),
            features=[
                (
                    "transportation",
                    shapely.LineString((np.asarray(track) - 64) * [1, -1]),
                    tags,
                )
                for track in tracks
            ],
        )
        product = assemble(source, 61)
        ballast = indexed_surface_elevations(product["rail ballast"])
        for axis in axes:
            stations = np.linspace(0.5, axis.length - 0.5, 111)
            xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
            z = ballast(xy)
            self.assertTrue(np.isfinite(z).all())
            self.assertLessEqual(
                np.abs(np.diff(z) / np.diff(stations)).max(), MAXIMUM_RAIL_GRADE + 1e-6
            )
        self.assertIn("rail head", product)
        self.assertIn("rail sleeper", product)

    def test_perpendicular_tracks_each_have_sleepers_away_from_the_crossing(self):
        graph, courses, _, _ = self._fixture(perpendicular=True)
        [diamond] = rail_diamonds(courses, graph.paths, ALIGNMENT_ALLOWANCE_M)
        outline = shapely.union_all(
            shapely.buffer(diamond.axes, BALLAST_WIDTH / 2, cap_style="flat")
        )
        hardware = plan_switch_hardware(
            TrackLayout((), (), (diamond,)), diamond.axes, outline
        )
        self.assertTrue(hardware.sleepers.intersects(shapely.box(29, -1.5, 32, 1.5)))
        self.assertTrue(hardware.sleepers.intersects(shapely.box(-1.5, 29, 1.5, 32)))

    def test_four_arms_with_no_through_path_evidence_do_not_become_a_diamond(self):
        graph, courses, _, _ = self._fixture(segmented=True)
        self.assertEqual(len(courses), 4)
        self.assertEqual(
            list(rail_diamonds(courses, graph.paths, ALIGNMENT_ALLOWANCE_M)), []
        )
