"""Replay a paved crossing and fit a bounded correction to its receiving road."""

import argparse
import json
from pathlib import Path
from time import monotonic

import numpy as np
import shapely
from outshine.architecture.transport.crossing_grades import (
    AREA_TOLERANCE_M2,
    STATION_SPACING_M,
    clip_grade_cells,
    fit_grade_correction,
    grade_intervals,
    walking_grade_bands,
)
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.road_grades import GRADE_LIMITS
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import at_grade_width, indexed_surface_elevations

from lib.tests.fixtures.infrastructure.route_review import _assemble

CATALOG = (
    Path(__file__).resolve().parents[2] / "tests/fixtures/infrastructure/cases.json"
)


def _axes(direction):
    along = direction / np.linalg.norm(direction)
    return np.array([along, along[::-1] * [-1, 1]])


def _road_contact(source, crossing):
    for name, geometry, tags in source.features:
        if name != "transportation" or tags.get("id") != crossing.road:
            continue
        points, owners = shapely.get_coordinates(
            shapely.get_parts(geometry), return_index=True
        )
        start = np.flatnonzero(owners[:-1] == owners[1:])
        segments = points[start[:, None] + [0, 1]]
        for pair in segments:
            segment = shapely.LineString(pair)
            hit = segment.intersection(crossing.span)
            if not hit.is_empty and hit.geom_type == "Point":
                return np.array(hit.coords[0]), _axes(pair[1] - pair[0]), tags
    raise ValueError("no observed carriageway segment at the selected crossing")


def _local_panels(world, material, origin, axes, window):
    vertices, faces = world.ground_pavement(material)
    xyz = np.c_[(vertices[:, :2] - origin) @ axes.T, vertices[:, 2]]
    areas = shapely.polygons(xyz[faces, :2])
    keep = (shapely.area(areas) > AREA_TOLERANCE_M2) & shapely.intersects(areas, window)
    return xyz, faces[keep], areas[keep]


def _measure(surface, strips, stations, correction, heading):
    xyz, faces, areas = surface
    _, face, pieces = clip_grade_cells(areas, strips)
    if not len(pieces):
        return None
    v, f = project_triangles(pieces, xyz[faces[face]])
    use = shapely.area(shapely.polygons(v[f, :2])) > AREA_TOLERANCE_M2
    before = _face_gradients(v[:, :2], f[use], v[:, 2])
    after = _face_gradients(
        v[:, :2], f[use], v[:, 2] + np.interp(v[:, 0], stations, correction)
    )
    return np.array(
        [abs(before @ heading.T).max(axis=0), abs(after @ heading.T).max(axis=0)]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("path", type=int)
    parser.add_argument("road", type=int)
    parser.add_argument("--radius", type=float)
    parser.add_argument("--stations", type=float, nargs=2, required=True)
    parser.add_argument("--change", type=float, required=True)
    parser.add_argument("--crossfall", type=float, required=True)
    parser.add_argument("--grade", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    left, right = args.stations
    if not np.isfinite(
        [left, right, args.change, args.grade, args.crossfall]
    ).all() or not (
        left < 0 < right and args.change > 0 and args.grade > 0 and args.crossfall > 0
    ):
        parser.error(
            "provide finite positive bounds and stations bracketing the crossing"
        )
    catalog = json.loads(CATALOG.read_text())
    case = next(
        c
        for c in catalog["cases"]
        if c["id"] == args.case and c["split"] == "development"
    )
    if args.radius:
        case = case | {"radius_m": args.radius}
    pins = {
        row["url"]: row["sha256"]
        for entries in catalog["sources"].values()
        for row in entries
    }
    source, world = _assemble(
        case, catalog["source_snapshot"], pins, Path("build/reference-sources")
    )
    (crossing,) = (
        c
        for c in world.architecture.ground_crosswalks
        if c.source == args.path and c.road == args.road
    )
    origin, axes, tags = _road_contact(source, crossing)
    width = at_grade_width(tags)
    course = shapely.transform(crossing.course, lambda xy: (xy - origin) @ axes.T)
    walk = course.buffer(crossing.width / 2, cap_style="flat", join_style="mitre")
    bands = walking_grade_bands(course, walk, crossing.width)
    if not left < walk.bounds[0] < walk.bounds[2] < right:
        parser.error("the correction window must cover the complete crossing")
    margin = max(abs(walk.bounds[1]), abs(walk.bounds[3]), width / 2)
    window = shapely.box(left, -margin, right, margin)
    road, *approaches = (
        _local_panels(world, material, origin, axes, window)
        for material in ("road", "sidewalk", "paving")
    )
    began = monotonic()
    stations = np.linspace(
        left, right, 1 + int(np.ceil((right - left) / STATION_SPACING_M))
    )
    limits = np.array([args.grade, args.crossfall])
    allowed = grade_intervals(
        stations,
        road,
        width,
        GRADE_LIMITS[tags["class"]],
        approaches,
        bands,
        limits,
    )
    correction = (
        None
        if allowed is None
        else fit_grade_correction(stations, allowed, args.change)
    )
    if correction is None:
        parser.exit(1, "No correction fits the selected windows and bounds.\n")
    fit_seconds = monotonic() - began
    strips = shapely.box(stations[:-1], -margin, stations[1:], margin)
    reports = [
        _measure(
            surface, shapely.intersection(strips, region), stations, correction, heading
        )
        for region, heading in bands
        for surface in (road, *approaches)
    ]
    grades = np.max([row for row in reports if row is not None], axis=0)
    if np.any(grades[1] > limits + 1e-7):
        parser.exit(
            1, "The emitted trial panels exceed the requested walking grades.\n"
        )
    sampler = indexed_surface_elevations(road[:2])
    baseline = sampler(np.c_[stations, np.zeros(len(stations))])
    np.savez(
        args.output,
        station=stations,
        baseline=baseline,
        correction=correction,
        origin=origin,
        axes=axes,
        walking_grades=grades,
    )
    print(
        json.dumps(
            {
                "width_m": crossing.width,
                "grades": grades.tolist(),
                "height_change_m": float(abs(correction).max()),
                "fit_seconds": round(fit_seconds, 3),
            }
        )
    )


if __name__ == "__main__":
    main()
