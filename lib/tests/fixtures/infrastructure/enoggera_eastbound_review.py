"""Drive from the southern feeder over the shared crossing to the eastern outlet."""

import argparse
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.road_bridges import BridgeGround
from outshine.architecture.transport.road_connection import cubic_road_connection
from outshine.architecture.transport.road_deck_connection import (
    fit_road_deck_connection,
)
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    LOWER_CLEARANCE,
)
from outshine.terrain.ground_surface import indexed_surface_elevations, route_area
from shapely.ops import substring

from .enoggera_diverge_review import _check as check_diverge
from .enoggera_diverge_review import _load_reference
from .enoggera_diverge_review import _prepare as prepare_diverge
from .enoggera_road_review import _surface_reservations
from .north_road_review import _course
from .route_review import _assemble
from .surface_road_review import _write_mesh


def _oriented_course(source, identifier):
    axis, direction = _course(source, (identifier,))
    return axis if direction == 1 else shapely.reverse(axis)


def _port(axis, station, direction):
    centre = axis.interpolate(station).coords[0]
    tangent = np.subtract(
        axis.interpolate(station + 0.04).coords[0],
        axis.interpolate(station - 0.04).coords[0],
    )
    return centre, direction * tangent


def _fit_port(
    axis, deck, width, ground, baseline, occupied, cut_fraction, *, reused=None
):
    area = route_area(axis, width).difference(deck.footprint)
    lower = tuple(
        _surface_reservations(
            baseline, ("sidewalk", "unpaved path"), area, LOWER_CLEARANCE["path"]
        )
    )
    if reused is not None:
        lower += (
            *_surface_reservations(
                baseline, ("road",), area.difference(reused), DEFAULT_ROAD_CLEARANCE_M
            ),
            *_surface_reservations(
                baseline,
                ("rail ballast",),
                area,
                LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED,
            ),
        )
    upper = tuple(
        _surface_reservations(
            baseline, ("bridge deck",), area, DEFAULT_ROAD_CLEARANCE_M, parent=deck
        )
    )
    fit = fit_road_deck_connection(
        axis,
        {"class": "motorway", "width": width},
        deck,
        ground,
        indexed_surface_elevations(baseline["road"]),
        cut_length_m=axis.length * cut_fraction,
        cut_depth_m=2.5,
        occupied=occupied,
        lower=lower,
        upper=upper,
    )
    if fit is None:
        raise ValueError("No full-width landing at the selected port")
    return fit


def _plan(source, decks, baseline, radius, fork_design, design):
    fork = prepare_diverge(source, decks, baseline, radius, fork_design)
    branch, diverge, (west, east), _ = fork
    arrival, departure = design["inlet"], design["outlet"]
    origin = _oriented_course(source, arrival["carriageway"])
    shared_course = _oriented_course(source, fork_design["departure"]["carriageway"])
    east_course = _oriented_course(source, fork_design["arrival"]["carriageway"])
    destination = _oriented_course(source, departure["carriageway"])
    origin_station = origin.length - arrival["setback_m"]
    merge_station = arrival["merge_m"]
    departure_station = east_course.length - departure["departure_setback_m"]
    landing_station = departure["landing_m"]
    inlet = cubic_road_connection(
        _port(origin, origin_station, 1),
        _port(shared_course, merge_station, 1),
        handles=arrival["handles"],
        minimum_radius_m=22.5,
        error_m=0.025,
    )
    outlet = cubic_road_connection(
        _port(destination, landing_station, -1),
        _port(east_course, departure_station, -1),
        handles=departure["handles"],
        minimum_radius_m=22.5,
        error_m=0.025,
    )
    if inlet is None or outlet is None:
        raise ValueError("No tangent connection to the selected carriageways")
    width = fork_design["width_m"]
    ground = BridgeGround(source, *source.road_terrain.grid(radius))
    occupied = shapely.union_all(
        [shape for layer, shape, _ in source.features if layer in {"building", "water"}]
    )
    approach = _fit_port(
        inlet, west, width, ground, baseline, occupied, arrival["cut_fraction"]
    )
    reuse = route_area(substring(destination, 0, landing_station + 6), 2 * width)
    landing = _fit_port(
        outlet,
        east,
        width,
        ground,
        baseline,
        occupied,
        departure["cut_fraction"],
        reused=reuse,
    )
    sections = (
        substring(origin, origin_station - 6, origin_station),
        inlet,
        substring(shared_course, merge_station, fork_design["departure"]["station_m"]),
        diverge,
        substring(east_course, fork_design["arrival"]["station_m"], departure_station),
        shapely.reverse(outlet),
        substring(destination, landing_station, landing_station + 21),
    )
    points = list(sections[0].coords)
    for section in sections[1:]:
        if not np.allclose(points[-1], section.coords[0], rtol=0, atol=2e-6):
            raise ValueError("The selected route sections must share their ports")
        points.extend(list(section.coords)[1:])
    return (approach, branch, landing), shapely.LineString(points), fork


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", type=Path)
    args = parser.parse_args()
    layout, frame, snapshot, pins, cache = _load_reference()
    design, fork_design = layout["enoggera_eastbound"], layout["enoggera_east_diverge"]
    for index, window in enumerate(design["windows"]):
        radius = window["radius_m"]
        centre = np.asarray(window["offset_m"]) / frame.metres + [frame.lon, frame.lat]
        case = {"at": centre[::-1].tolist(), "radius_m": radius}
        _, baseline = _assemble(case, snapshot, pins, cache)
        captured = []

        def prepare(source, decks, radius=radius, baseline=baseline, captured=captured):
            captured.append(_plan(source, decks, baseline, radius, fork_design, design))
            return captured[-1][0]

        _, world = _assemble(case, snapshot, pins, cache, planned_connections=prepare)
        ((_, drive, fork),) = captured
        stations = np.linspace(0, drive.length, 1 + int(np.ceil(drive.length / 0.20)))
        xy = shapely.get_coordinates(shapely.line_interpolate_point(drive, stations))
        z = indexed_surface_elevations(world["road"])(xy)
        if not np.isfinite(z).all():
            raise ValueError("Missing pavement on the eastbound drive")
        grades = np.abs(np.diff(z) / np.diff(stations))
        if grades.max() > GRADE_LIMITS["motorway"]:
            raise ValueError("The generated drive exceeds motorway grade")
        print(
            json.dumps(
                case
                | {
                    "drive_m": drive.length,
                    "pavement_probes": len(stations),
                    "maximum_grade": float(grades.max()),
                    "diverge": check_diverge(world, *fork),
                }
            ),
            flush=True,
        )
        if index == 0 and args.mesh is not None:
            _write_mesh(args.mesh, (drive,), world, (), prefix="eastbound")


if __name__ == "__main__":
    main()
