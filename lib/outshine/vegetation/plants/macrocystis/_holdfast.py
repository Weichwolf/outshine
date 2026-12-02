"""Rock-conforming branching haptera for the conical giant kelp holdfast."""

import numpy as np

from outshine.vegetation.spine_frames import unit
from outshine.vegetation.waterline_plants import tube, tube_cross_section, tube_indices

HOLDFAST = "giant kelp holdfast"


def haptera_tubes(mesh, paths, radii):
    sides = 5
    rings = paths.shape[1]
    tangent = unit(np.gradient(paths, axis=1))
    lateral = unit(np.cross([0, 0, 1], tangent))
    normal = np.cross(tangent, lateral)
    u, v = tube_cross_section(sides)[:, :2].T
    section = lateral[:, :, None] * u[:, None] + normal[:, :, None] * v[:, None]
    vertices = paths[:, :, None] + radii[:, :, None, None] * section
    starts = rings * sides * np.arange(len(paths))
    faces = tube_indices(rings, sides)[None] + starts[:, None, None]
    mesh.add(HOLDFAST, vertices.reshape(-1, 3), faces.reshape(-1, 3))


def haptera_forks(mesh, paths, widths, azimuth, bottom):
    # Fork partway down the primary arm and sink the growing tip into the rock.
    join = paths[:, 2]
    forward = paths[:, 0, :2] - join[:, :2]
    beside = forward[:, ::-1] * [-1, 1]
    side = np.sin(azimuth)
    reach = (0.65 + 0.28 * np.abs(side))[:, None] * forward
    spread = (0.38 + 0.25 * np.abs(side)) * np.where(side < 0, -1, 1)
    t = np.linspace(0, 1, 4)
    shape = reach[:, None] * t[:, None] + (
        beside[:, None] * spread[:, None, None] * t[:, None] ** 1.35
    )
    xy = join[:, None, :2] + shape
    bed = bottom(xy.reshape(-1, 2)).reshape(xy.shape[:2])
    keep = np.isfinite(bed).all(axis=1)
    if keep.any():
        bed, xy, join = bed[keep], xy[keep], join[keep]
        depth = 0.004
        z = bed + (join[:, 2, None] - bed[:, :1] + depth) * (1 - t) ** 1.6 - depth
        radii = widths[keep, None] * np.array([0.010, 0.008, 0.005, 0.0026])
        haptera_tubes(mesh, np.dstack((xy, z)), radii)


def draw_holdfast(mesh, xy, floor, rng, bottom, *, diameter_m=None):
    crown_rise = rng.uniform(0.075, 0.15)
    crown = np.array([*xy, floor + crown_rise])
    count = rng.integers(15, 25)
    phase = rng.uniform(0, 2 * np.pi) + np.arange(count) * 2.39996
    phase += rng.uniform(-0.52, 0.52, count)
    t = np.linspace(0, 1, 6)
    outer = rng.uniform(0.11, 0.35, (count, 1))
    inner = rng.uniform(0.017, 0.055, (count, 1))
    scale = 1.0
    if diameter_m is not None:
        low, high = diameter_m
        span = low + (high - low) * (crown_rise - 0.075) / 0.075
        scale = span / (2 * outer.max())
    radius = scale * (inner + (outer - inner) * (1 - t) ** 1.22)
    twist = rng.uniform(-1.56, 1.56, (count, 1))
    angle = phase[:, None] + twist * t + 0.29 * np.sin(np.pi * t + phase[:, None])
    lateral = xy + radius[..., None] * np.stack((np.cos(angle), np.sin(angle)), axis=-1)
    terrain = bottom(lateral.reshape(-1, 2)).reshape(count, -1)
    valid = np.isfinite(terrain).all(axis=1)
    paths, widths = [], []
    for path, elevations in zip(lateral[valid], terrain[valid], strict=True):
        lift = rng.uniform(0.012, 0.040) * np.sin(np.pi * t) - 0.006
        height = elevations + lift
        height += (crown[2] + rng.uniform(-0.022, 0.015) - height[-1]) * t ** 3
        paths.append(np.column_stack((path, height)))
        widths.append(rng.uniform(0.7, 1.3) * np.sqrt(scale))
    if paths:
        paths, widths = np.asarray(paths), np.asarray(widths)
        primary_radii = widths[:, None] * np.array([0.003, 0.008, 0.013, 0.016, 0.018, 0.018])
        haptera_tubes(mesh, paths, primary_radii)
        # Vary which arms fork based on their existing growth directions.
        azimuth = phase[valid]
        forked = np.cos(azimuth * 2.0 + twist[valid, 0]) < 0.66
        if forked.any():
            haptera_forks(mesh, paths[forked], widths[forked], azimuth[forked], bottom)
    collar = np.broadcast_to(crown, (6, 3)).copy()
    collar[:, 2] = np.linspace(floor - 0.006, crown[2] + 0.005, len(collar))
    width = np.array([0.049, 0.063, 0.064, 0.055, 0.046, 0.044])
    width[:4] *= min(1.0, 0.5 + 0.65 * scale)
    tube(mesh, HOLDFAST, collar, width, sides=6)
    return crown
