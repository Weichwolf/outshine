"""Fit road junction faces and route stations in the same height solve."""

from time import perf_counter

import numpy as np
import shapely
from scipy import sparse

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .bridge_junctions import BridgeJunction
from .crossing_profiles import (
    CLEARANCE_TOLERANCE_M,
    crossing_surface,
    height_difference_rows,
)
from .heights import _face_gradients, _gradient_matrix, _gradient_weights


def _visible_parts(profile, area, patches, windows, profile_count):
    if isinstance(profile, Mesh):
        return [(profile, area)]
    claimed = [
        (profile_count + i, area.intersection(patch.footprint))
        for i, (window, patch) in enumerate(zip(windows, patches, strict=True))
        if profile in window.approaches and area.intersects(patch.footprint)
    ]
    rest = area.difference(shapely.union_all([piece for _, piece in claimed]))
    return [(profile, rest), *claimed]


def _replacement_crossings(surfaces, patches, windows, crossings):
    count = len(surfaces)
    meshes = (*surfaces, *(patch.mesh for patch in patches))
    for crossing in crossings:
        above = _visible_parts(crossing.above, crossing.area, patches, windows, count)
        below = _visible_parts(crossing.below, crossing.area, patches, windows, count)
        for upper, upper_area in above:
            for lower, lower_area in below:
                if upper < count and (isinstance(lower, Mesh) or lower < count):
                    continue
                region = upper_area.intersection(lower_area)
                if region.area <= 1e-9:
                    continue
                xy, first, second = surface_overlay(
                    meshes[upper], crossing_surface(meshes, lower), region
                )
                if len(xy):
                    yield (upper, lower), xy, (first, second), crossing.clearance_m


def crossing_clearances_fit(surfaces, patches, windows, crossings):
    meshes = (*surfaces, *(patch.mesh for patch in patches))
    for (upper, lower), xy, (first, second), clearance in _replacement_crossings(
        surfaces, patches, windows, crossings
    ):
        gap = face_height(meshes[upper], first, xy) - face_height(
            crossing_surface(meshes, lower), second, xy
        )
        if not np.isfinite(gap).all() or gap.min() < clearance - CLEARANCE_TOLERANCE_M:
            return False
    return True


def _port_faces(tree, points):
    found, face = tree.query_nearest(
        shapely.points(points), max_distance=CONTACT_TOLERANCE_M, all_matches=False
    )
    if len(found) != len(points):
        return None
    ordered = np.empty_like(face)
    ordered[found] = face
    return ordered


def _junction_contacts(
    meshes, surfaces, layouts, windows, offsets, strides, size, limit
):
    panels = [shapely.polygons(mesh.vertices[mesh.triangles, :2]) for mesh in meshes]
    trees = [shapely.STRtree(faces) for faces in panels]
    contacts, count = [], 0
    for index, (layout, window) in enumerate(
        zip(layouts, windows, strict=True), len(surfaces)
    ):
        for profile, port in zip(window.approaches, layout.ports, strict=True):
            if port.length <= CONTACT_TOLERANCE_M:
                continue
            points = layout.contact_points(panels[profile], port)
            _, keep = np.unique(np.round(points, 9), axis=0, return_index=True)
            points = points[keep]
            count += len(points)
            if count > limit:
                return None
            first, second = (
                _port_faces(trees[profile], points),
                _port_faces(trees[index], points),
            )
            if first is None or second is None or not len(points):
                return None
            rows, _ = height_difference_rows(
                meshes,
                (profile, index),
                points,
                (first, second),
                offsets,
                strides,
                size,
            )
            contacts.append(rows)
    return sparse.vstack(contacts, format="csc") if contacts else None


def _profile_bounds(bounds, size):
    low, high, fixed = [], [], []
    for index, (minimum, maximum) in enumerate(bounds):
        if minimum is not None and minimum == maximum:
            fixed.append((index, minimum))
        else:
            if minimum is not None:
                low.append((index, minimum))
            if maximum is not None:
                high.append((index, maximum))
    for values, sign, equality in (
        (low, -1, False),
        (high, 1, False),
        (fixed, 1, True),
    ):
        if values:
            columns, heights = np.asarray(values).T
            rows = len(values)
            matrix = sparse.coo_matrix(
                (np.full(rows, sign), (np.arange(rows), columns.astype(int))),
                shape=(rows, size),
            ).tocsc()
            yield matrix, sign * heights, equality


def solve_junction_profiles(problem, surfaces, layouts, windows, crossings, budget):
    import clarabel

    meshes = (*surfaces, *(layout.mesh for layout in layouts))
    counts = np.asarray([len(layout.mesh.vertices) for layout in layouts])
    starts = len(problem.cost) + np.r_[0, np.cumsum(counts)]
    size = int(starts[-1])
    if (
        size > budget.max_vertices
        or sum(len(layout.mesh.triangles) for layout in layouts) > budget.max_faces
        or not budget.time_limit_s
    ):
        return None
    offsets = np.r_[problem.offsets[:-1], starts[:-1]]
    strides = (2,) * len(surfaces) + (1,) * len(layouts)
    contacts = _junction_contacts(
        meshes, surfaces, layouts, windows, offsets, strides, size, budget.max_faces
    )
    if contacts is None:
        return None
    blocks, limits, cones = [], [], []

    def add(matrix, limit, cone):
        blocks.append(matrix)
        limits.append(limit)
        cones.extend(cone)

    def embed(matrix, offset=0):
        rows, columns = matrix.shape
        return sparse.hstack(
            (
                sparse.csc_matrix((rows, offset)),
                matrix,
                sparse.csc_matrix((rows, size - offset - columns)),
            )
        )

    add(
        embed(problem.matrix),
        problem.limits,
        [clarabel.NonnegativeConeT(len(problem.limits))],
    )
    if problem.equality is not None:
        count = problem.equality.shape[0]
        add(embed(problem.equality), np.zeros(count), [clarabel.ZeroConeT(count)])
    for matrix, limit, equality in _profile_bounds(problem.bounds, size):
        cone = clarabel.ZeroConeT if equality else clarabel.NonnegativeConeT
        add(matrix, limit, [cone(len(limit))])
    count = contacts.shape[0]
    add(contacts, np.zeros(count), [clarabel.ZeroConeT(count)])
    parts = tuple(BridgeJunction(layout.footprint, layout.mesh) for layout in layouts)
    for indices, xy, faces, clearance in _replacement_crossings(
        surfaces, parts, windows, crossings
    ):
        count = len(xy)
        rows, fixed = height_difference_rows(
            meshes, indices[::-1], xy, faces[::-1], offsets, strides, size
        )
        add(rows, -clearance - fixed, [clarabel.NonnegativeConeT(count)])
    if sum(map(len, limits)) > budget.max_faces:
        return None

    weights = np.empty(size - len(problem.cost))
    prior = np.empty_like(weights)
    for start, stop, layout in zip(starts[:-1], starts[1:], layouts, strict=True):
        mesh = layout.mesh
        xy, faces = mesh.vertices[:, :2], mesh.triangles
        n = len(faces)
        coeff = _gradient_weights(xy, faces) / layout.face_grade_limits[:, None, None]
        coeff = np.concatenate((np.zeros((n, 1, 3)), -coeff), axis=1)
        matrix = _gradient_matrix(faces, coeff, len(xy))[:, : len(xy)]
        add(
            embed(matrix, start),
            np.tile([1.0, 0.0, 0.0], n),
            [clarabel.SecondOrderConeT(3) for _ in faces],
        )
        slots = slice(start - starts[0], stop - starts[0])
        weights[slots] = 1 / (len(layouts) * len(xy))
        prior[slots] = mesh.vertices[:, 2]
    penalty = sparse.diags(np.r_[np.zeros(len(problem.cost)), weights], format="csc")
    reference = np.zeros(size)
    for offset, surface in zip(problem.offsets[:-1], surfaces, strict=True):
        station_heights = surface.vertices[::2, 2]
        reference[offset : offset + len(station_heights)] = station_heights
    reference[starts[0] :] = prior
    system = sparse.vstack(blocks, format="csc")
    relative_limits = np.concatenate(limits) - system @ reference
    relative_objective = np.r_[problem.cost, np.zeros_like(weights)]
    profile_row_max = abs(problem.matrix).max(axis=1).toarray().ravel()
    row_scale = np.ones(len(relative_limits))
    base_scale = np.sqrt(np.maximum(1.0, profile_row_max))
    settings = clarabel.DefaultSettings()
    settings.verbose = False
    settings.max_threads = 1
    settings.max_iter = budget.max_iterations
    settings.tol_feas = 1e-9
    deadline = perf_counter() + budget.time_limit_s
    for profile_weight in (1.0, 2.0):
        row_scale[: len(base_scale)] = profile_weight * base_scale
        scaled_system = (sparse.diags(row_scale) @ system).tocsc()
        remaining = deadline - perf_counter()
        if remaining <= 0:
            return None
        settings.time_limit = remaining
        fit = clarabel.DefaultSolver(
            penalty,
            relative_objective,
            scaled_system,
            relative_limits * row_scale,
            cones,
            settings,
        ).solve()
        correction = np.asarray(fit.x)
        if correction.shape != (size,):
            return None
        x = reference + correction
        if (
            np.isfinite(x).all()
            and problem.accepts(x[: starts[0]])
            and abs(contacts @ x).max(initial=0) <= CONTACT_TOLERANCE_M
        ):
            break
        if str(fit.status) not in ("Solved", "AlmostSolved"):
            return None
    else:
        return None
    profiles = problem.meshes(x[: starts[0]])
    patches = []
    for start, stop, layout in zip(starts[:-1], starts[1:], layouts, strict=True):
        xy = layout.mesh.vertices[:, :2]
        faces = layout.mesh.triangles
        gradient = _face_gradients(xy, faces, x[start:stop])
        if np.any(
            np.linalg.norm(gradient, axis=1) > layout.face_grade_limits * (1 + 1e-7)
        ):
            return None
        patches.append(
            BridgeJunction(layout.footprint, Mesh(np.c_[xy, x[start:stop]], faces))
        )
    patches = tuple(patches)
    return (
        (profiles, patches)
        if crossing_clearances_fit(profiles, patches, windows, crossings)
        else None
    )
