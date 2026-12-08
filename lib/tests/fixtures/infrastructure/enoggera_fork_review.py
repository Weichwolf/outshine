"""Replay shared motorway forks and deck contacts in Enoggera."""

import argparse
import json
from dataclasses import replace
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.layered_path_fit import seat_layered_path
from outshine.architecture.transport.layered_path_routes import layered_path_routes
from outshine.architecture.transport.road_bridge_networks import ROAD_DECK_GUARD_WIDTH_M
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    fit_road_span,
    ground_port_combinations,
    ground_port_stations,
    reframe_fitted_span,
)
from outshine.architecture.transport.road_fork_inlets import road_fork_inlets
from outshine.architecture.transport.road_forks import (
    mapped_road_forks,
    road_fork_exits,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS, carriageway_width
from outshine.architecture.transport.road_terminals import mapped_road_terminals
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.geodesy import LocalMetricFrame
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
)
from outshine.world import mesh, sources
from outshine.world.layered_path_repairs import receiving_walk_deck
from outshine.world.road_connection_repairs import (
    accepts_road_connection,
    protected_road_cuts,
)
from outshine.world.road_deck_repairs import _lower_surfaces, measure_deck_transition
from outshine.world.road_fork_repairs import _fork_layout
from outshine.world.road_overpass_replacements import _surface

from .enoggera_interchange_review import _directed, _load_reference
from .route_review import _assemble, _offline


def _source_fork(source, decks, design):
    radius = design["window"]["radius_m"]
    extent = shapely.box(-radius, -radius, radius, radius)
    expected = tuple(design["approach"]["ways"])
    matches = [
        fork
        for fork in mapped_road_forks(source.transport_graph, source.metric, extent)
        if (fork.inlet.sections[-1][0], *(way for way, _, _ in fork.stem.sections))
        == expected
    ]
    if len(matches) != 1:
        raise ValueError("The pinned ground approach must lead to one directed fork")
    (fork,) = matches
    tags = dict(fork.tags)
    width = carriageway_width(tags)
    ways = {
        id(axis): row["id"]
        for name, axis, row in (*source.features, *source.viaduct_context)
        if name == "transportation" and "id" in row
    }
    exits = {
        seat.deck.outline_id: seat
        for seat in road_fork_exits(
            fork, source.transport_graph, source.metric, decks.values(), ways, width
        )
        if seat.deck is not None
    }
    if exits.keys() != {
        design[name]["outline"] for name in ("east_exit", "south_exit")
    }:
        raise ValueError("The observed fork must retain both paved deck exits")
    ordered = tuple(
        exits[design[name]["outline"]] for name in ("east_exit", "south_exit")
    )
    inlets = road_fork_inlets(source.transport_graph, fork, ordered, source.metric)
    if tuple(tuple(way for way, _, _ in extra.course.sections) for extra in inlets) != (
        tuple(design["north"]["ways"]),
        tuple(design["west"]["ways"]),
    ):
        raise ValueError("The observed fork must retain both nested ground approaches")
    return fork, tags, width, ordered, inlets


def _plan(source, design, stations, observed):
    fork, tags, width, exits, inlets = observed
    offset = fork.inlet.axis.length - fork.inlet.sections[-1][2].length
    plan, _ = _fork_layout(
        fork, width, (stations[0] + offset, *stations[1:]), exits, inlets
    )
    if plan is None:
        return None, tags
    owned = frozenset(design[name]["ways"][0] for name in ("approach", "north", "west"))
    plan = replace(plan, ground_sources=owned)
    return replace(plan, cuts=protected_road_cuts(source, plan)), tags


def _clearance_floors(world, footprint, cuts):
    for name, floor, domain, clearance in _lower_surfaces(world, footprint):
        if name in ("road", "unpaved road"):
            domain = domain.difference(cuts)
        if domain.area >= 1e-7:
            yield floor, domain, clearance
    for parts in (world["bridge deck"], *world.raised_pavement()):
        floor, domain = _surface({"bridge deck": parts}, "bridge deck", footprint)
        if domain.area > 1e-6:
            yield floor, domain, DEFAULT_ROAD_CLEARANCE_M


def _station_choices(source, design, pavement, search):
    approaches = tuple(design[key] for key in ("approach", "north", "west"))
    if not search:
        yield tuple(leg["port_m"] for leg in approaches)
        return
    by_way = {
        tags["id"]: tags
        for layer, _, tags in source.features
        if layer == "transportation" and "id" in tags
    }
    ways = tuple(leg["ways"][0] for leg in approaches)
    choices = tuple(
        ground_port_stations(
            _directed(source, (way,)),
            carriageway_width(by_way[way]),
            pavement,
            GRADE_LIMITS[by_way[way]["class"]],
        )
        for way in ways
    )
    yield from ground_port_combinations(choices, 24)


def _measure(world, connection, floors, grade_limit):
    road = connection.road
    pavement = indexed_surface_elevations(world["road"])
    ground = indexed_surface_elevations(world.ground_pavement("road"))
    stations = 0
    maximum_grade = 0.0
    for axis in road.axes:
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

    ground_count = (
        len(road.anchors) - len(connection.contacts) - len(connection.span_seams)
    )
    seams = [(edge, ground) for edge in road.anchors[:ground_count]]
    seams.extend((contact.edge, pavement) for contact in connection.contacts)
    seams.extend((edge, pavement) for edge in connection.span_seams)
    seams = [
        (edge, outside) for seam, outside in seams for edge in shapely.get_parts(seam)
    ]
    maximum_step = 0.0
    for edge, outside in seams:
        along = np.subtract(edge.coords[-1], edge.coords[0])
        step = 0.001 * along[::-1] * [-1, 1] / np.linalg.norm(along)
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                edge, np.linspace(0.05, 0.95, 25), normalized=True
            )
        )
        if not shapely.contains_xy(road.footprint, *(points[len(points) // 2] + step)):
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
        "course_lengths_m": [axis.length for axis in road.axes],
        "pavement_stations": stations,
        "seam_probes": 25 * len(seams),
        "maximum_step_m": maximum_step,
        "maximum_grade": maximum_grade,
        "minimum_clearance_m": minimum_clearance,
    }


def _fit(source, baseline, decks, design, search):
    ground = BridgeGround(
        source, *source.road_terrain.grid(design["window"]["radius_m"])
    )
    load = baseline.ground_pavement("road")
    pavement = Mesh(*load)
    height = indexed_surface_elevations(load)
    occupied = shapely.union_all(baseline.architecture.building_footprints)
    observed = _source_fork(source, decks, design)
    for attempts, stations in enumerate(
        _station_choices(source, design, pavement, search), 1
    ):
        plan, tags = _plan(source, design, stations, observed)
        if plan is None:
            continue
        floors = tuple(_clearance_floors(baseline, plan.footprint, plan.cuts))
        connection = fit_road_span(
            plan,
            tags,
            ground,
            height,
            cut_depth_m=design["cut_depth_m"],
            occupied=occupied,
            ground_pavement=pavement,
            lower=floors,
        )
        if connection is not None:
            return connection, floors, GRADE_LIMITS[tags["class"]], attempts, stations
    raise ValueError("No fork fits within the port search budget")


def _path_contacts(source, world, road, radius):
    extent = shapely.box(-radius, -radius, radius, radius)
    found = []
    for path in layered_path_routes(source.transport_graph, source.metric, extent):
        if not path.axis.intersects(road.footprint):
            continue
        bridge, _ = _surface(world, path.bridge.material, path.bridge.axis.buffer(12.0))
        ground, _ = _surface(
            world, path.ground.material, path.ground.axis.buffer(12.0), at_grade=True
        )
        if bridge is None or ground is None:
            continue
        for seat in seat_layered_path(
            path, bridge, ground, extent, width_m=path.width_m
        ):
            carrier = receiving_walk_deck(
                world.architecture.viaducts, path, seat.edge_profiles[0]
            )
            if carrier is None:
                continue
            found.append(
                {
                    "sources": [
                        arm.source[1]
                        for arm in (path.bridge.route, path.source, path.ground.route)
                    ],
                    "source_gap_m": path.ground_gap_m,
                    "seat_setback_m": seat.setbacks_m,
                    "receiving_deck": carrier.outline_id,
                    "clear_width_m": path.width_m,
                    "toward_ground": sorted(path.toward_ground),
                    "toward_bridge": sorted(path.toward_bridge),
                }
            )
            break
    if not found:
        raise ValueError("No layered access corridor has two paved contacts")
    return found


def _mounted_paths(world):
    if not world.architecture.fitted_paths:
        raise ValueError("No layered access path passed scene acceptance")
    return [
        {
            "length_m": path.ground.route.line.length
            + path.suspended.route.line.length,
            "paved_area_m2": path.ground.footprint.area + path.suspended.footprint.area,
            "supports": len(path.columns),
            "rejected_cap_sources": sorted({key for key, _ in path.blocked_caps}),
        }
        for path in world.architecture.fitted_paths
    ]


def _review(
    design,
    snapshot,
    pins,
    cache,
    *,
    search=False,
    reference=None,
    prepare_only=False,
    path_contacts=False,
    mount_paths=False,
):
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

    with (
        patch.object(mesh, "_assemble", record),
        patch.object(mesh, "road_fork_repairs", return_value=iter(())),
    ):
        source, baseline = _assemble(
            case, snapshot, pins, cache, automatic_overpasses=True, revise_decks=retain
        )
    with patch.object(sources, "acquire", partial(_offline, pins=pins)):
        frame = LocalMetricFrame(
            source.lat, source.lon, source.datum, tuple(source.metres)
        )
        if reference is None:
            connection, floors, grade, attempts, stations = _fit(
                source, baseline, decks, design, search
            )
            if prepare_only:
                return connection, frame, grade, stations
        else:
            original, origin, grade, stations = reference
            connection = reframe_fitted_span(original, origin, frame)
            road = connection.road
            floors = tuple(
                _clearance_floors(baseline, road.footprint, road.ground_pavement)
            )
            attempts = 0
        args, options = calls[id(baseline)]
        if mount_paths:
            options = {
                name: value
                for name, value in options.items()
                if name != "planned_paths"
            }
        connections = (*options.get("planned_road_connections", ()), connection)
        build = mesh.assemble if mount_paths else assemble
        world = build(*args, **(options | {"planned_road_connections": connections}))
    if world is None or not any(
        road is connection.road for road in world.architecture.bridge_networks
    ):
        raise ValueError("Scene assembly did not mount the fitted fork")
    report = _measure(world, connection, floors, grade)
    if mount_paths:
        report["baseline_paths"] = _mounted_paths(baseline)
        report["mounted_paths"] = _mounted_paths(world)
    if path_contacts:
        report["path_contacts"] = _path_contacts(
            source, world, connection.road, case["radius_m"]
        )
    if reference is not None:
        before_z = original.road.top.vertices[:, 2] + origin.datum
        after_z = connection.road.top.vertices[:, 2] + frame.datum
        report["maximum_reprojection_height_error_m"] = float(
            np.max(abs(before_z - after_z))
        )
    return (
        report | {"port_attempts": attempts, "port_stations_m": stations},
        world,
        connection.road,
    )


def _installed_fork(world, expected):
    matches = [
        fork
        for fork in world.architecture.road_forks
        if expected.issubset(
            {way for way, _, _ in fork.connection.replaced_source_sections}
        )
    ]
    if len(matches) != 1:
        raise ValueError(f"Ordinary assembly must mount a fork for {sorted(expected)}")
    (fork,) = matches
    return fork


def _native_review(
    design, snapshot, pins, cache, path_contacts, mount_paths, airport=None
):
    window = design["window"]
    source, world = _assemble(window, snapshot, pins, cache, automatic_overpasses=True)
    expected = {
        way
        for name in ("approach", "north", "west")
        for way in design[name]["ways"][1:]
    }
    fork = _installed_fork(world, expected)
    exits = {contact.outline_id for contact in fork.connection.contacts}
    if exits != {design[name]["outline"] for name in ("east_exit", "south_exit")}:
        raise ValueError("Ordinary assembly must preserve both deck exits")
    inlets = len(fork.connection.road.anchors) - len(fork.connection.contacts)
    if inlets != 3:
        raise ValueError(
            "Ordinary assembly must tie all three inlets to ground pavement"
        )
    floors = tuple(terms[1:] for terms in fork.floors)
    report = _measure(world, fork.connection, floors, GRADE_LIMITS["motorway"])
    report["deck_exits"] = sorted(exits)
    report["ground_inlets"] = inlets
    if mount_paths:
        report["mounted_paths"] = _mounted_paths(world)
    if path_contacts:
        report["path_contacts"] = _path_contacts(
            source, world, fork.connection.road, window["radius_m"]
        )
    if airport:
        fork = _installed_fork(world, set(airport["sections"]))
        exits = {contact.outline_id for contact in fork.connection.contacts}
        ground = len(fork.connection.road.anchors) - len(fork.connection.contacts)
        if exits != {airport["deck_exit"]} or ground != 2:
            raise ValueError(
                "The airport fork must retain both ground ties and its deck exit"
            )
        floors = tuple(terms[1:] for terms in fork.floors)
        report["airport_fork"] = _measure(
            world, fork.connection, floors, GRADE_LIMITS["motorway"]
        )
    return report, world, fork.connection.road


def _terminal_review(design, snapshot, pins, cache):
    _, world = _assemble(
        design["window"], snapshot, pins, cache, automatic_overpasses=True
    )
    reports = {}
    road = None
    expected_decks = set(design["decks"])
    split_decks = set(design["split_decks"])
    split, merge, outlet = None, None, None
    for repair in world.architecture.road_terminal_connections:
        connection = repair.connection
        decks = {contact.outline_id for contact in connection.contacts}
        ways = {
            way for way, layer, _ in connection.replaced_source_sections if layer == 0
        }
        elevated = {
            way for way, layer, _ in connection.replaced_source_sections if layer > 0
        }
        if decks == split_decks:
            retired = {row.source for row in connection.road.ground_replacements}
            if ways != set(design["split_ways"]) or retired != ways:
                raise ValueError(
                    "The split must consume exactly its own ground approaches"
                )
            if elevated != set(design["split_deck_ways"]):
                raise ValueError("The split must consume exactly its own deck ends")
            if len(connection.road.axes) != 2:
                raise ValueError("The split must keep both movements from the trunk")
            split = repair
        if decks == {design["merge_deck"]} and len(connection.contacts) == 2:
            land = {row.source for row in connection.road.ground_replacements}
            if elevated != set(design["merge_elevated_ways"]) or land != set(
                design["merge_ground_ways"]
            ):
                raise ValueError(
                    "The merge must own its elevated link and both ground arms"
                )
            merge = repair
        if decks == {design["single_outlet_deck"]} and set(
            design["single_outlet_ground_ways"]
        ).issubset(ways):
            if len(connection.contacts) != 1 or len(connection.road.anchors) != 2:
                raise ValueError("The single deck outlet must reach level pavement")
            outlet = repair
        if decks != expected_decks:
            continue
        if len(ways) != 1:
            raise ValueError("The west approaches must retain separate carriageways")
        (way,) = ways
        reports[way] = _measure(
            world,
            connection,
            tuple(floor[1:] for floor in repair.floors),
            GRADE_LIMITS["motorway"],
        )
        road = connection.road
    if reports.keys() != set(design["ground_ways"]):
        raise ValueError(f"Missing west bridge approach: {reports.keys()}")
    if split is None:
        raise ValueError("The westbound split must join both receiving decks")
    if merge is None:
        raise ValueError("The eastbound merge must reach two seats on the shared deck")
    if outlet is None:
        raise ValueError("The single carriageway must join the paved ground outlet")
    split_road = split.connection.road
    bottom = indexed_surface_elevations(world.ground_pavement("road"))
    branch = split_road.axes[1]
    at = np.linspace(4.0, branch.length - 4.0, 1 + int(np.ceil(branch.length / 0.2)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(branch, at))
    if np.isfinite(bottom(xy)).any():
        raise ValueError("The retired branch still has ground pavement beneath it")
    split_report = _measure(
        world,
        split.connection,
        tuple(floor[1:] for floor in split.floors),
        GRADE_LIMITS["motorway"],
    )
    split_report["retired_branch_ground_probes"] = len(at)
    merge_report = _measure(
        world,
        merge.connection,
        tuple(floor[1:] for floor in merge.floors),
        GRADE_LIMITS["motorway"],
    )
    return (
        {
            "west_terminals": reports,
            "east_split": split_report,
            "east_merge": merge_report,
            "single_outlet": _measure(
                world,
                outlet.connection,
                tuple(floor[1:] for floor in outlet.floors),
                GRADE_LIMITS["motorway"],
            ),
        },
        world,
        road,
    )


def _coupled_approach_report(world, design):
    mounted = {
        (way, contact.outline_id): repair
        for repair in world.architecture.road_terminal_connections
        for contact in repair.connection.contacts
        for way, layer, _ in repair.connection.replaced_source_sections
        if layer == 0
    }
    if not set(map(tuple, design["retained_approaches"])).issubset(mounted):
        raise ValueError("The lower approach must preserve the existing terminals")
    outlet = design["lower_outlet"]
    exit_repair = mounted.get((outlet["ground_way"], outlet["outline"]))
    if exit_repair is None or not accepts_road_connection(world, exit_repair):
        raise ValueError("Ordinary assembly must seat the lower outlet")
    sections = exit_repair.connection.replaced_source_sections
    if not any(way == outlet["deck_way"] and layer > 0 for way, layer, _ in sections):
        raise ValueError("The lower outlet must claim its replaced elevated section")
    if any(
        gap.source_way == outlet["deck_way"]
        for gap in world.architecture.road_deck_end_gaps
    ):
        raise ValueError("The rebuilt lower outlet must close its observed gap")
    target = design["lower_approach"]
    repair = mounted.get((target["way"], target["destination"]))
    if repair is None or not accepts_road_connection(world, repair):
        raise ValueError("Ordinary assembly must seat the lower approach")
    road = repair.connection.road
    roof = next(
        (
            surface
            for surface in world.viaduct_surfaces
            if surface.deck.outline_id == target["overhead"]
        ),
        None,
    )
    if roof is None:
        raise ValueError("The lower approach must pass beneath the existing deck")
    vertices, faces = world["bridge deck"]
    swept = road.footprint.buffer(-ROAD_DECK_GUARD_WIDTH_M)
    soffit, area = _surface(
        {"deck": (vertices, faces[roof.faces["bridge deck"]])},
        "deck",
        swept.intersection(roof.deck.footprint),
        underside=True,
    )
    if soffit is None or area.is_empty:
        raise ValueError("The drawn deck must overlap the lower carriageway")
    xy, upper, lower = surface_overlay(soffit, road.top, area)
    if not len(xy):
        raise ValueError("The lower carriageway must have rendered headroom")
    gap = float(
        np.min(face_height(soffit, upper, xy) - face_height(road.top, lower, xy))
    )
    if gap < DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M:
        raise ValueError("Insufficient headroom above the lower approach")
    return _measure(
        world,
        repair.connection,
        tuple(row[1:] for row in repair.floors),
        GRADE_LIMITS["motorway"],
    ) | {"minimum_overhead_clearance_m": gap}


def _coupled_review(design, snapshot, pins, cache, upper_evidence):
    source, world = _assemble(
        design["window"], snapshot, pins, cache, automatic_overpasses=True
    )
    radius = design["window"]["radius_m"]
    expected = design["returning_terminal"]
    terminals = [
        run
        for run in mapped_road_terminals(
            source,
            world.architecture.viaducts,
            shapely.box(-radius, -radius, radius, radius),
            returning_only=True,
        )
        if run.tags["id"] == expected["way"]
        and run.deck.outline_id == expected["destination"]
    ]
    if len(terminals) != 1:
        raise ValueError(
            "The returning motorway terminal must resolve to its observed deck"
        )
    (transition,) = world.architecture.road_deck_transitions
    joined = [
        [app.deck.outline_id, app.source_way]
        for app in (transition.joint.departure, transition.joint.arrival)
    ]
    if joined != upper_evidence:
        raise ValueError(
            "The combined scene must retain the observed upper motorway joint"
        )
    upper_report = measure_deck_transition(
        world, transition.connection, transition.width
    )
    loop_repairs = [
        repair
        for repair in world.architecture.road_terminal_connections
        if any(
            way == expected["way"]
            for way, _, _ in repair.connection.replaced_source_sections
        )
    ]
    if len(loop_repairs) != 2 or not all(
        accepts_road_connection(world, item) for item in loop_repairs
    ):
        raise ValueError("Both returning terminal sections must be mounted together")
    if any(
        cap.source_id == expected["source_outline"] for cap in world.unfitted_routes
    ):
        raise ValueError("The mounted loop must retire its unfitted bridge outline")
    loop_reports = [
        _measure(
            world,
            item.connection,
            tuple(row[1:] for row in item.floors),
            GRADE_LIMITS["motorway"],
        )
        for item in loop_repairs
    ]
    interruption = design["interrupted_terminal"]
    owners = {(interruption["ground"], 0), (interruption["elevated"], 1)}
    recovery = [
        item
        for item in world.architecture.road_terminal_connections
        if owners.issubset(
            (way, level) for way, level, _ in item.connection.replaced_source_sections
        )
        and any(
            contact.outline_id == interruption["destination"]
            for contact in item.connection.contacts
        )
    ]
    if len(recovery) != 1 or not accepts_road_connection(world, recovery[0]):
        raise ValueError("An interrupted motorway terminal must connect both ports")
    interrupted_pavement = _measure(
        world,
        recovery[0].connection,
        tuple(row[1:] for row in recovery[0].floors),
        GRADE_LIMITS["motorway"],
    )
    merge = design["north_merge"]
    owners = {(way, 0) for way in merge["ground"]} | {(merge["elevated"], 1)}
    north = [
        item
        for item in world.architecture.road_forks
        if owners.issubset(
            (way, level) for way, level, _ in item.connection.replaced_source_sections
        )
    ]
    if len(north) != 1 or not accepts_road_connection(world, north[0]):
        raise ValueError("The northern motorway merge must preserve both ground drives")
    connection = north[0].connection
    if len(connection.road.axes) != 2 or tuple(
        contact.outline_id for contact in connection.contacts
    ) != (merge["destination"],):
        raise ValueError("Both northern motorway approaches must use the same deck")
    north_pavement = _measure(
        world,
        connection,
        tuple(row[1:] for row in north[0].floors),
        GRADE_LIMITS["motorway"],
    )
    group = tuple(_installed_fork(world, set(ids)) for ids in design["sections"])
    if not all(accepts_road_connection(world, item) for item in group):
        raise ValueError("Each member of the coupled fork must preserve its contacts")
    head, returning, below = (item.connection.road for item in group)
    reports = [
        _measure(
            world,
            item.connection,
            tuple(floor[1:] for floor in item.floors),
            GRADE_LIMITS["motorway"],
        )
        for item in group
    ]
    clearances = []
    for other in (returning, below):
        area = head.footprint.intersection(other.footprint)
        crossing = max(shapely.get_parts(area), key=lambda item: item.area)
        xy, high, low = surface_overlay(head.top, other.top, crossing)
        if not len(xy):
            raise ValueError("Both independent road crossings must be realized")
        clearance = (
            float(
                np.min(
                    face_height(head.top, high, xy) - face_height(other.top, low, xy)
                )
            )
            - SLAB_DEPTH
        )
        if clearance < DEFAULT_ROAD_CLEARANCE_M - CONTACT_TOLERANCE_M:
            raise ValueError("The mounted road crossing has insufficient headroom")
        clearances.append(clearance)
    decks = [
        deck
        for deck in world.architecture.viaducts
        if deck.outline_id == design["overhead_deck"] and deck.deck_grade is not None
    ]
    if len(decks) != 1:
        raise ValueError("The revised viaduct must be mounted with the coupled spans")
    axes = (*head.axes, *returning.axes, *below.axes)
    return (
        {
            "spans": reports,
            "crossing_clearances_m": clearances,
            "lower_approach": _coupled_approach_report(world, design),
            "returning_terminal_length_m": terminals[0].seat.length,
            "returning_pavement": loop_reports,
            "interrupted_terminal": interrupted_pavement,
            "north_merge": north_pavement,
            "upper_transition": upper_report,
        },
        world,
        replace(head, axes=axes),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    parser.add_argument("--shifted", action="store_true")
    parser.add_argument("--search", action="store_true")
    parser.add_argument("--path-contacts", action="store_true")
    parser.add_argument("--mount-paths", action="store_true")
    parser.add_argument("--native-fork", action="store_true")
    parser.add_argument("--airport", action="store_true")
    parser.add_argument("--east-terminals", action="store_true")
    parser.add_argument("--west-coupled", action="store_true")
    args = parser.parse_args()
    config, _, snapshot, pins, cache = _load_reference()
    design = config["enoggera_fork"]
    reference = None
    native = args.native_fork or args.airport
    airport = config["enoggera_airport_fork"] if args.airport else None
    if args.shifted and not native and not (args.east_terminals or args.west_coupled):
        reference = _review(
            design, snapshot, pins, cache, search=args.search, prepare_only=True
        )
    if airport:
        key = "shifted_window" if args.shifted else "window"
        design = design | {"window": airport[key]}
    elif args.shifted:
        design = design | {"window": design["shifted_window"]}
    if args.west_coupled:
        settings = config["enoggera_west_coupled"]
        key = "shifted_window" if args.shifted else "window"
        report, world, plan = _coupled_review(
            settings | {"window": settings[key]},
            snapshot,
            pins,
            cache,
            config["enoggera_interchange"]["upper_join"]["expected_evidence"],
        )
    elif args.east_terminals:
        terminal = config["enoggera_east_terminals"]
        key = "shifted_window" if args.shifted else "window"
        report, world, plan = _terminal_review(
            terminal | {"window": terminal[key]}, snapshot, pins, cache
        )
    elif native:
        report, world, plan = _native_review(
            design,
            snapshot,
            pins,
            cache,
            args.path_contacts,
            args.mount_paths,
            airport,
        )
    else:
        report, world, plan = _review(
            design,
            snapshot,
            pins,
            cache,
            search=args.search,
            reference=reference,
            path_contacts=args.path_contacts,
            mount_paths=args.mount_paths,
        )
    print(json.dumps(report), flush=True)
    if args.mesh:
        paths = {}
        for index, path in enumerate(world.architecture.fitted_paths):
            for name, part in (("suspended", path.suspended), ("ground", path.ground)):
                key = f"path-{index}-{name}"
                paths[key] = np.asarray(part.route.line.coords)
                paths[key + ":v"] = part.surface.mesh.vertices
                paths[key + ":f"] = part.surface.mesh.triangles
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
            **paths,
        )


if __name__ == "__main__":
    main()
