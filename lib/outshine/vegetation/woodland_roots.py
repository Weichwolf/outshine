"""Fit exposed sections of shallow structural roots to the solved forest floor."""

import numpy as np
import shapely

from outshine.vegetation.tube_topology import InvalidTubeSurface
from outshine.vegetation.woodland_stem import stem_shell

EXPOSED_ROOT_FULL_M = 21.0
ROOTED_STEM_REACH_M = 32.0
MIN_STEM_RADIUS_M = 0.13


def root_mesh(domain, height, centre_xy, bearing, radius, reach, bend, detail):
    t = np.linspace(0, 1, max(8, int(np.ceil(reach / 0.14)) + 1))
    sideways = bearing[::-1] * [-1, 1]
    curve = bend * np.sin(1.27 * np.pi * t) * t
    xy = centre_xy + reach * t[:, None] * bearing + curve[:, None] * sideways
    direction = np.gradient(xy, axis=0)
    lateral = direction[:, ::-1] * [-1, 1]
    lateral /= np.linalg.norm(lateral, axis=1, keepdims=True)
    width = radius * (0.13 + 0.87 * (1 - t) ** 1.4)
    limits = lateral * width[:, None]
    boundary = shapely.Polygon(np.vstack((xy + limits, (xy - limits)[::-1])))
    if not domain.covers(boundary):
        return None

    floor = height(xy)
    if not np.isfinite(floor).all():
        return None
    descent = (floor[0] - floor[-1]) / reach
    exposure = np.clip(0.82 + 1.6 * descent, 0.30, 1.10)
    retreat = np.clip((t - 0.66) / 0.34, 0, 1)
    retreat = retreat**2 * (3 - 2 * retreat)
    relief = exposure * (0.28 + 0.66 * np.exp(-4 * t)) - 1.84 * retreat
    offset = width * (detail * relief - (1 - detail) * 1.75)
    angle = np.linspace(0, 2 * np.pi, 8, endpoint=False)
    sides = xy[:, None] + np.cos(angle)[None, :, None] * limits[:, None, :]
    grade = height(sides.reshape(-1, 2)).reshape(sides.shape[:2])
    if not np.isfinite(grade).all():
        return None
    # Keep the top curved and seat the lower half in the same surface.
    z = grade + offset[:, None] - 0.69 * width[:, None] * np.sin(angle)
    surface = np.concatenate((sides, z[..., None]), axis=-1)
    centre = np.column_stack((xy, floor + offset))
    tangent = np.gradient(centre, t, axis=0)
    tangent /= np.linalg.norm(tangent, axis=1, keepdims=True)
    try:
        return stem_shell(surface, t, centre, tangent)
    except InvalidTubeSurface:
        return None


def lateral_roots(stem, xy, radius, domain, height, distance, seed):
    if radius < MIN_STEM_RADIUS_M:
        return
    reach = ROOTED_STEM_REACH_M - EXPOSED_ROOT_FULL_M
    detail = float(np.clip((ROOTED_STEM_REACH_M - distance) / reach, 0, 1))
    detail = detail**2 * (3 - 2 * detail)
    rng = np.random.default_rng(seed ^ 0x14A59)
    if detail == 0 or rng.random() < 0.28:
        return

    # Closed rings store the buried collar as the first cap.
    vertices, faces = stem["vertices"], stem["faces"]
    collar = vertices[faces[faces[:, 0] == len(vertices) - 2, 1], :2] - xy
    radii = np.linalg.norm(collar, axis=1)
    directions = collar / radii[:, None]
    candidates = np.flatnonzero(
        (radii >= np.roll(radii, 1)) & (radii > np.roll(radii, -1))
    )
    ranked = candidates[np.argsort(-radii[candidates], kind="stable")]
    used = []
    count = rng.integers(1, 4)
    for index in ranked:
        bearing = directions[index]
        if any(bearing @ other > 0.59 for other in used):
            continue
        reach = radii[index] + radius * rng.uniform(2.6, 6.1)
        width = radius * rng.uniform(0.28, 0.45)
        bend = radius * rng.uniform(-1.05, 1.05)
        for fraction in (1.0, 0.72, 0.50):
            mesh = root_mesh(
                domain,
                height,
                xy,
                bearing,
                width,
                reach * fraction,
                bend * fraction,
                detail,
            )
            if mesh is not None:
                yield mesh["vertices"], mesh["faces"]
                used.append(bearing)
                break
        if len(used) >= count:
            break
