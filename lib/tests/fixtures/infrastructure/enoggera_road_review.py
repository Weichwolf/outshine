"""Replay the authored motorway connection to the Enoggera Creek viaduct."""

import argparse
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_connection import cubic_road_connection
from outshine.architecture.transport.road_deck_connection import (
    fit_road_deck_connection,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.contracts import Mesh
from outshine.geometry.clearance import vertical_clearance
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.world import sources
from shapely.ops import substring

from .north_road_review import _course
from .route_review import HERE, _assemble, _offline
from .surface_road_review import _write_mesh
from .west_road_review import _port, replace_west_features


def _surface_reservations(world, materials, domain, clearance, *, parent=None):
    bounds = np.asarray(domain.bounds).reshape(2, 2)
    for material in materials:
        if material not in world:
            continue
        vertices, faces = map(np.asarray, world[material])
        points = vertices[faces, :2]
        selected = (points.max(axis=1) >= bounds[0]).all(axis=1) & (
            points.min(axis=1) <= bounds[1]
        ).all(axis=1)
        a, b = (points[:, 1:] - points[:, :1]).transpose(1, 0, 2)
        cross = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
        if parent is None:
            selected &= cross > 1e-8
        else:
            gap = abs(vertices[faces, 2] + SLAB_DEPTH - parent.height(points))
            selected &= (cross < -1e-8) & np.any(gap > 0.002, axis=1)
        panels = shapely.polygons(points[selected])
        area = shapely.union_all(shapely.intersection(panels, domain))
        if area.area > 1e-7:
            yield Mesh(vertices, faces[selected]), area, clearance


def _check_route(source, world, plan, parent, drive, departure, receiving, owner):
    graph = source.transport_graph
    (route,) = (path for path in graph.paths if path.source[1] == owner)
    (main,) = (path for path in graph.paths if path.source[1] == departure)
    (collector,) = (path for path in graph.paths if path.source[1] == receiving)
    links = set(graph.connections("motor"))
    if (
        route.attributes.directions != (1,)
        or not any((node, route.nodes[0]) in links for node in main.nodes)
        or route.nodes[-1] not in collector.nodes[1:-1]
    ):
        raise ValueError(
            "The authored connection must preserve directed travel at both ports"
        )
    pavement = indexed_surface_elevations(world["road"])
    stations = np.linspace(0, drive.length, 1 + int(np.ceil(drive.length / 0.25)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(drive, stations))
    z = pavement(xy)
    if not np.isfinite(z).all():
        raise ValueError("The emitted carriageway loses support on the drive")
    grade = float(np.max(abs(np.diff(z) / np.diff(stations))))
    if grade > GRADE_LIMITS["motorway"] + 2e-5:
        raise ValueError(f"The emitted drive has an excessive grade: {grade:.5f}")
    road = plan.road
    xyz = road.top.vertices[road.top.triangles].mean(axis=1)
    error = float(np.max(abs(pavement(xyz[:, :2]) - xyz[:, 2])))
    if not np.isfinite(error) or error > 0.003:
        raise ValueError(f"Another surface covers the fitted approach: {error:.5f} m")

    underside = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
    walk = tuple(
        _surface_reservations(
            world, ("sidewalk", "unpaved path"), road.footprint, LOWER_CLEARANCE["path"]
        )
    )
    retained = shapely.union_all([area for _, area, _ in walk])
    if road.lower_routes.difference(retained).area > 0.005:
        raise ValueError("The connection removes part of the lower path")
    clearances = [vertical_clearance(floor, underside) for floor, _, _ in walk]
    if not clearances or any(
        not result["valid"]
        or result["minimum_clearance_m"] < LOWER_CLEARANCE["path"] - 0.003
        for result in clearances
    ):
        raise ValueError("The lower path must survive with full clearance")
    water = indexed_surface_elevations(world["water"])(xy)
    wet = np.isfinite(water)
    if not wet.any() or not np.allclose(
        z[wet], parent.height(xy[wet]), rtol=0, atol=0.003
    ):
        raise ValueError("The drive must cross the creek on the selected viaduct")
    return {
        "drive_m": drive.length,
        "maximum_grade": grade,
        "pavement_probes": len(xyz),
        "wet_probes": int(wet.sum()),
        "path_clearance_m": min(result["minimum_clearance_m"] for result in clearances),
        "suppressed_caps": sorted(
            {
                cap.source_id
                for cap in world.architecture.rejected_bridge_caps
                if cap.source_id is not None
                and road.footprint.intersects(cap.footprint)
            }
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    layout = json.loads((HERE / "brisbane-surface-roads.json").read_text())
    catalog = json.loads((HERE / "cases.json").read_text())
    north, west, design = (
        layout[key] for key in ("north_approach", "west_ramp", "enoggera_connection")
    )
    pins = {
        row["url"]: row["sha256"]
        for rows in catalog["sources"].values()
        for row in rows
    }
    pins.update(north["source_pins"])
    snapshot, cache = catalog["source_snapshot"], Path("build/reference-sources")
    with patch.object(sources, "acquire", partial(_offline, pins=pins)):
        frame = sources.LocalScene(
            dict(zip(("latitude", "longitude"), north["at"], strict=True)),
            snapshot,
            cache,
            north["radius_m"],
            pins=pins,
            optimize_bridge_surfaces=False,
        )

    mainline, incoming = _course(frame, (west["main"],))
    collector, outgoing = _course(frame, (design["carriageway"],))
    entry, start = _port(mainline, design["entry_north_m"])
    merge, end = _port(collector, design["merge_north_m"])
    _, exit_station = _port(collector, design["exit_north_m"])
    axis = cubic_road_connection(
        entry,
        merge,
        handles=design["handles"],
        minimum_radius_m=west["minimum_radius_m"],
        error_m=0.025,
    )
    if axis is None or incoming != 1 or outgoing != 1:
        raise ValueError("No tangent forward connection at the selected ports")
    owner = west["replaced"][0]
    kept = {owner: axis.coords}
    for identifier, course, station in (
        (west["main"], mainline, start),
        (design["carriageway"], collector, end),
    ):
        kept[identifier] = [
            *substring(course, 0, station).coords,
            *list(substring(course, station, course.length).coords)[1:],
        ]
    drive = shapely.LineString(
        [
            *substring(mainline, start - 4, start).coords,
            *list(axis.coords)[1:],
            *list(substring(collector, end, exit_station).coords)[1:],
        ]
    )
    vector_layers = sources.LocalScene.vector_layers

    def revise(scene, receipt, *, layers=None):
        data = vector_layers(scene, receipt, layers=layers)
        tile = tuple(receipt["tile"])
        if tile != tuple(west["tile"]):
            return data
        data = replace_west_features(data, tile, frame, west, kept)
        layer = data["transportation"]
        rows = [
            feature
            | {"properties": feature["properties"] | {"brunnel": "bridge", "layer": 1}}
            if feature["id"] == owner
            else feature
            for feature in layer["features"]
            if feature["id"] != west["landing"]
        ]
        return data | {"transportation": layer | {"features": rows}}

    for i, window in enumerate(design["windows"]):
        centre = np.asarray(window["offset_m"]) / frame.metres + [frame.lon, frame.lat]
        case = {"at": centre[::-1].tolist(), "radius_m": window["radius_m"]}
        _, baseline = _assemble(case, snapshot, pins, cache)
        captures = []

        def prepare(
            source, decks, *, window=window, baseline=baseline, captures=captures
        ):
            (parent,) = (deck for deck in decks if deck.outline_id == design["outline"])
            ((route, tags),) = (
                (geometry, tags)
                for name, geometry, tags in source.features
                if name == "transportation" and tags.get("id") == owner
            )
            ground = BridgeGround(source, *source.road_terrain.grid(window["radius_m"]))
            domain = route_area(route, west["width_m"]).difference(parent.footprint)
            plan = fit_road_deck_connection(
                route,
                tags,
                parent,
                ground,
                indexed_surface_elevations(baseline["road"]),
                cut_length_m=design["cut_length_m"],
                cut_depth_m=design["cut_depth_m"],
                occupied=shapely.union_all(
                    [
                        geometry
                        for name, geometry, _ in source.features
                        if name in {"water", "building"}
                    ]
                ),
                lower=tuple(
                    _surface_reservations(
                        baseline,
                        ("sidewalk", "unpaved path"),
                        domain,
                        LOWER_CLEARANCE["path"],
                    )
                ),
                upper=tuple(
                    _surface_reservations(
                        baseline,
                        ("bridge deck",),
                        domain,
                        DEFAULT_ROAD_CLEARANCE_M,
                        parent=parent,
                    )
                ),
            )
            if plan is None:
                raise ValueError(
                    "No certified full-width deck connection in the pinned window"
                )
            captures[:] = [(plan, parent)]
            return (plan,)

        with patch.object(sources.LocalScene, "vector_layers", revise):
            source, world = _assemble(
                case, snapshot, pins, cache, planned_connections=prepare
            )
        ((plan, parent),) = captures
        local = shapely.transform(
            drive,
            lambda xy, source=source: source.metric(
                *(xy / frame.metres + [frame.lon, frame.lat]).T
            ),
        )
        print(
            json.dumps(
                case
                | _check_route(
                    source,
                    world,
                    plan,
                    parent,
                    local,
                    west["main"],
                    design["carriageway"],
                    owner,
                )
            ),
            flush=True,
        )
        if i == 0 and args.mesh is not None:
            _write_mesh(args.mesh, (local,), world, (), prefix="approach")


if __name__ == "__main__":
    main()
