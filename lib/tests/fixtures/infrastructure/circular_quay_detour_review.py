import json
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.bridge_approaches import road_tie_edge
from outshine.architecture.transport.road_deck_connection import ground_port_conflicts
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.surface_route_detour import plan_surface_detour
from outshine.architecture.transport.transport_levels import _transport_corridors
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area

from .route_review import _assemble

HERE = Path(__file__).parent
SOURCE_IDS = (4478236222, 19861020, 4478236192)
AT = (-33.86153524626536, 151.2123444874705)
WIDTH = 3.4
RECIPE = {
    "model": "circle",
    "radius_m": 4.0,
    "error_m": 0.005,
    "end_guard_m": 0.45,
    "maximum_shift_m": 4.0,
}


def _ports(source):
    axes = [
        shapely.union_all(
            [
                g
                for layer, g, tags in source.features
                if tags.get("id") == i and layer == "transportation"
            ]
        )
        for i in SOURCE_IDS
    ]
    axis, *tails = (shapely.line_merge(line) for line in axes)
    ports = np.asarray(
        [
            axis.coords[0],
            next(
                xy
                for xy in axis.coords[1:-1]
                if tails[0].boundary.covers(shapely.Point(xy))
            ),
            axis.coords[-1],
        ]
    )
    if not tails[1].boundary.covers(shapely.Point(ports[2])):
        raise ValueError("missing directed service return")
    return ports


def _reservations(source, world, area):
    features = [
        {"geometry": shapely.geometry.mapping(g.intersection(area)), "properties": tags}
        for name, g, tags in source.features
        if name == "transportation" and area.intersects(g)
    ]
    axes, widths, levels, _ = _transport_corridors(features, 1)
    upper = [
        shapely.union_all(
            [
                route_area(shapely.geometry.shape(geometry), width)
                for geometry, width, level in zip(axes, widths, levels, strict=True)
                if level == wanted
            ]
        )
        for wanted in (1, 2)
    ]
    fixed = [g for g in world.architecture.building_footprints if area.intersects(g)]
    if "water" in world:
        vertices, triangles = map(np.asarray, world["water"])
        fixed.extend(shapely.polygons(vertices[triangles, :2]))
    return shapely.union_all([*fixed, upper[0].intersection(upper[1])])


def review(source, world):
    centre = source.metric(AT[1], AT[0])[0]
    e, n = centre
    small = shapely.box(e - 34, n - 45, e + 34, n + 45)
    large = shapely.box(e - 60, n - 45, e + 60, n + 45)
    occupied = _reservations(source, world, large.buffer(WIDTH))
    ports = _ports(source)
    road_height = indexed_surface_elevations(world.ground_pavement("road"))
    grade = GRADE_LIMITS["service"]
    reports = []
    for a, b in ((0, 1), (1, 2), (2, 0)):
        options = {"width": WIDTH, "horizontal": RECIPE, "vertex_limit": 256}
        _, local = plan_surface_detour(ports[[a, b]], small, occupied, **options)
        detour, expanded = plan_surface_detour(
            ports[[a, b]], large, occupied, **options
        )
        if detour is None:
            raise ValueError(f"missing clear route from {a} to {b}: {expanded}")
        ends = [road_tie_edge(axis, WIDTH) for axis in (detour, detour.reverse())]
        profiles = [road_height(np.asarray(edge.coords)) for edge in ends]
        if not np.isfinite(profiles).all():
            raise ValueError("reference pavement missing at a prescribed port")
        reports.append(
            {
                "ports": [a, b],
                "local": local,
                "expanded": expanded,
                "length_m": detour.length,
                "port_grade_conflicts": [
                    bool(ground_port_conflicts(edge, road_height, grade))
                    for edge in ends
                ],
                "port_heights_m": np.asarray(profiles).tolist(),
            }
        )
    return reports


def main():
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        row["url"]: row["sha256"]
        for rows in catalog["sources"].values()
        for row in rows
    }
    for lat, lon, radius in ((*AT, 120), (AT[0] + 0.000025, AT[1] - 0.00002, 124)):
        source, world = _assemble(
            {"at": (lat, lon), "radius_m": radius},
            catalog["source_snapshot"],
            pins,
            Path("build/reference-sources"),
            automatic_overpasses=True,
        )
        print(json.dumps(review(source, world)), flush=True)


if __name__ == "__main__":
    main()
