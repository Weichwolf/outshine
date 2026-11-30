"""Replay the Howrah road openings from the pinned infrastructure corpus."""

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import shapely
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import route_area
from outshine.transport.bridge_junctions import patch_mesh
from outshine.transport.bridgehead_roads import (
    lower_bridgehead_roads,
    mapped_bridgehead_roads,
)
from outshine.transport.bridges import plan_water_crossings
from outshine.transport.road_bridge_networks import face_height, surface_overlay
from outshine.transport.road_bridge_piers import fit_road_bridge_piers
from outshine.transport.road_bridges import BridgeGround
from outshine.transport.road_cut import _soil_patch, fit_road_cut
from outshine.transport.road_grades import (
    GRADE_LIMITS,
    SHOULDER_GRADE,
    carriageway_width,
)
from outshine.transport.route_tiles import geography
from outshine.transport.stacked_bridge_approaches import _anchor_cuts
from outshine.transport.surface import _orient_surface, _sorted_boundary
from outshine.transport.viaducts import SLAB_DEPTH
from outshine.world.sources import LocalScene
from shapely.ops import substring

from .stacked_road_profiles import RoadOpening, RoadSurface, fit_stacked_road_profiles

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "infrastructure"


def _anchor(axis, width):
    points = shapely.get_coordinates(axis)
    direction = points[1] - points[0]
    normal = direction[::-1] * [1, -1] / np.linalg.norm(direction)
    return shapely.LineString(points[0] + np.outer([-width / 2, width / 2], normal))


def _pavement(area, anchors, ground, recipe):
    return patch_mesh(
        area,
        ground.height,
        np.zeros(2),
        recipe["mesh_spacing_m"],
        breaks=_anchor_cuts(anchors, area),
    )


def _upper_road(ground, recipe, head, span):
    roads = head.exit, head.entry, head.trunk
    axes = tuple(road.axis for road in roads)
    widths = tuple(road.width for road in roads)
    area = shapely.union_all(
        [route_area(axis, width) for axis, width in zip(axes, widths, strict=True)],
        grid_size=1e-6,
    )
    from_ties = (*axes[:-1], axes[-1].reverse())
    anchors = tuple(
        _anchor(axis, width) for axis, width in zip(from_ties, widths, strict=True)
    )
    surface = _pavement(area, anchors, ground, recipe)
    vertices = surface.vertices.copy()
    seat = shapely.dwithin(shapely.points(vertices[:, :2]), anchors[-1], 2e-6)
    vertices[seat, 2] = span.height(vertices[seat, :2])
    return RoadSurface(
        Mesh(vertices, surface.triangles),
        axes,
        anchors,
        np.array([road.grade for road in roads]),
        recipe["ground_relief_m"],
    ), area


def _lower_road(road, upper_area, ground, recipe):
    axis, width = road.axis, road.width
    crossing = route_area(axis, width).intersection(upper_area)
    points = shapely.points(shapely.get_coordinates(axis.intersection(upper_area)))
    stations = shapely.line_locate_point(axis, points)
    reach = recipe["lower_approach_reach_m"]
    axis = substring(
        axis, max(0, stations.min() - reach), min(axis.length, stations.max() + reach)
    )
    anchors = (_anchor(axis, width), _anchor(axis.reverse(), width))
    surface = _pavement(route_area(axis, width), anchors, ground, recipe)
    return RoadSurface(
        surface,
        (axis,),
        anchors,
        np.array([road.grade]),
        recipe["ground_relief_m"],
    ), crossing


def _cut_reservations(source, replaced, ground_leads):
    tolerance = 2e-6
    leads = [
        (
            lead.axis.buffer(tolerance, cap_style="flat"),
            shapely.Point(lead.axis.coords[-1]),
            lead.axis.buffer(lead.width),
            min(lead.width, lead.axis.length) / 2,
        )
        for lead in ground_leads
    ]
    for path in source.road_bridge_graph.paths:
        kind = path.attributes.kind
        if (
            path.source in replaced
            or path.attributes.domain[1] != 0
            or kind not in GRADE_LIMITS
        ):
            continue
        xy = source.metric(
            *np.asarray([geography(node.point) for node in path.nodes]).T
        )
        tags = dict(path.attributes.tags) | {"class": kind}
        axis = shapely.LineString(xy)
        protected = route_area(axis, carriageway_width(tags))
        for matched, junction, shoulder, minimum in leads:
            if (
                axis.dwithin(junction, tolerance)
                or axis.intersection(matched).length > minimum
            ):
                protected = protected.difference(shoulder)
        yield protected
    yield from (shape for layer, shape, _ in source.features if layer == "building")


def fit_bridgehead(source_cache, bank):
    catalog = json.loads((FIXTURES / "cases.json").read_text())
    fixture = json.loads((FIXTURES / "howrah-cantilever.json").read_text())
    (case,) = (case for case in catalog["cases"] if case["id"] in fixture["cases"])
    recipe = fixture["bridgehead_fit"]
    lat, lon = case["at"]
    pins = {
        row["url"]: row["sha256"]
        for rows in catalog["sources"].values()
        for row in rows
    }
    radius = recipe["radius_m"]
    source = LocalScene(
        {"latitude": lat, "longitude": lon},
        catalog["source_snapshot"],
        source_cache,
        radius,
        pins=pins,
        water_bridge_profiles=fixture["water_bridge_profiles"],
    )
    if any(pins.get(row["url"]) != row["sha256"] for row in source.receipts):
        raise ValueError("Howrah replay requires pinned source data")
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    extent = shapely.box(-radius, -radius, radius, radius)
    water = shapely.union_all(
        [shape for layer, shape, _ in source.features if layer == "water"]
    )
    (crossing,) = (
        item
        for item in plan_water_crossings(
            source.features,
            extent,
            water,
            source.covered_height,
            profiles=source.water_bridge_profiles,
        )
        if item.cantilever is not None
    )
    span, design = crossing.span, crossing.cantilever
    inner = (span.length - design.main_span_m) / 2 + recipe["deck_seat_inset_m"]
    station, inward = (inner, 1) if bank == "east" else (span.length - inner, -1)
    graph, project = source.road_bridge_graph, source.metric
    (head,) = mapped_bridgehead_roads(
        graph,
        project,
        source.road_bridge_context[0],
        span,
        crossing.layer,
        station,
        inward,
        design.carriageway_m,
    )
    crossing_roads = tuple(lower_bridgehead_roads(graph, project, head))
    lower_sources = {key for key, _ in crossing_roads}
    if {key[1] for key in lower_sources} != set(recipe["expected_lower_way_ids"][bank]):
        raise ValueError("pinned lower crossing inventory changed")
    upper, area = _upper_road(ground, recipe, head, span)
    lower, openings = zip(
        *(_lower_road(road, area, ground, recipe) for _, road in crossing_roads),
        strict=True,
    )
    gap = recipe["road_clearance_m"] + recipe["clearance_reserve_m"] + SLAB_DEPTH
    contacts = tuple(RoadOpening(0, j, area, gap) for j, area in enumerate(openings, 1))
    # Keep the original ground under the upper road where the network permits it.
    roads = (replace(upper, ground_relief_m=0.0), *lower)
    result = fit_stacked_road_profiles(roads, contacts, ground, source)
    if result is None:
        roads = (upper, *lower)
        result = fit_stacked_road_profiles(roads, contacts, ground, source)
    if result is None:
        raise ValueError(f"no feasible {bank} bridgehead fit")
    protected = shapely.union_all(
        list(_cut_reservations(source, lower_sources, head.ground_leads))
    )
    return result, roads, contacts, ground, recipe, protected, crossing


def _deck_bearing(deck, edge, crossing):
    tolerance = 2e-6
    if edge.difference(crossing.pavement).length > tolerance:
        raise ValueError("ramp bearing is outside the receiving pavement")
    boundary = _sorted_boundary(_orient_surface(deck.vertices, deck.triangles))
    blocks = deck.vertices[boundary]
    near = shapely.dwithin(shapely.points(blocks[..., :2]), edge, tolerance).all(axis=1)
    receiving = shapely.union_all(shapely.linestrings(blocks[near, :, :2]))
    if edge.difference(receiving.buffer(tolerance)).length > tolerance:
        raise ValueError("ramp mesh does not cover the deck bearing")
    points = np.concatenate((blocks[near].reshape(-1, 3), blocks[near].mean(axis=1)))
    if np.max(abs(crossing.span.height(points[:, :2]) - points[:, 2])) > tolerance:
        raise ValueError("ramp and deck bearing have different heights")
    return edge


def fit_ramps(source_cache, bank):
    surfaces, roads, openings, ground, recipe, protected, crossing = fit_bridgehead(
        source_cache, bank
    )
    upper, *lower = surfaces
    ties = shapely.union_all(roads[0].anchors[:-1])
    at_ground_tie = shapely.dwithin(shapely.points(upper.vertices[:, :2]), ties, 2e-6)
    ceiling = upper.vertices.copy()
    ceiling[~at_ground_tie, 2] -= 0.01
    cut = fit_road_cut(
        ground,
        lower,
        reach_m=recipe["shoulder_reach_m"],
        max_grade=SHOULDER_GRADE,
        protected=protected,
        overhead=Mesh(ceiling, upper.triangles),
    )
    if cut is None:
        raise ValueError("no feasible shared road cut")
    deck = shapely.union_all(shapely.polygons(upper.vertices[upper.triangles, :2]))
    area = shapely.union_all([deck, cut.footprint]).envelope.buffer(
        recipe["mesh_spacing_m"]
    )
    outside = _soil_patch(ground, area.difference(cut.footprint), shapely.Polygon())
    if outside is None:
        raise ValueError("no continuous original ground around the cut")
    parts = (cut.soil, *lower, outside)
    offsets = np.r_[0, np.cumsum([len(p.vertices) for p in parts])]
    contacts = Mesh(
        np.concatenate([p.vertices for p in parts]),
        np.concatenate(
            [
                p.triangles + offset
                for p, offset in zip(parts, offsets[:-1], strict=True)
            ]
        ),
    )
    traffic = shapely.union_all(
        [
            protected,
            *(
                shapely.union_all(shapely.polygons(p.vertices[p.triangles, :2]))
                for p in lower
            ),
        ]
    ).buffer(recipe["pier_lateral_reserve_m"])
    *arms, trunk = roads[0].axes
    axes = tuple(
        shapely.LineString(np.vstack((arm.coords, np.asarray(trunk.coords)[1:])))
        for arm in arms
    )
    seat = _deck_bearing(upper, roads[0].anchors[-1], crossing)
    piers = fit_road_bridge_piers(
        upper,
        axes,
        contacts,
        traffic,
        slab_depth_m=SLAB_DEPTH,
        bearings=seat,
        **recipe["ramp_pier"],
    )
    if piers is None:
        raise ValueError("no clear supports between the road ties and bridge bearing")
    return surfaces, roads, openings, cut, outside, piers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-cache", type=Path, default=Path("build/reference-sources")
    )
    parser.add_argument("--bank", choices=("west", "east"), default="west")
    options = parser.parse_args()
    surfaces, _, openings, cut, _, piers = fit_ramps(options.source_cache, options.bank)
    print(
        f"Shared cut: {cut.footprint.area:.1f} m², {len(cut.soil.triangles)} soil faces"
    )
    print(f"Ramp piers: {len(piers)}")
    for opening in openings:
        high, low = surfaces[opening.upper], surfaces[opening.lower]
        xy, a, b = surface_overlay(high, low, opening.footprint)
        clearance = face_height(high, a, xy) - face_height(low, b, xy) - SLAB_DEPTH
        print(
            f"Opening {opening.lower}: {clearance.min():.3f} m at the tightest of {len(xy)} overlay vertices"
        )
