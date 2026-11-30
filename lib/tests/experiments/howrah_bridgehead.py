"""Replay the western Howrah road openings from the pinned infrastructure corpus."""

import argparse
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.contracts import Mesh
from outshine.terrain.ground_surface import route_area
from outshine.transport.bridge_junctions import patch_mesh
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


def _upper_road(ground, recipe):
    axes = tuple(map(shapely.LineString, recipe["upper_axes_local_m"]))
    widths = recipe["upper_widths_m"]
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
    vertices[seat, 2] = recipe["deck_seat_local_m"]
    return RoadSurface(
        Mesh(vertices, surface.triangles),
        axes,
        anchors,
        np.full(len(axes), GRADE_LIMITS[recipe["upper_road_class"]]),
        recipe["ground_relief_m"],
    ), area


def _lower_road(source, way_id, upper_area, ground, recipe):
    (path,) = (p for p in source.road_bridge_graph.paths if p.source[1] == way_id)
    xy = source.metric(*np.asarray([geography(node.point) for node in path.nodes]).T)
    axis = shapely.LineString(xy)
    tags = dict(path.attributes.tags) | {"class": path.attributes.kind}
    width = carriageway_width(tags)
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
        np.array([GRADE_LIMITS[tags["class"]]]),
        recipe["ground_relief_m"],
    ), crossing


def _cut_reservations(source, recipe):
    replaced = set(recipe["lower_way_ids"])
    for path in source.road_bridge_graph.paths:
        kind = path.attributes.kind
        if (
            path.source[1] in replaced
            or path.attributes.domain[1] != 0
            or kind not in GRADE_LIMITS
        ):
            continue
        xy = source.metric(
            *np.asarray([geography(node.point) for node in path.nodes]).T
        )
        tags = dict(path.attributes.tags) | {"class": kind}
        yield route_area(shapely.LineString(xy), carriageway_width(tags))
    yield from (shape for layer, shape, _ in source.features if layer == "building")


def fit_west_bridgehead(source_cache):
    catalog = json.loads((FIXTURES / "cases.json").read_text())
    fixture = json.loads((FIXTURES / "howrah-cantilever.json").read_text())
    (case,) = (case for case in catalog["cases"] if case["id"] in fixture["cases"])
    recipe = fixture["west_crossing_fit"]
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
    upper, area = _upper_road(ground, recipe)
    lower, openings = zip(
        *(
            _lower_road(source, key, area, ground, recipe)
            for key in recipe["lower_way_ids"]
        ),
        strict=True,
    )
    gap = recipe["road_clearance_m"] + recipe["clearance_reserve_m"] + SLAB_DEPTH
    contacts = tuple(RoadOpening(0, j, area, gap) for j, area in enumerate(openings, 1))
    roads = (upper, *lower)
    result = fit_stacked_road_profiles(roads, contacts, ground, source)
    if result is None:
        raise ValueError("no feasible west bridgehead fit")
    return result, roads, contacts, ground, source, recipe


def fit_west_ramps(source_cache):
    surfaces, roads, openings, ground, source, recipe = fit_west_bridgehead(
        source_cache
    )
    protected = shapely.union_all(list(_cut_reservations(source, recipe)))
    upper, *lower = surfaces
    cut = fit_road_cut(
        ground,
        lower,
        reach_m=recipe["shoulder_reach_m"],
        max_grade=SHOULDER_GRADE,
        protected=protected,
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
    piers = fit_road_bridge_piers(
        upper,
        roads[0].axes,
        contacts,
        traffic,
        slab_depth_m=SLAB_DEPTH,
        **recipe["ramp_pier"],
    )
    if piers is None:
        raise ValueError("no clear supports between grounded ramp sections")
    return surfaces, roads, openings, cut, outside, piers


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-cache", type=Path, default=Path("build/reference-sources")
    )
    options = parser.parse_args()
    surfaces, _, openings, cut, _, piers = fit_west_ramps(options.source_cache)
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
