"""Subtract a vertically swept floor from other triangle surfaces."""

from collections import defaultdict
from itertools import chain

import numpy as np
import shapely


def clip_triangle_weights(planes, origin, edges):
    """Return the clipped triangle in coordinates along its two edges."""
    polygon = np.array([[0, 0], [1, 0], [0, 1]], dtype=float)
    normal, offset = planes[:, :3], planes[:, 3]
    projected = normal @ edges.T
    height = normal @ origin + offset
    for direction, start in zip(projected, height, strict=True):
        distances = polygon @ direction + start
        if distances.max() < -1e-9:
            return None
        if distances.min() >= -1e-9:
            continue
        clipped = []
        previous, before = polygon[-1], distances[-1]
        for point, after in zip(polygon, distances, strict=True):
            if before * after < 0:
                clipped.append(
                    previous + before / (before - after) * (point - previous)
                )
            if after >= 0:
                clipped.append(point)
            previous, before = point, after
        if len(clipped) < 3:
            return None
        polygon = np.asarray(clipped)
    return shapely.Polygon(polygon)


class ClearanceCut:
    def __init__(self, floor, clearance):
        self.index = shapely.STRtree(shapely.polygons(floor[:, :, :2]))
        self.z_min = floor[:, :, 2].min(axis=1)
        self.z_max = floor[:, :, 2].max(axis=1) + clearance
        corners = floor[:, 0]
        sides = np.roll(floor, -1, axis=1) - floor
        upward = np.cross(sides[:, 0], sides[:, 1])
        orientation = np.sign(upward[:, 2])
        upward *= orientation[:, None] / np.linalg.norm(upward, axis=1)[:, None]
        inward = np.stack((-sides[:, :, 1], sides[:, :, 0], sides[:, :, 0] * 0), axis=2)
        inward *= (
            orientation[:, None, None] / np.linalg.norm(inward, axis=2)[:, :, None]
        )
        side_offset = -np.einsum("ijk,ijk->ij", inward, floor)
        floor_offset = -np.einsum("ij,ij->i", upward, corners)
        self.planes = np.column_stack(
            (
                np.dstack((inward, side_offset)),
                np.c_[upward, floor_offset][:, None, :],
                np.c_[-upward, -floor_offset + clearance * upward[:, 2]][:, None, :],
            )
        )

    def _candidate_pairs(self, triangles):
        xy = triangles[:, :, :2]
        bounds = shapely.box(*np.c_[xy.min(axis=1), xy.max(axis=1)].T)
        face_ids, prism_ids = self.index.query(bounds)
        z = triangles[:, :, 2]
        possible = (z.max(axis=1)[face_ids] >= self.z_min[prism_ids]) & (
            z.min(axis=1)[face_ids] <= self.z_max[prism_ids]
        )
        face_ids, prism_ids = face_ids[possible], prism_ids[possible]
        # Bound scratch space when many consecutive vehicle poses overlap.
        batch = 16_384
        for start in range(0, len(face_ids), batch):
            faces = face_ids[start : start + batch]
            prisms = prism_ids[start : start + batch]
            planes = self.planes[prisms]
            projected = np.einsum("nvi,npi->nvp", triangles[faces], planes[:, :, :3])
            # Reject only if all three vertices lie outside the same plane.
            keep = (projected.max(axis=1) + planes[:, :, 3] >= -1e-9).all(axis=1)
            yield from zip(faces[keep], prisms[keep], strict=True)

    def _contacts(self, triangles):
        candidates = defaultdict(list)
        for face, prism in self._candidate_pairs(triangles):
            candidates[face].append(prism)
        for face, prisms in candidates.items():
            origin = triangles[face, 0]
            edges = triangles[face, 1:] - origin
            openings = [
                cut
                for prism in prisms
                if (cut := clip_triangle_weights(self.planes[prism], origin, edges))
                is not None
            ]
            if openings:
                yield face, origin, edges, openings

    def occupied_projections(self, triangles):
        """Project each convex face fragment inside the swept floor volume.

        Even a vertical face can close a passage. Preserve line projections
        and let the caller apply the contact tolerance before subtraction.
        """
        for _, origin, edges, openings in self._contacts(triangles):
            for fragment in openings:
                if fragment.area > 1e-10:
                    xy = origin[:2] + shapely.get_coordinates(fragment) @ edges[:, :2]
                    yield shapely.MultiPoint(xy).convex_hull

    def intersects_surface(self, vertices, faces):
        if not len(faces):
            return False
        triangles = np.asarray(vertices)[np.asarray(faces)]
        return any(
            opening.area > 1e-10
            for _, _, _, openings in self._contacts(triangles)
            for opening in openings
        )

    def subtract(self, vertices, faces):
        return self._subtract(vertices, faces, None)[:2]

    def _subtract(self, vertices, faces, sources):
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        if not len(faces):
            return vertices, faces, sources
        contacts = self._contacts(vertices[faces])
        first = next(contacts, None)
        if first is None:
            return vertices, faces, sources
        unit = shapely.Polygon(((0, 0), (1, 0), (0, 1)))
        keep = np.ones(len(faces), dtype=bool)
        fragments = []
        parents = []
        for face, origin, edges, openings in chain((first,), contacts):
            keep[face] = False
            area = unit.difference(
                shapely.union_all(openings, grid_size=1e-9), grid_size=1e-9
            )
            if not area.is_empty:
                triangles_2d = shapely.orient_polygons(
                    shapely.constrained_delaunay_triangles(area)
                )
                xy = shapely.get_coordinates(triangles_2d).reshape(-1, 4, 2)[:, :3]
                if sources is not None:
                    parents.extend([sources[face]] * len(xy))
                fragments.append(origin + xy.reshape(-1, 2) @ edges)
        if keep.all():
            return vertices, faces, sources
        original, kept = np.unique(faces[keep], return_inverse=True)
        if sources is not None:
            sources = sources[keep]
        if not fragments:
            return vertices[original], kept.reshape(-1, 3), sources
        # Adjacent prism cuts can leave a sliver on their common edge after
        # rounding in face coordinates. Test new fragments in metres.
        pieces = np.vstack(fragments).reshape(-1, 3, 3)
        sides = pieces - np.roll(pieces, 1, axis=1)
        base = np.linalg.norm(sides, axis=2).max(axis=1)
        twice_area = np.linalg.norm(np.cross(sides[:, 0], sides[:, 1]), axis=1)
        valid = twice_area > 1e-7 * base
        if sources is not None:
            sources = np.concatenate((sources, np.asarray(parents, dtype=int)[valid]))
        points = pieces[valid].reshape(-1, 3)
        new_faces = np.arange(len(original), len(original) + len(points)).reshape(-1, 3)
        return (
            np.vstack((vertices[original], points)),
            np.vstack((kept.reshape(-1, 3), new_faces)),
            sources,
        )


def cut_indexed_surface(vertices, faces, cuts):
    """Keep descendants contiguous and map old face boundaries to new ones."""
    vertices, faces = np.asarray(vertices), np.asarray(faces)
    parents = np.arange(len(faces))
    for cut in cuts:
        vertices, faces, parents = cut._subtract(vertices, faces, parents)
    order = parents.argsort(kind="stable")
    return vertices, faces[order], parents[order]
