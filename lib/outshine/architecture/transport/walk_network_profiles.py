"""Fit a continuous walking surface under a fixed road over its full width."""

from dataclasses import dataclass
from time import monotonic

import numpy as np
import shapely
from scipy.optimize import linprog
from scipy.sparse import csc_matrix, eye, hstack, vstack

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)

from .bridge_junctions import patch_mesh
from .heights import _gradient_matrix, _gradient_weights
from .passage_pavement import MAXIMUM_GRADE
from .road_bridge_networks import _contact_matrix


@dataclass(frozen=True, slots=True)
class RecessedWalkNetwork:
    footprint: shapely.Geometry
    surface: SurfaceSampler
    ports: shapely.Geometry
    breaks: np.ndarray

    @property
    def retaining_edge(self):
        return self.footprint.boundary.difference(
            self.ports.buffer(CONTACT_TOLERANCE_M)
        )

    def heights(self, ground):
        return self.surface.partition_heights(ground[:, :2])


def _grade_constraints(mesh):
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    angles = np.arange(8) * np.pi / 4
    directions = np.c_[np.cos(angles), np.sin(angles)]
    gradients = np.einsum("ij,tjk->tik", directions, _gradient_weights(xy, faces))
    rows = _gradient_matrix(faces, gradients, len(xy))[:, : len(xy)]
    return rows, np.full(rows.shape[0], MAXIMUM_GRADE * np.cos(np.pi / 8))


def fit_walk_network(
    footprint, ports, terrain, deck, covered, separation, spacing, deadline
):
    if ports.is_empty or covered.is_empty or monotonic() >= deadline:
        return None
    mesh = patch_mesh(footprint, terrain, np.zeros(2), spacing, breaks=(ports,))
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    heights = mesh.vertices[:, 2]
    if not np.isfinite(heights).all():
        return None
    fixed = shapely.dwithin(shapely.points(xy), ports, CONTACT_TOLERANCE_M)
    if any(
        shapely.dwithin(shapely.points(xy[fixed]), port, CONTACT_TOLERANCE_M).sum() < 2
        for port in shapely.get_parts(ports)
        if port.geom_type == "LineString"
    ):
        return None
    if not fixed.any():
        return None
    points, lower, upper = surface_overlay(mesh, deck, covered)
    if not len(points):
        return None
    grades, grade = _grade_constraints(mesh)
    ceiling = _contact_matrix(xy, faces, lower, points)
    limit = face_height(deck, upper, points) - separation
    bounds = np.r_[grade, limit, heights, -heights]
    hard = vstack((grades, ceiling), format="csc")
    unity = eye(len(xy), format="csc")
    rows = vstack(
        (
            hstack((hard, csc_matrix(hard.shape))),
            hstack((unity, -unity)),
            hstack((-unity, -unity)),
        ),
        format="csc",
    )
    weights = np.bincount(
        faces.ravel(),
        np.repeat(shapely.area(shapely.polygons(xy[faces])) / 3, 3),
        minlength=len(xy),
    )
    remaining = deadline - monotonic()
    if remaining <= 0:
        return None
    result = linprog(
        np.r_[np.zeros(len(xy)), weights],
        A_ub=rows,
        b_ub=bounds,
        bounds=[
            (z, z) if p else (None, None) for z, p in zip(heights, fixed, strict=True)
        ]
        + [(0, None)] * len(xy),
        method="highs",
        options={"time_limit": remaining},
    )
    if not result.success:
        return None
    street = Mesh(np.c_[xy, result.x[: len(xy)]], faces)
    return RecessedWalkNetwork(
        footprint,
        SurfaceSampler(
            street, xy_tolerance_m=CONTACT_TOLERANCE_M, height_tolerance_m=3e-6
        ),
        ports,
        shapely.boundary(shapely.polygons(xy[faces])),
    )
