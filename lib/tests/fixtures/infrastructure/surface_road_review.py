"""Replay a proposed surface replacement for a shallow road-tunnel pair."""

import argparse
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.access_selection import tile_cell_metres
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.roadside_clearances import fit_roadside_alignment
from outshine.terrain.ground_surface import indexed_surface_elevations, path_width
from outshine.world import sources
from shapely.affinity import scale

from .buried_road_review import check_bores, plan_bores
from .north_road_review import (
    check_north_openings,
    check_north_plan,
    north_tunnels,
    plan_north_approaches,
)
from .route_review import HERE, _assemble, _offline
from .west_road_review import (
    check_west_ramp,
    fit_west_ramp,
    replace_west_features,
    west_courses,
)


def surface_features(data, tile, layout):
    layer = data["transportation"]
    rows = {row["id"]: row for row in layer["features"]}
    lane, opposite = (rows[identifier] for identifier in layout["lanes"])
    sidewalk = rows[layout["sidewalk"]]
    cell = tile_cell_metres(tile, layer["extent"])

    def metric(axis):
        return scale(axis, cell, cell, origin=(0, 0))

    axis, other = (shapely.geometry.shape(row["geometry"]) for row in (lane, opposite))
    walks = [
        (metric(part), path_width(sidewalk["properties"]))
        for part in shapely.get_parts(shapely.geometry.shape(sidewalk["geometry"]))
    ]
    width = layout["lane_width_m"]
    shifted = fit_roadside_alignment(metric(axis), metric(other), walks, width)
    if shifted is None:
        raise ValueError(
            "No surface alignment fits the two lanes and parallel sidewalk"
        )
    revised = shapely.LineString(
        [
            axis.coords[0],
            *shapely.get_coordinates(shifted)[1:-1] / cell,
            axis.coords[-1],
        ]
    )
    features = []
    for feature in layer["features"]:
        if feature["id"] not in layout["lanes"]:
            features.append(feature)
            continue
        tags = feature["properties"].copy()
        if tags.pop("brunnel", None) != "tunnel" or tags.pop("layer", 0) >= 0:
            raise ValueError("Expected an observed tunnel lane")
        tags["width"] = width
        geometry = (
            shapely.geometry.mapping(revised)
            if feature["id"] == lane["id"]
            else feature["geometry"]
        )
        features.append(feature | {"properties": tags, "geometry": geometry})
    return data | {"transportation": layer | {"features": features}}


def check_lanes(source, world, layout):
    axes = {
        tags["id"]: (axis, tags)
        for layer, axis, tags in source.features
        if layer == "transportation" and tags.get("id") in layout["lanes"]
    }
    road = indexed_surface_elevations(world["road"])
    counts, grades = [], []
    connections = tuple(source.transport_graph.connections("motor"))
    incoming = {b for _, b in connections}
    outgoing = {a for a, _ in connections}
    for identifier in layout["lanes"]:
        axis, tags = axes[identifier]
        (route,) = (
            path
            for path in source.transport_graph.paths
            if path.source[1] == identifier
        )
        (direction,) = route.attributes.directions
        ordered = route.nodes[::direction]
        start, finish = ordered[0], ordered[-1]
        if start not in incoming or finish not in outgoing:
            raise ValueError(f"Absent directed approach to {identifier}")
        run = np.linspace(0.25, axis.length - 0.25, 1 + int(np.ceil(axis.length / 0.2)))
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, run))
        z = road(xy)
        if not np.isfinite(z).all():
            raise ValueError(f"Missing road support on {identifier}")
        grade = float(np.max(np.abs(np.diff(z) / np.diff(run))))
        if grade > GRADE_LIMITS[tags["class"]] + 1e-5:
            raise ValueError(f"Excessive road grade on {identifier}: {grade}")
        counts.append(len(run))
        grades.append(grade)
    first, second = (axes[key][0] for key in layout["lanes"])
    separation = first.distance(second)
    if separation < layout["lane_width_m"]:
        raise ValueError("The directional lanes overlap")
    protected = {
        tags["id"]
        for layer, _, tags in source.features
        if layer == "transportation"
        and tags.get("id") in layout["retained_bores"]
        and tags.get("brunnel") == "tunnel"
    }
    if protected != set(layout["retained_bores"]):
        raise ValueError("The deep motorway source routes must survive")
    (walk,) = (
        axis
        for layer, axis, tags in source.features
        if layer == "transportation" and tags.get("id") == layout["sidewalk"]
    )
    nearby = walk.intersection(first.buffer(2 * layout["lane_width_m"]))
    section = max(
        (part for part in shapely.get_parts(nearby) if part.geom_type == "LineString"),
        key=lambda part: part.length,
    )
    stations = np.linspace(
        0.1, section.length - 0.1, 1 + int(np.ceil(section.length / 0.25))
    )
    sidewalk = indexed_surface_elevations(world["sidewalk"])
    z = sidewalk(
        shapely.get_coordinates(shapely.line_interpolate_point(section, stations))
    )
    if (
        not np.isfinite(z).all()
        or np.max(np.abs(np.diff(z) / np.diff(stations))) > MAXIMUM_GRADE
    ):
        raise ValueError("The retained parallel sidewalk is discontinuous or too steep")
    return [first, second], {
        "lane_separation_m": separation,
        "lane_support_samples": counts,
        "maximum_grades": grades,
        "sidewalk_support_samples": len(z),
        "sidewalk_length_m": section.length,
        "retained_bore_sources": sorted(protected),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    parser.add_argument("--river-mesh", type=Path)
    parser.add_argument("--north-mesh", type=Path)
    args = parser.parse_args()
    layout = json.loads((HERE / "brisbane-surface-roads.json").read_text())
    catalog = json.loads((HERE / "cases.json").read_text())
    (case,) = (row for row in catalog["cases"] if row["id"] == layout["source_case"])
    tile = "/".join(map(str, layout["tile"]))
    if case["split"] != "development" or tile not in case["tiles"]:
        raise ValueError("The review requires a pinned development tile")
    pins = {
        row["url"]: row["sha256"]
        for rows in catalog["sources"].values()
        for row in rows
    }
    north = layout["north_approach"]
    pins.update(north["source_pins"])
    vector_layers = sources.LocalScene.vector_layers

    def replace_selected(scene, receipt, *, layers=None):
        data = vector_layers(scene, receipt, layers=layers)
        tile = tuple(receipt["tile"])
        if tile == tuple(layout["tile"]):
            data = surface_features(data, tile, layout)
        return data

    cache = Path("build/reference-sources")
    centre = layout["windows"][0]["at"]
    with (
        patch.object(sources.LocalScene, "vector_layers", replace_selected),
        patch.object(sources, "acquire", partial(_offline, pins=pins)),
    ):
        context = sources.LocalScene(
            dict(zip(("latitude", "longitude"), centre, strict=True)),
            catalog["source_snapshot"],
            cache,
            max(map(abs, layout["bore_plan_bounds_m"])),
            pins=pins,
            optimize_bridge_surfaces=False,
        )
        design = plan_bores(context, layout)
        terminal = sources.LocalScene(
            dict(zip(("latitude", "longitude"), north["at"], strict=True)),
            catalog["source_snapshot"],
            cache,
            north["radius_m"],
            pins=pins,
            optimize_bridge_surfaces=False,
        )
        approaches = plan_north_approaches(design, terminal, layout)
        portal_window = north | {"radius_m": north["review_radius_m"]}
        _, world = _assemble(portal_window, catalog["source_snapshot"], pins, cache)
        report = check_north_plan(
            terminal, approaches, world, north["overpass_bounds_m"]
        )
        print(json.dumps({"north_approaches": report}), flush=True)
        project_tunnels = partial(north_tunnels, terminal, approaches)
        proposal = layout["west_ramp"]
        axis, kept = west_courses(terminal, proposal)

        def select_west(scene, receipt, *, layers=None):
            data = replace_selected(scene, receipt, layers=layers)
            return replace_west_features(
                data, tuple(receipt["tile"]), terminal, proposal, kept
            )

        snapshot = catalog["source_snapshot"]
        with patch.object(sources.LocalScene, "vector_layers", select_west):
            _, prepared = _assemble(
                portal_window, snapshot, pins, cache, planned_tunnels=project_tunnels
            )
            ramp = fit_west_ramp(axis, terminal, prepared, proposal)
            project_all = partial(
                north_tunnels, terminal, (*approaches, (axis, ramp, 1))
            )
            for i, window in enumerate((portal_window, north["shifted_window"])):
                source, world = _assemble(
                    window, snapshot, pins, cache, planned_tunnels=project_all
                )

                def project(xy, target=source):
                    return target.metric(
                        *(xy / terminal.metres + [terminal.lon, terminal.lat]).T
                    )

                bounds = np.array(north["overpass_bounds_m"]).reshape(2, 2)
                overpass = project(bounds).ravel()
                bores = project_all(source)
                result = check_north_openings(
                    world, bores[:-1], window["radius_m"], overpass
                )
                result["west_ramp"] = check_west_ramp(
                    source, world, shapely.transform(axis, project), bores[-1], proposal
                )
                print(json.dumps({"north_at": window["at"]} | result), flush=True)
                if args.north_mesh is not None and i == 0:
                    _write_mesh(args.north_mesh, (axis,), world, (), prefix="approach")
        reviews = (
            (layout["windows"], args.mesh, False),
            (layout["river_windows"], args.river_mesh, True),
        )
        for windows, export, crossing in reviews:
            for i, window in enumerate(windows):
                source, world = _assemble(
                    window, catalog["source_snapshot"], pins, cache
                )
                axes, surface = (
                    ((), {}) if crossing else check_lanes(source, world, layout)
                )
                products, underground = check_bores(
                    design, source, world, window["radius_m"], require_crossing=crossing
                )
                print(json.dumps(window | surface | underground), flush=True)
                if export is not None and i == 0:
                    _write_mesh(export, axes, world, products, prefix="bore")


def _write_mesh(path, axes, world, products, *, prefix):
    arrays = {f"lane-{j}": shapely.get_coordinates(axis) for j, axis in enumerate(axes)}
    layers = (
        *world.items(),
        *((f"{prefix}{j}-{name}", (v, f)) for j, (name, v, f) in enumerate(products)),
    )
    for material, (vertices, faces) in layers:
        arrays[material + ":v"] = vertices
        arrays[material + ":f"] = faces
    np.savez_compressed(path, **arrays)


if __name__ == "__main__":
    main()
