"""Join a through footway to a stair end before emitting the perimeter walls."""

import numpy as np
import shapely
from scipy import sparse

from outshine.geometry.face_windows import MeshFaceWindows
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    path_material,
)

from .grade_constraints import CUT_BANK_GRADE, LANDING_CROSSFALL
from .heights import (
    GRADE_NORMALIZED_TOLERANCE,
    _gradient_matrix,
    _gradient_weights,
    fit_height_adjustment,
)
from .passage_pavement import MAXIMUM_GRADE, MINIMUM_END_CROSSFALL_REACH_M
from .pavement_junction_fit import JUNCTION_BUDGET
from .road_grades import SHOULDER_GRADE
from .stair_branches import StairApron
from .stair_walk_profile import MAX_CUT_FILL_M


def _approach(leg, centre, reach, width, roads):
    # Include a nearby kerb in the same fit so that a short inclined strip
    # cannot remain between a crossing and the flat stair end.
    ends = []
    for sign in (-1, 1):
        stop = np.clip(
            centre + sign * (reach + MINIMUM_END_CROSSFALL_REACH_M), 0, leg.length
        )
        ray = shapely.LineString(leg.interpolate([centre, stop]))
        contact = ray.intersection(roads)
        run = reach
        if not contact.is_empty:
            run = max(run, contact.distance(leg.interpolate(centre)) - width / 2)
        ends.append(leg.interpolate(centre + sign * run))
    return shapely.LineString(ends)


def landing_junctions(stairs, routes, roads):
    ends = [port for stair in stairs for port in stair.ports]
    if not ends:
        return
    points = shapely.points([port.point for port in ends])
    index = shapely.STRtree(points)
    for line, tags in routes:
        if tags.get("subclass") not in {"footway", "pedestrian"}:
            continue
        width = at_grade_width(tags)
        if (
            not width
            or width < PASSAGE_WIDTH_M
            or path_material(tags) not in PAVED_WALK_MATERIALS
        ):
            continue
        parts = shapely.get_parts(line)
        parts = parts[shapely.get_type_id(parts) == 1]
        for i, j in index.query(parts, "dwithin", width / 2).T:
            port = ends[j]
            span = np.linalg.norm(port.edge[1] - port.edge[0])
            for leg in shapely.get_segments(parts[i]):
                if not leg.dwithin(points[j], width / 2):
                    continue
                centre = leg.project(points[j])
                reach = min(centre, leg.length - centre, span + width)
                if reach < span:
                    continue
                segment = shapely.LineString(
                    leg.interpolate([centre - reach, centre + reach])
                )
                if segment.buffer(width / 2).covers(shapely.LineString(port.edge)):
                    yield (
                        _approach(leg, centre, reach, width, roads),
                        width,
                        port.elevation,
                    )


def landing_grade_breaks(sites, walks, exposed):
    """Resolve each half of the through walk independently at stair junctions."""
    for width in sorted({width for _, width, _ in sites}):
        axes = [axis for axis, span, _ in sites if span == width]
        reach = max(
            width / 2 + max(width, MINIMUM_END_CROSSFALL_REACH_M),
            MAX_CUT_FILL_M / MAXIMUM_GRADE,
        )
        # Retain whole contours. Ending a cut inside an adjacent triangle
        # changes the locked boundary of the extended fit.
        inset = exposed.buffer(width / 4, quad_segs=4).boundary
        contours = shapely.get_parts(inset.intersection(walks))
        nearby = shapely.STRtree(contours).query(
            axes, predicate="dwithin", distance=reach
        )
        yield from contours[np.unique(nearby[1])]


def _height_indices(xy, edges, movable):
    # Resolve sub-contact edges with one unknown height. Keep the original
    # triangle coordinates for every slope bound and leave all pins intact.
    short = edges[movable[edges].all(axis=1)]
    short = short[
        np.linalg.norm(xy[short[:, 0]] - xy[short[:, 1]], axis=1) <= CONTACT_TOLERANCE_M
    ]
    if not len(short):
        return None
    graph = sparse.coo_matrix((np.ones(len(short)), short.T), shape=(len(xy), len(xy)))
    _, group = sparse.csgraph.connected_components(graph, directed=False)
    _, first = np.unique(group, return_index=True)
    return first[group]


def _fit(triangles, tread, walk, axis, width, level, reach, terrace, extended=False):
    if len(triangles) > JUNCTION_BUDGET.max_faces:
        return
    # The terrain partition nodes neighbouring panels on the same micron grid.
    xy, inverse = np.unique(
        triangles[:, :, :2].reshape(-1, 2).round(6), axis=0, return_inverse=True
    )
    if len(xy) > JUNCTION_BUDGET.max_vertices:
        return
    faces = inverse.reshape(-1, 3)
    panels = shapely.polygons(xy[faces])
    pavement = shapely.union_all(panels[tread | walk], grid_size=1e-6)
    if (
        not pavement.covers(axis)
        or axis.distance(pavement.boundary) < PASSAGE_WIDTH_M / 2
    ):
        return
    strip = axis.buffer(width / 2)
    inside = (walk | tread) & (
        shapely.area(shapely.intersection(panels, strip)) > CONTACT_TOLERANCE_M**2
    )
    if not (inside & tread).any() or not (inside & walk).any():
        return
    native = np.empty(len(xy))
    native[faces] = triangles[:, :, 2]
    if np.any(abs(native[faces] - triangles[:, :, 2]) > CONTACT_TOLERANCE_M):
        return
    distance = shapely.distance(shapely.points(xy), axis)
    edge = np.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    edges, counts = np.unique(edge, axis=0, return_counts=True)
    # Leave a width for the transition beyond each side of the path.
    locked = distance >= reach
    locked[edges[counts != 2]] = True
    seam = np.zeros(len(xy), dtype=bool)
    seam[faces[tread]] = True
    seam &= distance < width
    max_change = MAX_CUT_FILL_M if terrace else width * MAXIMUM_GRADE
    if not seam.any() or np.max(abs(native[seam] - level)) > max_change:
        return
    if np.any(locked & seam & (abs(native - level) > CONTACT_TOLERANCE_M)):
        return
    z = native.copy()
    z[seam] = level
    movable = ~(locked | seam)
    if not movable.any():
        return
    along = np.diff(shapely.get_coordinates(axis), axis=0)[0] / axis.length
    frame = np.stack([along, along[::-1] * [-1, 1]])
    valid = shapely.area(shapely.polygons(triangles[:, :, :2])) > CONTACT_TOLERANCE_M**2
    panels_xy = triangles[valid, :, :2].reshape(-1, 2)
    weights = frame @ _gradient_weights(
        panels_xy, np.arange(len(panels_xy)).reshape(-1, 3)
    )
    matrix = _gradient_matrix(faces[valid], weights, len(xy))[:, :-1]
    original = (matrix @ native).reshape(-1, 2)
    limits = np.maximum(abs(original), MAXIMUM_GRADE)
    indices = _height_indices(xy, edges, movable)
    if indices is not None:
        movable &= indices == np.arange(len(xy))
        matrix = _gradient_matrix(indices[faces[valid]], weights, len(xy))[:, :-1]
    free = np.flatnonzero(movable)
    # Treads publish their own flat floor. Their buried support can slope.
    limits[(inside & walk)[valid]] = (MAXIMUM_GRADE - 1e-5, LANDING_CROSSFALL - 0.0002)
    constraints = sparse.vstack([matrix, -matrix])
    cost = sparse.eye(len(z), format="csr")
    # Only soil and the cut beneath the flat treads may steepen.
    bank = ~walk[valid]
    grades = (SHOULDER_GRADE, CUT_BANK_GRADE) if terrace else (0,)
    linear = np.zeros(len(free))
    if extended:
        # Spend the available rise over a longer approach. Let the direction
        # of the slope change, but reject any steeper outer pavement face.
        outer = (walk & ~inside)[valid]
        if not outer.any():
            return
        grades = (CUT_BANK_GRADE,)
        limits[outer, 0] = limits[outer, 0].max()
        slopes = matrix[np.repeat(outer, 2)]
        cost += width**2 * (slopes.T @ slopes)
        linear = width**2 * (slopes.T @ (slopes @ z))[free]
    for grade in grades:
        if grade:
            limits[bank] = np.maximum(limits[bank], grade)
        fitted = fit_height_adjustment(
            z,
            constraints,
            np.tile(limits.ravel(), 2),
            cost,
            free,
            linear,
            JUNCTION_BUDGET,
            precision=1e-11 if extended else 1e-9,
        )
        if fitted is not None and extended:
            before = np.linalg.norm(original[outer], axis=1)
            after = np.linalg.norm((slopes @ fitted).reshape(-1, 2), axis=1)
            if np.any(after > before + GRADE_NORMALIZED_TOLERANCE):
                return
        if fitted is not None and indices is not None:
            fitted = fitted[indices]
        if fitted is not None and np.max(abs(fitted - native)) <= max_change:
            return fitted[faces]


def fit_landing_grades(partitions, sites, tops, *, graded):
    if not sites:
        yield from partitions
        return
    # Plain aprons blend the support into the port height. At that height
    # the blend is constant. Turning and profiled aprons own other surfaces.
    steps = tops
    tops = tops | {
        key: (panel.elevation, material)
        for key, (panel, material) in graded.items()
        if type(panel) is StairApron and material in PAVED_WALK_MATERIALS
    }
    parts = list(partitions)
    windows = MeshFaceWindows()
    edited = set()
    occupied = []
    for axis, width, level in sites:
        shoulder = width / 2 + max(width, MINIMUM_END_CROSSFALL_REACH_M)
        # Run needed to absorb the full allowed cut at the through grade.
        transition = MAX_CUT_FILL_M / MAXIMUM_GRADE
        for reach, terrace, extended in (
            (1.5 * width, False, False),
            (shoulder, True, False),
            (transition, True, True),
        ):
            if extended and reach <= shoulder:
                continue
            area = axis.buffer(reach)
            if any(area.intersects(previous) for previous in occupied):
                break
            rows, triangles, tread, walk = [], [], [], []
            for i, (name, points, faces) in enumerate(parts):
                target = name in tops and tops[name][0] == level
                if (
                    not target
                    and not (extended and name in steps)
                    and name not in (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
                ):
                    continue
                ids = windows.indices(i, points, faces, area.bounds)
                if len(ids):
                    rows.append((i, faces[ids]))
                    triangles.append(points[faces[ids]])
                    tread.extend([target] * len(ids))
                    walk.extend([name in PAVED_WALK_MATERIALS] * len(ids))
            if not any(tread) or not any(walk):
                break
            result = _fit(
                np.concatenate(triangles),
                np.array(tread),
                np.array(walk),
                axis,
                width,
                level,
                reach,
                terrace,
                extended,
            )
            if result is None:
                continue
            occupied.append(area)
            start = 0
            for i, selected in rows:
                name, points, faces = parts[i]
                levels = result[start : start + len(selected)]
                start += len(selected)
                if np.array_equal(points[selected, 2], levels):
                    continue
                if i not in edited:
                    points = points.copy()
                    parts[i] = name, points, faces
                    edited.add(i)
                points[selected, 2] = levels
            break
    yield from parts
