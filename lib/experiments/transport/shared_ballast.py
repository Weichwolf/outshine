"""Fit a shared rail formation above a pinned pedestrian tunnel."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import shapely
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.lattice import terrain_height
from outshine.transport.bridge_junctions import patch_mesh
from outshine.transport.elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.transport.heights import _gradient_weights
from outshine.transport.passage_pavement import triangle_weights
from outshine.transport.rail_approaches import MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from outshine.transport.rail_hardware import RailRecipe
from outshine.transport.road_tunnels import LINING_DEPTH
from outshine.transport.tram_grades import _corridor_faces
from outshine.world.mesh import assemble
from outshine.world.sources import LocalScene
from scipy import sparse
from scipy.optimize import linprog

CATALOG = (
    Path(__file__).resolve().parents[2] / "tests/fixtures/infrastructure/cases.json"
)
SPACING_M = 1.8


def formation_domain(lines, window, tunnel):
    focus = tunnel.footprint.buffer(3 * BALLAST_WIDTH)
    candidates = [
        part
        for line in lines
        if line.intersects(focus)
        for part in shapely.get_parts(line.intersection(window))
        if part.geom_type == "LineString" and part.length >= BALLAST_WIDTH
    ]
    bed = shapely.union_all(
        shapely.buffer(
            candidates, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        ),
        grid_size=1e-6,
    )
    members = [
        (area, [line for line in candidates if line.difference(area).length <= 1e-5])
        for area in shapely.get_parts(bed)
        if area.intersects(tunnel.footprint)
    ]
    if not members:
        raise ValueError("no mapped rail formation crosses this tunnel")
    outline, courses = max(members, key=lambda group: len(group[1]))
    if len(courses) < 2:
        raise ValueError("the window must contain a shared railway formation")
    return outline, courses


def roof_contacts(tunnel, surface, tree):
    first, last = tunnel.covered
    width = tunnel.points.shape[1]
    panels = tunnel.faces.min(axis=1) // width
    roof = tunnel.points.reshape(-1, 3)[
        tunnel.faces[(first <= panels) & (panels < last)]
    ]
    projected = shapely.polygons(roof[:, :, :2])
    roof_id, face = tree.query(projected, "intersects")
    overlap = shapely.intersection(projected[roof_id], tree.geometries[face])
    xy, owner = shapely.get_coordinates(overlap, return_index=True)
    planes = roof[roof_id[owner]]
    ceiling = np.sum(triangle_weights(planes[:, :, :2], xy) * planes[:, :, 2], axis=1)
    floor = ceiling + tunnel.clearance + LINING_DEPTH + BALLAST_DEPTH
    face = face[owner]
    return surface[face], face, xy, floor


def fit_shared_ballast(outline, courses, terrain, tunnel):
    mesh = patch_mesh(
        outline, lambda xy: terrain(xy) + BALLAST_DEPTH, np.zeros(2), SPACING_M
    )
    xy, prior, faces = mesh.vertices[:, :2], mesh.vertices[:, 2], mesh.triangles
    surface = xy[faces]
    tree = shapely.STRtree(shapely.polygons(surface))
    size = len(xy)
    identity = sparse.eye(size, format="csr")
    matrices = [
        sparse.hstack((identity, -identity)),
        sparse.hstack((-identity, -identity)),
    ]
    limits = [prior, -prior]

    def face_rows(index, weights):
        batch = np.arange(len(index)).repeat(3)
        return sparse.csr_matrix(
            (weights.ravel(), (batch, faces[index].ravel())), shape=(len(index), size)
        )

    def constrain(rows, maximum):
        matrices.append(sparse.hstack((rows, sparse.csr_matrix(rows.shape))))
        limits.append(np.broadcast_to(maximum, (rows.shape[0],)))

    face, heading, _ = _corridor_faces(tree, courses, RailRecipe().sleeper_length_m)
    gradients = _gradient_weights(xy, faces)
    for axis in (heading, heading[:, [1, 0]] * [-1, 1]):
        rows = face_rows(face, np.einsum("fi,fij->fj", axis, gradients[face]))
        constrain(rows, MAXIMUM_RAIL_GRADE)
        constrain(-rows, MAXIMUM_RAIL_GRADE)

    triangles, face, contact, floor = roof_contacts(tunnel, surface, tree)
    roof = face_rows(face, triangle_weights(triangles, contact))
    if not len(floor):
        raise ValueError("no shared formation face overlaps the covered section")
    constrain(-roof, -floor)

    tracks = []
    sampler = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    for line in courses:
        count = int(np.ceil(line.length / SPACING_M))
        station = np.linspace(0, line.length, count + 1)
        points = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
        sampled = sampler.sample(points)
        face = sampled.face_indices
        if np.any(face < 0):
            exact = SurfaceSampler(mesh, xy_tolerance_m=0.0)
            face = face.copy()
            missing = face < 0
            face[missing] = exact.sample(points[missing]).face_indices
        if np.any(face < 0):
            raise ValueError("mapped rail stations lack a complete formation surface")
        z = face_rows(face, triangle_weights(surface[face], points))
        step = line.length / count
        pitch = (z[1:] - z[:-1]) / step
        rate = (pitch[1:] - pitch[:-1]) / step
        constrain(rate, MAXIMUM_GRADE_CHANGE)
        constrain(-rate, MAXIMUM_GRADE_CHANGE)
        end = z[[0, -1]]
        target = terrain(points[[0, -1]]) + BALLAST_DEPTH
        constrain(end, target + 0.06)
        constrain(-end, -target + 0.06)
        tracks.append(pitch)

    matrix = sparse.vstack(matrices, format="csr")
    bounds = np.concatenate(limits)
    fit = linprog(
        np.r_[np.zeros(size), np.ones(size)],
        A_ub=matrix,
        b_ub=bounds,
        bounds=[(z - 1, z + 1) for z in prior] + [(0, None)] * size,
        method="highs",
        options={"time_limit": 14},
    )
    if not fit.success:
        raise ValueError(fit.message)
    error = float(np.max(matrix @ fit.x - bounds))
    if error > 1e-7:
        raise ValueError(f"shared formation violates a fit constraint by {error}")
    fitted = fit.x[:size]
    delta = fitted - prior
    report = {
        "courses": len(tracks),
        "vertices": size,
        "fit_constraints": len(bounds),
        "largest_fit_residual": error,
        "cover_above_required_m": float(np.min(roof @ fitted - floor)),
        "height_change_m": [float(delta.min()), float(delta.max())],
        "maximum_sampled_track_grades": [
            float(np.max(np.abs(pitch @ fitted))) for pitch in tracks
        ],
    }
    return Mesh(np.c_[xy, fitted], faces), report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_id")
    parser.add_argument("--window", nargs=4, type=float, required=True)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalog = json.loads(CATALOG.read_text())
    cases = {
        case["id"]: case for case in catalog["cases"] if case["split"] == "development"
    }
    if args.case_id not in cases:
        parser.error("choose a pinned development case")
    case = cases[args.case_id]
    pins = {
        item["url"]: item["sha256"]
        for entries in catalog["sources"].values()
        for item in entries
    }
    latitude, longitude = case["at"]
    radius = case["radius_m"]
    west, south, east, north = args.window
    if not (-radius <= west < east <= radius and -radius <= south < north <= radius):
        parser.error("the window must be nonempty and inside the pinned crop")
    source = LocalScene(
        {"latitude": latitude, "longitude": longitude},
        catalog["source_snapshot"],
        args.cache,
        radius,
        pins=pins,
    )
    if any(item.get("sha256") != pins.get(item["url"]) for item in source.receipts):
        raise ValueError("source bytes differ from the pinned development case")
    world = assemble(source, radius)
    if len(world.pedestrian_tunnels) != 1 or world.terrain_lattice is None:
        parser.error(
            "the case must have one solved pedestrian tunnel and a terrain lattice"
        )
    [passage] = world.pedestrian_tunnels
    outline, courses = formation_domain(
        source.surface_rail_lines, shapely.box(*args.window), passage.bore
    )
    began = time.perf_counter()
    product, report = fit_shared_ballast(
        outline,
        courses,
        lambda xy: terrain_height(world.terrain_lattice, xy),
        passage.bore,
    )
    print(
        json.dumps(
            report | {"fit_seconds": time.perf_counter() - began}, sort_keys=True
        )
    )
    np.savez(
        args.output,
        vertices=product.vertices,
        faces=product.triangles,
        footprint=np.frombuffer(shapely.to_wkb(outline), np.uint8),
        **{f"axis_{i}": np.asarray(line.coords) for i, line in enumerate(courses)},
    )


if __name__ == "__main__":
    main()
