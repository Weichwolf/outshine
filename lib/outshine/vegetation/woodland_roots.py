"""Fit exposed sections of shallow structural roots to the solved forest floor."""

from functools import partial

import numpy as np
import shapely

from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.open_cover import mesh_footprint
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.tube_topology import InvalidTubeSurface
from outshine.vegetation.woodland_stem import stem_shell

EXPOSED_ROOT_FULL_M = 21.0
ROOTED_STEM_REACH_M = 32.0
MIN_STEM_RADIUS_M = 0.13
TRAIL_ROOT_REACH_M = 6.2
TRAIL_ROOT_MAX_RELIEF_M = 0.074


def trail_root_axis(centre, end, bend, wear):
    length = np.linalg.norm(end - centre)
    t = np.linspace(0, 1, int(np.ceil(length / 0.075)) + 1)
    bearing = (end - centre) / length
    normal = bearing[::-1] * [-1, 1]
    xy = centre + (end - centre) * t[:, None]
    irregularity = wear(xy)
    sway = bend + 0.19 * (irregularity - 0.5)
    xy += (sway * np.sin(np.pi * t))[:, None] * normal
    return xy, t, irregularity


def trail_root_mesh(axis, radius, domain, height, trail, *, fork=False):
    xy, t, irregularity = axis
    tangent = np.gradient(xy, axis=0)
    lateral = tangent[:, ::-1] * [-1, 1]
    lateral /= np.linalg.norm(lateral, axis=1, keepdims=True)
    section = np.linspace(-1, 1, 9)
    swell = 0.78 + 0.49 * irregularity
    width = radius * swell * (0.29 + 0.71 * (1 - t) ** 0.72)
    sides = xy[:, None] + lateral[:, None] * (width[:, None] * section)[..., None]
    boundary = shapely.Polygon(np.vstack((sides[:, 0], sides[::-1, -1])))
    if not domain.covers(boundary):
        return None
    floor = height(sides.reshape(-1, 2)).reshape(sides.shape[:2])
    if not np.isfinite(floor).all():
        return None

    # Wear exposes the crown on the tread. Soil pockets bury intermittent
    # sections on the shoulder, and the root tip sinks back below the grade.
    exposure = trail.weight(xy)
    retreat = np.clip((1 - t) / 0.18, 0, 1)
    retreat = retreat**2 * (3 - 2 * retreat)
    uncover = np.clip(0.28 + 1.18 * irregularity, 0.49, 1)
    crest = width * (0.20 + 1.16 * exposure) * uncover
    crest = np.minimum(crest, TRAIL_ROOT_MAX_RELIEF_M) * retreat
    pockets = np.clip((0.55 - irregularity) / 0.38, 0, 1)
    burial = 0.043 * (1 - exposure) ** 2 * pockets + 0.009 * (1 - retreat)
    if fork:
        # Hide the first ring beneath its parent so the two crests join cleanly.
        blend = np.clip(t / 0.13, 0, 1)
        crest *= blend**2 * (3 - 2 * blend)
        burial += 0.009 * (1 - blend)
    relief = (crest[:, None] + 0.009) * (1 - section**2) ** 1.25
    relief -= (0.009 + burial)[:, None]
    points = np.concatenate((sides, (floor + relief)[..., None]), axis=2)
    ids = np.arange(points.shape[0] * len(section)).reshape(-1, len(section))
    a, b = ids[:-1, :-1], ids[1:, :-1]
    indices = np.stack((a, b, b + 1, a, b + 1, a + 1), axis=-1).reshape(-1, 3)
    soil = np.maximum(
        np.abs(section)[None, :] ** 1.3,
        0.10 + 0.53 * (1 - exposure[:, None]) + 0.32 * (1 - irregularity[:, None]),
    )
    return (points.reshape(-1, 3), indices), soil.ravel().astype("f4")


def exposed_trail_roots(source, trail, support, anchors, radii, ranks, exclusion=None):
    """Drape supported woody ridges from existing stems across an observed path."""
    domain = mesh_footprint(support).buffer(0.002).buffer(-0.002)
    if exclusion is not None:
        domain = domain.difference(exclusion)
    height = indexed_surface_elevations(support)
    wear = partial(patch_density, source, seed=0x4F91, scale=0.065)
    observed = trail.footprint
    for xy, stem_radius, rank in zip(anchors, radii, ranks, strict=True):
        point = shapely.Point(xy)
        projection = trail.axis.project(point)
        direction = 1 if rank < 0.5 else -1
        offsets = direction * (0.85 + 0.95 * rank), -direction * (2.1 + 2.2 * rank)
        for offset in offsets:
            station = trail.axis.interpolate(
                np.clip(projection + offset, 0, trail.axis.length)
            )
            if not observed.covers(station):
                continue
            centre = np.array(station.coords[0])
            across = centre - xy
            distance = np.linalg.norm(across)
            if not (0.5 <= distance <= TRAIL_ROOT_REACH_M):
                continue
            end = centre + across / distance * (0.82 + 0.58 * rank)
            bend = np.sign(offset) * (0.15 + 0.29 * rank)
            radius = np.clip(stem_radius * (0.58 + 0.27 * rank), 0.055, 0.18)
            main = trail_root_axis(xy, end, bend, wear)
            mesh = trail_root_mesh(main, radius, domain, height, trail)
            if mesh is None:
                continue
            yield mesh
            line, fraction, _ = main
            junction = np.searchsorted(fraction, 0.48 + 0.18 * rank)
            outward = (across / distance)[::-1] * [-1, 1]
            divergence = np.sign(offset) * (0.54 + 0.55 * rank)
            fork_end = end - 0.20 * across / distance + divergence * outward
            side = trail_root_axis(line[junction], fork_end, -0.43 * bend, wear)
            fork = trail_root_mesh(
                side, radius * 0.51, domain, height, trail, fork=True
            )
            if fork is not None:
                yield fork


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


def lateral_roots(
    stem, xy, radius, domain, height, distance, seed, *, minimum_radius_m=MIN_STEM_RADIUS_M,
):
    if radius < minimum_radius_m:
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
