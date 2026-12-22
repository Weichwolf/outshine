"""Conservative occlusion probes for remote fitted wheel tracks."""

import numpy as np

from outshine.geometry.mesh_buffers import grouped_rows
from outshine.terrain.ground_surface import terrain_triangles


def near_clip_bounds(camera, wide, rear, mirrors):
    """Bound the near rectangle of every direct and reflected projection."""
    matrices = [camera, wide, rear, *(camera @ plane.mirror() for plane in mirrors)]
    corners = np.array([[x, y, -1., 1.] for x in (-1, 1) for y in (-1, 1)])
    bounds = []
    for matrix in matrices:
        if matrix is not None:
            world = corners @ np.linalg.inv(matrix).T
            xyz = world[:, :3] / world[:, 3:]
            bounds.append((xyz.min(axis=0), xyz.max(axis=0)))
    return bounds


def track_envelopes(vertices, faces):
    """Enclose fitted panels in padded prisms, using boxes for slivers."""
    if faces.shape[1] == 4:
        faces = terrain_triangles(faces)
    panels = np.asarray(vertices[faces], dtype=float)
    a, b, c = panels.transpose(1, 0, 2)
    normal = np.cross(b - a, c - a)
    area2 = np.linalg.norm(normal, axis=1)
    longest = np.linalg.norm(panels - np.roll(panels, 1, axis=1), axis=2).max(axis=1)
    # The centroid is one third of the minimum altitude from the closest
    # edge. Expand in the fitted plane and along its normal to cover both
    # snap rounding and float32 projection. Bound expansion on thin faces.
    margin = .005
    regular = area2 > 12 * margin * longest
    envelopes = np.empty((len(panels), 8, 3))
    triangles = panels[regular]
    scale = (3 * margin * longest[regular] / area2[regular])[:, None, None]
    triangles += scale * (triangles - triangles.mean(axis=1, keepdims=True))
    offset = normal[regular, None] * (margin / area2[regular])[:, None, None]
    # Repeat the last corner so both shapes share the same six quad faces.
    envelopes[regular, :4] = (triangles - offset)[:, [0, 1, 2, 2]]
    envelopes[regular, 4:] = (triangles + offset)[:, [0, 1, 2, 2]]
    slivers = panels[~regular]
    lo, hi = slivers.min(axis=1) - margin, slivers.max(axis=1) + margin
    corners = np.arange(8)[:, None] & [1, 2, 4]
    envelopes[~regular] = np.where(corners, hi[:, None], lo[:, None])
    return envelopes


def track_probe(vertices, faces, near_planes):
    """Return a closed query mesh or require full detail if the near clip reaches it."""
    boxes = track_envelopes(vertices, faces)
    lo, hi = boxes.min(axis=1), boxes.max(axis=1)
    # Clipping off the front of a probe would invalidate its depth bound.
    for lower, upper in near_planes:
        if ((hi >= lower) & (lo <= upper)).all(axis=1).any():
            return None
    sides = np.array([
        [0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1],
        [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3],
    ])
    indices = 8 * np.arange(len(boxes))[:, None, None] + sides
    return boxes.reshape(-1, 3), indices.reshape(-1, 4)


def track_groups(vertices, faces):
    """Keep distant parts of one fitted mesh from requesting wear for each other."""
    if len(faces) < 16:
        yield slice(None)
        return
    # Group by centre only. Each probe encloses its complete original faces,
    # including long triangles crossing cell boundaries. Limit to 8 x 8 queries.
    centres = vertices[faces, :2].mean(axis=1)
    origin = centres.min(axis=0)
    pitch = np.maximum(128., (centres.max(axis=0) - origin) / 8)
    x, y = np.minimum(((centres - origin) / pitch).astype(int), 7).T
    for _, rows in grouped_rows(x + 8 * y):
        yield rows
