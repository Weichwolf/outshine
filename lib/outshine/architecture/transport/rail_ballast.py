"""Coupled ballasted track grades above covered infrastructure."""

import time
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations

import numpy as np
import shapely
from scipy import sparse
from scipy.optimize import linprog

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.elevated_rail import BALLAST_DEPTH, BALLAST_WIDTH
from outshine.architecture.transport.grade_constraints import corridor_faces
from outshine.architecture.transport.heights import _gradient_weights
from outshine.architecture.transport.passage_pavement import triangle_weights
from outshine.architecture.transport.rail_approaches import (
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_water_spans import bank_rail_height
from outshine.architecture.transport.road_tunnels import (
    LINING_DEPTH,
    TunnelSection,
    floor_constraints,
    tunnel_surface,
)
from outshine.architecture.transport.viaducts import LOWER_CLEARANCE
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

SPACING_M = 1.8
MAXIMUM_RAIL_BED_COURSES = 64
MAXIMUM_BED_ADJUSTMENT_M = 1.0
CONTACT_M = 4e-6
ANCHOR_HEIGHT_TOLERANCE_M = CONTACT_M * MAXIMUM_RAIL_GRADE * np.sqrt(2)


@dataclass(frozen=True, slots=True)
class _CourseEnd:
    tangent: np.ndarray
    spacing: float
    grade: sparse.csr_matrix
    height: sparse.csr_matrix
    target: float


@dataclass(frozen=True, slots=True)
class RailBoreConnection:
    section: TunnelSection
    continuation: shapely.LineString
    bore_end: int
    outer_grade: float
    clearance_m: float


@dataclass(frozen=True, slots=True)
class RailBallastAnchor:
    continuation: shapely.LineString
    section: shapely.LineString
    retained: SurfaceSampler
    reference_inward: bool = False


@dataclass(frozen=True, slots=True)
class _BallastSystem:
    mesh: Mesh
    matrix: sparse.csr_matrix
    limits: np.ndarray
    bounds: list
    grades: tuple
    crossfall_rows: slice
    terrain_rows: slice
    roof: sparse.csr_matrix | None
    floor: np.ndarray | None
    connections: tuple
    anchors: tuple


@dataclass(frozen=True, slots=True)
class _ConnectedProfile:
    matrix: sparse.csr_matrix
    limits: np.ndarray
    bounds: list
    cost: np.ndarray
    bed_contact: sparse.csr_matrix
    profile_contact: sparse.csr_matrix
    expected: np.ndarray


def _fit_course_ends(ends, constrain):
    free = []
    for coincident in ends.values():
        joined = set()
        for (i, a), (j, b) in combinations(enumerate(coincident), 2):
            if a.tangent @ b.tangent >= -0.95:
                continue
            rate = MAXIMUM_GRADE_CHANGE * (a.spacing + b.spacing) / 2
            constrain(a.grade + b.grade, rate)
            constrain(-a.grade - b.grade, rate)
            joined.update((i, j))
        free.extend(end for i, end in enumerate(coincident) if i not in joined)
    return free


def tunnel_roof_contacts(tunnel, tree):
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
    return face, xy, floor


def overpass_ballast_limits(overpasses, triangles):
    clearance = LOWER_CLEARANCE["rail"] + RAIL_TOP_ABOVE_BED
    for deck in overpasses:
        face = triangles.query(deck.footprint, "intersects")
        if not len(face):
            continue
        if (soffit := getattr(deck, "soffit_triangles", None)) is not None:
            projected = shapely.polygons(soffit[..., :2])
            valid = shapely.area(projected) > 1e-12
            soffit, projected = soffit[valid], projected[valid]
            above, face = triangles.query(projected, "intersects")
            overlap = shapely.intersection(triangles.geometries[face], projected[above])
            xy, owner = shapely.get_coordinates(overlap, return_index=True)
            surface = soffit[above[owner]]
            z = (triangle_weights(surface[..., :2], xy) * surface[..., 2]).sum(axis=1)
            yield face[owner], xy, z - clearance
            continue
        overlap = shapely.intersection(triangles.geometries[face], deck.footprint)
        xy, owner = shapely.get_coordinates(overlap, return_index=True)
        yield face[owner], xy, deck.soffit(xy) - clearance


def _profile_faces(sampler, points):
    _, faces = sampler.partition_contacts(points)
    if np.any(faces < 0):
        raise ValueError("mapped rail stations lack a complete formation surface")
    return faces


def _seam_probe(centre, direction, reach, tree):
    axis = shapely.LineString((centre, centre + reach * direction))
    intersections = shapely.intersection(
        tree.geometries[tree.query(axis, "intersects")], axis
    )
    cuts = (shapely.get_coordinates(intersections) - centre) @ direction
    return min(reach, float(np.min(cuts[cuts > CONTACT_M], initial=reach))) / 2


def _seam_knots(mesh, tree, boundary):
    near = tree.query(boundary, "dwithin", CONTACT_M)
    edge_knots = shapely.get_coordinates(
        shapely.intersection(tree.geometries[near], boundary)
    )
    vertices = np.unique(mesh.triangles[near])
    on_cap = shapely.dwithin(
        shapely.points(mesh.vertices[vertices, :2]), boundary, CONTACT_M
    )
    return edge_knots, vertices[on_cap]


def _contact_rows(boundary, centre, direction, length, knots, tree, sampler, face_rows):
    mesh = sampler.mesh
    step = _seam_probe(centre, direction, min(0.25, length), tree)
    edge_knots, vertices = _seam_knots(mesh, tree, boundary)
    points = np.unique(np.vstack((boundary.coords, edge_knots, knots)), axis=0)
    probes = np.vstack((points, centre, centre + step * direction))
    face = _profile_faces(sampler, probes)
    faces = mesh.vertices[mesh.triangles[face], :2]
    rows = face_rows(face, triangle_weights(faces, probes))
    height = sparse.csr_matrix(
        (np.ones(len(vertices)), (np.arange(len(vertices)), vertices)),
        shape=(len(vertices), len(mesh.vertices)),
    )
    return (
        sparse.vstack((rows[:-1], height), format="csr"),
        (rows[-1:] - rows[-2:-1]) / step,
        np.vstack((probes[:-1], mesh.vertices[vertices, :2])),
    )


def _contact_frame(outline, boundary, continuation):
    centre = np.asarray(boundary.coords).mean(axis=0)
    start, next_point = np.asarray(continuation.coords)[:2]
    direction = next_point - start
    length = np.linalg.norm(direction)
    if (
        length <= CONTACT_M
        or np.linalg.norm(start - centre) > CONTACT_M
        or not outline.boundary.buffer(CONTACT_M).covers(boundary)
    ):
        raise ValueError("rail bed lacks the required terminal cross-section")
    return centre, direction / length, length


def _seam_rows(connection, outline, tree, sampler, face_rows):
    section, end = connection.section, connection.bore_end
    if end not in (0, -1):
        raise ValueError("rail connection must use a bore end")
    boundary = shapely.LineString(section.sections[end])
    centre, direction, length = _contact_frame(
        outline, boundary, connection.continuation
    )
    neighbour = 1 if end == 0 else -2
    outgoing = centre - section.sections[neighbour].mean(axis=0)
    outgoing /= np.linalg.norm(outgoing)
    if np.linalg.norm(outgoing - direction) * boundary.length > 2 * CONTACT_M:
        raise ValueError("bore and rail bed disagree on the connection tangent")
    terminal = 0 if end == 0 else len(section.station) - 1
    pavement = section.pavement
    selected = pavement.sections == terminal
    if np.any(pavement.offsets[selected]):
        raise ValueError("bore seam requires a level cross-section")
    height, grade, _ = _contact_rows(
        boundary,
        centre,
        direction,
        length,
        pavement.points[selected],
        tree,
        sampler,
        face_rows,
    )
    return height, grade


def _anchor_breaks(anchor):
    mesh = anchor.retained.mesh
    reference_tree = shapely.STRtree(
        shapely.polygons(mesh.vertices[mesh.triangles, :2])
    )
    knots, vertices = _seam_knots(mesh, reference_tree, anchor.section)
    return reference_tree, np.vstack((knots, mesh.vertices[vertices, :2]))


def _anchor_rows(anchor, breaks, outline, tree, sampler, face_rows):
    boundary = anchor.section
    centre, direction, length = _contact_frame(outline, boundary, anchor.continuation)
    reference_tree, knots = breaks
    height, grade, points = _contact_rows(
        boundary,
        centre,
        direction,
        length,
        knots,
        tree,
        sampler,
        face_rows,
    )
    side = 1 if anchor.reference_inward else -1
    reach = _seam_probe(centre, side * direction, 0.25, reference_tree)
    reference = anchor.retained.partition_heights(
        np.vstack((points, centre, centre + side * reach * direction))
    )
    if not np.isfinite(reference).all():
        raise ValueError("existing rails do not support the full ballast anchor")
    slope = (reference[-1] - reference[-2]) / (side * reach)
    return sparse.vstack((height, grade), format="csr"), np.r_[reference[:-2], slope]


def _ballast_system(
    outline,
    courses,
    terrain,
    tunnels,
    overpasses,
    approach_adjustment_m,
    connections=(),
    anchors=(),
    fixed_deck=None,
    end_heights=None,
):
    terrain = bank_rail_height(terrain, courses, overpasses)
    minimum, maximum = np.asarray(outline.bounds).reshape(2, 2)
    if (
        len(courses) > MAXIMUM_RAIL_BED_COURSES
        or np.prod(np.ceil((maximum - minimum) / SPACING_M) + 2) > 40000
    ):
        raise ValueError("rail bed window exceeds the formation fit budget")
    anchor_breaks = tuple(_anchor_breaks(anchor) for anchor in anchors)
    if anchor_breaks:
        knots = shapely.MultiPoint(
            np.concatenate([points for _, points in anchor_breaks])
        )
        outline = shapely.snap(outline, knots, CONTACT_M)
        if not outline.is_valid:
            raise ValueError("existing rail anchors split the bed outline")
    breaks = ()
    if fixed_deck is not None:
        deck_area, deck_height = fixed_deck
        breaks = tuple(shapely.get_parts(deck_area.boundary))
        deck_domain = deck_area.buffer(CONTACT_M)
        shapely.prepare(deck_domain)

    def prior_height(xy):
        heights = terrain(xy) + BALLAST_DEPTH
        if fixed_deck is not None:
            supported = shapely.intersects_xy(deck_domain, *xy.T)
            heights[supported] = deck_height(xy[supported])
        return heights

    mesh = patch_mesh(outline, prior_height, np.zeros(2), SPACING_M, breaks=breaks)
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

    if fixed_deck is not None:
        deck_faces = tree.query(deck_area, "intersects")
        overlap = shapely.intersection(tree.geometries[deck_faces], deck_area)
        points, owners = shapely.get_coordinates(overlap, return_index=True)
        indices = deck_faces[owners]
        rows = face_rows(indices, triangle_weights(surface[indices], points))
        values = deck_height(points)
        constrain(rows, values + 1e-8)
        constrain(-rows, -values + 1e-8)

    face, heading, _ = corridor_faces(tree, courses, BALLAST_WIDTH)
    gradients = _gradient_weights(xy, faces)
    crossfall = MAXIMUM_RAIL_GRADE
    if len(anchors) == 2 and len(courses) == 1:
        change = MAXIMUM_GRADE_CHANGE * SPACING_M
        if all(
            np.ptp(anchor.retained.partition_heights(np.asarray(anchor.section.coords)))
            <= change * anchor.section.length
            for anchor in anchors
        ):
            crossfall = change

    def constrain_slope(axis, limit):
        rows = face_rows(face, np.einsum("fi,fij->fj", axis, gradients[face]))
        constrain(rows, limit)
        constrain(-rows, limit)

    constrain_slope(heading, MAXIMUM_RAIL_GRADE)
    start = sum(map(len, limits))
    constrain_slope(heading[:, [1, 0]] * [-1, 1], crossfall)
    crossfall_rows = slice(start, start + 2 * len(face))
    for face, points, ceiling in overpass_ballast_limits(overpasses, tree):
        constrain(face_rows(face, triangle_weights(surface[face], points)), ceiling)

    roof_rows, roof_floor = [], []
    for tunnel in tunnels:
        face, contact, floor = tunnel_roof_contacts(tunnel, tree)
        if len(floor):
            roof_rows.append(face_rows(face, triangle_weights(surface[face], contact)))
            roof_floor.append(floor)
    if tunnels and not roof_rows:
        raise ValueError("no shared formation face overlaps the covered section")
    roof = sparse.vstack(roof_rows, format="csr") if roof_rows else None
    floor = np.concatenate(roof_floor) if roof_rows else None
    if roof is not None:
        constrain(-roof, -floor)

    tracks = []
    ends = defaultdict(list)
    sampler = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    for line in courses:
        count = int(np.ceil(line.length / SPACING_M))
        station = np.linspace(0, line.length, count + 1)
        points = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
        face = _profile_faces(sampler, points)
        z = face_rows(face, triangle_weights(surface[face], points))
        step = line.length / count
        pitch = (z[1:] - z[:-1]) / step
        rate = (pitch[1:] - pitch[:-1]) / step
        constrain(rate, MAXIMUM_GRADE_CHANGE)
        constrain(-rate, MAXIMUM_GRADE_CHANGE)
        target = terrain(points[[0, -1]]) + BALLAST_DEPTH
        for i, sign, height in zip((0, -1), (1, -1), target, strict=True):
            tangent = points[i + sign] - points[i]
            length = np.linalg.norm(tangent)
            end = tuple(points[i])
            if end_heights is not None:
                height = end_heights.get(end, height)
            ends[end].append(
                _CourseEnd(tangent / length, step, pitch[i] * sign, z[i], height)
            )
        tracks.append(pitch)

    free = _fit_course_ends(ends, constrain)
    terrain_start = sum(map(len, limits))
    if not (connections or anchors or fixed_deck):
        for end in free:
            constrain(end.height, end.target + 0.06)
            constrain(-end.height, -end.target + 0.06)
    matrix = sparse.vstack(matrices, format="csr")
    bounds = np.concatenate(limits)
    earthwork = MAXIMUM_BED_ADJUSTMENT_M + approach_adjustment_m
    seams = tuple(_seam_rows(c, outline, tree, sampler, face_rows) for c in connections)
    return _BallastSystem(
        mesh,
        matrix,
        bounds,
        [(z - earthwork, z + earthwork) for z in prior] + [(0, None)] * size,
        tuple(tracks),
        crossfall_rows,
        slice(terrain_start, len(bounds)),
        roof,
        floor,
        seams,
        tuple(
            _anchor_rows(anchor, breaks, outline, tree, sampler, face_rows)
            for anchor, breaks in zip(anchors, anchor_breaks, strict=True)
        ),
    )


def _anchor_constraints(anchors, width):
    heights, height_limits, grades, grade_targets = [], [], [], []
    for row, targets in anchors:
        if row.shape[1] < width:
            row = sparse.hstack(
                (row, sparse.csr_matrix((row.shape[0], width - row.shape[1]))),
                format="csr",
            )
        heights.extend((row[:-1], -row[:-1]))
        height_limits.extend(
            (
                targets[:-1] + ANCHOR_HEIGHT_TOLERANCE_M,
                -targets[:-1] + ANCHOR_HEIGHT_TOLERANCE_M,
            )
        )
        grades.append(row[-1:])
        grade_targets.append(targets[-1:])
    return heights, height_limits, grades, grade_targets


def fit_shared_ballast(
    outline,
    courses,
    terrain,
    tunnels,
    *,
    overpasses=(),
    approach_adjustment_m=0.0,
    anchors=(),
    fixed_deck=None,
    end_heights=None,
    allow_turnout_earthwork=False,
):
    system = _ballast_system(
        outline,
        courses,
        terrain,
        tunnels,
        overpasses,
        approach_adjustment_m,
        anchors=anchors,
        fixed_deck=fixed_deck,
        end_heights=end_heights,
    )
    size = len(system.mesh.vertices)
    matrix, limits, bounds = system.matrix, system.limits, system.bounds
    cost = np.r_[np.zeros(size), np.ones(size)]
    if len(courses) > 1 and fixed_deck is None:
        # Trade mean earthwork against peak height difference across the bed.
        column = np.zeros(len(limits))
        column[system.crossfall_rows] = -1
        matrix = sparse.hstack((matrix, column[:, None]), format="csr")
        limits = limits.copy()
        limits[system.crossfall_rows] = 0
        bounds = [*bounds, (0, MAXIMUM_RAIL_GRADE)]
        cost = np.r_[cost, size * BALLAST_WIDTH]
    heights, height_limits, grades, grade_targets = _anchor_constraints(
        system.anchors, len(cost)
    )
    if heights:
        matrix = sparse.vstack((matrix, *heights), format="csr")
        limits = np.concatenate((limits, *height_limits))
    seam = sparse.vstack(grades, format="csr") if grades else None
    expected = np.concatenate(grade_targets) if grades else None
    pins = system.terrain_rows
    refit = allow_turnout_earthwork and end_heights is None and pins.start < pins.stop
    # Infeasible terrain pins at switches can stall dual simplex before refitting.
    method = "highs-ipm" if refit else "highs"
    options = {"time_limit": 14}
    if fixed_deck is not None:
        method = "highs-ds"
        options.update(
            primal_feasibility_tolerance=1e-9, dual_feasibility_tolerance=1e-9
        )

    def solve(matrix, limits):
        problem = {
            "A_ub": matrix,
            "b_ub": limits,
            "A_eq": seam,
            "b_eq": expected,
            "bounds": bounds,
        }
        start = time.monotonic()
        result = linprog(cost, **problem, method=method, options=options)
        if result.status == 4 and method == "highs-ipm":
            # A numerical failure does not establish infeasibility. Retry the
            # same turnout constraints with dual simplex in the remaining time.
            remaining = options["time_limit"] - (time.monotonic() - start)
            if remaining > 0:
                result = linprog(
                    cost,
                    **problem,
                    method="highs-ds",
                    options={"time_limit": remaining},
                )
        return result

    fit = solve(matrix, limits)
    if fit.status == 2 and refit:
        # Adjacent DEM samples can disagree by more than the permitted
        # crossfall. Keep grade, clearance and bounded cut/fill on every vertex.
        keep = np.ones(len(limits), dtype=bool)
        keep[pins] = False
        matrix, limits = matrix[keep], limits[keep]
        fit = solve(matrix, limits)
    if not fit.success:
        raise ValueError(fit.message)
    error = float(np.max(matrix @ fit.x - limits))
    if seam is not None:
        error = max(error, float(np.max(np.abs(seam @ fit.x - expected))))
    if error > 1e-7:
        raise ValueError(f"shared formation violates a fit constraint by {error}")
    fitted = fit.x[:size]
    xy, prior = system.mesh.vertices[:, :2], system.mesh.vertices[:, 2]
    delta = fitted - prior
    report = {
        "courses": len(system.grades),
        "vertices": size,
        "fit_constraints": len(limits) + len(grade_targets),
        "largest_fit_residual": error,
        "cover_above_required_m": float(np.min(system.roof @ fitted - system.floor))
        if system.roof is not None
        else None,
        "height_change_m": [float(delta.min()), float(delta.max())],
        "maximum_sampled_track_grades": [
            float(np.max(np.abs(pitch @ fitted))) for pitch in system.grades
        ],
    }
    return Mesh(np.c_[xy, fitted], system.mesh.triangles), report


def _solve_connected_profiles(bed, profiles):
    size = len(bed.mesh.vertices)
    bounds = [*bed.bounds, *(bound for profile in profiles for bound in profile.bounds)]
    offsets = np.cumsum([len(bed.bounds), *(len(p.bounds) for p in profiles)])
    contacts = []
    for profile, offset in zip(profiles, offsets[:-1], strict=True):
        count = profile.bed_contact.shape[0]
        contacts.append(
            sparse.hstack(
                (
                    profile.bed_contact,
                    sparse.csr_matrix((count, offset - size)),
                    profile.profile_contact,
                    sparse.csr_matrix(
                        (count, len(bounds) - offset - len(profile.bounds))
                    ),
                )
            )
        )
    matrix = sparse.block_diag(
        (bed.matrix, *(p.matrix for p in profiles)), format="csr"
    )
    limits = np.concatenate((bed.limits, *(p.limits for p in profiles)))
    anchor_bounds, anchor_limits, anchor_grades, anchor_targets = _anchor_constraints(
        bed.anchors, len(bounds)
    )
    if anchor_bounds:
        matrix = sparse.vstack((matrix, *anchor_bounds), format="csr")
        limits = np.concatenate((limits, *anchor_limits))
    seam = sparse.vstack((*contacts, *anchor_grades), format="csr")
    expected = np.concatenate((*(p.expected for p in profiles), *anchor_targets))
    fit = linprog(
        np.concatenate((np.zeros(size), np.ones(size), *(p.cost for p in profiles))),
        A_ub=matrix,
        b_ub=limits,
        A_eq=seam,
        b_eq=expected,
        bounds=bounds,
        method="highs",
        options={"time_limit": 20},
    )
    if not fit.success:
        raise ValueError(fit.message)
    if (
        np.max(matrix @ fit.x - limits) > 1e-7
        or np.max(abs(seam @ fit.x - expected)) > 1e-7
    ):
        raise ValueError("coupled rail profile violates a fit constraint")
    return fit.x[:size], np.split(fit.x, offsets[:-1])[1:]


def fit_connected_rail_ballast(
    outline,
    courses,
    terrain,
    tunnels,
    connections,
    *,
    overpasses=(),
    approach_adjustment_m=0.0,
    anchors=(),
):
    """Fit prepared footprints together, fixing the far end of each bore."""
    if not connections or len(connections) > 2:
        raise ValueError("one or two complete rail bore connections required")
    bed = _ballast_system(
        outline,
        courses,
        terrain,
        tunnels,
        overpasses,
        approach_adjustment_m,
        connections,
        anchors,
    )
    profiles = []
    for connection, (height, grade) in zip(connections, bed.connections, strict=True):
        section, end = connection.section, connection.bore_end
        known = (
            (None, connection.outer_grade)
            if end == 0
            else (connection.outer_grade, None)
        )
        clearance = (connection.clearance_m, connection.clearance_m)
        block, rhs, box, _ = floor_constraints(
            section,
            known,
            clearance=clearance,
            grade=MAXIMUM_RAIL_GRADE,
            grade_change=MAXIMUM_GRADE_CHANGE,
        )
        n = len(section.station)
        count = height.shape[0]
        terminal, neighbour = (0, 1) if end == 0 else (n - 1, n - 2)
        step = abs(section.station[terminal] - section.station[neighbour])
        indices = np.arange(count + 1)
        bore_rows = sparse.coo_matrix(
            (
                np.r_[np.full(count, -1.0), -1 / step, 1 / step],
                (np.r_[indices, count], np.r_[np.full(count + 1, terminal), neighbour]),
            ),
            shape=(count + 1, len(box)),
        )
        profiles.append(
            _ConnectedProfile(
                block,
                rhs,
                box,
                np.r_[np.zeros(n), np.ones(n), 0.0],
                sparse.vstack((height, grade), format="csr"),
                bore_rows,
                np.zeros(count + 1),
            )
        )
    heights, fitted = _solve_connected_profiles(bed, profiles)
    bores = tuple(
        tunnel_surface(c.section, z[: len(c.section.station)], c.clearance_m)
        for c, z in zip(connections, fitted, strict=True)
    )
    if any(bore is None for bore in bores):
        raise ValueError("coupled rail profile does not cover its required bore")
    mesh = Mesh(np.c_[bed.mesh.vertices[:, :2], heights], bed.mesh.triangles)
    surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=CONTACT_M)
    for connection, bore in zip(connections, bores, strict=True):
        edge = bore.points[connection.bore_end]
        heights = surface.partition_heights(edge[:, :2])
        if (
            not np.isfinite(heights).all()
            or np.max(abs(heights - edge[:, 2])) > CONTACT_M
        ):
            raise ValueError("fitted bore and ballast have a height discontinuity")
    return mesh, bores
