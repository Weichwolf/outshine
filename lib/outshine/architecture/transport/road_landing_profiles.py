"""Limit changes of road grade at bridge joins."""

import numpy as np
import shapely
from scipy.sparse import block_diag, csc_matrix, diags, hstack, vstack

from outshine.contracts import Mesh

from .heights import fit_height_adjustment
from .road_grade_contacts import (
    GRADE_CHANGE_PER_M,
    TOLERANCE_M,
    curvature_part,
    fixed_join_curvature,
    intersection_points,
    join_samples,
    join_tracks,
    sample_weights,
    surface_index,
)
from .road_grades import GRADE_BUDGET

GRADE_TOLERANCE = 1e-7


def _join_curvature(link, terrain, ground_index, deck):
    deck_index = surface_index(deck)
    for path, contact in join_tracks(
        link.course,
        link.ground_edge,
        link.ground_axis.coords[0],
        min(link.width, link.ground_width),
    ):
        xy, on_ground, count = join_samples(path, contact, ground_index, deck_index)
        soil = curvature_part(terrain, ground_index, xy, on_ground, count)
        slab = curvature_part(deck, deck_index, xy, ~on_ground, count)
        if soil is not None and slab is not None:
            yield soil, slab


def parent_join_curvature(link, parent, top):
    paved = parent.pavement.union(link.deck_fill).buffer(TOLERANCE_M)
    shapely.prepare(paved)

    def valid_track(track):
        if not paved.covers(track) or any(
            shore.footprint.intersects(track) for shore in parent.shore_approaches
        ):
            return False
        if (span := parent.deck_grade) is not None:
            station = (shapely.get_coordinates(track) - span.origin) @ span.direction
            breaks = span.deck_breaks()
            if station.max() > breaks[0] and station.min() < breaks[-1]:
                return False
        return True

    return fixed_join_curvature(
        link.course,
        link.deck_edge,
        link.axis.coords[0],
        link.width,
        top,
        parent.height,
        valid_track,
    )


def _terrain_free(terrain, ground_index, links, fixed, reach):
    feet = shapely.union_all([link.footprint for link in links])
    seam = shapely.union_all([link.ground_edge for link in links])
    faces = ground_index.query(feet, "intersects")
    panels = ground_index.geometries[faces]
    locked = shapely.area(shapely.intersection(panels, feet)) > 1e-7
    near = shapely.dwithin(shapely.points(terrain.vertices[:, :2]), seam, reach)
    near[terrain.triangles[faces[locked]]] = False
    near[fixed] = False
    return near


def _limit_curvature(heights, curvature, grades, limits, cost, free):
    initial = curvature @ heights
    if np.max(abs(initial)) <= GRADE_CHANGE_PER_M + GRADE_TOLERANCE:
        return None
    full = vstack((grades, curvature, -curvature), format="csc")
    limits = np.r_[limits, np.full(2 * len(initial), GRADE_CHANGE_PER_M)]
    return fit_height_adjustment(
        heights, full, limits, cost, free, np.zeros(len(free)), GRADE_BUDGET
    )


def _stable_contact(terrain, index, fitted, links):
    delta = fitted.vertices[:, 2] - terrain.vertices[:, 2]
    for link in links:
        points = intersection_points(link.ground_edge, index)
        if not len(points):
            return False
        samples = sample_weights(terrain, index, points)
        if samples is None:
            return False
        nodes, weights = samples
        if np.max(abs((weights * delta[nodes]).sum(axis=1))) > TOLERANCE_M:
            return False
    return True


def fit_landing_profiles(terrain, grade, decks, reach):
    ground_index = surface_index(terrain)
    links, tops, problems = zip(*decks, strict=True)
    counts = [len(top.vertices) for top in tops]
    curvature = []
    for i, (link, top) in enumerate(zip(links, tops, strict=True)):
        paths = tuple(_join_curvature(link, terrain, ground_index, top))
        if paths:
            soil = vstack([p[0] for p in paths], format="csc")
            blocks = [csc_matrix((soil.shape[0], n)) for n in counts]
            blocks[i] = vstack([p[1] for p in paths], format="csc")
            curvature.append(hstack((soil, *blocks), format="csc"))
    if not curvature:
        return None
    free = [_terrain_free(terrain, ground_index, links, grade.pins, reach)]
    for link, top, problem in decks:
        nearby = shapely.dwithin(
            shapely.points(top.vertices[:, :2]), link.ground_edge, reach
        )
        nearby[problem.fixed] = False
        free.append(nearby)
    surfaces = (terrain, *tops)
    heights = _limit_curvature(
        np.concatenate([surface.vertices[:, 2] for surface in surfaces]),
        vstack(curvature, format="csc"),
        block_diag(
            [
                vstack((grade.gradients, -grade.gradients)),
                *(p.grades_and_clearance for p in problems),
            ],
            format="csc",
        ),
        np.r_[grade.limits, grade.limits, *[p.limits for p in problems]],
        block_diag(
            [diags(grade.weights), *(0.1 * p.objective for p in problems)], format="csc"
        ),
        np.flatnonzero(np.concatenate(free)),
    )
    if heights is None:
        return None
    new = [
        Mesh(np.c_[surface.vertices[:, :2], z], surface.triangles)
        for surface, z in zip(
            surfaces,
            np.split(heights, np.cumsum([len(mask) for mask in free[:-1]])),
            strict=True,
        )
    ]
    return new if _stable_contact(terrain, ground_index, new[0], links) else None
