"""Fit carriageways and shoulders on a single continuous terrain lattice."""

from collections import defaultdict
from dataclasses import dataclass, replace
from math import ceil, inf

import numpy as np
import shapely
from scipy.ndimage import binary_dilation, label
from shapely.ops import substring

from outshine.geometry.mesh_buffers import face_polygons, grouped_rows, unique_rows
from outshine.geometry.polygons import simple_parts
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    ROAD_WIDTH,
    at_grade_width,
    default_road_width,
    mapped_carriageway_width,
    mapped_lane_count,
    marked_ground_carriageway_width,
    path_material,
    route_area,
    terrain_triangles,
)

from .grade_constraints import (
    CUT_BANK_GRADE,
    PAVEMENT_CROSS_SLOPE,
    ROAD_CROSSFALL_LIMIT,
    LatticeFaces,
    axial_frames,
    bounded_segments,
    corridor_faces,
    corridor_segments,
    pavement_faces,
    segment_faces,
)
from .heights import HeightBudget, _face_gradients, _gradient_weights, surface_bends
from .passage_pavement import MAXIMUM_GRADE as WALK_GRADE
from .route_class import route_storey
from .route_tiles import geography
from .weighted_heights._solve import solve

GRADE_LIMITS = {
    "motorway": 0.07,
    "trunk": 0.085,
    "primary": 0.10,
    "secondary": 0.12,
    "tertiary": 0.14,
    "minor": 0.16,
    "service": 0.17,
    "track": 0.22,
    "busway": 0.10,
}
SHOULDER_GRADE = 0.55
GRADE_TOLERANCE = 1e-7
# These grades determine terrain, entrances and eye height across separate render processes.
# Bound the work by mesh size and solver iterations so scheduling cannot move a door.
GRADE_BUDGET = HeightBudget(time_limit_s=inf)
GRADE_SUPPORT_M = 2 * max(ROAD_WIDTH.values())


def carriageway_width(tags):
    mapped = mapped_carriageway_width(tags) or marked_ground_carriageway_width(tags)
    if mapped is not None:
        return mapped
    kind = tags["class"]
    width = default_road_width(tags)
    if tags.get("ramp") and (lanes := mapped_lane_count(tags)):
        return width * lanes / 2
    if (kind in {"primary", "secondary", "tertiary", "minor"} or tags.get("ramp")) and (
        tags.get("oneway") in (1, -1, "yes", "1", "-1")
    ):
        return width / 2
    return width


@dataclass(frozen=True, slots=True)
class RoadGradeFit:
    vertices: np.ndarray
    faces: np.ndarray
    limits: np.ndarray
    unresolved_faces: int


@dataclass(frozen=True, slots=True)
class _DirectionalGrades:
    faces: np.ndarray
    frames: np.ndarray

    def violations(self, gradients):
        grades = _frame_grades(self.frames, gradients[self.faces])
        return self.faces[_over_grade(self.frames, grades)]


def _frame_grades(frames, gradients):
    return np.linalg.norm(np.einsum("fki,fi->fk", frames, gradients), axis=1)


def _over_grade(frames, grades, allowed=1.0):
    # Circular and axial constraints both scale the first unit axis by 1 / grade.
    # Apply the same absolute rise/run tolerance as the emitted triangle check.
    scale = np.linalg.norm(frames[:, 0], axis=1)
    return grades > allowed + GRADE_TOLERANCE * scale


def carriageway_axes(paths, project, extent):
    bounds = {}
    for path in paths:
        attributes = path.attributes
        limit = GRADE_LIMITS.get(attributes.kind)
        if limit is None or attributes.domain != ("land", 0, "", "", False):
            continue
        width = at_grade_width(dict(attributes.tags))
        if width is None:
            continue
        coords = project(*np.asarray([geography(node.point) for node in path.nodes]).T)
        axis = shapely.LineString(coords)
        if width not in bounds:
            bounds[width] = extent.buffer(width / 2, quad_segs=1)
        clipped = axis.intersection(bounds[width])
        if clipped.geom_type.endswith("LineString") and not clipped.is_empty:
            for part in shapely.get_parts(clipped):
                yield part, width, limit


def layered_grade_contacts(features, cell_diagonal):
    """Let a shared node and its neighbouring terrain cells fit both road axes."""
    nodes = set()
    approaches = []
    for feature, (name, axis, tags) in enumerate(features):
        kind = tags.get("class")
        if (
            name != "transportation"
            or kind not in GRADE_LIMITS
            or not axis.geom_type.endswith("LineString")
        ):
            continue
        if at_grade_width(tags) is not None:
            nodes.update(map(tuple, shapely.get_coordinates(axis)))
        elif (
            not tags.get("brunnel")
            and tags.get("layer", 0) > 0
            and not any(route_storey(tags))
        ):
            approaches.append((feature, axis, kind))
    for feature, axis, kind in approaches:
        width = ROAD_WIDTH[kind]
        # A face is free only if every incident cell of its vertices is free.
        reach = width / 2 + 2 * cell_diagonal
        for line in shapely.get_parts(axis):
            if line.is_empty:
                continue
            for end in (0, -1):
                at = line.coords[end]
                if at in nodes:
                    arm = substring(line if end == 0 else line.reverse(), 0, reach)
                    if arm.length:
                        yield (
                            feature,
                            shapely.Point(at).buffer(reach),
                            (arm, width, GRADE_LIMITS[kind]),
                        )


def ground_carriageways(axes, extent, features):
    areas = defaultdict(list)
    for name, geometry, tags in features:
        grade = GRADE_LIMITS.get(tags.get("class"))
        if name == "transportation" and grade is not None:
            width = at_grade_width(tags)
            if width is not None:
                area = route_area(geometry, width).intersection(extent)
                if not area.is_empty:
                    areas[grade].append(area)
    for axis, width, limit in axes:
        areas[limit].append(route_area(axis, width))
    return dict(areas)


def _base_limits(mesh, carriageways):
    index = mesh.index
    limits = np.full(len(mesh.faces), np.inf)
    for grade, pavement in carriageways.items():
        hits = pavement_faces(index, shapely.get_parts(pavement), mesh.triangles)
        np.minimum.at(limits, hits, grade)
    return limits


def _reserved_cells(vertices, quads, protected):
    unsafe = np.zeros(len(quads), dtype=bool)
    parts = simple_parts(protected)
    if not len(parts) or not len(quads):
        return unsafe
    # A grade correction often spans just a few streets. Keep complete
    # polygons with holes, lines and points meeting the patch envelope.
    xy = vertices[quads, :2]
    low, high = xy.min(axis=(0, 1)), xy.max(axis=(0, 1))
    west, south, east, north = shapely.bounds(parts).T
    nearby = parts[(east >= low[0]) & (west <= high[0]) & (north >= low[1]) & (south <= high[1])]
    if not len(nearby):
        return unsafe
    index = shapely.STRtree(face_polygons(xy))
    # Bound pair storage even if many protected surfaces cover the patch.
    batch = max(1, (1 << 19) // len(quads))
    for start in range(0, len(nearby), batch):
        _, cells = index.query(nearby[start:start + batch], predicate="intersects")
        unsafe[cells] = True
    return unsafe


@dataclass(frozen=True, slots=True)
class _GradePatch:
    rows: np.ndarray
    regions: np.ndarray
    region: int

    def contains(self, faces):
        return self.regions[faces // 2] == self.region

    def refresh(self, vertices, faces, gradients):
        # Components are disjoint and their rims stay pinned. Only these
        # gradients can change before the next pass or final certification.
        gradients[self.rows] = _face_gradients(vertices[:, :2], faces[self.rows], vertices[:, 2])

    def pinned(self, incidence, nodes, local):
        # Only the original terrain faces count. Directional constraints
        # repeat faces but cannot make a boundary node movable.
        count = np.bincount(local[:len(self.rows)].ravel(), minlength=len(nodes))
        return count != incidence[nodes]


def _patches(vertices, quads, violations, protected, *, support_m=GRADE_SUPPORT_M):
    columns = int(quads[0, 3] - quads[0, 0] - 1)
    shape = (len(quads) // columns, columns)
    spacing = vertices[1, 0] - vertices[0, 0]
    reach = max(2, ceil(support_m / spacing))
    neighbors = np.ones((3, 3), dtype=bool)
    requested = binary_dilation(
        violations.reshape(shape), structure=neighbors, iterations=reach
    )
    safe = requested.ravel().copy()
    safe[safe] = ~_reserved_cells(vertices, quads[safe], protected)
    safe = safe.reshape(shape)
    active = binary_dilation(
        violations.reshape(shape) & safe,
        structure=neighbors,
        iterations=reach,
        mask=safe,
    )
    regions = label(active, structure=neighbors)[0].ravel()
    cells = np.flatnonzero(regions)
    for region, rows in grouped_rows(regions[cells]):
        # Keep both triangles in their original order within each component.
        selected = (2 * cells[rows, None] + [0, 1]).ravel()
        yield _GradePatch(selected, regions, region)


def _incompatible_contacts(xyz, faces, caps, fixed):
    """Prove a hard grade conflict along a path between pinned vertices."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import dijkstra

    pinned = np.flatnonzero(fixed)
    if len(pinned) < 2:
        return False
    heights = xyz[pinned, 2]
    target = heights - heights.min()
    # The circular face limit bounds the absolute rise along each edge.
    # Either adjacent face suffices. Duplicate directed edges summed by
    # CSR only weaken the bound since every rise is nonnegative.
    a = faces.ravel()
    b = faces[:, [1, 2, 0]].ravel()
    delta = xyz[a, :2] - xyz[b, :2]
    rise = np.hypot(*delta.T) * np.repeat(caps + GRADE_TOLERANCE, 3)
    # One extra source starts every pinned vertex at its relative height.
    # A shorter path to a pin proves that even the allowed cumulative
    # rise from another pin cannot reach its required height.
    source = len(xyz)
    graph = csr_matrix(
        (np.r_[rise, target], (np.r_[a, np.full(len(pinned), source)], np.r_[b, pinned])),
        shape=(source + 1, source + 1),
    )
    upper = dijkstra(graph, directed=False, indices=source)
    return np.any(upper[pinned] + 1e-6 < target)


def _patch_heights(faces, xyz, frames, coefficients, fixed, weights, options):
    pinned = np.flatnonzero(fixed)
    target = xyz[:, 2]

    def fit(rows):
        return solve(
            faces[rows], target, frames[rows], coefficients[rows], pinned,
            target[pinned], weights, GRADE_BUDGET, **options,
        )

    if len(faces) >= 100 and "excess_limits" not in options:
        # Removing hard limits leaves the same convex objective. A minimum
        # feasible for every omitted limit also minimizes the full problem.
        # Soft limits carry their own costs and must stay in the full fit.
        def grades(z):
            heights = z[faces]
            slopes = np.einsum("fij,fj->fi", coefficients, heights - heights[:, :1])
            return _frame_grades(frames, slopes)

        active = grades(target) > 0.65
        for _ in range(3):
            if active.all():
                break
            heights, report = fit(active)
            # Adding constraints cannot repair an infeasible subset.
            if report["solver_status"] == "PrimalInfeasible":
                return None
            if report["solver_status"] != "Solved" or heights is None or not np.isfinite(heights).all():
                break
            heights[pinned] = target[pinned]
            slopes = grades(heights)
            missing = ~active & (slopes >= 1 - 1e-7)
            if not missing.any():
                if np.isfinite(slopes).all() and not _over_grade(frames, slopes).any():
                    return heights
                break
            active |= missing
    return fit(slice(None))[0]


def _fit_patch(vertices, faces, patch, incidence, prior, limits, directions):
    selected = patch.rows
    framed = patch.contains(directions.faces)
    directed_faces = directions.faces[framed]
    patch_faces = faces[selected]
    face_count = len(patch_faces)
    nodes, local = np.unique(
        np.vstack((patch_faces, faces[directed_faces])), return_inverse=True
    )
    local = local.reshape(-1, 3)
    if len(nodes) > GRADE_BUDGET.max_vertices or len(local) > GRADE_BUDGET.max_faces:
        return None
    fixed = patch.pinned(incidence, nodes, local)
    body = ~fixed[local].any(axis=1)
    original = np.linalg.norm(prior[selected], axis=1)
    caps = np.maximum(original, SHOULDER_GRADE)
    road = np.isfinite(limits[selected])
    perimeter = road & ~body[:face_count]
    caps[perimeter] = np.maximum(original[perimeter], limits[selected][perimeter])
    certified = body[:face_count] & road
    caps[certified] = limits[selected][certified]
    axis_frames = directions.frames[framed]
    axis_grades = _frame_grades(axis_frames, prior[directed_faces])
    inner = body[face_count:]
    axis_frames[~inner] /= np.maximum(1.0, axis_grades[~inner])[:, None, None]
    excess = np.r_[
        np.where(certified, np.maximum(0.0, original / caps - 1), 0.0),
        np.where(inner, np.maximum(0.0, axis_grades - 1), 0.0),
    ]
    if not np.any(excess > 1e-8):
        return None
    frames = np.concatenate((np.eye(2)[None] / caps[:, None, None], axis_frames))
    xyz = vertices[nodes]
    coefficients = _gradient_weights(xyz[:, :2], local)
    weights = np.ones(len(nodes))
    pavement = local[:face_count][road]
    triangles = xyz[pavement, :2]
    area = 0.5 * np.median(abs(np.linalg.det(triangles[:, 1:] - triangles[:, :1])))
    smoothing_length = 2 * np.sqrt(2 * area)
    bending = surface_bends(
        xyz[:, :2],
        pavement,
        triangles.mean(axis=1),
        coefficients[:face_count][road],
        weight=smoothing_length**4 / area,
    )
    for fallback in (False, True):
        if not fallback and face_count >= 100 and _incompatible_contacts(xyz, local[:face_count], caps, fixed):
            continue
        options = {"bending": bending}
        if fallback:
            # A cut or fill moves part of the grade from the road onto its banks.
            # Keep pavement and fixed contacts constrained, allow steeper earthworks.
            relief = np.max(original[certified] - SHOULDER_GRADE, initial=0.0)
            if relief > 0:
                frames[:face_count][~road] = (
                    np.eye(2)[None] / (caps[~road] + relief)[:, None, None]
                )
            # Compare dimensionless grade errors with displacement relative to
            # the original height change across the supported road section.
            peak = np.max(original[road])
            scale = max(smoothing_length, GRADE_SUPPORT_M * peak)
            weights /= scale**2
            options["bending"] = bending / scale
            if relief > 0:
                options["smoothing"] = (xyz[:, :2], smoothing_length / scale)
            options["excess_limits"] = excess
        heights = _patch_heights(local, xyz, frames, coefficients, fixed, weights, options)
        if heights is None or not np.isfinite(heights).all():
            continue
        heights[fixed] = xyz[fixed, 2]
        slopes = _frame_grades(frames, _face_gradients(xyz[:, :2], local, heights))
        allowed = 1 + excess if fallback else 1
        if np.any(_over_grade(frames, slopes, allowed)):
            continue
        if fallback and np.maximum(0.0, slopes - 1).sum() >= excess.sum() - 1e-7:
            continue
        return nodes[~fixed], heights[~fixed]
    return None


def _junction_targets(faces, heading, owner, widths, lines):
    """Prefer a flatter shared surface as connecting road directions diverge."""
    # Compare only directions sharing a triangle, including every arm of a fork.
    # Reversing a source line must not change the angle or the preferred slope.
    starts = np.r_[0, np.flatnonzero(np.diff(faces)) + 1]
    ends = np.r_[starts[1:], len(faces)]
    group = np.repeat(np.arange(len(starts)), ends - starts)
    preferred = np.full(len(starts), ROAD_CROSSFALL_LIMIT)
    axes, widths = np.asarray(lines), np.asarray(widths)
    for step in range(1, (ends - starts).max()):
        a = np.flatnonzero(
            (faces[:-step] == faces[step:]) & (owner[:-step] != owner[step:])
        )
        b = a + step
        cosine = np.abs((heading[a] * heading[b]).sum(axis=1))
        slope = np.maximum(PAVEMENT_CROSS_SLOPE, ROAD_CROSSFALL_LIMIT * cosine)
        first, second = owner[a], owner[b]
        reach = np.maximum(widths[first], widths[second]) / 2
        contact = shapely.dwithin(axes[first], axes[second], reach)
        np.minimum.at(preferred, group[a[contact]], slope[contact])
    keep = preferred < ROAD_CROSSFALL_LIMIT - GRADE_TOLERANCE
    return faces[starts[keep]], preferred[keep]


def _walk_contacts(mesh, features):
    """Keep earthworks off paved paths. Detailed crossfall belongs to the walk fit."""
    paths = [
        (line, width)
        for name, line, tags in features
        if name == "transportation"
        and tags.get("class") == "path"
        and tags.get("subclass") not in {"steps", "stairs"}
        and path_material(tags) in PAVED_WALK_MATERIALS
        and (width := at_grade_width(tags)) is not None
    ]
    if not paths:
        return np.empty(0, dtype=int), np.empty(0, dtype=int)
    lines, widths = zip(*paths, strict=True)
    segments, owners = corridor_segments(lines)
    # An arm incident to an in-mesh fork necessarily overlaps the mesh
    # bounds, even when its other endpoint is far outside the tile.
    index = mesh.index
    widths = np.asarray(widths)
    segments, owners = bounded_segments(segments, owners, widths, mesh.bounds)
    hits, _, _ = segment_faces(index, segments, owners, widths, triangles=mesh.triangles)
    # Count distinct neighbours so repeated or reversed ways cannot make a fork.
    xy = segments.reshape(-1, 2)
    first, ids = unique_rows(xy, sorted_rows=True)
    points = xy[first]
    edges = ids.reshape(-1, 2)
    edges = np.sort(edges[edges[:, 0] != edges[:, 1]], axis=1)
    edges = edges[unique_rows(edges, sorted_rows=True)[0]]
    forks = np.flatnonzero(np.bincount(edges.ravel()) >= 3)
    _, contacts = index.query(shapely.points(points[forks]), predicate="intersects")
    return np.unique(hits), contacts


def _fit_surface(
    vertices, quads, mesh, limits, protected, directions, gradients, *, targets=None
):
    faces = mesh.faces
    constraints = directions
    if targets is None:
        needs_fit = np.linalg.norm(gradients, axis=1) > limits + 1e-8
        needs_fit[directions.violations(gradients)] = True
    else:
        joints, slopes, walks = targets
        needs_fit = np.zeros(len(faces), dtype=bool)
        needs_fit[joints] = (
            np.linalg.norm(gradients[joints], axis=1) > slopes + GRADE_TOLERANCE
        )
        walks = np.setdiff1d(walks, joints, assume_unique=True)
        caps = np.r_[slopes, np.full(len(walks), WALK_GRADE)]
        constraints = _DirectionalGrades(
            np.r_[directions.faces, joints, walks],
            np.concatenate((directions.frames, np.eye(2)[None] / caps[:, None, None])),
        )
    result = vertices
    if not needs_fit.any():
        return result
    for region in _patches(
        vertices, quads, needs_fit.reshape(-1, 2).any(axis=1), protected
    ):
        patch = _fit_patch(
            vertices, faces, region, mesh.incidence, gradients, limits, constraints
        )
        if patch is not None:
            if result is vertices:
                result = vertices.copy()
            nodes, elevations = patch
            result[nodes, 2] = elevations
            region.refresh(result, faces, gradients)
    return result


def _fit_walk_banks(fitted, prior, faces, limits, walks, forks):
    """Recover paved shoulders without moving any road, seam or reserved vertex."""
    vertices = fitted.vertices
    free = np.zeros(len(vertices), dtype=bool)
    # Include one ring of incident walk triangles so the first row on each
    # arm can move with the turn. Leave isolated straight walks untouched.
    free[faces[forks]] = True
    paths = faces[walks]
    free[paths[free[paths].any(axis=1)]] = True
    free[faces[np.isfinite(limits)]] = False
    free &= vertices[:, 2] != prior[:, 2]
    if not free.any():
        return fitted
    affected = free[faces].any(axis=1)
    if affected.sum() > GRADE_BUDGET.max_faces:
        return fitted
    nodes, local = np.unique(faces[affected], return_inverse=True)
    if len(nodes) > GRADE_BUDGET.max_vertices:
        return fitted
    local = local.reshape(-1, 3)
    xy = vertices[nodes, :2]
    z = vertices[nodes, 2]
    fixed = ~free[nodes]
    pavement = np.zeros(len(faces), dtype=bool)
    pavement[walks] = True
    pavement = pavement[affected]
    grades = np.linalg.norm(_face_gradients(xy, local, z), axis=1)
    if not np.any(grades[pavement] > WALK_GRADE + GRADE_TOLERANCE):
        return fitted
    caps = np.maximum(CUT_BANK_GRADE, grades)
    caps[pavement] = WALK_GRADE
    # Only existing walk violations can retain slack. No face may get worse
    # beyond its allowed grade, even where a fixed contact prevents a full fit.
    heights, _ = solve(
        local,
        z,
        np.eye(2)[None] / caps[:, None, None],
        _gradient_weights(xy, local),
        np.flatnonzero(fixed),
        z[fixed],
        np.ones(len(nodes)),
        GRADE_BUDGET,
        excess_limits=np.maximum(grades / caps - 1, 0),
    )
    if heights is None or not np.isfinite(heights).all():
        return fitted
    heights[fixed] = z[fixed]
    slopes = np.linalg.norm(_face_gradients(xy, local, heights), axis=1)
    if np.any(slopes > np.maximum(caps, grades) + GRADE_TOLERANCE):
        return fitted
    result = vertices.copy()
    result[nodes, 2] = heights
    return replace(fitted, vertices=result)


class GradeMesh:
    """Share the planar faces while road and rail passes change only heights."""

    def __init__(self, vertices, quads, *, lattice_width=None):
        xy = vertices[:, :2]
        self.faces = terrain_triangles(quads)
        self.triangles = np.asarray(xy[self.faces], dtype=float)
        if lattice_width is not None:
            east, north = xy[:lattice_width, 0], xy[::lattice_width, 1]
        if lattice_width is not None and (np.diff(east) > 0).all() and (np.diff(north) > 0).all():
            self.index = LatticeFaces(self.triangles, east, north)
        else:
            self.index = shapely.STRtree(face_polygons(self.triangles))
        self.bounds = xy.min(axis=0), xy.max(axis=0)
        self._corridors = {}
        corners = self.faces.ravel().astype(np.intp, copy=False)
        self.incidence = np.bincount(corners, minlength=len(vertices))
        # No patch may move a lattice boundary, even if all its faces are selected.
        self.incidence[((xy == self.bounds[0]) | (xy == self.bounds[1])).any(axis=1)] = -1

    def gradients(self, vertices):
        """Evaluate both terrain triangles with the same rounding as _face_gradients."""
        if not isinstance(self.index, LatticeFaces) or vertices.dtype != np.float64:
            return _face_gradients(vertices[:, :2], self.faces, vertices[:, 2])
        # Both triangles start at the southwest corner and share a determinant.
        # Keep the products separate before subtracting along the opposite edges.
        dx = np.diff(self.index.east)[None, :]
        dy = np.diff(self.index.north)[:, None]
        determinant = dx * dy
        if np.any(determinant == 0):
            raise ValueError("height fit needs nondegenerate projected faces")
        east, north = dy / determinant, dx / determinant
        z = vertices[:, 2].reshape(len(self.index.north), len(self.index.east))
        origin = z[:-1, :-1]
        b, c, d = z[:-1, 1:] - origin, z[1:, 1:] - origin, z[1:, :-1] - origin
        slopes = np.empty((*origin.shape, 2, 2))
        slopes[:, :, 0, 0] = east * b
        slopes[:, :, 0, 1] = north * c - north * b
        slopes[:, :, 1, 0] = east * c - east * d
        slopes[:, :, 1, 1] = north * d
        return slopes.reshape(-1, 2)

    def corridor(self, lines, widths):
        """Share XY contacts across street relief, road grading and rail grading."""
        key = tuple(lines), tuple(np.broadcast_to(widths, (len(lines),)))
        if key not in self._corridors:
            self._corridors[key] = corridor_faces(
                self.index, lines, widths, triangles=self.triangles, bounds=self.bounds,
            )
        return self._corridors[key]


def fit_road_grades(vertices, quads, carriageways, protected, *, axes=(), features=(), mesh=None):
    """Keep the original XY mesh and pin every exterior and reserved contact."""
    mesh = mesh or GradeMesh(vertices, quads)
    faces = mesh.faces
    limits = _base_limits(mesh, carriageways)
    walks, forks = _walk_contacts(mesh, features)
    fitted = _fit_carriageways(
        vertices, quads, mesh, limits, protected, axes, walks
    )
    if not len(forks) or fitted.vertices is vertices:
        return fitted
    return _fit_walk_banks(fitted, vertices, faces, limits, walks, forks)


def _fit_carriageways(vertices, quads, mesh, limits, protected, axes, walks):
    faces = mesh.faces
    gradients = mesh.gradients(vertices)
    result = vertices
    for directions, targets in _grade_passes(mesh, limits, axes, walks):
        result = _fit_surface(
            result, quads, mesh, limits, protected, directions, gradients,
            targets=targets,
        )
    certified = np.isfinite(limits) & (
        np.linalg.norm(gradients, axis=1) <= limits + GRADE_TOLERANCE
    )
    certified[directions.violations(gradients)] = False
    return RoadGradeFit(
        result,
        faces[certified],
        limits[certified],
        int((np.isfinite(limits) & ~certified).sum()),
    )


def _grade_passes(mesh, limits, axes, walks):
    yield _DirectionalGrades(np.empty(0, dtype=int), np.empty((0, 2, 2))), None
    if not axes:
        return
    lines, widths, grades = zip(*axes, strict=True)
    axis_faces, heading, owner = mesh.corridor(lines, widths)
    within = np.isfinite(limits[axis_faces])
    if not within.any():
        return
    axis_faces, heading, owner = axis_faces[within], heading[within], owner[within]
    across = heading[:, ::-1] * [-1, 1]
    directions = _DirectionalGrades(
        np.tile(axis_faces, 2),
        np.concatenate(
            (
                axial_frames(heading, np.asarray(grades)[owner]),
                axial_frames(across, ROAD_CROSSFALL_LIMIT),
            )
        ),
    )
    # Stabilize the required grades first so a softer junction preference
    # cannot trade an already passable approach for a flatter turn.
    yield directions, None
    targets = _junction_targets(axis_faces, heading, owner, widths, lines)
    if len(targets[0]):
        yield directions, (*targets, walks)
