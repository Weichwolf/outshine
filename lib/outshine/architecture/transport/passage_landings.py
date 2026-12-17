"""Tie branch paving to the level terminal pad of a folded walk."""

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import cut_terrain


def landing_profile(side, passages):
    previous, end = np.asarray(side.course.coords[-2:])
    axis = end - previous
    axis /= np.linalg.norm(axis)
    frame = np.stack((axis, axis[::-1] * [-1, 1]))
    half = side.width_m / 2
    pad = shapely.Polygon(
        end + half * np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) @ frame
    )
    vertices = side.floor.vertices
    z = vertices[np.argmin(np.linalg.norm(vertices[:, :2] - end, axis=1)), 2]
    # Continue the landing only towards crossing arms. Leave drainage
    # on the low side open beneath the approach.
    arms = [
        shapely.LineString([end + half * (pt - end) / np.linalg.norm(pt - end), pt])
        for passage in passages
        for segment in shapely.get_segments(passage.route)
        if segment.boundary.dwithin(shapely.Point(end), CONTACT_TOLERANCE_M)
        for pt in segment.coords
        if np.linalg.norm(np.subtract(pt, end)) > half
        and abs((pt - end) @ axis) < 0.5 * np.linalg.norm(pt - end)
    ]
    return pad, side.width_m, z, shapely.union_all(arms)


def tie_paving(vertices, faces, pad, reach, z, arms, footprint):
    """Keep the original grade on the outside and share the whole pad edge."""
    outer = pad.buffer(reach, join_style="mitre")
    local = faces[scan_window_faces(vertices, faces, outer.bounds)]
    if not len(local):
        return vertices, faces
    original = vertices[local]
    panels = shapely.polygons(original[:, :, :2])
    patches = []
    border = outer.difference(pad)
    # Split before transferring heights. A later cut through a narrow
    # triangle would interpolate across two different slopes.
    for part in (pad, border.intersection(footprint), border.difference(footprint)):
        points, _ = project_triangles(shapely.intersection(panels, part), original)
        patches.append(points)
    new = np.vstack(patches)
    xy = shapely.points(new[:, :2])
    weights = np.clip(1 - shapely.distance(xy, pad) / reach, 0, 1)
    delta = z - new[:, 2]
    if arms.is_empty:
        delta = np.minimum(0, delta)
    else:
        distance = shapely.distance(xy, arms)
        delta = np.minimum(0, delta) + np.maximum(0, delta) * np.clip(
            2 - 2 * distance / reach, 0, 1
        )
    new[:, 2] += weights * delta
    kept, indices = cut_terrain(vertices, faces, outer)
    return np.vstack((kept, new)), np.vstack(
        (indices, len(kept) + np.arange(len(new)).reshape(-1, 3))
    )
