"""Refine solved terrain while pinning its contacts and exclusion boundaries."""

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import (
    index_triangles,
    unique_rows,
    weld_triangle_corners,
)
from outshine.geometry.polygons import mesh_footprint, polygonal_area
from outshine.geometry.segment_crossings import (
    grid_crossings,
    grid_distances,
    line_segments,
    segment_clearance,
    segment_grid,
    segment_index,
)
from outshine.geometry.triangulation import (
    improve_terrain_diagonals,
    split_indexed_edges,
    triangle_edge_index,
)
from outshine.terrain.ground_surface import (
    indexed_surface_elevations,
    partition_triangles,
)
from outshine.terrain.regional_tessellation import BISECTION_LEVELS, EDGE_TARGET_PX

FOOTPRINT_CLOSE_M = 0.002
FOOTPRINT_ROUNDING_M = 1e-5
RELIEF_VERTEX_GRID_M = 1e-6
CELL_CHILDREN = np.array([(0, 0), (1, 0), (0, 1), (1, 1)])
CELL_PROBES = np.array([
    *((x, y) for y in range(0, 5, 2) for x in range(0, 5, 2)),
    (1, 1), (3, 1), (1, 3), (3, 3),
])
PROBE_PAIRS = np.array(((0, 2), (0, 6), (2, 8), (6, 8), (0, 8), (2, 6)))
PROBE_MIDPOINTS = np.array((1, 3, 5, 7, 4, 4))
CELL_CORNERS = np.array((0, 2, 6, 8))
TRIANGLE_EDGES = np.array(((0, 1), (1, 2), (2, 0)))
COARSE_MIN_EDGE_M = 1.0
MIN_PROJECTED_EDGE_M = 0.08


def indexed_boundary_distance(boundary):
    index, _ = segment_index((boundary,))

    clearance = segment_clearance(index)

    def distance(xy, reach, *, project=False):
        if not project:
            gaps = grid_distances(index, xy, reach)
            if gaps is not None:
                return gaps
        # Triangle corners and stacked surfaces frequently share horizontal positions.
        inverse = None
        if len(xy) >= 1024:
            xy = np.asarray(xy)
            first, inverse = unique_rows(xy)
            xy = xy[first]
        if not project:
            gaps = clearance(xy, reach)
            return gaps if inverse is None else gaps[inverse]

        points = shapely.points(xy)
        (hits, segments), gaps = index.query_nearest(
            points, max_distance=reach, all_matches=False, return_distance=True,
        )
        edges = index.geometries[segments]
        along = shapely.line_locate_point(edges, points[hits])
        anchors = shapely.get_coordinates(shapely.line_interpolate_point(edges, along))
        if inverse is None:
            return hits, gaps, anchors
        # Restore original order and multiplicity, excluding out-of-range rows.
        rows = np.full(len(xy), -1, dtype=np.intp)
        rows[hits] = np.arange(len(hits))
        rows = rows[inverse]
        hits = np.flatnonzero(rows >= 0)
        return hits, gaps[rows[hits]], anchors[rows[hits]]

    return distance


def cell_interpolation_error(heights):
    expected = heights[:, PROBE_PAIRS].mean(axis=2)
    midpoint_error = np.abs(heights[:, PROBE_MIDPOINTS] - expected).max(axis=1)
    corners = heights[:, CELL_CORNERS]
    # Each quadrant centre is on one candidate diagonal and inside a face
    # of the other. Measure its residual against both triangulations.
    diagonal = 0.75 * corners + 0.25 * corners[:, ::-1]
    face = 0.5 * corners + 0.25 * (corners[:, [1, 0, 3, 2]] + corners[:, [2, 3, 0, 1]])
    interior = heights[:, 9:]
    interior_error = np.maximum(np.abs(interior - diagonal), np.abs(interior - face)).max(axis=1)
    return np.maximum(midpoint_error, interior_error)


def grid_cuts(area, bounds, step, phase):
    lo, hi = bounds
    cuts = []
    for axis in (0, 1):
        start, stop = np.ceil((bounds[:, axis] - phase[axis]) / step[axis]).astype(int)
        positions = np.arange(start, stop) * step[axis] + phase[axis]
        lines = np.broadcast_to([lo, hi], (len(positions), 2, 2)).copy()
        lines[:, :, axis] = positions[:, None]
        cuts.extend(shapely.intersection(shapely.linestrings(lines), area))
    return cuts


def lattice_coordinates(step_m, frame):
    if frame is None:
        return np.full(2, step_m, dtype=float), np.zeros(2)
    scale = frame.scale[:2]
    return step_m / scale, -np.remainder(frame.origin[:2], step_m) / scale


def relief_cuts(area, centre, bounds, step_m, frame, refinement_reaches_m):
    step, phase = lattice_coordinates(step_m, frame)
    cuts = grid_cuts(area, bounds, step, phase)
    for reach in refinement_reaches_m:
        window = centre + np.array([[-reach], [reach]])
        coarse_cells = (window - phase) / step
        limits = np.stack((np.floor(coarse_cells[0]), np.ceil(coarse_cells[1])))
        bounds = limits * step + phase
        area = area.intersection(shapely.box(*bounds.ravel()))
        if area.is_empty:
            break
        step /= 2
        cuts.extend(grid_cuts(area, bounds, step, phase))
    return cuts


def sample_lattice(keys, origin, stride, step, phase, displacement, cache):
    values = np.fromiter((cache.get(key, np.nan) for key in keys), dtype=float)
    missing = np.flatnonzero(np.isnan(values))
    if len(missing):
        keys_missing = keys[missing]
        y, x = np.divmod(keys_missing, stride)
        probes = np.column_stack((x, y)) + origin
        measured = displacement(probes * step + phase)
        values[missing] = measured
        cache.update(zip(keys_missing, measured, strict=True))
    return values


def adaptive_relief_cuts(
    area, centre, bounds, step_m, frame, displacement, projection, *, height_error_m=None,
):
    """Cut world-aligned cells where the sampled height changes warrant it."""
    focal, altitude_m, tolerance, levels = projection
    step, phase = lattice_coordinates(step_m, frame)
    cuts = grid_cuts(area, bounds, step, phase)
    lo, hi = (bounds - phase) / step
    first, end = np.floor(lo).astype(int), np.ceil(hi).astype(int)
    cells = np.stack(np.meshgrid(
        np.arange(first[0], end[0]), np.arange(first[1], end[1]),
    ), axis=-1).reshape(-1, 2)
    # Encode the finest lattice relative to the first cell. A single index
    # per probe allows shared samples to survive cuts at every depth.
    lattice_size = 1 << (levels + 1)
    origin, finest_step = first * lattice_size, step / lattice_size
    stride = (end[0] - first[0]) * lattice_size + 1
    shapely.prepare(area)
    measured = {}
    for level in range(levels):
        lower = cells * step + phase
        upper = lower + step
        touches = shapely.intersects(area, shapely.box(*lower.T, *upper.T))
        cells, lower, upper = cells[touches], lower[touches], upper[touches]
        if not len(cells):
            break
        probes = ((4 * cells[:, None] + CELL_PROBES) << (levels - level - 1)) - origin
        keys, inverse = np.unique(probes[..., 0] + stride * probes[..., 1], return_inverse=True)
        heights = sample_lattice(keys, origin, stride, finest_step, phase, displacement, measured)
        heights = heights[inverse.reshape(-1, len(CELL_PROBES))]
        residual = cell_interpolation_error(heights)
        middle = (lower + upper) / 2
        if height_error_m is None:
            distance = np.maximum(
                0, np.linalg.norm(middle - centre, axis=1) - np.linalg.norm(step) / 2
            )
            screen = residual * focal / np.maximum(0.7, np.hypot(distance, 0.5 * altitude_m))
            active = screen > tolerance
        else:
            active = residual > max(height_error_m, 0.5 * altitude_m * tolerance / focal)
        if not active.any():
            break
        west, south = lower[active].T
        east, north = upper[active].T
        x, y = middle[active].T
        horizontal = np.stack((np.column_stack((west, y)), np.column_stack((east, y))), axis=1)
        vertical = np.stack((np.column_stack((x, south)), np.column_stack((x, north))), axis=1)
        cuts.extend(shapely.intersection(shapely.linestrings(np.vstack((horizontal, vertical))), area))
        cells = (2 * cells[active, None] + CELL_CHILDREN).reshape(-1, 2)
        step = step / 2
    return cuts


def refine_surface_relief(mesh, centre, displacement, **options):
    return refine_surface_reliefs({None: mesh}, centre, displacement, **options)[None]


def refine_surface_reliefs(
    meshes,
    centre,
    displacement,
    *,
    reach_m,
    step_m,
    clearance_m,
    reserve=None,
    exclusion=None,
    habitat=None,
    frame=None,
    refinement_reaches_m=(),
    reference_ground=None,
    adaptive_projection=None,
    projection_origin=None,
    height_error_m=None,
    taper=None,
    retain_coarse=False,
    coarse_contacts=None,
    footprint_cache=None,
    coarse_error_m=None,
    coarse_levels=1,
    coarse_edge_bounds_m=(COARSE_MIN_EDGE_M, None),
    lod_residual_m=None,
):
    """Share the relief domain and lattice across materials on one support.

    Set step_m to None to use the retained coarse pass alone.
    """
    lo, hi = centre - reach_m, centre + reach_m
    limit = shapely.box(*lo, *hi)
    if habitat is not None:
        limit = limit.intersection(habitat)
        if limit.is_empty:
            return meshes
        bounds = np.asarray(limit.bounds).reshape(2, 2)
        lo, hi = bounds[0], bounds[1]
    targets = {}
    for name, mesh in meshes.items():
        vertices, faces = np.asarray(mesh[0], dtype=float), np.asarray(mesh[1], dtype=int)
        if not len(faces):
            continue
        if retain_coarse and step_m is None:
            # Only the fine pass needs the per-face window test.
            near = np.broadcast_to(True, len(faces))
        else:
            corners = vertices[faces, :2]
            near = np.all(corners.max(axis=1) >= lo, axis=1) & np.all(
                corners.min(axis=1) <= hi, axis=1
            )
        if retain_coarse or near.any():
            targets[name] = vertices, faces, near
    if not targets:
        return meshes
    refined = dict(meshes)
    details = targets
    if retain_coarse:
        base = relief_support(targets.values(), whole=True)
        coarse_area = relief_footprint(
            base, *(coarse_contacts or (reserve, exclusion)), cache=footprint_cache,
        )
        if habitat is not None:
            coarse_area = coarse_area.intersection(habitat)
        if coarse_area.is_empty:
            return refined
        coarse_distance = indexed_boundary_distance(coarse_area.boundary)
        # DEM-based displacements never query the supporting triangles.
        sampler = None

        def coarse_sample(xy, *, ceiling=None):
            nonlocal sampler
            if sampler is None:
                sampler = indexed_surface_elevations(base)
            return sampler(xy, ceiling=ceiling)

        details = coarse_reliefs(
            targets, refined, base, coarse_area, displacement, coarse_distance,
            coarse_sample, coarse_error_m, coarse_levels, coarse_edge_bounds_m,
            final_surface=step_m is None,
        )
        if lod_residual_m is not None and adaptive_projection is not None:
            focal, altitude, tolerance, _ = adaptive_projection
            if lod_residual_m * focal <= tolerance * max(0.7, 0.5 * altitude):
                return refined

    if step_m is None:
        return refined
    local = {name: target for name, target in targets.items() if target[2].any()}
    if not local:
        return refined
    support = reference_ground if reference_ground is not None else relief_support(local.values())
    footprint = relief_footprint(support, reserve, exclusion, cache=footprint_cache)
    area = footprint.buffer(-clearance_m, quad_segs=4).intersection(limit)
    if area.is_empty:
        return refined
    distance_to_boundary = indexed_boundary_distance(footprint.boundary)
    sample = indexed_surface_elevations(support)

    if retain_coarse and adaptive_projection is not None:
        return refine_fine_faces(
            details, refined, area, displacement, distance_to_boundary, sample,
            centre if projection_origin is None else projection_origin,
            step_m, adaptive_projection, height_error_m, taper, lod_residual_m,
        )

    bounds = np.stack((lo, hi))
    if adaptive_projection is None:
        cuts = relief_cuts(area, centre, bounds, step_m, frame, refinement_reaches_m)
    else:
        def measure(xy):
            heights = sample(xy)
            used = np.isfinite(heights) & shapely.intersects_xy(area, *xy.T)
            relief = np.zeros(len(xy))
            relief[used] = displacement(
                np.column_stack((xy[used], heights[used])), distance_to_boundary, sample,
            )
            # Measure the visible residual where it fades into a bounded coarse
            # surface. Its full-strength cells still use the same metric test.
            if taper is not None and (height_error_m is None or lod_residual_m is not None):
                relief[used] *= taper(xy[used])
            return relief

        cuts = adaptive_relief_cuts(
            area, centre if projection_origin is None else projection_origin,
            bounds, step_m, frame, measure, adaptive_projection,
            height_error_m=height_error_m,
        )

    for name, (vertices, faces, near) in details.items():
        if name not in local:
            continue
        coarse = refined[name][0] if refined[name] is not meshes[name] else vertices
        result = displace_mesh(
            vertices, faces, near, area, cuts, displacement, distance_to_boundary, sample,
            taper=taper, coarse=coarse, lod_residual_m=lod_residual_m,
        )
        if result is not None:
            refined[name] = result
    return refined


def relief_footprint(support, reserve, exclusion, *, cache=None):
    # Ignore narrow noding slivers in the parent mesh.
    footprint = mesh_footprint(support, cache=cache).buffer(FOOTPRINT_CLOSE_M).buffer(-FOOTPRINT_CLOSE_M)
    if reserve is not None:
        footprint = footprint.difference(mesh_footprint(reserve, cache=cache))
    if exclusion is not None:
        footprint = footprint.difference(exclusion)
    # Overlay slivers can leave lines alongside the polygons. A mixed
    # collection has no boundary and would disable all contact distances.
    return polygonal_area(footprint)


def relief_support(targets, *, whole=False):
    if len(targets) == 1:
        vertices, faces, near = next(iter(targets))
        return vertices, faces if whole else faces[near]
    points = np.concatenate([
        vertices[faces if whole else faces[near]] for vertices, faces, near in targets
    ])
    return points.reshape(-1, 3), np.arange(points.size // 3).reshape(-1, 3)


def coarse_face_coverage(vertices, faces, coverage, *, split_contacts):
    if len(faces) >= 8192 and segment_grid.get() is not None:
        # Off the boundary, a single corner classifies the entire triangle.
        # Keep exact coverage tests for tangencies and enclosed holes.
        lines = line_segments(coverage.boundary)
        crossed = grid_crossings(vertices[:, :2], lines, triangles=faces)
        if crossed is not None:
            inside = shapely.contains_xy(coverage, *vertices[faces[:, 0], :2].T)
            triangles = shapely.polygons(vertices[faces[crossed], :2])
            inside[crossed] = shapely.covers(coverage, triangles)
            return inside, crossed & ~inside if split_contacts else None
    triangles = shapely.polygons(vertices[faces, :2])
    inside = shapely.covers(coverage, triangles)
    contacts = None
    if split_contacts:
        contacts = ~inside
        contacts[contacts] = shapely.intersects(coverage, triangles[contacts])
    return inside, contacts


def coarse_vertex_relief(
    vertices,
    faces,
    inside,
    boundary,
    displacement,
    distance_to_boundary,
    sample,
    sampled,
):
    movable = np.zeros(len(vertices), dtype=bool)
    movable[faces] = True
    movable[faces[~inside]] = False
    movable[boundary] = False
    pending = movable & np.isnan(sampled)
    if pending.any():
        sampled[pending] = displacement(vertices[pending], distance_to_boundary, sample)
    return np.where(movable, sampled, 0)


def available_relief_edges(edges, counts, inside, split_fixed_edges):
    shared = counts == 2
    movable = shared.copy()
    movable[edges[~inside]] = False
    if not split_fixed_edges:
        return movable, movable
    available = np.zeros(len(counts), dtype=bool)
    available[edges[inside]] = True
    return available & shared, movable


def balance_relief_splits(vertices, index, active, inside, *, split_fixed_edges=False):
    """Balance a short-side split with the longest available terrain edge."""
    pairs, edges, counts = index
    selected = np.zeros(len(pairs), dtype=bool)
    selected[edges[active]] = True
    # The other side of an exterior edge may belong to an unsplit fitted route
    # or water mesh. Preserve its exact raster edge, including at contacts.
    selected &= counts == 2
    available, _ = available_relief_edges(edges, counts, inside, split_fixed_edges)
    a, b = pairs.T
    length2 = ((vertices[b, :2] - vertices[a, :2]) ** 2).sum(axis=1)
    longest = edges[np.arange(len(edges)), length2[edges].argmax(axis=1)]
    eligible = inside & available[longest]
    # A new split can also mark the shorter side of its neighbouring face.
    for _ in range(4):
        extend = eligible & selected[edges].any(axis=1) & ~selected[longest]
        if not extend.any():
            break
        selected[longest[extend]] = True
    return selected


def subdivide_visible_edges(samples, faces, projection):
    """Split interior draw edges on the fitted planes, carrying vertex fields."""
    for _ in range(BISECTION_LEVELS):
        index = triangle_edge_index(samples, faces)
        pairs, edges, counts = index
        segments = samples[pairs, :3]
        extent = segments[:, 1, :2] - segments[:, 0, :2]
        eligible = (counts == 2) & ((extent**2).sum(axis=1) > MIN_PROJECTED_EDGE_M**2)
        marked = np.zeros(len(pairs), dtype=bool)
        marked[eligible] = projection.edge_spans(segments[eligible]) > EDGE_TARGET_PX
        if not marked.any():
            break
        active = balance_relief_splits(
            samples, index, marked[edges], np.ones(len(faces), dtype=bool), split_fixed_edges=True,
        )
        samples, faces = split_indexed_edges(samples, faces, index, active)
    return samples, faces


def relief_nodes(corners):
    # Different parent planes can project the same contact with roundoff.
    # Include heights in the weld to retain distinct surfaces at the same XY.
    return weld_triangle_corners(corners, RELIEF_VERTEX_GRID_M)


def coarse_reliefs(
    targets, refined, base, area, displacement, distance_to_boundary, sample, error, levels,
    edge_bounds, *, final_surface=False,
):
    vertices, triangles = base
    fitted, faces = relief_nodes(vertices[triangles].reshape(-1, 3))
    valid = (np.diff(np.sort(faces, axis=1), axis=1) != 0).all(axis=1)
    parents = np.flatnonzero(valid)
    faces = faces[valid]
    index = triangle_edge_index(fitted, faces)
    boundary = np.unique(index.pairs[index.counts == 1])
    split_contacts = levels > 1
    # Allow for micron rounding when classifying faces. Height samples still
    # measure clearance to the original boundary.
    coverage = area.buffer(FOOTPRINT_ROUNDING_M, quad_segs=1)
    shapely.prepare(coverage)
    sampled = np.full(len(fitted), np.nan)
    inside, contacts = coarse_face_coverage(fitted, faces, coverage, split_contacts=split_contacts)
    dz = coarse_vertex_relief(
        fitted,
        faces,
        inside,
        boundary,
        displacement,
        distance_to_boundary,
        sample,
        sampled,
    )
    if error is not None:
        minimum_edge, maximum_edge = edge_bounds
        probes = _ReliefProbes(index)
        for level in range(levels):
            active = relief_edge_splits(
                fitted, faces, index, dz, inside, displacement, distance_to_boundary, sample, error,
                probes=probes, defer_centres=split_contacts, minimum_edge=minimum_edge, maximum_edge=maximum_edge,
            )
            if contacts is not None and contacts.any():
                # A long face spanning a contact can hide relief several metres
                # away from it. Split its fitted plane before displacing children.
                edges = fitted[faces[contacts][:, TRIANGLE_EDGES], :2]
                length_squared = np.sum((edges[:, :, 1] - edges[:, :, 0]) ** 2, axis=-1)
                active[contacts] |= length_squared > COARSE_MIN_EDGE_M**2
            if not active.any():
                break
            old_size = len(fitted)
            active = balance_relief_splits(fitted, index, active, inside)
            if not active.any():
                break
            fitted, faces, ancestors = split_indexed_edges(
                fitted, faces, index, active, return_parents=True,
            )
            parents = parents[ancestors]
            inside = inside[ancestors]
            if split_contacts:
                # Only bisected contact faces can change classification.
                changed = contacts.copy()
                changed[contacts] = active[index.edges[contacts]].any(axis=1)
                recheck = np.flatnonzero(changed[ancestors])
                contacts = contacts[ancestors]
                if len(recheck):
                    inside[recheck], touching = coarse_face_coverage(
                        fitted, faces[recheck], coverage, split_contacts=level + 1 < levels,
                    )
                    if touching is not None:
                        contacts[recheck] = touching
                sampled = np.r_[sampled, probes.edges[active]]
                dz = coarse_vertex_relief(
                    fitted,
                    faces,
                    inside,
                    boundary,
                    displacement,
                    distance_to_boundary,
                    sample,
                    sampled,
                )
            else:
                # Every incident parent of a marked edge lies on unreserved ground.
                midpoints = fitted[old_size:]
                dz = np.r_[dz, displacement(midpoints, distance_to_boundary, sample)]
            if level + 1 < levels:
                index = triangle_edge_index(fitted, faces)
                probes = probes.refined(index, faces, ancestors, active, old_size)
    if not dz.any():
        return targets
    coarse = fitted.copy()
    coarse[:, 2] += dz
    if final_surface and error is not None and not callable(error):
        material = np.searchsorted(
            np.cumsum([len(mesh[1]) for mesh in targets.values()]), parents, side="right",
        )
        faces = improve_terrain_diagonals(
            fitted, coarse, faces, material, inside, min(0.05, 0.5 * error),
        )
    details = {}
    start = 0
    for name, (_, original_faces, near) in targets.items():
        stop = start + len(original_faces)
        select = (parents >= start) & (parents < stop)
        subfaces = faces[select]
        details[name] = fitted, subfaces, near[parents[select] - start]
        refined[name] = coarse, subfaces
        start = stop
    return details


class _ReliefProbes:
    """Keep displacement samples for unchanged locations within one refinement."""

    def __init__(self, index):
        self.edges = np.full(len(index.pairs), np.nan)
        self.centres = np.full(len(index.edges), np.nan)

    def refined(self, index, faces, parents, split, old_size):
        child = _ReliefProbes(index)
        # Both indices sort endpoint pairs. Bisection preserves every unsplit
        # edge in that order and every new edge touches an appended vertex.
        child.edges[index.pairs[:, 1] < old_size] = self.edges[~split]
        unchanged = (faces < old_size).all(axis=1)
        child.centres[unchanged] = self.centres[parents[unchanged]]
        return child


def relief_edge_splits(
    vertices, faces, index, dz, inside, displacement, distance_to_boundary, sample, error,
    *, probes, defer_centres=False, minimum_edge=COARSE_MIN_EDGE_M, maximum_edge=None,
    split_fixed_edges=False,
):
    def measure(values, mask, nodes):
        pending = mask & np.isnan(values)
        if pending.any():
            points = vertices[nodes[pending]].mean(axis=1)
            values[pending] = displacement(points, distance_to_boundary, sample)
        threshold = error(vertices[nodes[mask]].mean(axis=1)) if callable(error) else error
        return abs(values[mask] - dz[nodes[mask]].mean(axis=1)) > threshold

    pairs, inverse, counts = index
    eligible, movable = available_relief_edges(inverse, counts, inside, split_fixed_edges)
    points = vertices[pairs]
    delta = points[:, 1, :2] - points[:, 0, :2]
    length_squared = np.sum(delta**2, axis=1)
    long = eligible & (length_squared >= minimum_edge**2)
    if not long.any():
        return np.zeros(inverse.shape, dtype=bool)
    measured_edges = long & movable
    selected = np.zeros(len(pairs), dtype=bool)
    selected[measured_edges] = measure(probes.edges, measured_edges, pairs)
    if maximum_edge is not None:
        selected |= eligible & (length_squared > maximum_edge**2)
    chosen = selected[inverse]
    eligible_length = np.where(long, length_squared, -1.0)[inverse]
    candidates = (eligible_length >= 0).any(axis=1)
    if defer_centres:
        candidates &= ~chosen.any(axis=1)
    missed_centres = np.flatnonzero(candidates)[measure(probes.centres, candidates, faces)]
    longest = eligible_length[missed_centres].argmax(axis=1)
    chosen[missed_centres, longest] = True
    return chosen


def displace_mesh(
    original, faces, near, area, cuts, displacement, distance_to_boundary, sample, *,
    taper, coarse, lod_residual_m,
):
    vertices, triangles = [coarse], [faces[~near]]
    size = len(coarse)
    changed = coarse is not original
    # Project both height fields through the same parent triangles at cuts.
    mesh = np.c_[original, coarse[:, 2]] if changed else original
    for detailed, points, indices in partition_triangles(
        mesh,
        faces[near],
        np.zeros(near.sum(), dtype=int),
        (False, True),
        {1: area},
        breaks=cuts,
    ):
        if detailed or coarse is not original:
            points, indices = index_triangles(points, indices)
            relief = (
                displacement(points[:, :3], distance_to_boundary, sample)
                if detailed else np.zeros(len(points))
            )
            if points.shape[1] == 4:
                relief += points[:, 2] - points[:, 3]
                points[:, 2] = points[:, 3]
            if lod_residual_m is not None:
                # Bound the camera-dependent correction to the shared surface.
                relief = bound_correction(relief, lod_residual_m)
            if taper is not None:
                relief *= taper(points[:, :2])
            changed |= bool(relief.any())
            points[:, 2] += relief
        if points is mesh:
            triangles.append(indices)
        else:
            vertices.append(points[:, :3])
            triangles.append(indices + size)
            size += len(points)
    if changed:
        return np.concatenate(vertices), np.concatenate(triangles)
    return None


def refine_fine_faces(
    details, refined, area, displacement, distance_to_boundary, sample,
    origin, step_m, projection, height_error_m, taper, lod_residual_m,
):
    """Refine the fitted triangles together, cutting only the fixed boundaries."""
    batches, labels, interior = [], [], []
    near_surfaces = [(name, part) for name, part in details.items() if part[2].any()]
    for label, (name, (original, faces, near)) in enumerate(near_surfaces):
        planes = np.c_[original, refined[name][0][:, 2]]
        for inside, points, indices in partition_triangles(
            planes, faces[near], np.zeros(near.sum(), dtype=int), (False, True), {1: area},
        ):
            batches.append(points[indices])
            labels.append(np.full(len(indices), label, dtype=int))
            interior.append(np.full(len(indices), inside, dtype=bool))
    if not batches:
        return refined

    corners = np.concatenate(batches).reshape(-1, 4)
    fitted, faces = relief_nodes(corners)
    labels, inside = np.concatenate(labels), np.concatenate(interior)
    valid = (np.diff(np.sort(faces, axis=1), axis=1) != 0).all(axis=1)
    faces, labels, inside = faces[valid], labels[valid], inside[valid]
    if not inside.any():
        return refined
    focal, altitude, tolerance, levels = projection

    def height_tolerance(points):
        if height_error_m is not None:
            return max(height_error_m, 0.5 * altitude * tolerance / focal)
        distance = np.linalg.norm(points[:, :2] - origin, axis=1)
        return np.maximum(0.7, np.hypot(distance, 0.5 * altitude)) * tolerance / focal

    def correction(points, boundary, parent):
        result = displacement(points[:, :3], boundary, parent) + points[:, 2] - points[:, 3]
        if lod_residual_m is not None:
            result = bound_correction(result, lod_residual_m)
        if taper is not None:
            result *= taper(points[:, :2])
        return result

    index = triangle_edge_index(fitted, faces)
    movable = np.zeros(len(fitted), dtype=bool)
    movable[faces[inside]] = True
    movable[faces[~inside]] = False
    movable[index.pairs[index.counts != 2]] = False
    dz = np.zeros(len(fitted))
    dz[movable] = correction(fitted[movable], distance_to_boundary, sample)
    probes = _ReliefProbes(index)
    for level in range(max(1, 2 * levels)):
        active = relief_edge_splits(
            fitted, faces, index, dz, inside, correction, distance_to_boundary, sample, height_tolerance,
            probes=probes, minimum_edge=step_m / 2**levels, maximum_edge=np.sqrt(2) * step_m,
            split_fixed_edges=True,
        )
        if not active.any():
            break
        active = balance_relief_splits(fitted, index, active, inside, split_fixed_edges=True)
        count = len(fitted)
        fitted, faces, parents = split_indexed_edges(
            fitted, faces, index, active, return_parents=True,
        )
        labels, inside = labels[parents], inside[parents]
        # Subdivide a fitted contact on its existing plane on both sides.
        fixed = faces[~inside]
        movable = np.ones(len(fitted) - count, dtype=bool)
        movable[fixed[fixed >= count] - count] = False
        added = probes.edges[active]
        added[~movable] = 0
        pending = movable & np.isnan(added)
        if pending.any():
            added[pending] = correction(fitted[count:][pending], distance_to_boundary, sample)
        dz = np.r_[dz, added]
        if level + 1 < 2 * levels:
            index = triangle_edge_index(fitted, faces)
            probes = probes.refined(index, faces, parents, active, count)

    if not dz.any():
        return refined
    points = np.c_[fitted[:, :2], fitted[:, 3] + dz]
    for label, (name, (_, faces_before, near)) in enumerate(near_surfaces):
        coarse = refined[name][0]
        refined[name] = (
            np.vstack((coarse, points)),
            np.vstack((faces_before[~near], faces[labels == label] + len(coarse))),
        )
    return refined


def bound_correction(correction, limit):
    return limit * np.tanh(correction / limit)
