"""Replay the Enoggera fork through its three ground and two deck contacts."""

import argparse
import json
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    RoadFeeder,
    fit_road_span,
    plan_road_span,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.world import mesh, sources
from outshine.world.road_deck_repairs import _lower_surfaces
from outshine.world.road_overpass_replacements import _surface
from shapely.ops import substring

from .enoggera_interchange_review import _directed, _load_reference
from .route_review import _assemble, _offline


def _deck_lead(source, decks, exit_route, width):
    axis = _directed(source, exit_route["ways"])
    deck = decks[exit_route["outline"]]
    seats = [
        segment
        for segment in shapely.get_parts(axis.intersection(deck.pavement))
        if segment.geom_type == "LineString" and segment.length > 2 * width
    ]
    start, available = min(
        (axis.project(shapely.Point(seat.coords[0])), seat.length) for seat in seats
    )
    return substring(axis, 0, start + min(12.0, available / 2)), deck


def _plan(source, decks, design):
    keys = "approach", "north", "west"
    approach, north, west = legs = tuple(design[key] for key in keys)
    first = tuple(_directed(source, route["ways"][:1]) for route in legs)
    cut_lengths = tuple(
        axis.length - route["port_m"] for axis, route in zip(first, legs, strict=True)
    )
    axes = tuple(_directed(source, route["ways"]) for route in legs)
    trunk, long_feeder, west_feeder = (
        substring(axis, route["port_m"], axis.length)
        for axis, route in zip(axes, legs, strict=True)
    )
    tags = next(
        tags
        for name, _, tags in source.features
        if name == "transportation" and tags.get("id") == approach["ways"][-1]
    )
    width = carriageway_width(tags)
    east, east_deck = _deck_lead(source, decks, design["east_exit"], width)
    south, south_deck = _deck_lead(source, decks, design["south_exit"], width)
    spine = shapely.LineString([*trunk.coords, *east.coords[1:]])
    plan = plan_road_span(
        spine,
        width,
        (cut_lengths[0], 0),
        deck_ends=(None, east_deck),
        feeders=(
            RoadFeeder(south.reverse(), deck=south_deck),
            RoadFeeder(long_feeder, cut_lengths[1], receiving_axis=1),
            RoadFeeder(west_feeder, cut_lengths[2], receiving_axis=2),
        ),
    )
    if plan is None:
        raise ValueError("The observed arms do not form a buildable fork layout")
    owned = frozenset(route["ways"][0] for route in (approach, north, west))
    reach = plan.cuts.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
    protected = shapely.union_all(
        [
            route_area(geometry, width)
            for name, geometry, properties in source.features
            if name == "transportation"
            and properties.get("id") not in owned
            and geometry.intersects(reach)
            and (width := at_grade_width(properties)) is not None
        ]
    )
    return replace(plan, cuts=reach.difference(protected), ground_sources=owned), tags


def _clearance_floors(world, plan):
    for name, floor, domain, clearance in _lower_surfaces(world, plan.footprint):
        if name in ("road", "unpaved road"):
            domain = domain.difference(plan.cuts)
        if domain.area >= 1e-7:
            yield floor, domain, clearance
    for parts in (world["bridge deck"], *world.raised_pavement()):
        floor, domain = _surface({"bridge deck": parts}, "bridge deck", plan.footprint)
        if domain.area > 1e-6:
            yield floor, domain, DEFAULT_ROAD_CLEARANCE_M


def _measure(world, plan, connection, floors, grade_limit):
    road = connection.road
    pavement = indexed_surface_elevations(world["road"])
    ground = indexed_surface_elevations(world.ground_pavement("road"))
    stations = 0
    maximum_grade = 0.0
    for axis in plan.axes:
        at = np.linspace(
            0.001, axis.length - 0.001, 1 + int(np.ceil(axis.length / 0.2))
        )
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, at))
        aim = road.height(xy)
        built = pavement(xy, ceiling=aim + PAVEMENT_SEAM_M)
        if not np.allclose(built, aim, atol=PAVEMENT_SEAM_M, rtol=0):
            raise ValueError("The built fork loses part of a required course")
        maximum_grade = max(
            maximum_grade, float(np.max(abs(np.diff(built) / np.diff(at))))
        )
        stations += len(at)
    if maximum_grade > grade_limit:
        raise ValueError("The built fork exceeds the grade limit")

    seams = [(edge, ground) for edge in plan.ground_edges]
    seams.extend((contact.edge, pavement) for _, contact in plan.deck_joins)
    maximum_step = 0.0
    for edge, outside in seams:
        along = np.subtract(edge.coords[-1], edge.coords[0])
        step = 0.001 * along[::-1] * [-1, 1] / np.linalg.norm(along)
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                edge, np.linspace(0.05, 0.95, 25), normalized=True
            )
        )
        if not shapely.contains_xy(plan.footprint, *(points[len(points) // 2] + step)):
            step = -step
        design = road.height(points + step)
        entering = outside(points - step, ceiling=design + PAVEMENT_SEAM_M)
        leaving = pavement(points + step, ceiling=design + PAVEMENT_SEAM_M)
        if (
            not np.isfinite(entering).all()
            or not np.isfinite(leaving).all()
            or not np.allclose(entering, leaving, atol=PAVEMENT_SEAM_M, rtol=0)
        ):
            raise ValueError("The built fork has a gap across a contact")
        maximum_step = max(maximum_step, float(np.max(abs(entering - leaving))))

    minimum_clearance = np.inf
    for floor, domain, limit in floors:
        xy, upper, lower = surface_overlay(road.top, floor, domain)
        if not len(xy):
            continue
        separation = face_height(road.top, upper, xy) - face_height(floor, lower, xy)
        clearance = float(np.min(separation)) - SLAB_DEPTH
        if clearance < limit - CONTACT_TOLERANCE_M:
            raise ValueError("The fitted slab cuts through a retained crossing")
        minimum_clearance = min(minimum_clearance, clearance)
    return {
        "course_lengths_m": [axis.length for axis in plan.axes],
        "pavement_stations": stations,
        "seam_probes": 25 * len(seams),
        "maximum_step_m": maximum_step,
        "maximum_grade": maximum_grade,
        "minimum_clearance_m": minimum_clearance,
    }


def _review(design, snapshot, pins, cache):
    case = design["window"]
    calls, decks = {}, {}
    assemble = mesh._assemble

    def record(*args, **kwargs):
        world = assemble(*args, **kwargs)
        if world is not None:
            calls[id(world)] = args, kwargs
        return world

    def retain(source, observed):
        decks.update((deck.outline_id, deck) for deck in observed if deck.outline_id)
        return observed, ()

    with patch.object(mesh, "_assemble", record):
        source, baseline = _assemble(
            case, snapshot, pins, cache, automatic_overpasses=True, revise_decks=retain
        )
    with patch.object(sources, "acquire", partial(_offline, pins=pins)):
        plan, tags = _plan(source, decks, design)
        ground = BridgeGround(source, *source.road_terrain.grid(case["radius_m"]))
        load = baseline.ground_pavement("road")
        floors = tuple(_clearance_floors(baseline, plan))
        connection = fit_road_span(
            plan,
            tags,
            ground,
            indexed_surface_elevations(load),
            cut_depth_m=design["cut_depth_m"],
            occupied=shapely.union_all(baseline.architecture.building_footprints),
            ground_pavement=Mesh(*load),
            lower=floors,
        )
        if connection is None:
            raise ValueError("The fork does not fit on the five observed contacts")
        args, options = calls[id(baseline)]
        connections = (*options.get("planned_road_connections", ()), connection)
        world = assemble(*args, **(options | {"planned_road_connections": connections}))
    if world is None or not any(
        road is connection.road for road in world.architecture.bridge_networks
    ):
        raise ValueError("Scene assembly did not mount the fitted fork")
    return (
        _measure(world, plan, connection, floors, GRADE_LIMITS[tags["class"]]),
        world,
        plan,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    config, _, snapshot, pins, cache = _load_reference()
    report, world, plan = _review(config["enoggera_fork"], snapshot, pins, cache)
    print(json.dumps(report), flush=True)
    if args.mesh:
        np.savez_compressed(
            args.mesh,
            **{
                name + ":v": np.asarray(pair[0])
                for name, pair in world.items()
                if len(pair[1])
            },
            **{
                name + ":f": np.asarray(pair[1])
                for name, pair in world.items()
                if len(pair[1])
            },
            **{
                f"line-{i}": np.asarray(axis.coords) for i, axis in enumerate(plan.axes)
            },
        )


if __name__ == "__main__":
    main()
