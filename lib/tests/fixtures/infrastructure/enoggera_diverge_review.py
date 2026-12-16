"""Replay the far-bank departure from the shared Enoggera Creek crossing."""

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
from outshine.architecture.transport.road_deck_connection import fit_road_between_decks
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from outshine.world import sources

from .enoggera_road_review import _surface_reservations
from .north_road_review import _course
from .route_review import HERE, _assemble, _offline
from .surface_road_review import _write_mesh


def _port(source, endpoint):
    course, travel = _course(source, (endpoint["carriageway"],))
    if travel == -1:
        course = shapely.reverse(course)
    station = endpoint["station_m"]
    point = course.interpolate(station).coords[0]
    tangent = np.subtract(
        course.interpolate(station + 0.04).coords[0],
        course.interpolate(station - 0.04).coords[0],
    )
    return point, tangent


def _prepare(source, decks, baseline, radius, design):
    ends = design["departure"], design["arrival"]
    parents = tuple(
        next(d for d in decks if d.outline_id == end["outline"]) for end in ends
    )
    axis = cubic_road_connection(
        *(_port(source, end) for end in ends),
        handles=design["handles"],
        minimum_radius_m=22.5,
        error_m=0.025,
    )
    if axis is None:
        raise ValueError("No tangent departure between the selected carriageways")
    deck_space = shapely.union_all([deck.footprint for deck in parents])
    area = route_area(axis, design["width_m"]).difference(deck_space)
    occupied = shapely.union_all(
        [shape for layer, shape, _ in source.features if layer in {"building", "water"}]
    )
    if any(
        area.intersection(d.footprint).area > 1e-6
        for d in decks
        if all(d is not parent for parent in parents)
    ):
        raise ValueError("The departure would cross an unrelated deck")
    lower = (
        *_surface_reservations(baseline, ("road",), area, DEFAULT_ROAD_CLEARANCE_M),
        *_surface_reservations(
            baseline, ("sidewalk", "unpaved path"), area, LOWER_CLEARANCE["path"]
        ),
    )
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    plan = fit_road_between_decks(
        axis,
        {"class": "motorway", "width": design["width_m"]},
        *parents,
        ground,
        occupied=occupied,
        lower=lower,
    )
    if plan is None:
        raise ValueError("The departure must fit below the motorway grade limit")
    return plan, axis, parents, lower


def _check(world, plan, axis, parents, lower):
    pavement = indexed_surface_elevations(world["road"])
    paths = tuple(
        indexed_surface_elevations(world[name])
        for name in ("sidewalk", "unpaved path")
        if name in world
    )
    samples = np.linspace(0, axis.length, 1 + int(np.ceil(axis.length / 0.20)))
    xy = shapely.get_coordinates(shapely.line_interpolate_point(axis, samples))
    heights = pavement(xy)
    expected = plan.road.height(xy)
    for deck in parents:
        contacts = shapely.intersects_xy(deck.footprint, *xy.T)
        expected[contacts] = deck.height(xy[contacts])
    grade = np.max(abs(np.diff(heights) / np.diff(samples)))
    if (
        not np.allclose(heights, expected, atol=0.003, rtol=0)
        or not grade <= GRADE_LIMITS["motorway"]
    ):
        raise ValueError("The emitted departure has a step, gap or competing surface")
    deck_space = shapely.union_all([deck.footprint for deck in parents])
    top = plan.road.top
    underside = Mesh(top.vertices - [0, 0, SLAB_DEPTH], top.triangles)
    margins = []
    lost = []
    floor_probes = 0
    for floor, reserved, clearance in lower:
        overlap = reserved.difference(deck_space.buffer(1e-5))
        probes, a, b = surface_overlay(underside, floor, overlap)
        if len(probes):
            soffit = face_height(underside, a, probes)
            gap = soffit - face_height(floor, b, probes)
            margins.append(float(gap.min() - clearance))
            interior = shapely.contains_xy(overlap.buffer(-0.002), *probes.T)
            points = probes[interior]
            surfaces = (pavement,) if clearance == DEFAULT_ROAD_CLEARANCE_M else paths
            present = np.zeros(len(points), dtype=bool)
            for sample in surfaces:
                present |= np.isfinite(sample(points, ceiling=soffit[interior] - 0.003))
            floor_probes += len(points)
            lost.extend(points[~present])
    if not margins or min(margins) < -0.003:
        raise ValueError("The departure intersects a reserved clearance volume")
    missing = shapely.points(np.asarray(lost).reshape(-1, 2))
    suppressed = sorted(
        {
            cap.source_id
            for cap in world.architecture.rejected_bridge_caps
            if cap.source_id is not None
            and shapely.intersects(missing, cap.footprint).any()
        }
    )
    return {
        "drive_m": axis.length,
        "maximum_grade": float(grade),
        "pavement_probes": len(xy),
        "reserved_clearance_margin_m": min(margins),
        "floor_probes": floor_probes,
        "missing_floor_probes": len(lost),
        "suppressed_source_caps": suppressed,
    }


def _load_reference():
    layout = json.loads((HERE / "brisbane-surface-roads.json").read_text())
    catalog = json.loads((HERE / "cases.json").read_text())
    north = layout["north_approach"]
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
    return layout, frame, snapshot, pins, cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    layout, frame, snapshot, pins, cache = _load_reference()
    design = layout["enoggera_east_diverge"]
    for i, window in enumerate(design["windows"]):
        centre = np.asarray(window["offset_m"]) / frame.metres + [frame.lon, frame.lat]
        case = {"at": centre[::-1].tolist(), "radius_m": window["radius_m"]}
        _, baseline = _assemble(case, snapshot, pins, cache)
        plans = []

        def prepare(
            source, decks, radius=case["radius_m"], baseline=baseline, plans=plans
        ):
            plans.append(_prepare(source, decks, baseline, radius, design))
            return (plans[-1][0],)

        _, world = _assemble(case, snapshot, pins, cache, planned_connections=prepare)
        ((plan, axis, parents, lower),) = plans
        print(json.dumps(case | _check(world, plan, axis, parents, lower)), flush=True)
        if i == 0 and args.mesh is not None:
            _write_mesh(args.mesh, (axis,), world, (), prefix="diverge")


if __name__ == "__main__":
    main()
