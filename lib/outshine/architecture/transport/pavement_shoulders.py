"""Blend existing ground into the rim of a new pedestrian link."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_indices import sequential_faces
from outshine.geometry.triangle_projection import project_groups
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    cut_terrain,
    replace_terrain_patch,
)

from .pavement_junction_fit import JUNCTION_BUDGET
from .retaining_contacts import pavement_retaining_contacts
from .road_grades import SHOULDER_GRADE
from .surface import _orient_surface, _sorted_boundary


def _blend_heights(walk, points, perimeter):
    edges = walk.vertices[
        _sorted_boundary(_orient_surface(walk.vertices, walk.triangles))
    ]
    index = shapely.STRtree(shapely.linestrings(edges[:, :, :2]))
    xy, rows = np.unique(points[:, :2], axis=0, return_inverse=True)
    samples = shapely.points(xy)
    first, last = edges[index.nearest(samples)].transpose(1, 0, 2)
    direction = last[:, :2] - first[:, :2]
    t = np.sum((xy - first[:, :2]) * direction, axis=1) / np.sum(direction**2, axis=1)
    rim = first + np.clip(t, 0, 1)[:, None] * (last - first)
    inner = np.linalg.norm(xy - rim[:, :2], axis=1)
    outer = shapely.distance(samples, perimeter)
    weight = outer / np.maximum(outer + inner, CONTACT_TOLERANCE_M)
    weight[inner <= 2 * CONTACT_TOLERANCE_M] = 1
    # At a facade the available run can vanish. Keep the remaining step
    # on the wall instead of pulling a narrow strip of soil upright.
    change = weight[rows] * (rim[rows, 2] - points[:, 2])
    limit = outer[rows] * SHOULDER_GRADE
    points[:, 2] += np.clip(change, -limit, limit)


def fit_walk_shoulders(walk, area, local, surfaces):
    """Keep the original material boundaries and extrapolate only within the verge."""
    core = shapely.union_all(shapely.polygons(walk.vertices[walk.triangles, :2]))
    if not area.covers(core):
        area = area.union(core)
    verge = area.difference(core)
    if verge.is_empty:
        return None
    layers = {}
    for name in (*SOIL_MATERIALS, *PAVED_WALK_MATERIALS):
        vertices, faces = local[name]
        nearby = scan_window_faces(vertices, faces, area.bounds)
        if len(nearby) or name == "sidewalk":
            layers[name] = vertices, faces[nearby]
    counts = [len(f) for _, f in layers.values()]
    if not 0 < sum(counts) <= JUNCTION_BUDGET.max_faces:
        return None
    panels = np.concatenate([v[f] for v, f in layers.values()])
    cells = shapely.intersection(shapely.polygons(panels[:, :, :2]), verge)
    bands = dict(zip(layers, project_groups(cells, panels, counts), strict=True))
    points = np.concatenate([v for v, _ in bands.values()])
    if not 0 < len(points) <= 3 * JUNCTION_BUDGET.max_faces:
        return None
    _blend_heights(walk, points, area.boundary)

    # Seat the rim against the graded ground before cutting out the walk.
    # The cut can retriangulate narrow contacts at the ends of the verge.
    ground = [points]
    for name, (v, f) in local.items():
        if name in layers:
            v, f = cut_terrain(*layers[name], verge)
        ground.append(v[f].reshape(-1, 3))
    xyz = np.concatenate(ground)
    walls = pavement_retaining_contacts(
        walk,
        Mesh(xyz, sequential_faces(len(xyz) // 3)),
        core.boundary.buffer(2 * CONTACT_TOLERANCE_M),
    )
    if walls is None:
        return None

    patches = {}
    for name, (vertices, faces) in bands.items():
        patch, points = points[: len(vertices)], points[len(vertices) :]
        if name == "sidewalk":
            faces = np.vstack((faces, walk.triangles + len(patch)))
            patch = np.vstack((patch, walk.vertices))
        patches[name] = (
            replace_terrain_patch(*surfaces[name], patch, faces, footprint=area)
            if len(faces)
            else cut_terrain(*surfaces[name], area)
        )
    return patches, walls, area
