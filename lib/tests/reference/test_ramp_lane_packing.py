import unittest
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.architecture.transport.balanced_cantilever import BalancedCantilever
from outshine.architecture.transport.bridge_approaches import (
    BridgeApproach,
    BridgeFeeder,
    GroundRoadArm,
    MappedLaneSection,
)
from outshine.architecture.transport.bridges import WaterCrossing
from outshine.architecture.transport.ramp_lane_packing import pack_ramp_lanes
from outshine.architecture.transport.water_span import WaterSpan
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.water.water_surface import WaterBody
from outshine.world.mesh import assemble
from shapely.geometry import LineString, box


def route(parts, *, outbound=False):
    points = [*parts[0].axis.coords]
    for part in parts[1:]:
        points.extend(part.axis.coords[1:])
    return SimpleNamespace(
        axis=LineString(points), lane_sections=parts, outbound=outbound, ground=None
    )


def feeder(parts, *, outbound=False):
    traced = route(parts, outbound=outbound).axis
    x, y = traced.coords[0]
    points = np.array([[x, y], [x + 80, y]])
    marked = GroundRoadArm(
        LineString(points), 3.0 * parts[0].count, 0.085, parts[0].count
    )
    return BridgeFeeder(
        traced,
        7.0,
        BridgeApproach(points, not outbound, outbound, marked_road=marked),
        0.085,
        ((2, traced),),
        outbound,
        parts,
    )


class RampLanePackingTest(unittest.TestCase):
    def test_one_and_two_lane_arms_join_three_lanes_between_the_side_paths(self):
        span = WaterSpan(np.zeros(2), np.array([1.0, 0.0]), 100, 0, 0)
        trunk = MappedLaneSection(LineString([(145, -4.5), (99.5, -4.5)]), 3)
        outer = MappedLaneSection(LineString([(175, -10), (145, -4.5)]), 1)
        inner = MappedLaneSection(LineString([(175, -2), (145, -4.5)]), 2)
        south = MappedLaneSection(LineString([(185, 4.5), (99.5, 4.5)]), 3)
        groups = (
            (route((outer, trunk)), route((inner, trunk))),
            (route((south,), outbound=True),),
        )
        walks = (box(100, -15, 185, -12.2), box(100, 9.5, 185, 12))
        ingress, egress = pack_ramp_lanes(span, 18, groups, walks)
        aperture = LineString([(100, -12), (100, 12)])
        self.assertAlmostEqual(
            ingress.area.intersection(aperture).length, 9.0, places=5
        )
        self.assertAlmostEqual(egress.area.intersection(aperture).length, 9.0, places=5)
        self.assertLess(ingress.area.intersection(egress.area).area, 1e-8)
        self.assertLess(
            shapely.union_all(walks).intersection(ingress.area.union(egress.area)).area,
            1e-8,
        )
        outlets = ingress.area.intersection(LineString([(171, -15), (171, 5)]))
        self.assertGreaterEqual(outlets.length, 9.0)
        self.assertFalse(ingress.paint.is_empty)
        self.assertIsNone(
            pack_ramp_lanes(span, 18, groups, (box(130, -18, 140, -3), walks[1]))
        )

    def test_packed_ramp_owns_the_original_axis_in_the_drawn_world(self):
        span = WaterSpan(np.zeros(2), np.array([1.0, 0.0]), 100, 7, 0)
        deck = box(0, -14, 100, 14)
        paved = box(0, -9, 100, 9)
        water = box(25, -90, 65, 90)
        cantilever = BalancedCantilever(66, 22, 40, 18, 18, 3, 5.5, 3, 22, 12, True)
        crossing = WaterCrossing(
            deck,
            span,
            paved,
            2,
            outline_id=7,
            cantilever=cantilever,
            road_paint=box(0, -0.06, 100, 0.06),
        )
        trunk = MappedLaneSection(LineString([(145, -4.5), (99.5, -4.5)]), 3)
        outer = MappedLaneSection(LineString([(175, -11), (145, -4.5)]), 1)
        inner = MappedLaneSection(LineString([(175, -2), (145, -4.5)]), 2)
        south = MappedLaneSection(LineString([(190, 7.5), (99.5, 4.5)]), 3)
        groups = (
            (feeder((outer, trunk)), feeder((inner, trunk))),
            (feeder((south,), outbound=True),),
        )
        road = {"class": "trunk", "oneway": 1}
        placed = road | {"brunnel": "bridge", "layer": 2}
        elevated = [
            ("transportation", item.axis, placed)
            for item in (trunk, outer, inner, south)
        ]
        ground = [
            (LineString(r.ground.points), road | {"lanes": r.lane_sections[0].count})
            for group in groups
            for r in group
        ]
        source = SimpleNamespace(
            lat=0,
            lon=0,
            datum=0,
            height=lambda points: np.zeros(len(points)),
            metres=np.full(2, 111000.0),
            features=[*elevated, *(("transportation", a, tags) for a, tags in ground)],
            road_bridge_context=({}, ground),
            road_bridge_feeders=lambda layer, outline, *, include_single: groups,
        )
        world = assemble(
            source, 300, crossings=[crossing], water_plan=[WaterBody(water, 0)]
        )
        inbound, outbound = world.architecture.water_bridge_feeders
        self.assertIsNotNone(inbound.road_paint)
        self.assertIsNotNone(outbound.road_paint)
        pavement = indexed_surface_elevations(world["road"])
        point = outer.axis.interpolate((175 - 170) / 30, normalized=True)
        outside = (point.x, point.y - 2.2)
        self.assertFalse(inbound.pavement.covers(shapely.Point(outside)))
        self.assertFalse(np.isfinite(pavement([outside])[0]))
        self.assertTrue(np.isfinite(pavement([point.coords[0]])[0]))
        for product, widths in ((inbound, (3.0, 6.0)), (outbound, (9.0,))):
            ties = product.joins[:-1]
            self.assertEqual(tuple(tie.length for tie in ties), widths)
            for tie, width in zip(ties, widths, strict=True):
                x, y = np.asarray(tie.coords).mean(axis=0)
                sample = [
                    [x + delta, y + offset]
                    for delta in (-0.05, 0.05)
                    for offset in (-0.49 * width, 0.49 * width)
                ]
                self.assertTrue(np.isfinite(pavement(sample)).all())
        self.assertFalse(np.isfinite(pavement([[220, -13.2]])[0]))
        paint = indexed_surface_elevations(world["pavement paint"])
        for x, y in ((220, -12.32), (222, -4.82), (260, 3.18)):
            np.testing.assert_allclose(paint([[x, y]]) - pavement([[x, y]]), 0.008)
