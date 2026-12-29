"""Fit rail running surfaces to the sides of a crossed roadway."""

from dataclasses import dataclass
from functools import partial
from itertools import combinations, product

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog
from scipy.spatial import cKDTree

from outshine.contracts import Mesh
from outshine.terrain.lattice import terrain_height, terrain_stencil

from .bridge_junctions import patch_mesh
from .grade_constraints import corridor_faces
from .heights import _gradient_weights
from .passage_pavement import MAXIMUM_GRADE, triangle_weights
from .pavement_crossing_fit import CROSSING_CROSSFALL
from .rail_approaches import MAXIMUM_BALLAST_CUT
from .rail_ballast import tunnel_roof_contacts
from .rail_hardware import RailRecipe
from .rail_hardware._geometry import SECTION
from .rail_parameters import BALLAST_DEPTH, MAXIMUM_GRADE_CHANGE, MAXIMUM_RAIL_GRADE
from .tram_rails import RAIL_HEAD_WIDTH_M, track_offsets

RAIL_RISE_M = RailRecipe().sleeper_height_m + SECTION[6, 1]
TRACK_LIFT_M = BALLAST_DEPTH + RAIL_RISE_M
GRID_STEP_M = 1.15
RAIL_CROSSFALL = 0.05
ROAD_GRADE = 0.085


@dataclass(frozen=True, slots=True)
class CrossingTrack:
    axis: shapely.LineString
    footprint: shapely.Polygon
    half_width: float
    road_direction: np.ndarray
    free_exit: bool = False
    crossings: tuple[tuple[shapely.Point, np.ndarray], ...] = ()
    grade: float = MAXIMUM_RAIL_GRADE
    walk: bool = False
    free_start: bool = False
    walk_link: tuple[shapely.LineString, float] | None = None

    def caps(self):
        ends = shapely.points(np.asarray(self.axis.coords)[[0, -1]])
        reach = shapely.union_all(shapely.buffer(ends, self.half_width + 1e-7))
        return self.footprint.boundary.intersection(reach)


def _prior(height, pavement, xy):
    distance = shapely.distance(shapely.points(xy), pavement)
    transition = np.clip(distance / 17.0, 0, 1)
    return height(xy) + TRACK_LIFT_M * transition**2 * (3 - 2 * transition)


def _crossing_mesh(tracks, outline, pavement, vertices, terrain):
    height = partial(terrain_height, vertices)
    caps = shapely.union_all([track.caps() for track in tracks])
    tie = pavement.intersection(outline.boundary, grid_size=1e-6)
    parent = terrain.query(tie.buffer(0.35), "intersects")
    native_edges = shapely.union_all(shapely.boundary(terrain.geometries[parent]))
    breaks = native_edges.intersection(tie.buffer(0.35))
    mesh = patch_mesh(
        outline,
        partial(_prior, height, pavement),
        np.zeros(2),
        GRID_STEP_M,
        breaks=(breaks, pavement.boundary),
    )
    points = shapely.points(mesh.vertices[:, :2])
    pinned = shapely.dwithin(points, tie, 2e-6)
    end = shapely.dwithin(points, caps, 2e-6)
    if not pinned.any() or not end.any():
        return None
    targets = mesh.vertices[:, 2].copy()
    level_ends = []
    for track in tracks:
        for side in (0, -1):
            endpoint = track.axis.coords[side]
            cap = end & shapely.dwithin(
                points, shapely.Point(endpoint), track.half_width + 2e-6
            )
            free = track.free_start if side == 0 else track.free_exit
            if free and not np.any(pinned & cap):
                level_ends.append(np.flatnonzero(cap))
                end[cap] = False
                continue
            targets[cap] = _prior(height, pavement, np.array([endpoint]))[0]
    targets[pinned] = height(mesh.vertices[pinned, :2])
    return mesh, targets, pinned | end, level_ends


def crossing_grade_rows(
    mesh, tracks, pavement, *, rail_crossfall=RAIL_CROSSFALL, grade_change=MAXIMUM_GRADE_CHANGE
):
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    tree = shapely.STRtree(shapely.polygons(xy[faces]))
    gradients = _gradient_weights(xy, faces)
    rail_width = RailRecipe().gauge_m + 2 * RAIL_HEAD_WIDTH_M
    axes = [track.axis for track in tracks]
    rail, along, _ = corridor_faces(tree, axes, rail_width)
    regions = [pavement.intersection(track.footprint) for track in tracks]
    track, road = tree.query(regions, "intersects")
    driving = np.asarray([track.road_direction for track in tracks])[track]
    for i, bed in enumerate(tracks):
        if not bed.crossings:
            continue
        mask = track == i
        centres = xy[faces[road[mask]]].mean(axis=1)
        contacts, directions = zip(*bed.crossings, strict=True)
        index = cKDTree(shapely.get_coordinates(contacts))
        driving[mask] = np.asarray(directions)[index.query(centres)[1]]
    directions = np.vstack(
        (along, along[:, ::-1] * [-1, 1], driving, driving[:, ::-1] * [-1, 1])
    )
    selected = np.r_[rail, rail, road, road]
    walk = all(bed.walk for bed in tracks)
    cap = np.repeat(
        [
            min(bed.grade for bed in tracks),
            rail_crossfall,
            MAXIMUM_GRADE - 0.0002 if walk else ROAD_GRADE,
            CROSSING_CROSSFALL - 0.0002 if walk else ROAD_GRADE,
        ],
        [len(rail), len(rail), len(road), len(road)],
    )
    weights = np.einsum("fi,fij->fj", directions, gradients[selected])
    table = sparse.csr_matrix(
        (
            weights.ravel(),
            (np.arange(len(selected)).repeat(3), faces[selected].ravel()),
        ),
        shape=(len(selected), len(xy)),
    )
    radius = (RailRecipe().gauge_m + RAIL_HEAD_WIDTH_M) / 2
    curvature = []
    for head in track_offsets(axes, radius):
        if head.geom_type != "LineString" or head.length <= 1:
            return None
        samples = np.linspace(
            0.02, head.length - 0.02, int(np.ceil(head.length / 1.8)) + 1
        )
        xy_samples = shapely.get_coordinates(
            shapely.line_interpolate_point(head, samples)
        )
        point, triangle = tree.query(shapely.points(xy_samples), "intersects")
        found, first = np.unique(point, return_index=True)
        if len(found) != len(samples):
            return None
        corners = faces[triangle[first]]
        weights = triangle_weights(xy[corners], xy_samples)
        heights = sparse.csr_matrix(
            (weights.ravel(), (found.repeat(3), corners.ravel())),
            shape=(len(samples), len(xy)),
        )
        step = samples[1] - samples[0]
        curvature.append((heights[:-2] - 2 * heights[1:-1] + heights[2:]) / step**2)
    return sparse.vstack((table, *curvature), format="csr"), np.r_[
        cap, np.full(sum(block.shape[0] for block in curvature), grade_change)
    ]


def crossing_embankment(tracks, tunnels, vertices, quads, protected, reach):
    """Raise the approach datum locally without moving existing structures."""
    bed = shapely.union_all([t.axis.buffer(t.half_width) for t in tracks])
    footprint = shapely.union_all([t.footprint for t in tracks])
    zone = footprint.buffer(2 * reach)
    ids = np.flatnonzero(shapely.contains_xy(zone, *vertices[:, :2].T))
    if not len(ids):
        return vertices
    cells = quads[np.any(np.isin(quads, ids), axis=1)]
    polygons = shapely.polygons(vertices[cells, :2])
    locked = cells[shapely.intersects(polygons, protected)]
    ids = np.setdiff1d(ids, locked)
    xy = vertices[ids, :2]
    rim = vertices[np.setdiff1d(cells, ids)]
    # Follow the existing grade at the edge. Limiting displacement alone
    # would add the taper slope to the natural slope of the road.
    ceiling = np.full(len(ids), np.inf)
    if len(rim):
        distance, near = cKDTree(rim[:, :2]).query(
            xy, k=range(1, min(16, len(rim)) + 1)
        )
        ceiling = np.min(rim[near, 2] + ROAD_GRADE * distance, axis=1)
    raised = vertices.copy()
    tree = shapely.STRtree([bed])
    border = shapely.intersects(polygons, footprint.boundary)
    ties = shapely.STRtree(shapely.intersection(polygons[border], footprint.boundary))
    for tunnel in tunnels:
        _, contacts, floor = tunnel_roof_contacts(tunnel, tree)
        if not len(floor):
            continue
        peak = np.argmax(floor)
        distance = np.linalg.norm(xy - contacts[peak], axis=1)
        target = (
            floor[peak]
            + RAIL_RISE_M
            - MAXIMUM_BALLAST_CUT
            - MAXIMUM_RAIL_GRADE * distance
        )
        # Where a paved tie lies directly above a bore, terrain interpolation
        # at the fixed edge must also clear the full structural depth.
        row, _, heights = tunnel_roof_contacts(tunnel, ties)
        if len(row):
            minimum = np.full(len(vertices), -np.inf)
            np.maximum.at(minimum, cells[border][row], heights[:, None] + RAIL_RISE_M)
            target = np.maximum(target, minimum[ids])
        raised[ids, 2] = np.maximum(raised[ids, 2], np.minimum(target, ceiling))
    return raised


def _roof_limits(mesh, tunnels):
    xy = mesh.vertices[:, :2]
    tree = shapely.STRtree(shapely.polygons(xy[mesh.triangles]))
    for tunnel in tunnels:
        face, contacts, floor = tunnel_roof_contacts(tunnel, tree)
        if not len(face):
            continue
        corners = mesh.triangles[face]
        weights = triangle_weights(xy[corners], contacts)
        rows = sparse.csr_matrix(
            (-weights.ravel(), (np.arange(len(face)).repeat(3), corners.ravel())),
            shape=(len(face), 2 * len(xy)),
        )
        yield rows, -floor - RAIL_RISE_M


def _walk_ties(tracks, vertices, xy, contact):
    """Reserve half a walk width for turning at the approach endpoint."""
    if not all(bed.walk and bed.walk_link for bed in tracks):
        return
    link, width = tracks[0].walk_link
    if not width or any(bed.walk_link != (link, width) for bed in tracks):
        return
    ends = np.asarray(link.coords)

    # The shorter end has less room to recover a grade. Try it first
    # when only one approach can be retained, independent of way order.
    def reach(start):
        point = shapely.Point(start)
        return min(bed.crossings[0][0].distance(point) for bed in tracks)

    for start, end in sorted(
        (ends, ends[::-1]), key=lambda pair: (reach(pair[0]), *pair[0])
    ):
        if np.any(start < vertices[0, :2]) or np.any(start > vertices[-1, :2]):
            continue
        along = (end - start) / link.length
        run = (xy - start) @ along
        across = abs((xy - start) @ (along[::-1] * [-1, 1]))
        ids = np.flatnonzero(
            contact
            & (run > width / 2)
            & (run < reach(start))
            & (across <= width / 2 + 2e-6)
        )
        if len(ids):
            datum = terrain_height(vertices, start[None])[0]
            allowance = (MAXIMUM_GRADE - 0.0002) * (run[ids] - width / 2)
            yield ids, datum, allowance, along


def _walk_rim(vertices, cells, weights, movable, along, n):
    """Keep the terrain immediately outside the rail pavement walkable."""
    sides = np.where(weights[:, 3] > 0, cells[:, 3], cells[:, 1])
    faces = np.unique(np.column_stack((cells[:, 0], sides, cells[:, 2])), axis=0)
    grad = _gradient_weights(vertices[:, :2], faces)
    axes = np.array([along, along[::-1] * [-1, 1]])
    terms = np.einsum("ij,fjk->fik", axes, grad)
    matrix = sparse.csr_matrix(
        (
            terms.ravel(),
            (np.arange(2 * len(faces)).repeat(3), faces.repeat(2, axis=0).ravel()),
        ),
        shape=(2 * len(faces), len(vertices)),
    )
    slopes = matrix @ vertices[:, 2]
    adjusted = matrix[:, movable]
    rows = sparse.hstack((sparse.csr_matrix((len(slopes), 2 * n)), adjusted, -adjusted))
    caps = np.tile([MAXIMUM_GRADE - 0.0002, CROSSING_CROSSFALL - 0.0002], len(faces))
    return rows, caps - slopes, caps + slopes


def _fit_pavement_datum(
    mesh,
    pinned,
    tie,
    vertices,
    quads,
    protected,
    grades,
    matrix,
    rhs,
    bounds,
    equal,
    tracks,
):
    """Solve the smallest local earthwork that connects both sides of a path."""
    xy = mesh.vertices[:, :2]
    contact = shapely.dwithin(shapely.points(xy), tie, 2e-6)
    ids, weights = terrain_stencil(vertices, xy)
    candidates = np.unique(ids[contact])
    cells = quads[np.isin(quads, candidates).any(axis=1)]
    locked = cells[shapely.intersects(shapely.polygons(vertices[cells, :2]), protected)]
    movable = np.setdiff1d(
        candidates, np.r_[locked.ravel(), ids[pinned & ~contact].ravel()]
    )
    if not len(movable):
        return None
    # Unknowns are relative rail heights and positive/negative terrain changes.
    # Moving a ground vertex shifts the grade rows but preserves the cut/fill
    # bounds and exact pavement contacts in this coordinate system.
    blend = sparse.csr_matrix(
        (weights.ravel(), (np.arange(len(xy)).repeat(4), ids.ravel())),
        shape=(len(xy), len(vertices)),
    )[:, movable]
    shift = grades @ blend
    n = len(xy)
    changes = sparse.vstack((sparse.csr_matrix((2 * n, len(movable))), shift, -shift))
    matrix = sparse.hstack((matrix, changes, -changes), format="csr")
    # The cropped end must stay level in world heights, including the
    # change of datum under each vertex of its cross section.
    if equal is not None:
        delta = equal[:, :n] @ blend
        equal = sparse.hstack((equal, delta, -delta), format="csr")

    def solve(system, limits):
        # One metre of earthwork costs as much as moving the whole deck one metre.
        return linprog(
            np.r_[np.zeros(n), np.ones(n), np.full(2 * len(movable), n)],
            A_ub=system,
            b_ub=limits,
            A_eq=equal,
            b_eq=None if equal is None else np.zeros(equal.shape[0]),
            bounds=[
                *bounds,
                *([(0, None)] * n),
                *([(0, TRACK_LIFT_M)] * (2 * len(movable))),
            ],
            method="highs",
            options={"time_limit": 7},
        )

    # Tie heights are world heights after applying the same terrain changes.
    ties = []
    for indices, datum, allowance, along in _walk_ties(tracks, vertices, xy, contact):
        select = sparse.eye(n, 2 * n, format="csr")[indices]
        change = blend[indices]
        bound = sparse.hstack((select, change, -change))
        rows, upper, lower = _walk_rim(
            vertices, ids[indices], weights[indices], movable, along, n
        )
        reach = bound, allowance + datum, allowance - datum
        full = (
            sparse.vstack((bound, rows)),
            np.r_[reach[1], upper],
            np.r_[reach[2], lower],
        )
        ties.append((full, reach))

    # Preserve as many approaches as possible. If a fixed terrain face cannot
    # meet the crossfall, retain the original height reach at that end.
    for count in range(len(ties), -1, -1):
        for selected in combinations(ties, count):
            for choice in product(*selected):
                rows, caps = [matrix], [rhs]
                for bound, upper, lower in choice:
                    rows.extend((bound, -bound))
                    caps.extend((upper, lower))
                system = sparse.vstack(rows, format="csr") if selected else matrix
                limits = np.concatenate(caps) if selected else rhs
                result = solve(system, limits)
                if not result.success or np.max(system @ result.x - limits) > 1e-7:
                    continue
                up, down = np.split(result.x[2 * n :], 2)
                vertices[movable, 2] += up - down
                return Mesh(
                    np.c_[xy, result.x[:n] + blend @ (up - down)], mesh.triangles
                )
    return None


def _crest_floor(track, station, vertices, ground):
    """Trim a local crest toward its chord, bounded by a vertical curve."""
    reach = track.grade / MAXIMUM_GRADE_CHANGE
    left = np.maximum(0, station - reach)
    right = np.minimum(track.axis.length, station + reach)
    start, end = (
        terrain_height(vertices, shapely.get_coordinates(track.axis.interpolate(at)))
        for at in (left, right)
    )
    chord = start + (end - start) * (station - left) / (right - left)
    sag = 0.5 * MAXIMUM_GRADE_CHANGE * (station - left) * (right - station)
    return np.maximum(chord, ground - sag)


def _cut_floor(tracks, pavement, vertices, xy, ground):
    """Use the lower shoulder or a shallow crest cut away from paved contacts."""
    floor = ground.copy()
    points = shapely.points(xy)
    for track in tracks:
        axis, half = track.axis, track.half_width
        ids = np.flatnonzero(
            shapely.dwithin(track.footprint, points, 1e-6)
            & ~shapely.dwithin(pavement, points, half)
        )
        if not len(ids):
            continue
        station = shapely.line_locate_point(axis, points[ids])
        crest = _crest_floor(track, station, vertices, ground[ids])
        floor[ids] = np.minimum(floor[ids], crest)
        centre = shapely.get_coordinates(axis.interpolate(station))
        start = axis.interpolate(np.maximum(0, station - GRID_STEP_M / 2))
        end = axis.interpolate(station + GRID_STEP_M / 2)
        tangent = shapely.get_coordinates(end) - shapely.get_coordinates(start)
        length = np.linalg.norm(tangent, axis=1)
        normal = tangent[:, ::-1] * [half, -half] / np.maximum(length[:, None], 1e-9)
        for edge in (centre - normal, centre + normal):
            floor[ids] = np.minimum(floor[ids], terrain_height(vertices, edge))
    return floor


def fit_crossing_surface(
    tracks, outline, pavement, vertices, terrain, *, tunnels=(), grading=None
):
    span = np.ptp(np.reshape(outline.bounds, (2, 2)), axis=0)
    if np.prod(np.ceil(span / GRID_STEP_M) + 2) > 65536:
        return None
    prepared = _crossing_mesh(tracks, outline, pavement, vertices, terrain)
    if prepared is None:
        return None
    mesh, target, pinned, level_ends = prepared
    prior = mesh.vertices[:, 2]
    count = len(prior)
    constraints = crossing_grade_rows(mesh, tracks, pavement)
    if constraints is None:
        return None
    grades, caps = constraints
    identity = sparse.eye(count, format="csr")
    blank = sparse.csr_matrix(grades.shape)
    matrix = sparse.bmat(
        [
            [identity, -identity],
            [-identity, -identity],
            [grades, blank],
            [-grades, blank],
        ],
        format="csr",
    )
    rhs = np.r_[prior, -prior, caps, caps]
    if tunnels:
        for rows, floor in _roof_limits(mesh, tunnels):
            matrix = sparse.vstack((matrix, rows), format="csr")
            rhs = np.r_[rhs, floor]
    # Limit earthworks at the ballast surface relative to ground. The running
    # head prior already includes a varying lift through the paved approach.
    ground = terrain_height(vertices, mesh.vertices[:, :2])
    travel = MAXIMUM_BALLAST_CUT + 3 * BALLAST_DEPTH
    bounds = [
        (z, z) if fixed else (h + RAIL_RISE_M - travel, h + RAIL_RISE_M + travel)
        for z, fixed, h in zip(target, pinned, ground, strict=True)
    ]
    # A free end has no adjoining bed to supply its elevation. Solve
    # one height for the whole cross section while retaining cut/fill bounds.
    equal = None
    if level_ends:
        pairs = np.concatenate(
            [np.column_stack((ids[:-1], ids[1:])) for ids in level_ends]
        )
        if len(pairs):
            rows = identity[pairs[:, 0]] - identity[pairs[:, 1]]
            equal = sparse.hstack((rows, sparse.csr_matrix(rows.shape)), format="csr")

    def solve(bounds):
        return linprog(
            np.r_[np.zeros(count), np.ones(count)],
            A_ub=matrix,
            b_ub=rhs,
            A_eq=equal,
            b_eq=None if equal is None else np.zeros(equal.shape[0]),
            bounds=[*bounds, *([(0, None)] * count)],
            method="highs",
            options={"time_limit": 7},
        )

    result = solve(bounds)
    if result.status == 2 and grading is not None and not tunnels:
        tie = pavement.intersection(outline.boundary, grid_size=1e-6)
        adjusted = _fit_pavement_datum(
            mesh,
            pinned,
            tie,
            vertices,
            *grading,
            grades,
            matrix,
            rhs,
            bounds,
            equal,
            tracks,
        )
        if adjusted is not None:
            return adjusted
    if result.status == 2:
        floor = _cut_floor(tracks, pavement, vertices, mesh.vertices[:, :2], ground)
        cuts = np.flatnonzero(~pinned & (floor < ground - 1e-6))
        if len(cuts):
            for i in cuts:
                bounds[i] = (floor[i] + RAIL_RISE_M - travel, bounds[i][1])
            result = solve(bounds)
    if not result.success or np.max(matrix @ result.x - rhs) > 1e-7:
        return None
    return Mesh(np.c_[mesh.vertices[:, :2], result.x[:count]], mesh.triangles)
