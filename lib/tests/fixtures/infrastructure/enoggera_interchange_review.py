"""Rebuild the six-port Enoggera study from pinned observations in two windows."""

import argparse
import json
from dataclasses import replace
from itertools import chain

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.rail_turnouts import ALIGNMENT_ALLOWANCE_M
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_connection import cubic_road_connection
from outshine.architecture.transport.road_deck_connection import (
    RoadFeeder,
    fit_road_span,
    plan_road_span,
)
from outshine.architecture.transport.road_grade_contacts import surface_index
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.road_surface_constraints import CHANNEL_CLEARANCE_M
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.road_overpass_replacements import PAVEMENT_SEAM_M
from shapely.ops import substring

from .enoggera_deck_join import enoggera_deck_join, measure_deck_join
from .enoggera_diverge_review import _load_reference
from .enoggera_road_review import _surface_reservations
from .enoggera_southwest_review import _axis
from .north_road_review import _course
from .route_review import _assemble

ALIGNMENT = {
    "model": "circle",
    "radius_m": 22.5,
    "error_m": 0.025,
    "end_guard_m": 1.875,
    "maximum_shift_m": 8,
}
LOWER_SURFACES = (
    ("water", ("water",), CHANNEL_CLEARANCE_M),
    ("rail_ballast", ("rail ballast",), LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED),
    ("pedestrian", ("sidewalk", "unpaved path"), LOWER_CLEARANCE["path"]),
)


def _window(frame, window):
    centre = np.asarray(window["offset_m"]) / frame.metres + [frame.lon, frame.lat]
    return {"at": centre[::-1].tolist(), "radius_m": window["radius_m"]}


def _directed(source, course):
    line, flow = _course(source, tuple(course))
    return line if flow == 1 else line.reverse()


def _port(line, station):
    xy = shapely.get_coordinates(
        shapely.line_interpolate_point(line, [station, station - 0.25, station + 0.25])
    )
    return xy[0], xy[2] - xy[1]


def _routes(source, frame, design, ramp):
    main = _axis(
        source,
        frame,
        ramp
        | {
            "carriageway": [*design["airport_approach"], *ramp["carriageway"]],
            "setback_m": [design["airport_setback_m"], ramp["setback_m"][1]],
        },
    )
    outlet = _directed(source, design["southeast_outlet"])
    tail = substring(outlet, 0, outlet.length - design["southeast_setback_m"])
    xy = np.asarray(tail.coords).copy()
    xy[0] = main.interpolate(main.project(shapely.Point(xy[0]))).coords[0]
    curved, _ = plan_horizontal_axis(xy, ALIGNMENT)
    routes = {"southwest": main, "southeast": shapely.LineString(curved).reverse()}
    for feeder in design["feeders"]:
        lead = _directed(source, feeder["course"])
        entry = _port(lead, feeder["entry_m"])
        prefix = ()
        if (follow := feeder.get("follow_to_m")) is not None:
            section = substring(lead, feeder["entry_m"], follow)
            prefix, _ = plan_horizontal_axis(
                shapely.get_coordinates(section), ALIGNMENT
            )
            entry = prefix[-1], prefix[-1] - prefix[-2]
        link = cubic_road_connection(
            entry,
            _port(routes[feeder["receives"]], feeder["merge_m"]),
            handles=feeder["handles"],
            minimum_radius_m=ALIGNMENT["radius_m"],
            error_m=ALIGNMENT["error_m"],
        )
        if link is None:
            raise ValueError(f"Unfit alignment for {feeder['name']}")
        routes[feeder["name"]] = (
            shapely.LineString([*prefix, *list(link.coords)[1:]])
            if len(prefix)
            else link
        )
    return routes


def _layout(routes, design, width):
    order = tuple(routes)
    layout = plan_road_span(
        routes["southwest"],
        width,
        design["main_cuts_m"],
        feeders=(
            RoadFeeder(routes["southeast"], design["southeast_cut_m"]),
            *(
                RoadFeeder(
                    routes[arm["name"]],
                    arm["cut_m"],
                    receiving_axis=order.index(arm["receives"]),
                )
                for arm in design["feeders"]
            ),
        ),
    )
    if layout is None:
        raise ValueError("The authored routes no longer form one connected layout")
    return layout


def _reservations(world, area):
    return {
        name: tuple(_surface_reservations(world, materials, area, clearance))
        for name, materials, clearance in LOWER_SURFACES
    }


def _retired_deck(source, decks, design, retired_id):
    retired = next(deck for deck in decks if deck.outline_id == retired_id)
    observed = {
        id(geometry): tags.get("id")
        for layer, geometry, tags in chain(source.features, source.viaduct_context)
        if layer == "transportation"
    }
    if (
        {observed.get(key) for key in retired.carriageways}
        != set(design["retired_carriageways"])
        or retired.tracks
        or retired.walks
    ):
        raise ValueError(
            "The replacement does not account for the retired deck's users"
        )
    return retired


def _crossing_tracks(source, area):
    tracks = tuple(
        axis
        for axis in source.surface_rail_lines
        if area.intersection(axis).length > CONTACT_TOLERANCE_M
    )
    if not tracks:
        raise ValueError("The interchange must exercise the lower railway")
    return tracks


def _fit(source, baseline, decks, layout, design, width, radius, retired_id):
    retired = _retired_deck(source, decks, design, retired_id)
    area = layout.footprint
    reservations = _reservations(baseline, area)
    tracks = _crossing_tracks(source, area)
    sweep = polygonal_area(
        area.intersection(
            shapely.union_all(
                shapely.buffer(tracks, BALLAST_WIDTH / 2 + ALIGNMENT_ALLOWANCE_M)
            )
        )
    )
    lower = [
        *reservations["pedestrian"],
        *(
            (mesh, domain.union(sweep), gap)
            for mesh, domain, gap in reservations["rail_ballast"]
        ),
    ]
    upper = []
    for deck in decks:
        overlap = polygonal_area(deck.footprint.intersection(area))
        if deck is retired or overlap.area <= 1e-6:
            continue
        if deck.outline_id in design["over_decks"]:
            rows, surface = lower, deck.height
        elif deck.outline_id in design["under_decks"]:
            rows, surface = upper, deck.soffit
        else:
            raise ValueError(f"Unclassified deck crossing {deck.outline_id}")
        mesh = patch_mesh(overlap, surface, np.asarray(layout.axes[0].coords[0]), 2)
        rows.append((mesh, overlap, DEFAULT_ROAD_CLEARANCE_M))
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    pavement = baseline.ground_pavement("road")
    plan = fit_road_span(
        layout,
        {"class": "motorway", "width": width},
        ground,
        indexed_surface_elevations(pavement),
        ground_pavement=Mesh(*pavement),
        cut_depth_m=design["cut_depth_m"],
        occupied=shapely.union_all(baseline.architecture.building_footprints),
        channel=reservations["water"],
        lower=lower,
        upper=upper,
        replaces=retired.footprint,
    )
    if plan is None:
        raise ValueError("No height fit for the six-port plan")
    return plan


def _frame_change(source, target):
    offset = target.metric(np.array([source.lon]), np.array([source.lat]))[0]
    return target.metres / source.metres, offset, source.datum - target.datum


def _project_mesh(mesh, scale, offset, datum_shift):
    vertices = mesh.vertices.copy()
    vertices[:, :2] = vertices[:, :2] * scale + offset
    vertices[:, 2] += datum_shift
    return Mesh(vertices, mesh.triangles)


def _project_plan(plan, source, target, retired):
    road = plan.road
    scale, offset, datum_shift = _frame_change(source, target)

    def project_shape(shape):
        return shapely.transform(shape, lambda xy: xy * scale + offset)

    axes = tuple(map(project_shape, road.axes))
    return replace(
        plan,
        road=replace(
            road,
            footprint=project_shape(road.footprint),
            lower_routes=project_shape(road.lower_routes),
            pier_exclusions=project_shape(road.pier_exclusions),
            outline=retired.footprint,
            top=_project_mesh(road.top, scale, offset, datum_shift),
            solid=_project_mesh(road.solid, scale, offset, datum_shift),
            ground_anchors=tuple(map(project_shape, road.ground_anchors)),
            deck_seams=tuple(map(project_shape, road.deck_seams)),
            axes=axes,
            carriageways=frozenset(map(id, axes)),
            ground_pavement=project_shape(road.ground_pavement),
        ),
    )


def _seam_jump(road, pavement):
    roof = surface_index(road.top)
    jumps = []
    for edge in road.pavement_contacts:
        points = shapely.get_coordinates(shapely.segmentize(edge, 0.05))
        sample = shapely.points(points)
        if not shapely.dwithin(
            sample, roof.geometries[roof.nearest(sample)], CONTACT_TOLERANCE_M
        ).all():
            raise ValueError("The fitted surface leaves an uncovered road contact")
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(
                edge, np.linspace(0.03, 0.97, 65), normalized=True
            )
        )
        dx, dy = points[-1] - points[0]
        step = 0.001 * np.array([-dy, dx]) / np.hypot(dx, dy)
        if shapely.contains_xy(road.footprint, *(xy[len(xy) // 2] + step)):
            step = -step
        inside = road.height(xy - step)
        outside = pavement(xy + step, ceiling=inside + PAVEMENT_SEAM_M)
        if not np.isfinite(inside).all() or not np.isfinite(outside).all():
            raise ValueError(
                "The emitted pavement does not seat across the road contact"
            )
        jumps.append(float(np.max(abs(inside - outside))))
    if max(jumps) > PAVEMENT_SEAM_M:
        raise ValueError("The emitted pavement leaves a step at a road contact")
    return max(jumps)


def _measure(world, plan, source):
    road = plan.road
    pavement = indexed_surface_elevations(world["road"])
    grades, paths = [], []
    for axis in road.axes:
        margin = CONTACT_TOLERANCE_M
        stations = np.linspace(
            margin, axis.length - margin, 1 + int(np.ceil(axis.length / 0.2))
        )
        xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
        target = road.height(xy)
        built = pavement(xy, ceiling=target + PAVEMENT_SEAM_M)
        if not np.isfinite(built).all() or not np.allclose(
            built, target, atol=PAVEMENT_SEAM_M, rtol=0
        ):
            raise ValueError(
                "The emitted road leaves a gap or a different surface on a chosen route"
            )
        grades.append(float(np.max(abs(np.diff(built) / np.diff(stations)))))
        paths.append(built + source.datum)
    if max(grades) > GRADE_LIMITS["motorway"]:
        raise ValueError("The emitted road exceeds the motorway grade")

    ballast = indexed_surface_elevations(world["rail ballast"])
    rail_probes = 0
    for axis in _crossing_tracks(source, road.footprint):
        for section in shapely.get_parts(axis.intersection(road.footprint.buffer(3))):
            if section.geom_type != "LineString":
                continue
            xy = shapely.get_coordinates(shapely.segmentize(section, 0.25))
            if not np.isfinite(ballast(xy)).all():
                raise ValueError(
                    "The assembled crossing breaks a retained rail formation"
                )
            rail_probes += len(xy)

    soffit = Mesh(road.top.vertices - [0, 0, SLAB_DEPTH], road.top.triangles)
    clearances = {}
    for name, rows in _reservations(world, road.footprint).items():
        shortest = np.inf
        for mesh, area, required in rows:
            xy, over, below = surface_overlay(soffit, mesh, area)
            gap = face_height(soffit, over, xy) - face_height(mesh, below, xy)
            shortest = min(shortest, gap.min(initial=np.inf))
            if shortest < required - CONTACT_TOLERANCE_M:
                raise ValueError(
                    f"The assembled crossing intrudes into the {name} clearance"
                )
        if not np.isfinite(shortest):
            raise ValueError(f"No emitted {name} surface to verify")
        clearances[name] = float(shortest)
    return {
        "pavement_probes": sum(len(path) for path in paths),
        "maximum_ground_seam_jump_m": _seam_jump(road, pavement),
        "maximum_grade": max(grades),
        "rail_probes": rail_probes,
        "clearance_m": clearances,
    }, paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upper-join", action="store_true")
    args = parser.parse_args()
    config, frame, snapshot, pins, cache = _load_reference()
    design, ramp = config["enoggera_interchange"], config["enoggera_southwest"]
    first = _window(frame, design["windows"][0])
    anchor, baseline = _assemble(first, snapshot, pins, cache)
    routes = _routes(anchor, frame, design, ramp)
    width = config["enoggera_east_diverge"]["width_m"]
    layout = _layout(routes, design, width)
    retired_id = ramp["retired_deck"]
    plan = None
    projected = None
    upper = None
    search = None

    def prepare(source, decks):
        nonlocal plan
        plan = _fit(
            source,
            baseline,
            decks,
            layout,
            design,
            width,
            first["radius_m"],
            retired_id,
        )
        return (plan,)

    def replay(source, decks):
        nonlocal projected
        retired = _retired_deck(source, decks, design, retired_id)
        projected = _project_plan(plan, anchor, source, retired)
        return (projected,)

    def revise(source, decks):
        nonlocal upper, search
        floor = _project_mesh(
            Mesh(*baseline.ground_pavement("road")), *_frame_change(anchor, source)
        )
        decks, upper, search = enoggera_deck_join(
            source,
            decks,
            design["upper_join"],
            shifted["radius_m"],
            floor,
            projected.road.outline,
        )
        return decks, (upper,)

    source, world = _assemble(first, snapshot, pins, cache, planned_connections=prepare)
    report, reference = _measure(world, plan, source)
    print(json.dumps({"window": 0, **report}), flush=True)

    shifted = _window(frame, design["windows"][1])
    source, world = _assemble(
        shifted,
        snapshot,
        pins,
        cache,
        planned_connections=replay,
        revise_decks=revise if args.upper_join else None,
    )
    report, heights = _measure(world, projected, source)
    print(json.dumps({"window": 1, **report}), flush=True)
    drift = max(np.max(abs(a - b)) for a, b in zip(reference, heights, strict=True))
    if drift > PAVEMENT_SEAM_M:
        raise ValueError("The emitted road shifts vertically between views")
    print(
        json.dumps({"maximum_cross_window_height_difference_m": float(drift)}),
        flush=True,
    )
    if upper is not None:
        report = measure_deck_join(
            world, upper, design["upper_join"]["pavement_width_m"]
        )
        print(json.dumps({"upper_join": report | search}), flush=True)


if __name__ == "__main__":
    main()
