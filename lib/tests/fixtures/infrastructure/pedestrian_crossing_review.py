"""Check local pedestrian connections through ordinary pinned scene assembly."""

import argparse
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.geometry.geodesy import metres_at
from outshine.world.crossing_contacts import _crossing_serves_approach

from .route_review import HERE, _assemble


def _offset_window(case, offset):
    latitude, longitude = case["at"]
    metres = metres_at(latitude)
    centre = np.array([longitude, latitude]) + offset / metres
    ports = (np.asarray(case["ports_enu_m"]) - offset) * metres_at(centre[1]) / metres
    return case | {"at": centre[::-1].tolist(), "ports_enu_m": ports.tolist()}


def replay(case, snapshot, pins, cache):
    _, world = _assemble(case, snapshot, pins, cache)
    architecture = world.architecture
    approaches = tuple(
        approach
        for approach in architecture.relative_walk_approaches
        if approach.source == case["walk"]
    )
    crossing = next(
        (
            item
            for item in architecture.ground_crosswalks
            if item.source == case["walk"] and item.road == case["road"]
        ),
        None,
    )
    report = {
        "case": case["id"],
        "approaches": [round(approach.course.length, 3) for approach in approaches],
        "crossing": None,
    }
    ports = case["ports_enu_m"]
    guides = [shapely.LineString(ports)]
    if approaches:
        for port in shapely.points(ports):
            nearest = min(approaches, key=lambda item: item.course.distance(port))
            guides.append(nearest.course)
    if crossing is not None:
        local = world.paved_walk_route(
            crossing.course.coords[0],
            crossing.course.coords[-1],
            crossing.course.buffer(5 * case["width_m"]),
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
        )
        report["crossing"] = {
            "span_m": round(crossing.span.length, 3),
            "centreline_grade": round(crossing.centreline_grade, 5),
            "marking": crossing.marking_evidence,
            "linked_approaches": sum(
                _crossing_serves_approach(crossing, item) for item in approaches
            ),
            "swept_trace_m": None if local is None else round(local.length, 3),
        }
        guides.append(crossing.course)
    window = shapely.union_all(guides).buffer(5 * case["width_m"])
    courses = {
        "longitudinal_trace_m": None,
        "swept_trace_m": case["maximum_crossfall"],
    }
    for name, crossfall in courses.items():
        route = world.paved_walk_route(
            *ports,
            window,
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=crossfall,
        )
        report[name] = None if route is None else round(route.length, 3)
    return report


def main():
    cases = json.loads((HERE / "pedestrian-crossings.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--case", choices=[case["id"] for case in cases])
    parser.add_argument("--offset-m", nargs=2, type=float, metavar=("EAST", "NORTH"))
    args = parser.parse_args()
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        source["url"]: source["sha256"]
        for group in catalog["sources"].values()
        for source in group
    }
    for case in cases:
        if args.case is None or case["id"] == args.case:
            if args.offset_m is not None:
                case = _offset_window(case, np.asarray(args.offset_m))
            report = replay(case, catalog["source_snapshot"], pins, args.cache)
            if args.offset_m is not None:
                report["offset_m"] = args.offset_m
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
