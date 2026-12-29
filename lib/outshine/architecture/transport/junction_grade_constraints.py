"""Directional grade and sampled vehicle constraints on a local junction."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.sparse import csc_matrix, csr_matrix, hstack, vstack

from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, triangle_weights
from outshine.terrain.ground_surface import at_grade_width, route_area

from .crossing_grades import AREA_TOLERANCE_M2
from .heights import _gradient_matrix, _gradient_weights
from .pavement_crossing_fit import (
    LOCAL_CROSSING_SPEED_M_S,
    VEHICLE_WHEELBASE_M,
    VERTICAL_ACCELERATION_M_S2,
)
from .road_grade_contacts import intersection_points
from .road_grades import GRADE_LIMITS, SHOULDER_GRADE
from .road_landing_grades import _road_bands

LOCAL_GRADE_CHANGE = VERTICAL_ACCELERATION_M_S2 / LOCAL_CROSSING_SPEED_M_S**2


@dataclass(frozen=True, slots=True)
class GradeSubdivision:
    regions: np.ndarray
    owners: np.ndarray
    gradients: np.ndarray
    sample_height: object


def junction_road_sections(routes, project, area, pavement):
    for line, tags in routes:
        limit = GRADE_LIMITS.get(tags.get("class"))
        if limit is None or (width := at_grade_width(tags)) is None:
            continue
        for axis in shapely.get_parts(project(line).intersection(area.buffer(width))):
            if axis.geom_type != "LineString" or axis.is_empty:
                continue
            footprint = route_area(axis, width).intersection(pavement)
            if footprint.area > AREA_TOLERANCE_M2:
                yield axis, width, footprint, limit


def _vehicle_rows(
    index,
    mesh,
    axis,
    width,
    footprint,
    area,
    reference=None,
    reference_height=None,
    grade_change_limit=None,
):
    samples = []
    step = VEHICLE_WHEELBASE_M / 2
    window = area if reference is None else area.buffer(step)
    for offset in (-width / 3, 0, width / 3):
        track = shapely.offset_curve(axis, offset).intersection(window)
        for line in shapely.get_parts(track):
            if line.geom_type != "LineString" or line.length <= 2 * step:
                continue
            if reference is None:
                stations = np.arange(step, line.length - step, 0.25)
            else:
                knots = np.concatenate(
                    (
                        shapely.get_coordinates(line),
                        intersection_points(line, index),
                        intersection_points(line, reference),
                    )
                )
                at = shapely.line_locate_point(line, shapely.points(knots))
                stations = np.unique(
                    np.clip(
                        (at[:, None] + [-step, 0, step]).round(7),
                        step,
                        line.length - step,
                    )
                )
            at = (stations[:, None] + [-step, 0, step]).ravel()
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(line, at)
            ).reshape(-1, 3, 2)
            supported = shapely.covers(
                footprint.buffer(CONTACT_TOLERANCE_M), shapely.linestrings(xy)
            )
            samples.extend(xy[supported])
            if reference is None or np.count_nonzero(supported) < 2:
                continue
            levels = reference_height(xy[supported].reshape(-1, 2)).reshape(-1, 3)
            bend = np.zeros(len(stations))
            bend[supported] = np.diff(levels, n=2, axis=1).ravel() / step**2
            valid = supported[:-1] & supported[1:]
            for cap in (-grade_change_limit, grade_change_limit):
                crossing = valid & ((bend[:-1] - cap) * (bend[1:] - cap) < 0)
                if not crossing.any():
                    continue
                start, end = bend[:-1][crossing], bend[1:][crossing]
                amount = (cap - start) / (end - start)
                centres = stations[:-1][crossing] + amount * np.diff(stations)[crossing]
                xy = shapely.get_coordinates(
                    shapely.line_interpolate_point(
                        line, (centres[:, None] + [-step, 0, step]).ravel()
                    )
                ).reshape(-1, 3, 2)
                supported_cap = shapely.covers(
                    footprint.buffer(CONTACT_TOLERANCE_M), shapely.linestrings(xy)
                )
                samples.extend(xy[supported_cap])
    xy = np.asarray(samples).reshape(-1, 2)
    if not len(xy):
        return csr_matrix((0, len(mesh.vertices))), xy
    faces = mesh.triangles[index.nearest(shapely.points(xy))]
    weights = triangle_weights(mesh.vertices[faces, :2], xy)
    weights *= np.tile([1, -2, 1], len(samples))[:, None] / step**2
    if reference is not None:
        weights[~shapely.intersects_xy(area, *xy.T)] = 0
    matrix = csr_matrix(
        (weights.ravel(), (np.repeat(np.arange(len(samples)), 9), faces.ravel())),
        shape=(len(samples), len(mesh.vertices)),
    )
    return matrix, xy


def junction_grade_constraints(
    mesh,
    area,
    roads,
    walk_areas,
    walk_bands,
    grade,
    crossfall,
    *,
    subdivision=None,
    ramp_bands=(),
    remeshed_faces=None,
    original_road_height=None,
    minimum_walk_overlap=1e-8,
    grade_change_limit=LOCAL_GRADE_CHANGE,
    vehicle_reference=None,
    surface_grade=None,
    surface_frames=1,
    surface_axes=None,
    tie_bands=(),
    separate_ties=False,
):
    v, f = mesh.vertices, mesh.triangles
    lattice = shapely.STRtree(shapely.polygons(v[f, :2]))
    weights = _gradient_weights(v[:, :2], f)
    if subdivision is None:
        index = lattice
        owners = np.arange(len(f))
        height = v[f, 2] - v[f, 2][:, :1]
        gradients = np.einsum("fij,fj->fi", weights, height)
    else:
        index = shapely.STRtree(subdivision.regions)
        owners = subdivision.owners
        gradients = subdivision.gradients
    rows, upper, lower, elastic = [], [], [], []

    def faces_in(region, minimum_area=1e-8):
        hit = index.query(region, "intersects")
        panels = index.geometries[hit]
        areas = shapely.area(panels)
        shapely.prepare(region)
        boundary = (areas > minimum_area) & ~shapely.covers(region, panels)
        areas[boundary] = shapely.area(shapely.intersection(panels[boundary], region))
        return hit[areas > minimum_area]

    def add(matrix, positive, negative, target=False):
        upper.append(positive.ravel())
        lower.append(negative.ravel())
        rows.append(matrix)
        relax = np.zeros(matrix.shape[0])
        if target:
            relax[1::2] = target
        elastic.append(relax)

    def slopes(regions, axes, maximum, target=False, carriageway=False, enforce=False):
        hard = carriageway and remeshed_faces is not None
        if hard:
            regions = regions[remeshed_faces[owners[regions]]]
        faces, owner = np.unique(owners[regions], return_inverse=True)
        coefficient = np.einsum("ij,fjk->fik", axes, weights[faces])
        matrix = _gradient_matrix(f[faces], coefficient, len(v))[:, : len(v)]
        baseline = gradients[regions] @ axes.T
        cap = (
            maximum if target or hard or enforce else np.maximum(maximum, abs(baseline))
        )
        positive = np.full((len(faces), 2), np.inf)
        negative = np.full_like(positive, np.inf)
        # Each overlap has the same correction gradient as its grid face.
        np.minimum.at(positive, owner, cap - baseline)
        np.minimum.at(negative, owner, cap + baseline)
        add(matrix, positive, negative, target)

    # Each frame adds two orthogonal bounds. The nearest tested axis is
    # at most pi/(4n) away, so the polygon stays inside the grade disk.
    axes = np.eye(2) if surface_axes is None else surface_axes
    if surface_frames < 1:
        raise ValueError("at least one surface frame required")
    component = SHOULDER_GRADE if surface_grade is None else surface_grade / np.sqrt(2)
    if surface_frames > 1:
        if surface_grade is None:
            raise ValueError("multiple surface frames require a grade limit")
        component = surface_grade * np.cos(np.pi / (4 * surface_frames))
    for i in range(surface_frames):
        angle = i * np.pi / (2 * surface_frames)
        x, y = np.cos(angle), np.sin(angle)
        slopes(
            np.arange(len(owners)),
            np.array([[x, y], [-y, x]]) @ axes if i else axes,
            np.asarray(component)[..., None],
            enforce=surface_grade is not None,
        )
    if surface_axes is not None:
        # Use the elastic column for excess longitudinal grade on the
        # tie-ins. Put the longitudinal direction second for add().
        slopes(
            np.arange(len(owners)),
            walk_bands[0][1][::-1],
            [np.max(surface_grade), grade],
            target=True,
        )
    group = 0
    for region, axes, allow_excess, transverse_limit in tie_bands:
        if separate_ties and allow_excess:
            group += 1
        slopes(
            faces_in(region),
            axes[::-1],
            [transverse_limit, grade],
            target=group if separate_ties and allow_excess else allow_excess,
            enforce=True,
        )
    vehicle_count = 0
    for line, width, footprint, limit in roads:
        bands, directions = _road_bands(line, width, footprint)
        for band, u in zip(bands, directions, strict=True):
            slopes(
                faces_in(band.intersection(footprint)),
                np.stack((u, u[::-1] * [-1, 1])),
                [limit, 0.08],
                carriageway=True,
            )
        sample_height = (
            original_road_height if subdivision is None else subdivision.sample_height
        )
        vehicle, xy = _vehicle_rows(
            lattice,
            mesh,
            line,
            width,
            footprint,
            area,
            vehicle_reference,
            sample_height,
            grade_change_limit,
        )
        field_bend = vehicle @ v[:, 2]
        reference_bend = field_bend
        if sample_height is not None:
            levels = sample_height(xy).reshape(-1, 3)
            reference_bend = (
                np.diff(levels, n=2, axis=1).ravel() / (VEHICLE_WHEELBASE_M / 2) ** 2
            )
            if subdivision is None and vehicle_reference is not None:
                # Rows across a rebuilt edge only include coefficients for
                # the moving part. The remaining wheels stay on native road.
                outside = ~shapely.intersects_xy(area, *xy.T).reshape(-1, 3)
                fixed = np.where(outside, levels, 0.0)
                field_bend += (
                    np.diff(fixed, n=2, axis=1).ravel() / (VEHICLE_WHEELBASE_M / 2) ** 2
                )
        baseline = field_bend if subdivision is None else reference_bend
        cap = np.maximum(grade_change_limit, abs(reference_bend))
        add(vehicle, cap - baseline, cap + baseline)
        vehicle_count += len(baseline)

    retained = surface_axes is not None or bool(tie_bands)
    for region, axes in walk_bands:
        slopes(
            faces_in(region, minimum_walk_overlap),
            axes,
            [grade, crossfall],
            target=not retained,
            enforce=retained,
        )
    walk, heading = walk_bands[0]
    adjacent = walk_areas.difference(walk)
    outside = (
        np.flatnonzero(shapely.contains_xy(adjacent, *v[f, :2].mean(axis=1).T))
        if subdivision is None
        else faces_in(adjacent)
    )
    slopes(outside, heading, [grade, crossfall])
    for region, forward in ramp_bands:
        axes = np.stack((forward, forward[::-1] * [-1, 1]))
        slopes(faces_in(region), axes, [grade, crossfall])
    matrix = vstack(rows, format="csc")
    groups = np.tile(np.concatenate(elastic), 2).astype(int)
    active = np.flatnonzero(groups)
    slack = csc_matrix(
        (-np.ones(len(active)), (active, groups[active] - 1)),
        shape=(len(groups), max(1, group)),
    )
    bounds = np.concatenate((*upper, *lower))
    return (*grade_system(matrix, bounds, slack), vehicle_count)


def grade_system(matrix, bounds, slack=None):
    """Scale two-sided grade constraints while keeping physical residuals recoverable."""
    if slack is None:
        slack = csc_matrix((len(bounds), 1))
    system = hstack((vstack((matrix, -matrix)), slack), format="csc")
    scale = 1 / np.clip(abs(system).max(axis=1).toarray().ravel(), 1, 1000)
    return system.multiply(scale[:, None]).tocsc(), bounds * scale, scale
