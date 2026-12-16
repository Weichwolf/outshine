"""Measure which contacts constrain a junction-wide crossing repair."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.crossing_grades import walking_grade_bands
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.junction_grade_constraints import (
    junction_grade_constraints,
    junction_road_sections,
)
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import height_on_triangles
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    indexed_surface_elevations,
)
from outshine.world import ground_contacts
from scipy.optimize import linprog
from scipy.sparse import csr_matrix, eye, hstack, vstack

from lib.tests.fixtures.infrastructure.route_review import _assemble

from .crossing_profile import CATALOG, _road_contact

AREA_TOLERANCE_M2 = 1e-10
SLOPE_TOLERANCE = 1e-7


def _replay(case, catalog, path, road, near):
    captured = {}
    normal = ground_contacts.install_crossing_fits

    def capture(crossings, routes, pavement, meshes, ground, extent, reserved):
        target = [c for c in crossings if (c.source, c.road) == (path, road)]
        if near is not None and target:
            point = shapely.Point(*near)
            target = [
                min(target, key=lambda c: (c.footprint.distance(point), c.course.wkb))
            ]
        if len(target) == 1:
            names = (
                "road",
                *PAVED_WALK_MATERIALS,
                "unpaved path",
                "unpaved road",
                *sorted(SOIL_MATERIALS),
            )
            surfaces = {}
            for name in names:
                if name not in meshes or not len(meshes[name][1]):
                    continue
                xyz, faces = map(np.asarray, meshes[name])
                if name in ("road", *PAVED_WALK_MATERIALS):
                    parts = ground.get(name, ())
                    faces = (
                        np.concatenate([faces[part] for part in parts])
                        if parts
                        else faces[:0]
                    )
                if len(faces):
                    surfaces[name] = xyz, faces
            captured.update(
                target=target[0],
                routes=tuple(routes),
                surfaces=surfaces,
                reserved=shapely.union_all(
                    [reserved, *(c.footprint for c in crossings if c is not target[0])]
                ),
            )
        return normal(crossings, routes, pavement, meshes, ground, extent, reserved)

    pins = {
        row["url"]: row["sha256"]
        for entries in catalog["sources"].values()
        for row in entries
    }
    with patch.object(ground_contacts, "install_crossing_fits", capture):
        source, world = _assemble(
            case, catalog["source_snapshot"], pins, Path("build/reference-sources")
        )
    if not captured:
        raise ValueError("Expected one matching crossing in the pinned scene")
    return source, world.architecture, captured


def _support(surfaces, frame, area):
    clouds, samplers, boundaries = [], [], {}
    for name, (vertices, faces) in surfaces.items():
        xyz = np.c_[frame(vertices[:, :2]), vertices[:, 2]]
        areas = shapely.polygons(xyz[faces, :2])
        inside = (shapely.area(areas) > AREA_TOLERANCE_M2) & shapely.intersects(
            areas, area.buffer(1)
        )
        clouds.append(xyz[faces[inside]])
        samplers.append(indexed_surface_elevations((xyz, faces[inside])))
        if name in ("road", *PAVED_WALK_MATERIALS):
            boundaries[name] = shapely.union_all(
                areas[inside], grid_size=1e-6
            ).intersection(area)
    original = np.concatenate(clouds)
    lookup = shapely.STRtree(shapely.polygons(original[:, :, :2]))

    def heights(xy):
        result = np.maximum.reduce([sample(xy) for sample in samplers])
        missing = ~np.isfinite(result)
        if missing.any():
            points = shapely.points(xy[missing])
            closest = lookup.nearest(points)
            if not shapely.dwithin(
                points, lookup.geometries[closest], CONTACT_TOLERANCE_M
            ).all():
                raise ValueError(
                    "The trial domain crosses an opening in the ground support"
                )
            result[missing] = height_on_triangles(
                xy[missing, None, :], original[closest]
            )[:, 0]
        return result

    return heights, boundaries


def _minimum_crossfall(system, rhs, scale, fixed, height_limit, crossfall):
    bounds = np.array(
        [*((0, 0) if pin else (-height_limit, height_limit) for pin in fixed), (0, 1)]
    )
    objective = np.r_[np.zeros(len(fixed)), 1.0]
    result = linprog(
        objective,
        A_ub=system,
        b_ub=rhs,
        bounds=bounds,
        method="highs-ds",
        options={"time_limit": 8.0, "primal_feasibility_tolerance": 1e-10},
    )
    if (
        not result.success
        or np.max((system @ result.x - rhs) / scale) > SLOPE_TOLERANCE
    ):
        raise ValueError(f"Could not resolve the bounded grade model: {result.message}")
    y = np.minimum(result.ineqlin.marginals, 0)
    low = np.maximum(result.lower.marginals, 0)
    high = np.minimum(result.upper.marginals, 0)
    residual = objective - (system.T @ y + low + high)
    dual = rhs @ y + low @ bounds[:, 0] + high @ bounds[:, 1]
    lower = dual + np.min(residual[:, None] * bounds, axis=1).sum()
    summary = {
        "crossfall_lower": crossfall + lower,
        "crossfall_fit": crossfall + result.x[-1],
    }
    return summary, abs(low[:-1] + high[:-1]), result.x[:-1]


def _minimum_shift(system, rhs, scale, allowed, selected, height_limit):
    count = len(allowed)
    motion = eye(count, format="csr")[selected]
    slack = csr_matrix(-np.ones((motion.shape[0], 1)))
    matrix = vstack(
        (
            hstack((system[:, :-1], csr_matrix((system.shape[0], 1)))),
            hstack((motion, slack)),
            hstack((-motion, slack)),
        ),
        format="csc",
    )
    limits = np.r_[rhs, np.zeros(2 * motion.shape[0])]
    result = linprog(
        np.r_[np.zeros(count), 1.0],
        A_ub=matrix,
        b_ub=limits,
        bounds=[*zip(-allowed, allowed, strict=True), (0, height_limit)],
        method="highs-ds",
        options={"time_limit": 8.0, "primal_feasibility_tolerance": 1e-10},
    )
    row_scale = np.r_[scale, np.ones(len(limits) - len(scale))]
    if (
        result.success
        and np.max((matrix @ result.x - limits) / row_scale) <= SLOPE_TOLERANCE
    ):
        return result.x[-1], result.x[:-1]
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("path", type=int)
    parser.add_argument("road", type=int)
    parser.add_argument("--radius", type=float)
    parser.add_argument("--near", nargs=2, type=float, metavar=("EAST", "NORTH"))
    parser.add_argument(
        "--window",
        nargs=3,
        type=float,
        required=True,
        metavar=("BEFORE", "AFTER", "HALF_WIDTH"),
    )
    parser.add_argument("--grade", type=float, default=0.08)
    parser.add_argument("--crossfall", type=float, default=0.02)
    parser.add_argument("--height-limit", type=float, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    left, right, half = args.window
    if not np.isfinite(
        [left, right, half, args.height_limit, args.grade, args.crossfall]
    ).all() or not (
        left < 0 < right
        and min(half, args.height_limit, args.grade, args.crossfall) > 0
    ):
        parser.error(
            "The local window must bracket the crossing and limits must be positive"
        )
    catalog = json.loads(CATALOG.read_text())
    case = next(
        c
        for c in catalog["cases"]
        if c["id"] == args.case and c["split"] == "development"
    )
    if args.radius:
        case = case | {"radius_m": args.radius}
    source, architecture, trial = _replay(
        case, catalog, args.path, args.road, args.near
    )
    crossing = trial["target"]
    origin, axes, _ = _road_contact(source, crossing)

    def frame(xy):
        q = xy - origin
        return q[:, 0, None] * axes[:, 0] + q[:, 1, None] * axes[:, 1]

    def project(geometry):
        return shapely.transform(geometry, frame)

    area = shapely.box(left, -half, right, half)
    course = project(crossing.course)
    walk = course.buffer(crossing.width / 2, cap_style="flat", join_style="mitre")
    if not area.covers(walk):
        parser.error("The trial area must cover the crossing and its approaches")
    reserved = project(trial["reserved"]).intersection(area)
    buildings = np.asarray(
        [
            part
            for geometry in architecture.building_footprints
            for part in shapely.get_parts(project(geometry).intersection(area))
            if part.area > AREA_TOLERANCE_M2
        ]
    )
    foundations = shapely.union_all(buildings)
    ramps = shapely.union_all(
        [project(ramp.footprint) for ramp in architecture.relative_walk_ramps]
    ).intersection(area)
    softened = shapely.union_all(
        [reserved.difference(ramps.buffer(CONTACT_TOLERANCE_M)), foundations]
    )
    height, surfaces = _support(trial["surfaces"], frame, area)
    paved = shapely.union_all(
        [surfaces[key] for key in PAVED_WALK_MATERIALS if key in surfaces]
    )
    mesh = patch_mesh(
        area,
        height,
        np.zeros(2),
        0.70,
        breaks=(
            walk.boundary,
            reserved.boundary,
            surfaces["road"].boundary,
            paved.boundary,
        ),
    )
    bands = walking_grade_bands(course, walk, crossing.width)
    system, rhs, scale, samples = junction_grade_constraints(
        mesh,
        area,
        junction_road_sections(trial["routes"], project, area, surfaces["road"]),
        paved,
        bands,
        args.grade,
        args.crossfall,
    )
    points = shapely.points(mesh.vertices[:, :2])
    edges = shapely.dwithin(points, area.boundary, CONTACT_TOLERANCE_M)
    fixed = edges | shapely.covers(reserved.buffer(CONTACT_TOLERANCE_M), points)
    pins = edges | shapely.covers(softened.buffer(CONTACT_TOLERANCE_M), points)
    closed, _, _ = _minimum_crossfall(
        system, rhs, scale, fixed, args.height_limit, args.crossfall
    )
    released, pressure, correction = _minimum_crossfall(
        system, rhs, scale, pins, args.height_limit, args.crossfall
    )
    report = {
        "faces": len(mesh.triangles),
        "vehicle_samples": samples,
        "fixed_contacts": closed,
        "refitted_ramps": released,
    }
    masks = [shapely.covers(g.buffer(CONTACT_TOLERANCE_M), points) for g in buildings]
    chosen = [
        index
        for index, mask in enumerate(masks)
        if pressure[mask & pins].max(initial=0) > 1e-6
    ]
    if chosen and released["crossfall_lower"] > args.crossfall + SLOPE_TOLERANCE:
        front = shapely.union_all(buildings[chosen])
        remaining = shapely.union_all(np.delete(buildings, chosen))
        pinned = edges | shapely.covers(
            softened.difference(front.buffer(CONTACT_TOLERANCE_M))
            .union(remaining)
            .buffer(CONTACT_TOLERANCE_M),
            points,
        )
        frontage = np.logical_or.reduce([masks[i] for i in chosen])
        allowed = np.where(pinned, 0, args.height_limit)
        trial_fit = _minimum_shift(
            system, rhs, scale, allowed, frontage, args.height_limit
        )
        if trial_fit is not None:
            movement, correction = trial_fit
            allowed[frontage & ~pinned] = movement + SLOPE_TOLERANCE
            compact = _minimum_shift(
                system,
                rhs,
                scale,
                allowed,
                np.ones(len(allowed), dtype=bool),
                args.height_limit,
            )
            if compact is not None:
                _, correction = compact
            report["adjustable_frontages"] = {
                "foundations": len(chosen),
                "maximum_height_change_m": movement,
                "maximum_surface_change_m": float(abs(correction).max()),
            }
    vertices, faces = mesh.vertices, mesh.triangles
    panels = shapely.polygons(vertices[faces, :2])
    gradient = _face_gradients(vertices[:, :2], faces, vertices[:, 2] + correction)
    report["measured_walking_grades"] = np.maximum.reduce(
        [
            abs(
                gradient[shapely.area(shapely.intersection(panels, band)) > 1e-8]
                @ heading.T
            ).max(axis=0, initial=0)
            for band, heading in bands
        ]
    ).tolist()
    np.savez(
        args.output,
        vertices=mesh.vertices,
        faces=mesh.triangles,
        correction=correction,
        origin=origin,
        axes=axes,
        crossing=walk.wkt,
        reserved=reserved.wkt,
        ramps=ramps.wkt,
        buildings=foundations.wkt,
    )
    print(json.dumps(report))


if __name__ == "__main__":
    main()
