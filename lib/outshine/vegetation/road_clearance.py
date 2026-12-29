"""Prune woody geometry in the clearance above fitted transport surfaces."""

from itertools import groupby, pairwise
from operator import itemgetter

import numpy as np
import shapely

from outshine.geometry.convex_clip import outside_convex
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import terrain_triangles


def _pairs(rows, columns):
    order = np.lexsort((columns, rows))
    for row, matches in groupby(
        zip(rows[order], columns[order], strict=True), key=itemgetter(0)
    ):
        yield row, np.fromiter((col for _, col in matches), dtype=int)


class RoadClearance:
    def __init__(self, surfaces, height, *, edge_overlap_m=0.0):
        self.triangles = np.concatenate(
            [
                np.asarray(vertices, dtype=float)[np.asarray(faces)]
                for vertices, faces in surfaces
            ]
        )
        a, b, c = self.triangles.transpose(1, 0, 2)
        vertical = np.cross(b - a, c - a)[:, 2]
        self.triangles = self.triangles[np.abs(vertical) > 1e-9]
        self.triangles[vertical[np.abs(vertical) > 1e-9] < 0] = self.triangles[
            vertical[np.abs(vertical) > 1e-9] < 0, ::-1
        ]
        self.plan = shapely.polygons(self.triangles[:, :, :2])
        self.index = shapely.STRtree(self.plan)
        low, high = (
            self.triangles[:, :, 2].min(axis=1),
            self.triangles[:, :, 2].max(axis=1),
        )
        self.low, self.high = low, high + height
        edges = np.roll(self.triangles, -1, axis=1) - self.triangles
        sides = np.stack(
            (-edges[:, :, 1], edges[:, :, 0], np.zeros(edges.shape[:2])), axis=2
        )
        sides /= np.linalg.norm(sides, axis=2, keepdims=True)
        floor = np.cross(edges[:, 0], -edges[:, 2])
        floor /= floor[:, 2:3].copy()
        self.normals = np.concatenate((sides, floor[:, None], -floor[:, None]), axis=1)
        base = -np.einsum("ij,ij->i", self.triangles[:, 0], floor)
        self.offsets = np.c_[
            edge_overlap_m - np.einsum("ijk,ijk->ij", self.triangles, sides),
            base,
            height - base,
        ]

    def prune(self, batches):
        for species, group, meshes, placements in batches:
            positions = [
                np.asarray(points) for points, _ in meshes.values() if len(points)
            ]
            if not positions or not len(placements):
                continue
            locations = np.asarray(placements)
            lo = np.min([p.min(axis=0) for p in positions], axis=0)
            hi = np.max([p.max(axis=0) for p in positions], axis=0)
            width = np.hypot(*np.maximum(abs(lo[:2]), abs(hi[:2]))) * locations[:, 4]
            x, y, z, _, scale = locations.T
            boxes = shapely.box(x - width, y - width, x + width, y + width)
            plant, road = self.index.query(boxes, "intersects")
            overlap = (z[plant] + lo[2] * scale[plant] < self.high[road]) & (
                z[plant] + hi[2] * scale[plant] > self.low[road]
            )
            unchanged = np.ones(len(locations), dtype=bool)
            for i, nearby in _pairs(plant[overlap], road[overlap]):
                revised = self._instance(meshes, locations[i], nearby)
                if revised is not meshes:
                    unchanged[i] = False
                    if revised:
                        yield species, group, revised, locations[i : i + 1]
            if unchanged.any():
                yield species, group, meshes, locations[unchanged]

    def _instance(self, meshes, placement, nearby):
        origin, angle, scale = placement[:3], placement[3], placement[4]
        c, s = np.cos(angle), np.sin(angle)
        rotate = np.array(((c, s, 0), (-s, c, 0), (0, 0, 1)))
        index = shapely.STRtree(self.plan[nearby])
        result = MeshBuffers()
        changed = False
        blends = getattr(meshes, "surface_blends", {})
        for material, (vertices, faces) in meshes.items():
            if not len(faces):
                continue
            vertices, faces = np.asarray(vertices), np.asarray(faces)
            triangles = terrain_triangles(faces) if faces.shape[1] == 4 else faces
            world = origin + (vertices @ rotate) * scale
            blend = np.asarray(blends[material]) if material in blends else None
            local = vertices if blend is None else np.column_stack((vertices, blend))
            remaining, cut = self._faces(np.c_[world, local], triangles, index, nearby)
            if cut:
                changed = True
                points = np.concatenate((local, *cut))
                result[material] = points[:, :3], remaining
                if blend is not None:
                    result.surface_blends[material] = (
                        points[:, 3] if blend.ndim == 1 else points[:, 3:]
                    )
            elif remaining is triangles:
                result[material] = vertices, faces
                if blend is not None:
                    result.surface_blends[material] = blend
            else:
                changed = True
                if len(remaining):
                    result[material] = vertices, remaining
                    if blend is not None:
                        result.surface_blends[material] = blend
        return result if changed else meshes

    def _faces(self, vertices, triangles, index, nearby):
        points = vertices[triangles, :3]
        lo, hi = points.min(axis=1), points.max(axis=1)
        low, high = shapely.total_bounds(index.geometries).reshape(2, 2)
        candidates = np.flatnonzero(
            (hi[:, :2] >= low).all(axis=1)
            & (lo[:, :2] <= high).all(axis=1)
            & (hi[:, 2] > self.low[nearby].min())
            & (lo[:, 2] < self.high[nearby].max())
        )
        boxes = shapely.box(
            lo[candidates, 0], lo[candidates, 1], hi[candidates, 0], hi[candidates, 1]
        )
        hits, road = index.query(boxes, "intersects")
        hits = candidates[hits]
        road = nearby[road]
        within = (lo[hits, 2] < self.high[road]) & (hi[hits, 2] > self.low[road])
        keep = np.ones(len(triangles), dtype=bool)
        clips, added = [], []
        offset = len(vertices)
        for face, obstacles in _pairs(hits[within], road[within]):
            original = vertices[triangles[face]]
            pieces = (original,)
            for obstacle in obstacles:
                pieces = tuple(
                    piece
                    for polygon in pieces
                    for piece in outside_convex(
                        polygon, self.normals[obstacle], self.offsets[obstacle]
                    )
                )
                if not pieces:
                    break
            if len(pieces) == 1 and pieces[0] is original:
                continue
            keep[face] = False
            for piece in pieces:
                clips.append(piece[:, 3:])
                added.extend(
                    (offset, a, b)
                    for a, b in pairwise(range(offset + 1, offset + len(piece)))
                )
                offset += len(piece)
        if clips:
            return np.vstack((triangles[keep], added)), clips
        return (triangles if keep.all() else triangles[keep]), ()
