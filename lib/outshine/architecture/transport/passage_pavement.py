"""Lay out grade-constrained pavement triangles with conforming terrain ends."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import (
    face_height,
    surface_overlay,
    triangle_weights,
)
from outshine.terrain.ground_surface import terrain_triangles

MAXIMUM_GRADE = 0.08
MINIMUM_END_CROSSFALL_REACH_M = 6.0
PROFILE_REACH_M = 55


def section_grade_bounds(station, panels, gains, biases, *, grade=MAXIMUM_GRADE):
    distance = np.diff(station)
    factor = gains * distance[panels]
    varying = abs(factor) > 1e-12
    if np.any(abs(biases[~varying]) > grade):
        return None
    lower, upper = face_difference_bounds(len(distance), panels, factor, biases, grade)
    return np.column_stack((np.maximum(lower, -grade), np.minimum(upper, grade)))


def face_difference_bounds(count, panels, gains, biases, grade=MAXIMUM_GRADE):
    """Intersect |gain * difference + bias| <= grade per panel for varying rows.

    Leave near-constant rows to the caller. A negative gain reverses the bounds.
    """
    varying = abs(gains) > 1e-12
    scale, offset = gains[varying], biases[varying]
    a = (-grade - offset) / scale
    b = (grade - offset) / scale
    lower = np.full(count, -np.inf)
    upper = np.full(count, np.inf)
    np.maximum.at(lower, panels[varying], np.minimum(a, b))
    np.minimum.at(upper, panels[varying], np.maximum(a, b))
    return lower, upper


@dataclass(frozen=True)
class PavementProfile:
    points: np.ndarray
    triangles: np.ndarray
    sections: np.ndarray
    offsets: np.ndarray
    prior: np.ndarray

    def offset_bounds(self):
        low, high = np.zeros(len(self.prior)), np.zeros(len(self.prior))
        np.minimum.at(low, self.sections, self.offsets)
        np.maximum.at(high, self.sections, self.offsets)
        return low, high

    def longitudinal_grade_terms(self, route):
        ids = self.sections[self.triangles]
        panels = ids.min(axis=1)
        centres = route.sections.mean(axis=1)
        forward = np.diff(centres, axis=0)
        forward /= np.linalg.norm(forward, axis=1)[:, None]
        xy = self.points[self.triangles]
        edges = xy[:, 1:] - xy[:, :1]
        projection = np.linalg.solve(
            edges.transpose(0, 2, 1), forward[panels, :, None]
        )[..., 0]
        station_delta = ids[:, 1:] - ids[:, :1]
        offsets = self.offsets[self.triangles]
        gain = (projection * station_delta).sum(axis=1)
        bias = (projection * (offsets[:, 1:] - offsets[:, :1])).sum(axis=1)
        return panels, gain, bias

    def clearance_terms(self, floors, ceilings):
        surface = Mesh(np.c_[self.points, np.zeros(len(self.points))], self.triangles)
        for constraints, sign in ((floors, -1), (ceilings, 1)):
            for other, domain, clearance in constraints:
                xy, first, second = surface_overlay(surface, other, domain)
                if not len(xy):
                    continue
                corners = self.triangles[first]
                weights = triangle_weights(self.points[corners], xy)
                offset = (weights * self.offsets[corners]).sum(axis=1)
                remaining = face_height(other, second, xy) - offset
                yield (
                    self.sections[corners],
                    sign * weights,
                    sign * remaining - clearance,
                )


class GroundSections:
    def __init__(self, vertices, quads, terrain, junctions):
        self.terrain = terrain
        self.lattice_origin = vertices[0, :2]
        self.patches = [
            SurfaceSampler(j.mesh, xy_tolerance_m=2e-6, height_tolerance_m=3e-6)
            for j in junctions
        ]
        triangles = [vertices[terrain_triangles(quads), :2]]
        triangles.extend(j.mesh.vertices[j.mesh.triangles, :2] for j in junctions)
        borders = shapely.boundary(shapely.polygons(np.concatenate(triangles)))
        self.edges = shapely.STRtree(borders)

    def heights(self, points):
        heights = self.terrain(points)
        for patch in self.patches:
            z = patch.sample(points).points_enu_m[:, 2]
            found = np.isfinite(z)
            heights[found] = z[found]
        return heights

    def end_breaks(self, a, b):
        edge = shapely.LineString([a, b])
        borders = self.edges.geometries[self.edges.query(edge, predicate="intersects")]
        xy = shapely.get_coordinates(shapely.intersection(edge, borders))
        axis = b - a
        length = np.linalg.norm(axis)
        along = np.sort(((xy - a) @ axis) / length)
        along = along[(along > 2e-6) & (along < length - 2e-6)]
        keep = np.diff(along, prepend=-np.inf) > 2e-6
        return along[keep] / length

    def breaks_in(self, footprint):
        borders = self.edges.geometries[
            self.edges.query(footprint, predicate="intersects")
        ]
        parts = shapely.get_parts(shapely.intersection(footprint, borders))
        return parts[shapely.get_type_id(parts) == 1]


def profile_vertices(sections, fractions=(0.0, 0.5, 1.0)):
    cross = sections[:, 1] - sections[:, 0]
    return sections[:, :1] + cross[:, None, :] * np.asarray(fractions)[None, :, None]


def profile_triangles(count, width=3):
    cells = (np.arange(count - 1)[:, None] * width + np.arange(width - 1)).ravel()
    return (cells[:, None] + [0, 1, width + 1, 0, width + 1, width]).reshape(-1, 3)


def section_strip(sections, lateral, height):
    delta = sections[:, 1:] - sections[:, :1]
    xy = sections[:, :1] + delta * np.asarray(lateral)[..., None]
    z = np.broadcast_to(height, xy.shape[:2])
    return np.dstack((xy, z)).reshape(-1, 3), profile_triangles(len(xy), xy.shape[1])


def pavement_ground_cells(pavement, terrain):
    panels = shapely.polygons(pavement.points[pavement.triangles])
    face, ground = terrain.query(panels, "intersects")
    return face, ground, shapely.intersection(panels[face], terrain.geometries[ground])


def pavement_ground_overlay(pavement, terrain):
    face, ground, cells = pavement_ground_cells(pavement, terrain)
    points, owner = shapely.get_coordinates(cells, return_index=True)
    corners = pavement.triangles[face[owner]]
    weights = triangle_weights(pavement.points[corners], points)
    return corners, ground[owner], points, weights


def endpoint_crossfall(route, heights, centre):
    offsets = np.zeros_like(heights)
    stair_ends = {contact.end for contact in route.stair_contacts}
    for side, distance in enumerate((route.station, route.station[-1] - route.station)):
        if side in stair_ends:
            continue
        end = (0, -1)[side]
        edge_offsets = heights[end] - heights[end, centre]
        reach = min(
            route.station[-1],
            max(
                MINIMUM_END_CROSSFALL_REACH_M,
                3 * abs(edge_offsets).max() / MAXIMUM_GRADE,
            ),
        )
        blend = np.clip(1 - distance / reach, 0, 1)
        offsets += (blend * blend * (3 - 2 * blend))[:, None] * edge_offsets
    for contact in route.stair_contacts:
        offsets[contact.sections] = 0.0
    return offsets


def sample_profile(route, ground, *, start_height=None, edge_profiles=(None, None)):
    fixed = np.array([0.0, 0.5, 1.0])
    stair_ends = {contact.end for contact in route.stair_contacts}
    planar_ends = stair_ends if start_height is None else stair_ends | {0}
    breaks, contacts = [np.empty(0)], {}
    ends = zip(route.sections[[0, -1]], edge_profiles, strict=True)
    for side, (section, profile) in enumerate(ends):
        if profile is not None:
            if side in planar_ends:
                raise ValueError("Multiple height constraints at a passage end")
            xyz = shapely.get_coordinates(profile, include_z=True)
            delta = section[1] - section[0]
            fraction = (xyz[:, :2] - section[0]) @ delta / (delta @ delta)
            aligned = section[0] + fraction[:, None] * delta
            if (
                len(xyz) < 2
                or not np.isfinite(xyz).all()
                or not np.allclose(xyz[:, :2], aligned, rtol=0, atol=2e-6)
                or not np.allclose(xyz[[0, -1], :2], section, rtol=0, atol=2e-6)
                or np.any(np.diff(fraction) <= 0)
            ):
                raise ValueError(
                    "A passage end needs one continuous full-width profile"
                )
            breaks.append(fraction[1:-1])
            contacts[(0, -1)[side]] = fraction, xyz[:, 2]
        elif side not in planar_ends:
            breaks.append(ground.end_breaks(*section))
    extra = np.sort(np.concatenate(breaks))
    spacing = 2e-6
    extra = extra[np.min(abs(extra[:, None] - fixed), axis=1) > spacing]
    extra = extra[np.diff(extra, prepend=-np.inf) > spacing]
    fractions = np.sort(np.r_[fixed, extra])
    centre = np.searchsorted(fractions, 0.5)
    grid = profile_vertices(route.sections, fractions)
    count, width = grid.shape[:2]
    points = grid.reshape(-1, 2)
    heights = ground.heights(points).reshape(count, width).copy()
    if start_height is not None:
        heights[0] = start_height(grid[0])
    for end, (at, z) in contacts.items():
        heights[end] = np.interp(fractions, at, z)
    offsets = endpoint_crossfall(route, heights, centre)
    return PavementProfile(
        points,
        profile_triangles(count, width),
        np.repeat(np.arange(count), width),
        offsets.ravel(),
        heights[:, centre],
    )
