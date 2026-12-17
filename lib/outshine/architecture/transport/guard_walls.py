"""Check lateral enclosure against the actual wall faces beside a walk."""

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces

EDGE_PROBE_M = 0.20
WALL_MATERIALS = ("wall", "street base", "foundation", "retaining wall", "glass")


def local_faces(mesh, bounds):
    vertices, faces = map(np.asarray, mesh)
    return vertices, faces[scan_window_faces(vertices, faces, bounds)]


def site_wall_probes(meshes, sites):
    bounds = shapely.total_bounds([s.footprint for s in sites]).reshape(2, 2)
    return wall_probes(meshes, bounds + np.array([[-EDGE_PROBE_M], [EDGE_PROBE_M]]))


def wall_probes(meshes, bounds):
    parts = [np.empty((0, 3, 3))]
    for name, mesh in meshes.items():
        if name.startswith(WALL_MATERIALS) and len(mesh[1]):
            vertices, faces = local_faces(mesh, bounds)
            parts.append(vertices[faces])
        elif name == "sidewalk" and len(mesh[1]):
            # Ground stair cuts also use the paving finish on vertical cheeks.
            vertices, faces = local_faces(mesh, bounds)
            panels = vertices[faces]
            normals = np.cross(panels[:, 1] - panels[:, 0], panels[:, 2] - panels[:, 0])
            parts.append(panels[np.abs(normals[:, 2]) < 1e-10])
    walls = np.concatenate(parts)
    xy = walls[:, :, :2]
    spans = shapely.box(*np.c_[xy.min(axis=1), xy.max(axis=1)].T)
    index = shapely.STRtree(spans)

    def blocks(edge, inward, level):
        start = edge + 0.03 * inward
        delta = -EDGE_PROBE_M * inward
        end = start + delta
        rays = shapely.box(*np.c_[np.minimum(start, end), np.maximum(start, end)].T)
        rows, faces = index.query(rays)
        direction = np.c_[delta[rows], np.zeros(len(rows))]
        base, middle, corner = walls[faces].transpose(1, 0, 2)
        u, v = middle - base, corner - base
        cross = np.cross(direction, v)
        det = np.einsum("ij,ij->i", u, cross)
        inv = np.divide(1.0, det, out=np.zeros_like(det), where=abs(det) > 1e-10)
        wall = np.ones(len(edge), dtype=bool)
        for height in (0.22, 0.85):
            up = np.c_[start[rows], level[rows] + height] - base
            across = np.cross(up, u)
            a = np.einsum("ij,ij->i", up, cross) * inv
            b = np.einsum("ij,ij->i", direction, across) * inv
            t = np.einsum("ij,ij->i", v, across) * inv
            hit = (inv != 0) & (a >= 0) & (b >= 0) & (a + b <= 1) & (t >= 0) & (t <= 1)
            solid = np.zeros(len(edge), dtype=bool)
            solid[rows[hit]] = True
            wall &= solid
        return wall

    return blocks


def _wall_samples(edges, inward, walls):
    delta = edges[:, 1] - edges[:, 0]
    lengths = np.linalg.norm(delta[:, :2], axis=1)
    counts = np.maximum(1, np.ceil(lengths / EDGE_PROBE_M).astype(int))
    rows = np.repeat(np.arange(len(counts)), counts)
    start = (
        np.arange(len(rows)) - np.repeat(counts.cumsum() - counts, counts)
    ) / counts[rows]
    t = start[:, None] + np.array([0.01, 0.5, 0.99]) / counts[rows, None]
    direction = inward[rows, :1] + t[..., None] * np.diff(inward, axis=1)[rows]
    direction /= np.maximum(np.linalg.norm(direction, axis=2, keepdims=True), 1e-10)
    points = edges[rows, :1] + t[..., None] * delta[rows, None]
    closed = walls(
        points[..., :2].reshape(-1, 2), direction.reshape(-1, 2), points[..., 2].ravel()
    )
    return rows, counts, start, closed.reshape(-1, 3).all(axis=1)


def enclosed_side(edges, inward, walls):
    directions = np.broadcast_to(inward, edges.shape[:2] + (2,))
    return _wall_samples(edges, directions, walls)[-1].all()


def wall_spans(edges, inward, walls):
    """Return only spans screened at both probe heights along the tread."""
    rows, counts, start, covered = _wall_samples(edges, inward, walls)
    delta = edges[:, 1] - edges[:, 0]
    if not covered.any():
        return shapely.Polygon()
    owners = rows[covered]
    ends = start[covered, None] + np.array([0, 1]) / counts[owners, None]
    runs = edges[owners, :1, :2] + ends[..., None] * delta[owners, None, :2]
    return shapely.union_all(shapely.linestrings(runs))
