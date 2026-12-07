"""Replay a ground-to-ground replacement of the south-west Enoggera ramp."""

import argparse
import json
from itertools import chain
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.horizontal import plan_horizontal_axis
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.road_bridge_networks import CHANNEL_CLEARANCE_M
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_connection import spline_road_connection
from outshine.architecture.transport.road_deck_connection import (
    fit_road_between_ground_ports,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    LOWER_CLEARANCE,
    SLAB_DEPTH,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.world.mesh import assemble
from shapely.ops import substring

from .enoggera_diverge_review import _load_reference
from .enoggera_diverge_review import _prepare as prepare_diverge
from .enoggera_eastbound_review import _measure as measure_eastbound
from .enoggera_eastbound_review import _plan as plan_eastbound
from .enoggera_road_review import _surface_reservations
from .north_road_review import _course
from .route_review import _assemble
from .surface_road_review import _write_mesh


def _axis(source, frame, design):
    observed, flow = _course(source, design["carriageway"])
    start, end = design["setback_m"]
    if flow != -1:
        raise ValueError("The proposed route must serve the southbound movement")
    route = shapely.reverse(substring(observed, end, observed.length - start))
    xy, _ = plan_horizontal_axis(
        shapely.get_coordinates(route),
        {
            "model": "circle",
            "radius_m": 22.5,
            "error_m": 0.025,
            "end_guard_m": 1.875,
            "maximum_shift_m": 8,
        },
    )
    guide = shapely.LineString(xy)
    stations = np.linspace(0, guide.length, 1 + int(np.ceil(guide.length / 10)))
    points = shapely.get_coordinates(shapely.line_interpolate_point(guide, stations))
    _, northing = frame.metric(*(points / source.metres + [source.lon, source.lat]).T).T
    low, high = design["northing_range_m"]
    phase = np.clip(
        np.minimum(northing - low, high - northing) / design["transition_m"], 0, 1
    )
    points[:, 0] += (
        design["lateral_shift_m"] * phase**3 * (10 - 15 * phase + 6 * phase**2)
    )
    axis = spline_road_connection(
        stations,
        points,
        xy[[1, -1]] - xy[[0, -2]],
        minimum_radius_m=22.5,
        error_m=0.025,
    )
    if axis is None:
        raise ValueError(
            "The selected approach ports need a gradeable horizontal corridor"
        )
    return axis


def _bounds(baseline, source, decks, axis, branch, obsolete, radius, width):
    footprint = route_area(axis, width)
    channel = tuple(
        _surface_reservations(baseline, ("water",), footprint, CHANNEL_CLEARANCE_M)
    )
    lower = (
        *_surface_reservations(
            baseline, ("sidewalk", "unpaved path"), footprint, LOWER_CLEARANCE["path"]
        ),
        *_surface_reservations(
            baseline,
            ("rail ballast",),
            footprint,
            LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED,
        ),
    )
    roof = branch.road.top
    overlap = polygonal_area(footprint.intersection(branch.road.footprint))
    upper = [
        (
            Mesh(roof.vertices - [0, 0, SLAB_DEPTH], roof.triangles),
            overlap,
            DEFAULT_ROAD_CLEARANCE_M,
        )
    ]
    for deck in decks:
        if deck is obsolete:
            continue
        overlap = polygonal_area(footprint.intersection(deck.footprint))
        if overlap.area > 1e-6:
            soffit = patch_mesh(overlap, deck.soffit, np.asarray(axis.coords[0]), 2)
            upper.append((soffit, overlap, DEFAULT_ROAD_CLEARANCE_M))
    return {
        "ground": BridgeGround(source, *source.road_terrain.grid(radius)),
        "occupied": shapely.union_all(
            [shape for layer, shape, _ in source.features if layer == "building"]
        ),
        "channel": channel,
        "lower": lower,
        "upper": tuple(upper),
    }


def _retained_port_heights(axis, draft, baseline):
    points, faces = draft["road"]
    paved = indexed_surface_elevations((points, faces))
    xy = np.asarray(axis.coords)
    outward = xy[[0, -1]] - xy[[1, -2]]
    outward /= np.linalg.norm(outward, axis=1)[:, None]

    def height(query):
        ports = np.linalg.norm(query[:, None] - xy[[0, -1]], axis=2).argmin(axis=1)
        step = 0.002 * outward[ports]
        near = paved(query + step)
        far = paved(query + 2 * step)
        inside = np.isfinite(near) & np.isfinite(far)
        fitted = baseline(query)
        fitted[inside] = 2 * near[inside] - far[inside]
        return fitted

    return height


def _measure(world, plan, axis, contact_height):
    distance = np.linspace(0, axis.length, 1 + int(np.ceil(axis.length / 0.20)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, distance))
    target = plan.road.height(xy)
    target[[0, -1]] = contact_height(xy[[0, -1]])
    paved = indexed_surface_elevations(world["road"])(xy, ceiling=target + 0.003)
    if not np.allclose(paved, target, rtol=0, atol=0.003):
        raise ValueError(
            "The assembled lower carriageway must meet both retained roads"
        )
    grade = float(np.max(np.abs(np.diff(paved) / np.diff(distance))))
    if grade > GRADE_LIMITS["motorway"]:
        raise ValueError("The assembled lower carriageway exceeds motorway grade")
    vertices, faces = map(np.asarray, world["bridge deck"])
    a, b = (vertices[faces[:, 1:], :2] - vertices[faces[:, :1], :2]).transpose(1, 0, 2)
    soffits = Mesh(vertices, faces[(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) < -1e-8])
    points, road, over = surface_overlay(plan.road.top, soffits, plan.road.footprint)
    gaps = face_height(soffits, over, points) - face_height(plan.road.top, road, points)
    overhead = np.unique(over[gaps > 0.01])
    clearance = float(gaps[np.isin(over, overhead)].min(initial=np.inf))
    if not DEFAULT_ROAD_CLEARANCE_M - 0.003 <= clearance < np.inf:
        raise ValueError(
            f"Insufficient clearance under the emitted soffits: {clearance}"
        )
    underside = Mesh(
        plan.road.top.vertices - [0, 0, SLAB_DEPTH], plan.road.top.triangles
    )
    wet_clearance = []
    for water, area, minimum in _surface_reservations(
        world, ("water",), plan.road.footprint, CHANNEL_CLEARANCE_M
    ):
        if plan.road.ground_pavement.intersection(area).area > 1e-6:
            raise ValueError("The ground tie-in must keep the channel open")
        points, a, b = surface_overlay(underside, water, area)
        gaps = face_height(underside, a, points) - face_height(water, b, points)
        if len(gaps):
            wet_clearance.append(float(gaps.min()))
    if not wet_clearance or min(wet_clearance) < CHANNEL_CLEARANCE_M - 0.003:
        raise ValueError("The emitted crossing must retain the channel clearance")
    return {
        "drive_m": axis.length,
        "pavement_probes": len(xy),
        "maximum_grade": grade,
        "overhead_clearance_m": clearance,
        "channel_clearance_m": min(wet_clearance),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    parser.add_argument(
        "--interchange", action="store_true", help="Replay both movements in one scene"
    )
    args = parser.parse_args()
    layout, frame, snapshot, pins, cache = _load_reference()
    design, fork_design = layout["enoggera_southwest"], layout["enoggera_east_diverge"]
    width = fork_design["width_m"]
    windows = (design["interchange_window"],) if args.interchange else design["windows"]
    for index, window in enumerate(windows):
        radius = window["radius_m"]
        centre = np.asarray(window["offset_m"]) / frame.metres + [frame.lon, frame.lat]
        case = {"at": centre[::-1].tolist(), "radius_m": radius}
        _, baseline = _assemble(case, snapshot, pins, cache)
        metrics = []

        def prepare(source, decks, radius=radius, baseline=baseline, metrics=metrics):
            obsolete = next(
                deck for deck in decks if deck.outline_id == design["retired_deck"]
            )
            carriers = {
                id(geometry): tags.get("id")
                for _, geometry, tags in chain(source.features, source.viaduct_context)
                if id(geometry) in obsolete.carriageways
            }
            unserved = set(carriers.values()).difference(design["carriageway"])
            if (
                unserved
                or not carriers
                or carriers.keys() != obsolete.carriageways
                or obsolete.tracks
                or obsolete.walks
            ):
                raise ValueError(
                    f"The proposed retirement leaves deck {obsolete.outline_id} users unserved: {sorted(map(str, unserved))}"
                )
            east_drive = None
            if args.interchange:
                connections, east_drive, fork = plan_eastbound(
                    source,
                    decks,
                    baseline,
                    radius,
                    fork_design,
                    layout["enoggera_eastbound"],
                )
                branch = fork[0]
            else:
                branch, *_ = prepare_diverge(
                    source, decks, baseline, radius, fork_design
                )
                connections = (branch,)
            axis = _axis(source, frame, design)
            options = _bounds(
                baseline, source, decks, axis, branch, obsolete, radius, width
            )

            def fit(height):
                result = fit_road_between_ground_ports(
                    axis,
                    {"class": "motorway", "width": width},
                    road_height=height,
                    cut_lengths_m=design["cut_lengths_m"],
                    cut_depth_m=3,
                    replaces=obsolete.footprint,
                    **options,
                )
                if result is None:
                    raise ValueError(
                        "No bounded grade solution for the replacement crossing"
                    )
                return result

            paved = indexed_surface_elevations(baseline["road"])
            draft = assemble(
                source,
                radius,
                decks,
                planned_road_connections=(*connections, fit(paved)),
            )
            contact = _retained_port_heights(axis, draft, paved)
            plan = fit(contact)
            metrics.append((plan, axis, contact, east_drive))
            return *connections, plan

        _, world = _assemble(case, snapshot, pins, cache, planned_connections=prepare)
        ((plan, axis, contact, east_drive),) = metrics
        report = case | _measure(world, plan, axis, contact)
        axes = (axis,)
        if east_drive is not None:
            report["eastbound"] = measure_eastbound(world, east_drive)
            axes = axis, east_drive
        print(json.dumps(report), flush=True)
        if index == 0 and args.mesh is not None:
            _write_mesh(args.mesh, axes, world, (), prefix="southwest")


if __name__ == "__main__":
    main()
