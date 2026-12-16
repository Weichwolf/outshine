"""Replay a narrower road crossing over the retained Enoggera rail yard."""

import argparse
import json
from functools import partial
from itertools import chain, pairwise
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.rail_turnouts import ALIGNMENT_ALLOWANCE_M
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    fit_road_span,
    grounded_ramp_layouts,
    plan_road_span,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from outshine.world.road_overpass_replacements import (
    _emitted_soffit,
    _surface,
    ground_port_heights,
)
from shapely.ops import substring

from .enoggera_diverge_review import _load_reference
from .enoggera_eastbound_review import _oriented_course
from .enoggera_road_review import _surface_reservations
from .route_review import _assemble
from .surface_road_review import _write_mesh

RAIL_CLEARANCE_M = LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED


def _road_axis(source, design, deck):
    identifiers = tuple(design["carriageway"])
    carriers = {
        id(axis): tags.get("id")
        for _, axis, tags in chain(source.features, source.viaduct_context)
        if id(axis) in deck.carriageways
    }
    if (
        not carriers
        or carriers.keys() != deck.carriageways
        or set(carriers.values()).difference(identifiers)
        or deck.tracks
        or deck.walks
    ):
        raise ValueError("The replacement must keep every user of the retired deck")
    graph = source.road_bridge_graph
    by_id = {identifier: [] for identifier in identifiers}
    for path in graph.bridge_road_paths:
        if path.source[1] in by_id and "motor" in path.attributes.public_modes:
            by_id[path.source[1]].append(path.nodes[:: path.attributes.directions[0]])
    links = set(graph.connections("motor"))
    for first, second in pairwise(identifiers):
        if not any(
            a[-1] == b[0] or (a[-1], b[0]) in links
            for a in by_id[first]
            for b in by_id[second]
        ):
            raise ValueError("The replacement must follow directed source connections")

    inlet, bridge, lead, continuation = (
        _oriented_course(source, identifier) for identifier in identifiers
    )
    outlet = shapely.line_merge(
        shapely.MultiLineString((lead, continuation)), directed=True
    )
    entry_m, exit_m = design["tie_reaches_m"]
    raw = shapely.line_merge(
        shapely.MultiLineString(
            (
                substring(inlet, inlet.length - entry_m, inlet.length),
                bridge,
                substring(outlet, 0, exit_m),
            )
        ),
        directed=True,
    )
    if raw.geom_type != "LineString":
        raise ValueError("The source courses do not meet in the direction of travel")
    points, _ = plan_horizontal_axis(
        shapely.get_coordinates(raw), design["horizontal_alignment"]
    )
    return shapely.LineString(points)


def _reservations(source, baseline, footprint, origin, decks):
    tracks = tuple(
        line for line in source.surface_rail_lines if line.intersects(footprint)
    )
    half_width = BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M
    vicinity = footprint.buffer(2 * half_width)
    sweep = polygonal_area(
        shapely.union_all(
            [line.intersection(vicinity).buffer(half_width) for line in tracks]
        ).intersection(footprint)
    )
    lower = (
        *(
            (surface, measured.union(sweep), clearance)
            for surface, measured, clearance in _surface_reservations(
                baseline, ("rail ballast",), footprint, RAIL_CLEARANCE_M
            )
        ),
        *_surface_reservations(
            baseline, ("sidewalk", "unpaved path"), footprint, LOWER_CLEARANCE["path"]
        ),
    )
    upper = tuple(
        (patch_mesh(overlap, deck.soffit, origin, 2), overlap, DEFAULT_ROAD_CLEARANCE_M)
        for deck in decks
        if (overlap := polygonal_area(deck.footprint.intersection(footprint))).area
        > 1e-6
    )
    return tracks, lower, upper


def _measure(world, road, axis, tie, tracks):
    distances = np.linspace(0, axis.length, 1 + int(np.ceil(axis.length / 0.20)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, distances))
    target = road.height(xy)
    target[[0, -1]] = tie(xy[[0, -1]])
    pavement = indexed_surface_elevations(world["road"])(xy, ceiling=target + 0.006)
    grade = float(np.max(np.abs(np.diff(pavement) / np.diff(distances))))
    if (
        not np.allclose(pavement, target, atol=0.006, rtol=0)
        or not grade <= GRADE_LIMITS["motorway"]
    ):
        raise ValueError(
            "The emitted carriageway must join its approaches at the allowed grade"
        )

    footprint = road.footprint
    bed = indexed_surface_elevations(world["rail ballast"])
    probes = [
        shapely.get_coordinates(shapely.segmentize(line.intersection(footprint), 0.15))
        for line in tracks
    ]
    if not probes or not np.isfinite(bed(np.concatenate(probes))).all():
        raise ValueError("The rail formations must run under the complete crossing")
    underside = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
    gaps = []
    for rail, area, _ in _surface_reservations(
        world, ("rail ballast",), footprint, RAIL_CLEARANCE_M
    ):
        points, i, j = surface_overlay(underside, rail, area)
        gaps.extend(face_height(underside, i, points) - face_height(rail, j, points))
    if not gaps or min(gaps) < RAIL_CLEARANCE_M - 3e-6:
        raise ValueError(
            "The emitted soffit must clear the entire fitted rail formation"
        )
    return {
        "drive_m": axis.length,
        "pavement_probes": len(xy),
        "maximum_grade": grade,
        "tracks": len(tracks),
        "rail_probes": sum(map(len, probes)),
        "rail_clearance_m": min(gaps) - RAIL_TOP_ABOVE_BED,
    }


def _run_window(case, design, snapshot, pins, cache, *, mapped_ports):
    _, baseline = _assemble(case, snapshot, pins, cache)
    pavement = indexed_surface_elevations(baseline["road"])
    plans = []
    radius = case["radius_m"]

    def prepare(source, decks):
        old = next(deck for deck in decks if deck.outline_id == design["retired_deck"])
        if mapped_ports:
            carriageways = {
                id(axis): (axis, tags)
                for layer, axis, tags in chain(source.features, source.viaduct_context)
                if layer == "transportation"
            }
            proposals = grounded_ramp_layouts(
                old,
                carriageways,
                source.road_bridge_context[0],
                shapely.box(-radius, -radius, radius, radius),
            )
        else:
            axis = _road_axis(source, design, old)
            width = design["width_m"]
            layout = plan_road_span(axis, width, design["tie_reaches_m"])
            if layout is None:
                raise ValueError("The authored carriageway must have a connected plan")
            proposals = ((layout, {"class": "motorway", "width": width}),)
        ground = BridgeGround(source, *source.road_terrain.grid(radius))
        occupied = shapely.union_all(
            [
                geometry
                for name, geometry, _ in source.features
                if name in {"building", "water"}
            ]
        )
        for layout, tags in proposals:
            axis = layout.axes[0]
            tracks, lower, upper = _reservations(
                source,
                baseline,
                layout.footprint,
                axis.coords[0],
                (deck for deck in decks if deck is not old),
            )
            fit = partial(
                fit_road_span,
                layout,
                tags,
                ground,
                occupied=occupied,
                cut_depth_m=design["cut_depth_m"],
                lower=lower,
                upper=upper,
                replaces=old.footprint,
            )
            first = fit(pavement)
            if first is None:
                continue
            draft = assemble(source, radius, decks, planned_road_connections=(first,))
            tie = ground_port_heights(
                axis, pavement, indexed_surface_elevations(draft["road"])
            )
            plan = fit(tie)
            if plan is not None:
                plans.append((plan, axis, tie, tracks))
                return (plan,)
        raise ValueError(
            "No bounded ramp layout fits the kept ground uses and approaches"
        )

    _, world = _assemble(case, snapshot, pins, cache, planned_connections=prepare)
    plan, axis, tie, tracks = plans[0]
    return _measure(world, plan.road, axis, tie, tracks), axis, world


def _run_automatic(case, design, snapshot, pins, cache):
    source, world = _assemble(case, snapshot, pins, cache, automatic_overpasses=True)
    old = shapely.union_all(
        [
            geometry
            for name, geometry, tags in source.features
            if name == "transportation"
            and tags.get("id") == design["retired_deck"]
            and geometry.geom_type.endswith("Polygon")
        ]
    )
    crossing = [
        deck
        for deck in world.architecture.bridge_networks
        if deck.outline is not None and deck.outline.intersection(old).area > 1e-6
    ]
    if len(crossing) != 1:
        raise ValueError("The normal assembly must replace the disconnected overpass")
    road = crossing[0]
    (axis,) = road.axes
    pavement = indexed_surface_elevations(world.ground_pavement("road"))
    tie = ground_port_heights(axis, pavement, pavement)
    tracks = [
        line for line in source.surface_rail_lines if line.intersects(road.footprint)
    ]
    passage = []
    soffit = _emitted_soffit(world, road)
    if soffit is None or not world.architecture.overpass_lower_routes:
        raise ValueError(
            "The native plan must publish the lower crossing and its soffit"
        )
    for route in world.architecture.overpass_lower_routes:
        floor, area = _surface(world, route.material, route.area, at_grade=True)
        if floor is None or not area.buffer(CONTACT_TOLERANCE_M).covers(route.pavement):
            raise ValueError("The lower crossing loses retained pavement width")
        points, a, b = surface_overlay(soffit, floor, route.pavement)
        gaps = face_height(soffit, a, points) - face_height(floor, b, points)
        if not len(gaps) or gaps.min() < route.clearance_m - CONTACT_TOLERANCE_M:
            raise ValueError("The emitted soffit constricts the lower crossing")
        passage.append(
            {
                "way": route.source_way,
                "retained_area_m2": route.pavement.area,
                "minimum_clearance_m": float(gaps.min()),
            }
        )
    return (
        _measure(world, road, axis, tie, tracks) | {"lower_crossings": passage},
        axis,
        world,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mapped-ports", action="store_true")
    modes.add_argument("--automatic", action="store_true")
    args = parser.parse_args()
    layout, frame, snapshot, pins, cache = _load_reference()
    design = layout["enoggera_rail_overpass"]
    for i, window in enumerate(design["windows"]):
        lon, lat = np.asarray(window["offset_m"]) / frame.metres + [
            frame.lon,
            frame.lat,
        ]
        case = window | {"at": (lat, lon)}
        if args.automatic:
            result, axis, world = _run_automatic(case, design, snapshot, pins, cache)
        else:
            result, axis, world = _run_window(
                case, design, snapshot, pins, cache, mapped_ports=args.mapped_ports
            )
        print(json.dumps(window | result), flush=True)
        if args.mesh and i == 0:
            _write_mesh(args.mesh, (axis,), world, (), prefix="rail-overpass")


if __name__ == "__main__":
    main()
