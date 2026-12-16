"""Fit a covered chamber to two directed inlets and a single shared outlet."""

from dataclasses import dataclass

import numpy as np
import shapely
from scipy.optimize import linprog

from outshine.architecture.transport.passage_pavement import triangle_weights
from outshine.contracts import Mesh
from outshine.geometry.route_sections import profile_triangles


@dataclass(frozen=True)
class ConfluenceFit:
    bed: Mesh
    perimeter: tuple[int, ...]
    stems: np.ndarray
    inverts: np.ndarray
    scale: float


def _chamber(port_sections):
    points = port_sections.reshape(-1, 2)
    hull = shapely.convex_hull(shapely.MultiPoint(points))
    if hull.geom_type != "Polygon" or len(hull.exterior.coords) != 7:
        return None
    shell = np.asarray(shapely.orient_polygons(hull).exterior.coords[:-1])
    owners = {tuple(xy): i for i, xy in enumerate(points)}
    perimeter = tuple(owners[tuple(xy)] for xy in shell)
    edges = {
        frozenset(pair) for pair in zip(perimeter, np.roll(perimeter, -1), strict=True)
    }
    if any(frozenset((i, i + 1)) not in edges for i in (0, 2, 4)):
        return None
    centre = [hull.centroid.x, hull.centroid.y]
    faces = np.c_[perimeter, np.roll(perimeter, -1), np.full(6, 6)]
    return np.vstack((points, centre)), faces, perimeter


def _constraints(points, faces, basis, roof_limit, depth, grade):
    sides = points[faces[:, 1:]] - points[faces[:, :1]]
    orientation = np.linalg.det(sides)
    if np.min(abs(orientation)) < 1e-8 or np.any(orientation * orientation[0] <= 0):
        return None
    selected, xy, cap = roof_limit(points, faces)
    if not len(xy):
        return None
    owners = faces[selected]
    weights = triangle_weights(points[owners], xy)
    cover = (basis[owners] * weights[:, :, None]).sum(axis=1)
    grad = np.linalg.solve(sides, basis[faces[:, 1:]] - basis[faces[:, :1]])
    angles = np.arange(8) * np.pi / 4
    directions = np.c_[np.cos(angles), np.sin(angles)]
    inclines = (directions @ grad).reshape(-1, basis.shape[1])
    # The eight inequalities form an inscribed octagon in the grade disk.
    return np.vstack((cover, inclines)), np.r_[
        cap - depth, np.full(len(inclines), grade * np.cos(np.pi / 8))
    ]


def fit_confluence(stems, outlet, inverts, width, depth, grade, fall, roof_limit):
    spans = np.linalg.norm(stems.mean(axis=2)[:, 1] - stems.mean(axis=2)[:, 0], axis=1)
    identity = np.eye(6)
    scale = float(np.hypot(1, grade))
    pipe_faces = profile_triangles(2, width=2)
    for setback in width * np.array([1.25, 1.5, 2, 2.5, 3]):
        if np.any(spans - setback < width):
            break
        progress = 1 - setback / spans
        cuts = np.round(
            stems[:, 0] + progress[:, None, None] * (stems[:, 1] - stems[:, 0]), 6
        )
        ports = np.concatenate((cuts, outlet[None]))
        chamber = _chamber(ports)
        if chamber is None:
            continue
        points, faces, perimeter = chamber
        segments = np.stack((stems[:, 0], cuts), axis=1)
        panels = (
            (segments[0].reshape(-1, 2), pipe_faces, identity[[0, 0, 2, 2]]),
            (segments[1].reshape(-1, 2), pipe_faces, identity[[1, 1, 3, 3]]),
            (points, faces, identity[[2, 2, 3, 3, 5, 5, 4]]),
        )
        bounds = [
            _constraints(*panel, roof_limit, scale * depth, grade) for panel in panels
        ]
        if any(bound is None for bound in bounds):
            continue
        a, b = zip(*bounds, strict=True)
        middle = inverts[:, 0] + progress * (inverts[:, 1] - inverts[:, 0])
        target = np.r_[
            inverts[:, 0],
            middle,
            (middle.sum() + inverts[:, 1].sum()) / 4,
            inverts[:, 1].min(),
        ]
        centres = np.vstack(
            (
                segments[:, 0].mean(axis=1),
                cuts.mean(axis=1),
                points[-1],
                outlet.mean(axis=0),
            )
        )
        upstream, downstream = [0, 1, 2, 3, 4], [2, 3, 4, 4, 5]
        a = np.vstack((*a, identity[downstream] - identity[upstream]))
        b = np.r_[
            *b, -fall * np.linalg.norm(centres[downstream] - centres[upstream], axis=1)
        ]
        limits = [(z - depth, z) for z in target[:2]] + [(None, None)] * 4
        result = linprog(
            np.r_[np.zeros(6), np.ones(6)],
            A_ub=np.vstack(
                (
                    np.c_[a, np.zeros_like(a)],
                    np.c_[identity, -identity],
                    np.c_[-identity, -identity],
                )
            ),
            b_ub=np.r_[b, target, -target],
            bounds=limits + [(0, None)] * 6,
            method="highs",
        )
        if result.success and np.max(a @ result.x[:6] - b) <= 1e-6:
            z = result.x[:6]
            return ConfluenceFit(
                Mesh(np.c_[points, z[[2, 2, 3, 3, 5, 5, 4]]], faces),
                perimeter,
                segments,
                z,
                scale,
            )
    return None
