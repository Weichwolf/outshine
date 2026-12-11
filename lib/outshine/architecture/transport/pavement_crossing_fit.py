"""Stage a continuous road, walk and shoulder correction at a local crossing."""

from dataclasses import dataclass
from weakref import ref

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.face_windows import FACES_PER_BLOCK, FaceWindows
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    ground_route_source,
    indexed_surface_elevations,
    project_triangles,
    route_area,
)

from .crossing_grades import (
    AREA_TOLERANCE_M2,
    STATION_SPACING_M,
    clip_grade_cells,
    fit_grade_correction,
    grade_intervals,
    walking_grade_bands,
)
from .ground_crosswalks import LOCAL_CROSSING_ROADS
from .heights import _face_gradients
from .passage_pavement import MAXIMUM_GRADE
from .road_grades import GRADE_LIMITS, SHOULDER_GRADE
from .route_class import route_class

CROSSING_CROSSFALL = 0.02
CORRECTION_REACH_WIDTHS = 3
LOCAL_CROSSING_SPEED_M_S = 20 / 3.6
VERTICAL_ACCELERATION_M_S2 = 1.8
VEHICLE_WHEELBASE_M = 2.0


@dataclass(frozen=True, slots=True)
class CrossingGroundFit:
    surface: dict[str, Mesh]
    affected: shapely.Geometry
    maximum_change_m: float
    correction: Mesh | None = None


def _frame(axis):
    along = axis / np.linalg.norm(axis)
    return np.array([along, along[::-1] * [-1, 1]])


def _transform(xy, matrix):
    return xy[:, 0, None] * matrix[0] + xy[:, 1, None] * matrix[1]


def _road_segment(crossing, routes, kinds=LOCAL_CROSSING_ROADS):
    found = []
    for axis, tags in routes:
        if route_class(tags) not in kinds or not axis.intersects(crossing.span):
            continue
        if ground_route_source(axis, tags) != crossing.road:
            continue
        points, owner = shapely.get_coordinates(
            shapely.get_parts(axis), return_index=True
        )
        indices = np.flatnonzero(owner[:-1] == owner[1:])
        pairs = points[indices[:, None] + [0, 1]]
        lines = shapely.linestrings(pairs)
        hits = shapely.intersection(lines, crossing.span)
        for i in np.flatnonzero(
            (shapely.get_type_id(hits) == 0) & ~shapely.is_empty(hits)
        ):
            start, end = pairs[i]
            found.append((np.asarray(hits[i].coords[0]), start, end, tags))
    if len(found) == 1:
        return found[0]
    return None


class CrossingPanelWindows:
    def __init__(self):
        self._indices = {}

    def indices(self, name, vertices, faces, bounds):
        if len(faces) <= FACES_PER_BLOCK:
            return _scan_window(vertices, faces, bounds)
        entry = self._indices.get(name)
        if entry is None or entry[0]() is not vertices or entry[1]() is not faces:
            entry = ref(vertices), ref(faces), FaceWindows(vertices, faces)
            self._indices[name] = entry
        return entry[2].indices(bounds)


def _scan_window(vertices, faces, bounds):
    lower, upper = np.asarray(bounds).reshape(2, 2)
    corners = vertices[faces, :2]
    return np.flatnonzero(
        ((corners.max(axis=1) >= lower) & (corners.min(axis=1) <= upper)).all(axis=1)
    )


def _local_panels(surfaces, origin, axes, window, *, windows=None):
    bounds = window.bounds
    for name, (vertices, faces) in surfaces.items():
        selected = (
            _scan_window(vertices, faces, bounds)
            if windows is None
            else windows.indices(name, vertices, faces, bounds)
        )
        used, indexed = np.unique(faces[selected], return_inverse=True)
        xyz = np.c_[_transform(vertices[used, :2] - origin, axes.T), vertices[used, 2]]
        indexed = indexed.reshape(-1, 3)
        panels = shapely.polygons(xyz[indexed, :2])
        keep = shapely.area(panels) > AREA_TOLERANCE_M2
        yield name, (xyz, indexed[keep], panels[keep])


def _vehicle_fit(road, stations, correction, width):
    height = indexed_surface_elevations(road[:2])
    step = VEHICLE_WHEELBASE_M / 2
    at = np.r_[stations[0] - step, stations, stations[-1] + step]
    influence = np.interp(at[:, None] + [-step, 0, step], stations, correction)
    at = at[np.any(abs(influence) > CONTACT_TOLERANCE_M, axis=1)]
    tracks = np.linspace(-width / 3, width / 3, 3)
    grid = np.stack(
        np.broadcast_arrays(
            at[:, None, None] + [-step, 0, step], tracks[None, :, None]
        ),
        axis=-1,
    )
    z = height(grid.reshape(-1, 2)).reshape(grid.shape[:-1])
    if not np.isfinite(z).all():
        return False
    revised = z + np.interp(grid[..., 0], stations, correction)
    gain = LOCAL_CROSSING_SPEED_M_S**2 / step**2
    original = abs(np.diff(z, n=2, axis=-1)[..., 0]) * gain
    adjusted = abs(np.diff(revised, n=2, axis=-1)[..., 0]) * gain
    return bool(
        np.all(adjusted <= np.maximum(original, VERTICAL_ACCELERATION_M_S2) + 1e-6)
    )


def _patch(surfaces, stations, correction, plateau, taper, axes, origin, walk_bands):
    band = np.array([-taper, -plateau, plateau, taper])
    x, y = np.meshgrid(stations, band, indexing="ij")
    corners = np.stack((x, y), axis=-1)
    quads = np.stack(
        (corners[:-1, :-1], corners[1:, :-1], corners[1:, 1:], corners[:-1, 1:]),
        axis=2,
    )
    cells = shapely.polygons(quads[:, :, [[0, 1, 2], [0, 2, 3]], :].reshape(-1, 3, 2))
    patches = {}
    for name, (xyz, faces, areas) in surfaces.items():
        _, hit, pieces = clip_grade_cells(areas, cells)
        if not len(hit):
            continue
        vertices, topology = project_triangles(pieces, xyz[faces[hit]])
        x, y = vertices[:, :2].T
        i = np.clip(stations.searchsorted(x) - 1, 0, len(stations) - 2)
        j = np.clip(band.searchsorted(y) - 1, 0, len(band) - 2)
        u = np.clip((x - stations[i]) / (stations[i + 1] - stations[i]), 0, 1)
        v = np.clip((y - band[j]) / (band[j + 1] - band[j]), 0, 1)
        q = correction[i]
        dq = correction[i + 1] - q
        fade = np.array([0, 1, 1, 0])
        f, df = fade[j], fade[j + 1] - fade[j]
        shift = (q + u * dq) * f + v * q * df + np.minimum(u, v) * dq * df
        panels = shapely.polygons(vertices[topology, :2])
        used = shapely.area(panels) > AREA_TOLERANCE_M2
        before = _face_gradients(vertices[:, :2], topology[used], vertices[:, 2])
        after = _face_gradients(vertices[:, :2], topology[used], vertices[:, 2] + shift)
        walk = walk_bands[0][0]
        crossing = (
            shapely.area(shapely.intersection(panels[used], walk)) > AREA_TOLERANCE_M2
        )
        if name in ("road", *PAVED_WALK_MATERIALS):
            limits = np.array([MAXIMUM_GRADE, CROSSING_CROSSFALL]) + 1e-6
            for region, heading in walk_bands:
                selected = (
                    crossing
                    if region is walk
                    else shapely.area(shapely.intersection(panels[used], region))
                    > AREA_TOLERANCE_M2
                )
                if np.any(abs(after[selected] @ heading.T) > limits):
                    return None
        if name != "road":
            grade = MAXIMUM_GRADE if name in PAVED_WALK_MATERIALS else SHOULDER_GRADE
            limit = np.maximum(grade, np.linalg.norm(before, axis=1))
            if np.any(
                np.linalg.norm(after[~crossing], axis=1) > limit[~crossing] + 1e-6
            ):
                return None
        vertices[:, 2] += shift
        vertices[:, :2] = _transform(vertices[:, :2], axes) + origin
        patches[name] = Mesh(vertices, topology)
    return patches


def fit_pavement_crossing(
    crossing, routes, surfaces, extent, reserved, *, windows=None
):
    if not crossing.marked:
        return None
    contact = _road_segment(crossing, routes)
    if contact is None:
        return None
    origin, start, end, tags = contact
    axes = _frame(end - start)
    width = at_grade_width(tags)
    margin = VEHICLE_WHEELBASE_M / 2
    left, right = (np.array([start, end]) - origin) @ axes[0] + [margin, -margin]
    reach = CORRECTION_REACH_WIDTHS * width
    left, right = max(left, -reach), min(right, reach)
    path = shapely.transform(
        crossing.course, lambda xy: _transform(xy - origin, axes.T)
    )
    walk = route_area(path, crossing.width)
    bands = walking_grade_bands(path, walk, crossing.width)
    if not left < walk.bounds[0] < walk.bounds[2] < right:
        return None
    plateau = max(abs(walk.bounds[1]), abs(walk.bounds[3]), width / 2)
    taper = plateau + width / 2
    stations = np.linspace(
        left, right, 1 + int(np.ceil((right - left) / STATION_SPACING_M))
    )
    rectangle = shapely.box(left, -taper, right, taper)

    def to_world(geometry):
        return shapely.transform(geometry, lambda xy: _transform(xy, axes) + origin)

    work = to_world(rectangle)
    if not extent.covers(work):
        return None
    local = dict(
        _local_panels(
            surfaces, origin, axes, work.buffer(VEHICLE_WHEELBASE_M), windows=windows
        )
    )
    road = local["road"]
    walks = [local[key] for key in PAVED_WALK_MATERIALS]
    limits = (MAXIMUM_GRADE, CROSSING_CROSSFALL)
    allowed = grade_intervals(
        stations,
        road,
        width,
        GRADE_LIMITS[route_class(tags)],
        walks,
        bands,
        limits,
    )
    if allowed is None or np.all((allowed[:, 0] <= 0) & (allowed[:, 1] >= 0)):
        return None
    change = VERTICAL_ACCELERATION_M_S2 / LOCAL_CROSSING_SPEED_M_S**2
    correction = fit_grade_correction(stations, allowed, change)
    if correction is None:
        return None
    active = np.flatnonzero(abs(correction) > 1e-8)
    if not len(active):
        return None
    change_range = slice(active[0] - 1, active[-1] + 2)
    active_area = shapely.box(
        stations[change_range.start], -taper, stations[change_range.stop - 1], taper
    )
    affected = to_world(active_area)
    neighbours = shapely.union_all(
        [
            route_area(axis, other_width)
            for axis, other in routes
            if ground_route_source(axis, other) != crossing.road
            and route_class(other) in GRADE_LIMITS
            and (other_width := at_grade_width(other)) is not None
            and axis.dwithin(affected, other_width / 2)
        ]
    )
    if (
        reserved.intersects(affected)
        or neighbours.intersection(affected).area > CONTACT_TOLERANCE_M
    ):
        return None
    # The same piecewise-linear correction reaches zero on every patch edge.
    if not _vehicle_fit(road, stations, correction, width):
        return None
    patches = _patch(
        local,
        stations[change_range],
        correction[change_range],
        plateau,
        taper,
        axes,
        origin,
        bands,
    )
    if patches is None:
        return None
    return CrossingGroundFit(patches, affected, float(abs(correction).max()))
