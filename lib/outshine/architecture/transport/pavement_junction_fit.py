"""Fit a shared height correction on the built surfaces around a crossing."""

from dataclasses import replace
from time import monotonic

import numpy as np
import shapely
from scipy.sparse import csr_matrix, diags, eye, hstack, vstack

from outshine.contracts import Mesh
from outshine.geometry.polygons import polygonal_area, projected_union
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, triangle_weights
from outshine.geometry.triangle_projection import height_on_triangles, project_triangles
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.terrain.wall_ground import WallGround

from .bridge_junctions import patch_mesh
from .crossing_drainage import constrain_drainage, drain_walk
from .crossing_grades import (
    AREA_TOLERANCE_M2,
    clip_grade_cells,
    clip_grade_pairs,
    walk_needs_fit,
    walking_grade_bands,
)
from .ground_crosswalks import LOCAL_CROSSING_ROADS
from .heights import (
    HeightBudget,
    _face_gradients,
    _gradient_weights,
    fit_height_adjustment,
    record_fit_timeout,
    surface_bends,
)
from .heights import grade_linprog as linprog
from .junction_grade_constraints import (
    LOCAL_GRADE_CHANGE,
    GradeSubdivision,
    junction_grade_constraints,
    junction_road_sections,
)
from .passage_pavement import MAXIMUM_GRADE
from .pavement_crossing_fit import (
    CORRECTION_REACH_WIDTHS,
    CROSSING_CROSSFALL,
    VEHICLE_WHEELBASE_M,
    WALK_GRADE_MARGIN,
    CrossingGroundFit,
    _frame,
    _local_panels,
    _road_segment,
    _transform,
)
from .ramp_grade_contacts import ramp_grade_bands
from .relative_walk_approaches import _clearance_radius
from .road_grades import GRADE_LIMITS

JUNCTION_BUDGET = HeightBudget(time_limit_s=1, max_vertices=4096, max_faces=32768)
JUNCTION_SPACING_M = 0.70
_RETAINED_BUDGET = replace(JUNCTION_BUDGET, time_limit_s=float("inf"))


def _linear_options(budget):
    options = {"primal_feasibility_tolerance": 1e-10}
    if np.isfinite(budget.time_limit_s):
        options["time_limit"] = budget.time_limit_s
    else:
        # Pivot counts and smoothing iterations bound retained walks even
        # when the host is busy. Both simplex stages use the same cap.
        options["maxiter"] = 8 * budget.max_vertices
    return options


def _pavement_areas(local, area):
    return {
        name: shapely.union_all(panels, grid_size=1e-6).intersection(area)
        for name, (_, _, panels) in local.items()
        if name in ("road", *PAVED_WALK_MATERIALS)
    }


def _road_height(points, faces):
    xyz = points[faces].reshape(-1, 3)
    triangles = np.arange(len(xyz)).reshape(-1, 3)
    sampler = indexed_surface_elevations((xyz, triangles))
    contact = None

    def sample_height(xy):
        nonlocal contact
        z = sampler(xy)
        missing = ~np.isfinite(z)
        if missing.any():
            if contact is None:
                contact = SurfaceSampler(
                    Mesh(xyz, triangles), xy_tolerance_m=CONTACT_TOLERANCE_M
                )
            z[missing] = contact.partition_heights(xy[missing])
        if not np.isfinite(z[missing]).all():
            raise ValueError(
                "A vehicle track is missing contact with the built carriageway"
            )
        return z

    return sample_height


def _subdivision(grid, local):
    regions, owners, gradients, fragments = [], [], [], {}
    total = 0
    for name, (points, faces, panels) in local.items():
        owner, source, pieces = clip_grade_cells(panels, grid)
        total += len(pieces)
        if total > JUNCTION_BUDGET.max_faces:
            return None, {}
        native = points[faces[source]]
        if not len(native):
            continue
        slope = _face_gradients(points[:, :2], faces[source], points[:, 2])
        regions.append(pieces)
        owners.append(owner)
        gradients.append(slope)
        fragments[name] = owner, pieces, native
    if not regions:
        return None, {}
    points, faces, _ = local["road"]
    return (
        GradeSubdivision(
            np.concatenate(regions),
            np.concatenate(owners),
            np.concatenate(gradients),
            _road_height(points, faces),
        ),
        fragments,
    )


def _solve(
    mesh,
    grid,
    system,
    rhs,
    scale,
    pinned,
    vertical_limit,
    *,
    budget=JUNCTION_BUDGET,
    allow_lowering=True,
):
    deadline = monotonic() + budget.time_limit_s
    free = np.flatnonzero(~pinned)
    if not len(free):
        return None
    weight = np.bincount(
        mesh.triangles.ravel(),
        np.repeat(shapely.area(grid) / 3, 3),
        minlength=len(mesh.vertices),
    )
    directions = system[:, :-1]
    local = directions[:, free]
    local.eliminate_zeros()
    # A positive volume cost makes fill and cut mutually exclusive at each
    # vertex. Their difference needs no auxiliary absolute-value constraints.
    volumes = weight[free]
    if allow_lowering:
        local = hstack((local, -local), format="csc")
        volumes = np.tile(volumes, 2)
    fit = linprog(
        volumes,
        A_ub=local,
        b_ub=rhs,
        bounds=(0, vertical_limit),
        method="highs-ds",
        options=_linear_options(budget),
    )
    if not fit.success:
        return None
    result = np.zeros(len(mesh.vertices))
    result[free] = fit.x[: len(free)]
    if allow_lowering:
        result[free] -= fit.x[len(free) :]
    if ((directions @ result - rhs) / scale).max() > 1e-7:
        return None
    active = np.flatnonzero(abs(result) > CONTACT_TOLERANCE_M)
    if not len(active):
        return result
    if monotonic() >= deadline:
        record_fit_timeout()
        return result

    xy, faces = mesh.vertices[:, :2], mesh.triangles
    bending = surface_bends(
        xy,
        faces,
        xy[faces].mean(axis=1),
        _gradient_weights(xy, faces),
        weight=VEHICLE_WHEELBASE_M**4,
        match_boundary=True,
    )
    cost = diags(weight, format="csc") + bending.T @ bending
    limit = eye(len(result), format="csc")
    constraints = vstack((directions, limit, -limit), format="csc")
    cut_limit = vertical_limit if allow_lowering else 0.0
    bounds = np.r_[
        rhs, np.full(len(result), vertical_limit), np.full(len(result), cut_limit)
    ]
    remaining = deadline - monotonic()
    if remaining <= 0:
        record_fit_timeout()
        return result
    smooth = fit_height_adjustment(
        result,
        constraints,
        bounds,
        cost,
        active,
        (cost @ result)[active],
        replace(budget, time_limit_s=remaining),
    )
    if (
        smooth is not None
        and ((directions @ smooth - rhs) / scale).max() <= 1e-7
        and np.linalg.norm(bending @ smooth) < np.linalg.norm(bending @ result)
    ):
        return smooth
    return result


def fit_walk_grades(
    mesh,
    area,
    bands,
    pinned,
    vertical_limit,
    grade,
    crossfall,
    *,
    drainage=(),
    surface_grade=None,
    surface_frames=1,
    iteration_limited=False,
    surface_axes=None,
    strict_ties=False,
    tie_bands=(),
    minimize_peak=False,
    outlets=(),
):
    grid = shapely.polygons(mesh.vertices[mesh.triangles, :2])
    system, rhs, scale, _ = junction_grade_constraints(
        mesh,
        area,
        (),
        shapely.Polygon(),
        bands,
        grade,
        crossfall,
        surface_grade=surface_grade,
        surface_frames=surface_frames,
        surface_axes=surface_axes,
        tie_bands=tie_bands,
        separate_ties=not strict_ties,
    )
    if drainage:
        system, rhs, scale = constrain_drainage(
            mesh, grid, system, rhs, scale, drainage
        )
    excess = system[:, len(pinned) :]
    if excess.shape[1] > 1:
        system = hstack((system[:, : len(pinned)], excess.sum(axis=1)), format="csc")
    retained = surface_axes is not None or bool(tie_bands)
    budget = _RETAINED_BUDGET if retained or iteration_limited else JUNCTION_BUDGET
    if retained and not strict_ties:
        # First minimize excess grade at the two end ties with the walking
        # surface held to its hard limits. Then freeze that optimum before
        # minimizing changes to the pavement.
        free = np.flatnonzero(~pinned)
        peak = linprog(
            np.r_[np.zeros(len(free)), 1.0],
            A_ub=system[:, np.r_[free, -1]],
            b_ub=rhs,
            bounds=[(-vertical_limit, vertical_limit)] * len(free) + [(0, None)],
            method="highs-ds",
            options=_linear_options(budget),
        )
        if not peak.success:
            return None
        cap = peak.x[-1] + 1e-7
        limits = np.array([cap])
        if excess.shape[1] > 1:
            # A steep tie must not grant the same excess to every other arm.
            count = excess.shape[1]
            total = linprog(
                np.r_[np.zeros(len(free)), np.ones(count)],
                A_ub=hstack((system[:, free], excess)),
                b_ub=rhs,
                bounds=[(-vertical_limit, vertical_limit)] * len(free)
                + [(0, cap)] * count,
                method="highs-ds",
                options=_linear_options(budget),
            )
            if not total.success:
                return None
            limits = np.minimum(cap, total.x[-count:] + 1e-8)
        rhs = rhs - excess @ limits
    if minimize_peak:
        # Minimize the deepest cut or fill before minimizing total earthwork.
        free = np.flatnonzero(~pinned)
        unit = eye(len(free), format="csc")
        matrix = vstack((system[:, free], unit, -unit))
        cost = np.r_[np.zeros(len(free)), 1.0]
        column = np.r_[np.zeros(len(rhs)), -np.ones(2 * len(free))]
        fit = linprog(
            cost,
            A_ub=hstack([matrix, column[:, None]]),
            b_ub=np.r_[rhs, np.zeros(2 * len(free))],
            bounds=[(None, None)] * len(free) + [(0, vertical_limit)],
            # Many tight rows share the peak variable on a full-width
            # bend. Avoid degenerate simplex pivots for that scalar bound.
            method="highs-ipm" if strict_ties and retained else "highs-ds",
            options=_linear_options(budget),
        )
        if not fit.success:
            return
        vertical_limit = min(vertical_limit, fit.fun + 1e-6)
    change = _solve(
        mesh, grid, system, rhs, scale, pinned, vertical_limit, budget=budget
    )
    if change is not None and len(outlets):
        change = drain_walk(
            mesh,
            change,
            pinned,
            outlets,
            system,
            rhs,
            vertical_limit,
            _linear_options(budget),
        )
    return change


def _piece_peak(pieces, before, after):
    # The difference is affine on each overlap. New vertices alone can
    # miss an old ridge cut by a new edge.
    samples, owner = shapely.get_coordinates(pieces, return_index=True)
    xy = samples[:, None, :]
    return float(np.max(abs(
        height_on_triangles(xy, after[owner]) - height_on_triangles(xy, before[owner])
    )))


def _overlap_peak(before, after, panels, grid, *, max_faces=None):
    new, old = shapely.STRtree(panels).query(grid, "intersects")

    def exact(rows):
        j, i, pieces = clip_grade_pairs(panels, grid, new[rows], old[rows])
        if not len(pieces):
            return None
        if max_faces is not None and len(pieces) > max_faces:
            return np.inf
        return _piece_peak(pieces, before[i], after[j])

    # If the budget could bind, count all positive-area overlaps exactly.
    if len(new) < 256 or (max_faces is not None and len(new) > max_faces):
        return exact(slice(None))

    # Each plane attains both extrema over a rectangle at its corners.
    # The common envelope encloses the polygon intersection. Independent
    # height ranges give a conservative upper bound even across ridges.
    a, b = shapely.bounds(panels)[old], shapely.bounds(grid)[new]
    box = np.column_stack((np.maximum(a[:, :2], b[:, :2]), np.minimum(a[:, 2:], b[:, 2:])))
    corners = box[:, [[0, 1], [0, 3], [2, 1], [2, 3]]]
    # Degenerate faces can touch the grid without enclosing area.
    # Keep their pairs on the exact path.
    with np.errstate(divide="ignore", invalid="ignore"):
        z = height_on_triangles(corners, before[old])
        w = height_on_triangles(corners, after[new])
        upper = np.maximum(z.max(axis=1) - w.min(axis=1), w.max(axis=1) - z.min(axis=1))

    # Seed the lower bound with real intersections only. A high envelope
    # may belong to two faces that meet at a single point.
    first = np.argpartition(-upper, 64)[:64]
    peak = exact(first)
    pending = np.ones(len(new), dtype=bool)
    pending[first] = False
    if peak is not None:
        pending &= ~(upper < peak - CONTACT_TOLERANCE_M)
    if pending.any():
        rest = exact(pending)
        if rest is not None:
            return rest if peak is None else max(peak, rest)
    return peak


def peak_surface_change(original, fitted):
    before = original.vertices[original.triangles]
    after = fitted.vertices[fitted.triangles]
    peak = _overlap_peak(
        before, after, shapely.polygons(before[:, :, :2]), shapely.polygons(after[:, :, :2]),
    )
    return np.inf if peak is None else peak


def project_grade_correction(mesh, grid, fragments, change):
    delta = np.c_[mesh.vertices[:, :2], change][mesh.triangles]
    active = np.any(delta[:, :, 2] != 0, axis=1)
    patches = {}
    for name, (owners, cells, native) in fragments.items():
        keep = active[owners]
        if keep.any():
            corrected = native[keep].copy()
            corrected[:, :, 2] += height_on_triangles(
                corrected[:, :, :2], delta[owners[keep]]
            )
            patches[name] = Mesh(*project_triangles(cells[keep], corrected))
    return CrossingGroundFit(
        patches, projected_union(grid[active], None), float(abs(change).max())
    )


def _crossing_lattice(
    area, local, breaks, spacing, *, boundary_noding_m=None, origin=None
):
    if area.is_empty:
        return None
    triangles = np.concatenate([points[faces] for points, faces, _ in local.values()])
    panels = shapely.polygons(triangles[..., :2])
    rim = area.boundary
    collar = rim.buffer(
        spacing / 80 if boundary_noding_m is None else boundary_noding_m
    )
    near = spacing / 128 if boundary_noding_m is None else boundary_noding_m * 5 / 8
    edges = shapely.boundary(panels[shapely.dwithin(panels, rim, near)])
    joins = tuple(
        line
        for line in shapely.get_parts(shapely.intersection(edges, collar))
        if line.geom_type == "LineString" and line.length > CONTACT_TOLERANCE_M
    )
    mesh = patch_mesh(
        area,
        lambda xy: np.zeros(len(xy)),
        np.zeros(2) if origin is None else origin,
        spacing,
        breaks=(*joins, *breaks),
    )
    if not 0 < len(mesh.vertices) <= JUNCTION_BUDGET.max_vertices:
        return None
    xy = mesh.vertices[:, :2]
    z = WallGround.from_triangles(triangles).heights(
        xy, tolerance=4 * CONTACT_TOLERANCE_M
    )
    if not np.isfinite(z).all():
        return None
    return Mesh(np.c_[xy, z], mesh.triangles)


def _preserve_outlet(mesh, grid, system, rhs, scale, outlet):
    xy, level = outlet
    cells = shapely.STRtree(grid).query(shapely.points(xy), "intersects")
    if not cells.size:
        return system, rhs, scale
    used, first = np.unique(cells[0], return_index=True)
    nodes = mesh.triangles[cells[1, first]]
    weights = triangle_weights(mesh.vertices[nodes, :2], xy[used])
    rows = csr_matrix(
        (weights.ravel(), (np.repeat(np.arange(len(nodes)), 3), nodes.ravel())),
        shape=(len(nodes), system.shape[1]),
    )
    return (
        vstack((system, rows), format="csc"),
        np.r_[rhs, level - np.sum(weights * mesh.vertices[nodes, 2], axis=1)],
        np.r_[scale, np.ones(len(nodes))],
    )


def _rebuild_seam(area, local, grid, points):
    seam = shapely.get_parts(area.boundary)
    source = np.concatenate([vertices[faces] for vertices, faces, _ in local.values()])
    native = shapely.STRtree(shapely.polygons(source[..., :2]))
    edge, panel = native.query(seam, "intersects")
    shared = shapely.intersection(seam[edge], native.geometries[panel])
    sample, owner = shapely.get_coordinates(shared, return_index=True)
    if not len(sample):
        return False
    new = shapely.STRtree(grid).nearest(shapely.points(sample))
    sample = sample[:, None, :]
    before = height_on_triangles(sample, source[panel[owner]])
    after = height_on_triangles(sample, points[new])
    return bool(np.all(abs(after - before) <= CONTACT_TOLERANCE_M))


def _rebuild_crossing(
    mesh,
    area,
    local,
    sections,
    walk_ground,
    walk_bands,
    limits,
    height_limit,
    outlet,
    *,
    drainage=(),
    retessellate=False,
    exact_walk=False,
    grade_change_limit=LOCAL_GRADE_CHANGE,
    vehicle_reference=None,
    surface_grade=None,
    solve=_solve,
):
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    grid = shapely.polygons(xy[faces])
    fixed = shapely.dwithin(shapely.points(xy), area.boundary, 3 * CONTACT_TOLERANCE_M)
    # Dropping a pinned face can expose an interior chord across native grades.
    remeshed = (
        np.ones(len(faces), dtype=bool) if retessellate else ~fixed[faces].all(axis=1)
    )
    road_points, road_faces, _ = local["road"]
    try:
        system, rhs, scale, _ = junction_grade_constraints(
            mesh,
            area,
            sections,
            walk_ground,
            walk_bands,
            *limits,
            remeshed_faces=remeshed,
            original_road_height=_road_height(road_points, road_faces),
            grade_change_limit=grade_change_limit,
            vehicle_reference=vehicle_reference,
            surface_grade=surface_grade,
            minimum_walk_overlap=0.0 if retessellate or exact_walk else 1e-8,
        )
    except ValueError:
        return None
    if outlet is not None:
        system, rhs, scale = _preserve_outlet(mesh, grid, system, rhs, scale, outlet)
    if drainage:
        system, rhs, scale = constrain_drainage(
            mesh, grid, system, rhs, scale, drainage
        )
    change = solve(mesh, grid, system, rhs, scale, fixed, height_limit)
    if change is None:
        return None
    points = np.c_[xy, mesh.vertices[:, 2] + change][faces[remeshed]]
    grid = grid[remeshed]
    affected = projected_union(grid, None)
    if not _rebuild_seam(affected, local, grid, points):
        return None
    patches = {}
    total = 0
    maximum_change = 0.0
    for name, (native, faces, panels) in local.items():
        if not len(panels):
            continue
        if retessellate:
            peak = _overlap_peak(native[faces], points, panels, grid, max_faces=JUNCTION_BUDGET.max_faces)
            if peak is None:
                continue
        else:
            owner, source, pieces = clip_grade_cells(panels, grid)
            cut_faces = len(pieces)
            if cut_faces > JUNCTION_BUDGET.max_faces:
                return None
            if not cut_faces:
                continue
            peak = _piece_peak(pieces, native[faces[source]], points[owner])
        maximum_change = max(maximum_change, peak)
        if not np.isfinite(peak) or maximum_change > height_limit + CONTACT_TOLERANCE_M:
            return None
        if retessellate:
            cells = shapely.intersection(grid, projected_union(panels, None))
            used = shapely.area(cells) > AREA_TOLERANCE_M2
            vertices, topology = project_triangles(cells[used], points[used])
            cut_faces = len(topology)
        else:
            vertices, topology = project_triangles(pieces, points[owner])
        total += cut_faces
        if total > JUNCTION_BUDGET.max_faces:
            return None
        patches[name] = Mesh(vertices, topology)
    return CrossingGroundFit(patches, affected, maximum_change)


def fit_junction_crossing(
    crossing,
    routes,
    surfaces,
    extent,
    reserved,
    *,
    ramps=(),
    plinths=(),
    simplify_road_edge=False,
    rebuild_width=None,
    swept_width=None,
    tie_width=None,
    outlet=None,
    drainage=None,
    windows=None,
):
    if not crossing.marked:
        return None
    contact = _road_segment(crossing, routes)
    if contact is None:
        return None
    origin, start, end, tags = contact
    axes = _frame(end - start)

    def project(geometry):
        return shapely.transform(geometry, lambda xy: _transform(xy - origin, axes.T))

    def unproject(geometry):
        return shapely.transform(geometry, lambda xy: _transform(xy, axes) + origin)

    width = at_grade_width(tags)
    course = project(crossing.course)
    if rebuild_width is None:
        walk = route_area(course, crossing.width)
        band = crossing.width
        if swept_width is not None:
            segments = 2
            radius = _clearance_radius(swept_width) / np.cos(np.pi / (4 * segments))
            walk = walk.union(course.buffer(radius, quad_segs=segments))
            band = max(band, 2 * radius)
        walk_bands = walking_grade_bands(course, walk, band)
    else:
        # Include the swept ends and leave room for its contact sampling.
        band = rebuild_width * 1.05
        walk = course.buffer(band / 2, quad_segs=16)
        walk_bands = walking_grade_bands(course, walk, band)
    reach = CORRECTION_REACH_WIDTHS * width
    left, south, right, north = walk.bounds
    area = shapely.box(
        min(left - width, -reach),
        south - width,
        max(right + width, reach),
        north + width,
    )
    spacing = JUNCTION_SPACING_M
    if tie_width is not None:
        # Allow separate corrections on both sides of the incoming walk
        # while preserving the full marked width and original road faces.
        spacing = min(spacing, tie_width / 2)
    if rebuild_width is not None:
        area = area.buffer(-VEHICLE_WHEELBASE_M, join_style="mitre")
        spacing = rebuild_width / 2
    if plinths:
        # Extend beyond the local junction so the grade can return to both approaches.
        along = (np.array([start, end]) - origin) @ axes[0]
        reaches = np.full(2, 2 * reach + width)
        reaches[np.argmin(abs(along))] = reach + 1.5 * width
        half = 2.5 * width
        area = shapely.box(
            min(left - width, -reaches[0]),
            min(south - width, -half),
            max(right + width, reaches[1]),
            max(north + width, half),
        )
        spacing = max(
            spacing,
            np.ceil(20 * np.sqrt(2 * area.area / JUNCTION_BUDGET.max_vertices)) / 20,
        )
    work = unproject(area)
    if not extent.covers(work) or (
        plinths and not any(p.intersects(work) for p in plinths)
    ):
        return None
    local_ramps = tuple(floor for floor in ramps if floor.footprint.intersects(work))
    if ramps and not local_ramps and not plinths:
        return None
    resting, ramp_bands = [], []
    for floor in local_ramps:
        stationary, bands = ramp_grade_bands(floor, project, work)
        resting.append(stationary)
        ramp_bands.extend((zone, forward @ axes.T) for zone, forward in bands)
    local = dict(_local_panels(surfaces, origin, axes, work, windows=windows))
    limits = np.array([MAXIMUM_GRADE, CROSSING_CROSSFALL])
    if tie_width is not None:
        limits -= WALK_GRADE_MARGIN
    walking = (local[name] for name in ("road", *PAVED_WALK_MATERIALS))
    if not walk_needs_fit(walking, walk_bands, limits + 1e-7):
        return None
    if plinths or swept_width is not None:
        limits -= [0.0005, 0.0002]
    supported = shapely.union_all(
        np.concatenate([panels for _, _, panels in local.values()]), grid_size=1e-6
    )
    openings = area.difference(supported.buffer(CONTACT_TOLERANCE_M))
    faster_roads = shapely.union_all(
        [
            route_area(project(axis), breadth)
            for axis, tags in routes
            if tags.get("class") in GRADE_LIMITS
            and tags.get("class") not in LOCAL_CROSSING_ROADS
            and (breadth := at_grade_width(tags)) is not None
            and axis.dwithin(work, breadth / 2)
        ]
    )
    local_reserve = polygonal_area(reserved).intersection(work, grid_size=1e-6)
    obstacles = shapely.union_all(
        [project(local_reserve), faster_roads, openings, *resting], grid_size=1e-6
    )
    blocked = polygonal_area(obstacles.intersection(area))
    bounds = _pavement_areas(local, area)
    walk_ground = shapely.union_all(
        [bounds.get(name, shapely.Polygon()) for name in PAVED_WALK_MATERIALS]
    )
    if not bounds["road"].union(walk_ground).buffer(CONTACT_TOLERANCE_M).covers(walk):
        return None
    road_edge = bounds["road"].boundary
    if rebuild_width is not None:
        editable = area.difference(blocked, grid_size=1e-6).buffer(0)
        mesh = _crossing_lattice(
            editable, local, (walk.boundary, road_edge, walk_ground.boundary), spacing
        )
        if mesh is None:
            return None
        if outlet is not None:
            samples, level = outlet
            outlet = _transform(samples - origin, axes.T), level
        drain_paths = (
            ()
            if drainage is None
            else tuple(
                replace(path, points=_transform(path.points - origin, axes.T))
                for path in drainage
            )
        )
        sections = junction_road_sections(routes, project, editable, bounds["road"])
        result = _rebuild_crossing(
            mesh,
            editable,
            local,
            sections,
            walk_ground,
            walk_bands,
            limits if drainage is None else limits - 1e-5,
            width * MAXIMUM_GRADE,
            outlet,
            drainage=drain_paths,
            exact_walk=drainage is not None,
        )
        if result is None:
            return None
        patches = {
            name: Mesh(
                np.c_[
                    _transform(patch.vertices[:, :2], axes) + origin,
                    patch.vertices[:, 2],
                ],
                patch.triangles,
            )
            for name, patch in result.surface.items()
        }
        return replace(result, surface=patches, affected=unproject(result.affected))
    if simplify_road_edge:
        road_edge = shapely.simplify(road_edge, CONTACT_TOLERANCE_M)
    mesh = patch_mesh(
        area,
        lambda xy: np.zeros(len(xy)),
        np.zeros(2),
        spacing,
        breaks=(
            walk.boundary,
            blocked.boundary if not blocked.is_empty else shapely.LineString(),
            road_edge,
            walk_ground.boundary,
        ),
    )
    if len(mesh.vertices) > JUNCTION_BUDGET.max_vertices:
        return None
    grid = shapely.polygons(mesh.vertices[mesh.triangles, :2])
    subdivision, fragments = _subdivision(grid, local)
    if subdivision is None:
        return None
    fixed = shapely.dwithin(
        shapely.points(mesh.vertices[:, :2]), area.boundary, CONTACT_TOLERANCE_M
    )
    blocked_faces = (
        shapely.area(shapely.intersection(grid, blocked)) > AREA_TOLERANCE_M2
    )
    fixed[mesh.triangles[blocked_faces]] = True
    try:
        system, rhs, scale, _ = junction_grade_constraints(
            mesh,
            area,
            junction_road_sections(routes, project, area, bounds["road"]),
            walk_ground,
            walk_bands,
            *limits,
            subdivision=subdivision,
            ramp_bands=ramp_bands,
        )
    except ValueError:
        return None
    if drainage:
        paths = tuple(
            replace(path, points=_transform(path.points - origin, axes.T))
            for path in drainage
        )
        system, rhs, scale = constrain_drainage(
            mesh, grid, system, rhs, scale, paths, correction_only=True
        )
    # A joint fit includes the wider plinth window and both ramp systems.
    # Give this bounded solve room to finish before discarding a feasible fit.
    budget = JUNCTION_BUDGET
    if local_ramps and plinths:
        budget = replace(budget, time_limit_s=4 * budget.time_limit_s)
    correction = _solve(
        mesh, grid, system, rhs, scale, fixed, width * MAXIMUM_GRADE, budget=budget
    )
    if correction is None:
        return None
    delta = np.c_[mesh.vertices[:, :2], correction][mesh.triangles]
    active = np.any(delta[:, :, 2] != 0, axis=1)
    patches = {}
    for name, (owner, pieces, native) in fragments.items():
        keep = active[owner]
        if not keep.any():
            continue
        corrected = native[keep].copy()
        corrected[:, :, 2] += height_on_triangles(
            corrected[:, :, :2], delta[owner[keep]]
        )
        v, f = project_triangles(pieces[keep], corrected)
        v[:, :2] = _transform(v[:, :2], axes) + origin
        patches[name] = Mesh(v, f)
    if not patches:
        return None
    affected = unproject(projected_union(grid[active], None))
    field = None
    if local_ramps:
        xy = _transform(mesh.vertices[:, :2], axes) + origin
        used, faces = np.unique(mesh.triangles[active], return_inverse=True)
        field = Mesh(np.c_[xy[used], correction[used]], faces.reshape(-1, 3))
    return CrossingGroundFit(patches, affected, float(abs(correction).max()), field)
