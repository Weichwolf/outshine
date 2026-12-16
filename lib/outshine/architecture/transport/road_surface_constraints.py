"""Construct constrained height problems for roads, bridge decks and walking routes."""

from dataclasses import dataclass, replace

import clarabel
import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags, triu, vstack

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import face_height, surface_overlay

from .bridge_passages import GRADE_CHANGE_PER_M
from .deck_clearance import SLAB_DEPTH
from .heights import (
    _gradient_matrix,
    _gradient_weights,
    surface_bends,
)
from .passage_pavement import MAXIMUM_GRADE, triangle_weights
from .road_bridge_terrain import (
    BRIDGEHEAD_CROSSFALL,
)
from .road_bridges import (
    APPROACH_SLOPE_SAMPLE_M,
)

PORTAL_GRADING_REACH_M = 16.0
CROSSFALL_TRANSITION_M = 18.0
BRIDGE_CROSSFALL = 0.045
CHANNEL_CLEARANCE_M = 5.0
BRIDGE_CLEARANCE_MARGIN_M = 0.15
SMOOTHING_LENGTH_M = 12.0


def contact_matrix(xy, faces, face, points):
    owners = faces[face]
    weights = triangle_weights(xy[owners], points)
    return csc_matrix(
        (weights.ravel(), (np.repeat(np.arange(len(face)), 3), owners.ravel())),
        shape=(len(face), len(xy)),
    )


def _patch_contacts(index, xy, faces, area):
    face = index.query(area, "intersects")
    points, owner = shapely.get_coordinates(
        shapely.intersection(index.geometries[face], area), return_index=True
    )
    return points, contact_matrix(xy, faces, face[owner], points)


def _floor_constraints(
    surface,
    ground,
    anchors,
    lower,
    water,
    source,
    slab_depth,
    clearance_floors,
    *,
    clearance_ceilings=(),
    terrain_relief_m=0.0,
    terrain_relief_area=None,
):
    xy, faces = surface.vertices[:, :2], surface.triangles
    panels = shapely.polygons(xy[faces])
    index = shapely.STRtree(panels)
    floor, base = ground.index.query(panels, "intersects")
    ground_overlay = shapely.intersection(panels[floor], ground.index.geometries[base])
    points, owner = shapely.get_coordinates(ground_overlay, return_index=True)
    allowance = 0.0
    if not anchors.is_empty:
        reach = shapely.distance(shapely.points(points), anchors)
        allowance = 0.105 * np.clip(1 - reach / PORTAL_GRADING_REACH_M, 0, 1)
    systems = [contact_matrix(xy, faces, floor[owner], points)]
    relief = terrain_relief_m
    if terrain_relief_area is not None:
        relief *= shapely.intersects_xy(terrain_relief_area, *points.T)
    thresholds = [ground.height(points) + 0.025 - allowance - relief]
    prior = surface.vertices[:, 2].copy()
    for body, area in water:
        probes, equations = _patch_contacts(index, xy, faces, area)
        water_z = body.heights(source, probes)
        systems.append(equations)
        thresholds.append(water_z + CHANNEL_CLEARANCE_M + slab_depth)
        distance = shapely.distance(shapely.points(xy), area)
        span = float(np.median(water_z)) + CHANNEL_CLEARANCE_M + slab_depth + 3.1
        prior = np.maximum(prior, span - 0.055 * distance)
    ground_index = shapely.STRtree(ground_overlay) if lower else None
    for area, clearance, _ in lower:
        probes, equations = _patch_contacts(index, xy, faces, area)
        contacts = ground_index.query(area, "intersects")
        breaks, owner = shapely.get_coordinates(
            shapely.intersection(ground_overlay[contacts], area), return_index=True
        )
        systems.extend(
            (equations, contact_matrix(xy, faces, floor[contacts[owner]], breaks))
        )
        thresholds.append(
            ground.height(np.concatenate((probes, breaks)))
            + clearance
            + slab_depth
            + BRIDGE_CLEARANCE_MARGIN_M
        )
    extent = shapely.box(*np.r_[xy.min(axis=0), xy.max(axis=0)])
    for contacts, sign, depth in (
        (clearance_floors, 1, slab_depth),
        (clearance_ceilings, -1, 0.0),
    ):
        for other, area, clearance in contacts:
            if not area.intersects(extent):
                continue
            probes, own, opposite = surface_overlay(surface, other, area)
            if len(probes):
                systems.append(sign * contact_matrix(xy, faces, own, probes))
                thresholds.append(
                    sign * face_height(other, opposite, probes) + clearance + depth
                )
    return panels, prior, vstack(systems, format="csc"), np.concatenate(thresholds)


def _contact_crossfall(standard, points, contacts):
    reach = shapely.distance(points, contacts)
    blend = np.clip(1 - reach / CROSSFALL_TRANSITION_M, 0, 1)
    return standard + (BRIDGEHEAD_CROSSFALL - standard) * blend


def _grade_limits(xy, faces, centres, axes, road_limits, anchors, coefficients):
    routes = np.asarray(axes, dtype=object)
    index = shapely.STRtree(routes)
    points = shapely.points(centres)
    best = index.nearest(points)
    lines = routes[best]
    along = shapely.line_locate_point(lines, points)
    before = shapely.get_coordinates(
        shapely.line_interpolate_point(lines, np.maximum(0, along - 1))
    )
    after = shapely.get_coordinates(shapely.line_interpolate_point(lines, along + 1))
    forward = after - before
    forward /= np.linalg.norm(forward, axis=1)[:, None]
    frame = np.stack((forward, forward[:, ::-1] * [1, -1]), axis=1)
    directed = np.einsum("fij,fjk->fik", frame, coefficients)
    grades = _gradient_matrix(faces, directed, len(xy))[:, : len(xy)]
    crossfall = (
        np.full(len(points), BRIDGE_CROSSFALL)
        if anchors.is_empty
        else _contact_crossfall(BRIDGE_CROSSFALL, points, anchors)
    )
    limits = np.c_[road_limits[best], crossfall].ravel()

    # Junction faces carry every crossing lane's grade, including turning lanes.
    panels = shapely.STRtree(shapely.polygons(xy[faces]))
    coords = [np.asarray(axis.coords) for axis in axes]
    spans = np.concatenate([np.stack((path[:-1], path[1:]), axis=1) for path in coords])
    segments = shapely.linestrings(spans)
    segment, face = panels.query(segments, "intersects")
    hit = (
        shapely.length(shapely.intersection(segments[segment], panels.geometries[face]))
        > 1e-6
    )
    segment, face = segment[hit], face[hit]
    vector = spans[segment, 1] - spans[segment, 0]
    vector /= np.linalg.norm(vector, axis=1)[:, None]
    lane = np.einsum("fi,fij->fj", vector, coefficients[face])[:, None, :]
    travel = _gradient_matrix(faces[face], lane, len(xy))[:, : len(xy)]
    return vstack((grades, travel), format="csc"), np.r_[
        limits, np.repeat(road_limits, [len(path) - 1 for path in coords])[segment]
    ]


def _curvature_cost(xy, faces, centres, coefficients):
    bend = surface_bends(xy, faces, centres, coefficients, weight=SMOOTHING_LENGTH_M**4)
    return bend.T @ bend


def _axis_grade_change(xy, faces, index, axis, step):
    if axis.length <= 2 * step:
        return None
    coordinates = shapely.get_coordinates(axis)
    delta = np.diff(coordinates, axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    valid = lengths > 0
    travelled = np.r_[0.0, np.cumsum(lengths)]
    segments = shapely.linestrings(
        np.stack((coordinates[:-1], coordinates[1:]), axis=1)[valid]
    )
    raw_segment, panel = index.query(segments, "intersects")
    cuts, owner = shapely.get_coordinates(
        shapely.intersection(segments[raw_segment], index.geometries[panel]),
        return_index=True,
    )
    segment = np.flatnonzero(valid)[raw_segment[owner]]
    local = cuts - coordinates[segment]
    station = travelled[segment] + (
        np.einsum("ij,ij->i", local, delta[segment]) / lengths[segment]
    )
    end = axis.length - step
    # The moving difference is affine between mesh and axis breaks at each offset.
    breaks = (station[:, None] + [-step, 0, step]).round(7)
    centers = np.unique(np.r_[step, end, np.clip(breaks, step, end).ravel()])
    positions = shapely.line_interpolate_point(
        axis, np.r_[centers - step, centers, centers + step]
    )
    triangle = index.nearest(positions)
    if np.any(shapely.distance(positions, index.geometries[triangle]) > 2e-6):
        return None
    height = contact_matrix(
        xy, faces, triangle, shapely.get_coordinates(positions)
    ).tocsr()
    count = len(centers)
    rows = height[:count] - 2 * height[count : 2 * count] + height[2 * count :]
    influence = np.diff(centers, prepend=centers[0]) + np.diff(
        centers, append=centers[-1]
    )
    return rows / step**2, influence * step


def longitudinal_profile(problem, axes):
    surface = problem.surface
    xy, faces = surface.vertices[:, :2], surface.triangles
    index = shapely.STRtree(shapely.polygons(xy[faces]))
    step = APPROACH_SLOPE_SAMPLE_M
    profiles = [
        _axis_grade_change(xy, faces, index, axis, step)
        for axis in axes
        if axis.length > 2 * step
    ]
    if not profiles or any(profile is None for profile in profiles):
        return problem
    rows, weight = zip(*profiles, strict=True)
    change = vstack(rows, format="csc")
    bend = change.multiply(np.sqrt(np.concatenate(weight))[:, None]).tocsc()
    cost = problem.objective + SMOOTHING_LENGTH_M**4 * (bend.T @ bend)
    return replace(
        problem,
        objective=triu(cost, format="csc"),
        grades_and_clearance=vstack(
            (problem.grades_and_clearance, change, -change), format="csc"
        ),
        limits=np.r_[problem.limits, np.full(2 * change.shape[0], GRADE_CHANGE_PER_M)],
    )


def _corridor_grades(panels, xy, faces, coefficients, corridors, crossfall_contacts):
    index = shapely.STRtree(panels)
    rows, bounds = [], []
    for axis, width, along, cross in corridors:
        points = np.asarray(axis.coords)
        step = np.diff(points, axis=0)
        lengths = np.linalg.norm(step, axis=1)
        valid = lengths > 1e-8
        ends = np.stack((points[:-1], points[1:]), axis=1)[valid]
        segments = shapely.linestrings(ends)
        direction = step[valid] / lengths[valid, None]
        bands = shapely.buffer(segments, width / 2, quad_segs=2)
        segment, face = index.query(bands, "intersects")
        area = shapely.area(shapely.intersection(bands[segment], panels[face]))
        segment, face = segment[area > 1e-9], face[area > 1e-9]
        forward = direction[segment]
        frame = np.stack((forward, forward[:, ::-1] * [1, -1]), axis=1)
        weights = np.einsum("fij,fjk->fik", frame, coefficients[face])
        rows.append(_gradient_matrix(faces[face], weights, len(xy))[:, : len(xy)])
        crossfall = np.full(len(face), cross)
        if crossfall_contacts:
            corners = shapely.points(xy[faces[face]])[:, :, None]
            crossfall = _contact_crossfall(cross, corners, crossfall_contacts)
            crossfall = crossfall.min(axis=1).max(axis=1)
        bounds.append(np.c_[np.full(len(face), along), crossfall].ravel())
    return vstack(rows, format="csc"), np.concatenate(bounds)


@dataclass(frozen=True, slots=True)
class BridgeSurfaceProblem:
    surface: Mesh
    objective: csc_matrix
    linear: np.ndarray
    grades_and_clearance: csc_matrix
    limits: np.ndarray
    fixed: np.ndarray
    locked: np.ndarray

    def validate(self, heights, tie_adjustment_m):
        expected = self.surface.vertices[:, 2]
        return (
            heights.shape == expected.shape
            and np.isfinite(heights).all()
            and np.max(self.grades_and_clearance @ heights - self.limits, initial=0.0)
            <= 2e-6
            and np.all(
                abs(heights[self.fixed] - expected[self.fixed])
                <= np.where(self.locked, 0.0, tie_adjustment_m) + 2e-6
            )
        )

    def constraints(self, tie_adjustment_m):
        if not len(self.fixed):
            return (
                self.grades_and_clearance,
                self.limits,
                [clarabel.NonnegativeConeT(len(self.limits))],
            )
        heights = self.surface.vertices[self.fixed, 2]
        pins = csc_matrix(
            (np.ones(len(self.fixed)), (np.arange(len(self.fixed)), self.fixed)),
            shape=(len(self.fixed), len(self.surface.vertices)),
        )
        if not tie_adjustment_m:
            rows = vstack((self.grades_and_clearance, pins), format="csc")
            bounds = np.r_[self.limits, heights]
            return (
                rows,
                bounds,
                [
                    clarabel.NonnegativeConeT(len(self.limits)),
                    clarabel.ZeroConeT(len(self.fixed)),
                ],
            )
        scale = 1 / np.maximum(
            np.asarray(abs(self.grades_and_clearance).max(axis=1).toarray()).ravel(),
            1,
        )
        adjustable = ~self.locked
        seats = pins[adjustable]
        rows = vstack(
            (self.grades_and_clearance.multiply(scale[:, None]), seats, -seats),
            format="csc",
        )
        bounds = np.r_[
            self.limits * scale,
            heights[adjustable] + tie_adjustment_m,
            -heights[adjustable] + tie_adjustment_m,
        ]
        cones = [clarabel.NonnegativeConeT(len(bounds))]
        if self.locked.any():
            locks = pins[self.locked]
            rows = vstack((rows, locks), format="csc")
            bounds = np.r_[bounds, heights[self.locked]]
            cones.append(clarabel.ZeroConeT(locks.shape[0]))
        return rows, bounds, cones


def bridge_surface_problem(
    surface,
    axes,
    road_limits,
    anchor_edges,
    lower,
    water,
    ground,
    source,
    *,
    slab_depth=SLAB_DEPTH,
    clearance_floors=(),
    clearance_ceilings=(),
    bounded_corridors=(),
    crossfall_contacts=(),
    terrain_relief_m=0.0,
    terrain_relief_area=None,
    locked_contacts=(),
    graded_walk=None,
    allow_unanchored=False,
):
    xy, faces = surface.vertices[:, :2], surface.triangles
    anchor = shapely.union_all(anchor_edges)
    fixed = np.flatnonzero(shapely.dwithin(shapely.points(xy), anchor, 3e-6))
    if (not len(fixed) and not allow_unanchored) or any(
        shapely.dwithin(shapely.points(xy[fixed]), line, 3e-6).sum() < 2
        for line in anchor_edges
    ):
        return None
    panels, target, floor, minimum = _floor_constraints(
        surface,
        ground,
        anchor,
        lower,
        water,
        source,
        slab_depth,
        clearance_floors,
        clearance_ceilings=clearance_ceilings,
        terrain_relief_m=terrain_relief_m,
        terrain_relief_area=terrain_relief_area,
    )
    coefficients = _gradient_weights(xy, faces)
    centres = xy[faces].mean(axis=1)
    grades, limits = _grade_limits(
        xy, faces, centres, axes, road_limits, anchor, coefficients
    )
    if bounded_corridors:
        rows, bounds = _corridor_grades(
            panels, xy, faces, coefficients, bounded_corridors, crossfall_contacts
        )
        grades = vstack((grades, rows), format="csc")
        limits = np.r_[limits, bounds]
    if graded_walk is not None:
        shared = shapely.area(shapely.intersection(panels, graded_walk)) > 1e-9
        if not shared.any():
            return None
        rows = _gradient_matrix(faces[shared], coefficients[shared], len(xy))[
            :, : len(xy)
        ]
        grades = vstack((grades, rows), format="csc")
        limits = np.r_[limits, np.full(rows.shape[0], MAXIMUM_GRADE / np.sqrt(2))]
    weight = np.bincount(
        faces.ravel(), np.repeat(shapely.area(panels) / 3, 3), minlength=len(xy)
    )
    cost = diags(weight, format="csc") + _curvature_cost(
        xy, faces, centres, coefficients
    )
    return BridgeSurfaceProblem(
        surface,
        triu(cost, format="csc"),
        -weight * target,
        vstack((grades, -grades, -floor), format="csc"),
        np.r_[limits, limits, -minimum],
        fixed,
        shapely.dwithin(
            shapely.points(xy[fixed]), shapely.union_all(locked_contacts), 3e-6
        ),
    )
