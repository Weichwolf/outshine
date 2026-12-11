"""Fit full-width walking passages with the road above them."""

from dataclasses import dataclass
from time import monotonic

import numpy as np
import shapely
from scipy.sparse import csc_matrix, diags

from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_junctions import patch_mesh
from .heights import _gradient_matrix, _gradient_weights
from .passage_pavement import MAXIMUM_GRADE
from .road_bridge_networks import _BridgeSurfaceProblem
from .stacked_road_profiles import fit_profile_opening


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


@dataclass(frozen=True, slots=True)
class WalkNetworkProfile:
    footprint: shapely.Geometry
    ports: shapely.Geometry
    problem: _BridgeSurfaceProblem

    def estimated_earthwork(self, fitted) -> float:
        displacement = fitted.vertices[:, 2] - self.problem.surface.vertices[:, 2]
        return float(self.problem.objective.diagonal() @ np.abs(displacement))


def _grade_constraints(mesh):
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    angles = np.arange(8) * np.pi / 4
    directions = np.c_[np.cos(angles), np.sin(angles)]
    gradients = np.einsum("ij,tjk->tik", directions, _gradient_weights(xy, faces))
    rows = _gradient_matrix(faces, gradients, len(xy))[:, : len(xy)]
    return rows, np.full(rows.shape[0], MAXIMUM_GRADE * np.cos(np.pi / 8))


def prepare_walk_network(footprint, ports, terrain, spacing, deadline):
    ports = shapely.line_merge(
        shapely.MultiLineString(
            [
                port
                for port in shapely.get_parts(ports)
                if port.geom_type == "LineString" and port.length > CONTACT_TOLERANCE_M
            ]
        )
    )
    if ports.is_empty or monotonic() >= deadline:
        return None
    mesh = patch_mesh(footprint, terrain, np.zeros(2), spacing, breaks=(ports,))
    xy, faces = mesh.vertices[:, :2], mesh.triangles
    heights = mesh.vertices[:, 2]
    if not np.isfinite(heights).all():
        return None
    fixed = np.flatnonzero(
        shapely.dwithin(shapely.points(xy), ports, CONTACT_TOLERANCE_M)
    )
    pinned = shapely.points(xy[fixed])
    if any(
        shapely.dwithin(pinned, port, CONTACT_TOLERANCE_M).sum() < 2
        for port in shapely.get_parts(ports)
    ):
        return None
    grades, grade = _grade_constraints(mesh)
    weights = np.bincount(
        faces.ravel(),
        np.repeat(shapely.area(shapely.polygons(xy[faces])) / 3, 3),
        minlength=len(xy),
    )
    problem = _BridgeSurfaceProblem(
        mesh,
        diags(weights, format="csc"),
        -weights * heights,
        grades,
        grade,
        fixed,
        np.ones(len(fixed), dtype=bool),
    )
    return WalkNetworkProfile(footprint, ports, problem)


def fit_walk_network_opening(road, walk, area, separation, deadline):
    result = fit_profile_opening(road, walk.problem, area, separation, deadline)
    if result is None:
        return None
    top, tread = result
    network = RecessedWalkNetwork(
        walk.footprint,
        SurfaceSampler(
            tread, xy_tolerance_m=CONTACT_TOLERANCE_M, height_tolerance_m=3e-6
        ),
        walk.ports,
        shapely.boundary(shapely.polygons(tread.vertices[tread.triangles, :2])),
    )
    return top, network


def fit_walk_network(
    footprint, ports, terrain, deck, covered, separation, spacing, deadline
):
    walk = prepare_walk_network(footprint, ports, terrain, spacing, deadline)
    if walk is None:
        return None
    count = len(deck.vertices)
    fixed_deck = _BridgeSurfaceProblem(
        deck,
        csc_matrix((count, count)),
        np.zeros(count),
        csc_matrix((0, count)),
        np.empty(0),
        np.arange(count),
        np.ones(count, dtype=bool),
    )
    result = fit_walk_network_opening(fixed_deck, walk, covered, separation, deadline)
    return None if result is None else result[1]
