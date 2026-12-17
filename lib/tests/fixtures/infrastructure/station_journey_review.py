"""Walk from stopped reference cars to an entrance across two windows."""

import argparse
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.pavement_junction_fit import peak_surface_change
from outshine.contracts import Mesh
from outshine.geometry.geodesy import metres_at
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .pedestrian_crossing_review import (
    _check_entrance_walk,
    _check_paved_strip,
    _entrance_steps,
    _offset_window,
    _station_exit,
    _strip_floor,
)
from .route_review import HERE, _assemble


def _project(xy, before, after):
    return (
        xy / metres_at(before[0]) + np.subtract(before[::-1], after[::-1])
    ) * metres_at(after[0])


def _overlap(world, datum, case, reference):
    # A common 4 m by 0.80 m strip inside both unmodified sidewalk ends.
    axis = np.array([1.0, -0.29])
    axis /= np.linalg.norm(axis)
    centre = np.array([120.0, -99.34])
    ends = centre + np.outer([-2, 2], axis)
    strip = shapely.LineString(ends).buffer(case["width_m"] / 2, cap_style="flat")
    strip = shapely.transform(strip, lambda xy: _project(xy, reference, case["at"]))
    mesh = Mesh(*world.ground_pavement("sidewalk"))
    floor, grades = _strip_floor(mesh, strip)
    # This shared run is straight. Project its direction into this window
    # before checking longitudinal grade and transverse fall on every face.
    first, last = _project(ends, reference, case["at"])
    along = (last - first) / np.linalg.norm(last - first)
    across = along[::-1] * [-1, 1]
    assert np.max(abs(grades @ along)) <= case["maximum_grade"]
    assert np.max(abs(grades @ across)) <= case["maximum_crossfall"]
    vertices = floor.reshape(-1, 3).copy()
    vertices[:, :2] = _project(vertices[:, :2], case["at"], reference)
    vertices[:, 2] += datum
    return _project(centre, reference, case["at"]), Mesh(
        vertices, np.arange(len(vertices)).reshape(-1, 3)
    )


def _walk(world, case, point, station):
    start = case["exit_enu_m"][2] if station else case["entrance_enu_m"][-1]
    near = start if station else case["entrance_enu_m"][-2]
    (guide,) = (
        line
        for line in world.architecture.station_sidewalks
        if line.dwithin(shapely.Point(near), 0.001)
        and line.dwithin(shapely.Point(point), 0.2)
    )
    corridor = shapely.LineString([start, *list(guide.coords)[2 if station else 0 :]])
    traces = []
    for a, b in ((start, point), (point, start)):
        trace = world.paved_walk_route(
            a,
            b,
            corridor.buffer(1.6),
            width=case["width_m"],
            headroom=case["headroom_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_traces=40,
        )
        assert trace is not None and trace.is_simple, (case["id"], a, b)
        traces.append(trace)
    assert traces[0].hausdorff_distance(traces[1]) < CONTACT_TOLERANCE_M
    if station:
        _check_paved_strip(world, traces[0], case)
        # The lower stair route finishes at the same sidewalk contact.
        approach = shapely.LineString(case["exit_enu_m"][:3])
        incoming = world.paved_walk_route(
            approach.coords[0],
            start,
            approach.buffer(case["width_m"]),
            width=case["width_m"],
            headroom=case["headroom_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_traces=3,
        )
        assert incoming is not None
        assert (
            abs(incoming.coords[-1][2] - traces[0].coords[0][2]) <= CONTACT_TOLERANCE_M
        )
    else:
        _check_entrance_walk(world, traces[0], case)
    return traces[0]


def replay(cases, snapshot, pins, cache, offset):
    source, door = cases
    overlaps = []
    lengths = []
    for station, original in ((True, source), (False, door)):
        case = _offset_window(original, offset)
        site, world = _assemble(
            case, snapshot, pins, cache, automatic_overpasses=station
        )
        point, mesh = _overlap(world, site.datum, case, door["at"])
        overlaps.append(mesh)
        route = _walk(world, case, point, station)
        if station:
            report = _station_exit(world, case)
            total = sum(
                len(stop.landings)
                for platform in world.architecture.surface_platforms
                for stop in platform.stops
            )
            lengths.append(report["landing_to_street_m"][0])
        else:
            report["entrance"] = _entrance_steps(world, case)
        lengths.append(route.length)
    change = peak_surface_change(*overlaps)
    assert change <= CONTACT_TOLERANCE_M, change
    lengths.append(report["entrance"]["landing_to_sill_m"])
    return {
        "offset_m": offset.tolist(),
        "overlap_change_m": float(change),
        "legs_m": np.round(lengths, 3).tolist(),
        "unverified_doors": total - len(report["doors_to_street_m"]),
        "car_doors_to_sill_m": [
            round(reach + runs[0] + sum(lengths[1:]), 3)
            for reach, runs in zip(
                report["door_offsets_m"], report["doors_to_street_m"], strict=True
            )
        ],
        "doors_to_sill_m": [
            round(runs[0] + sum(lengths[1:]), 3) for runs in report["doors_to_street_m"]
        ],
        "far_door_to_sill_m": round(
            report["far_door_to_street_m"][0] + sum(lengths[1:]), 3
        ),
        "landing_to_sill_m": round(sum(lengths), 3),
        "flights": report["flights"] + [report["entrance"]["risers"]],
        "branch_flights": [
            f + [report["entrance"]["risers"]] for f in report["branch_flights"]
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--offset-m", nargs=2, type=float, default=[0, 0])
    args = parser.parse_args()
    cases = json.loads((HERE / "pedestrian-crossings.json").read_text())
    pair = [
        next(c for c in cases if c["id"] == "brisbane-roma-street-" + key)
        for key in ("station-exit", "rail-decks")
    ]
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        s["url"]: s["sha256"] for group in catalog["sources"].values() for s in group
    }
    print(
        json.dumps(
            replay(
                pair,
                catalog["source_snapshot"],
                pins,
                args.cache,
                np.asarray(args.offset_m),
            )
        )
    )


if __name__ == "__main__":
    main()
