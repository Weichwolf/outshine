"""Fit scattered fallen twigs and branch fragments to a wooded floor."""

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.cypress_litter import DAMP_TWIG, WEATHERED_TWIG
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import planting_surface, rooted_open_sites
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.waterline_plants import tube

TWIG_REACH_M = 43.0


def fallen_branches(cover, surfaces, eye, seed, *, eligible, materials):
    sites = list(
        tile_sites(
            cover.source,
            eye[:2],
            TWIG_REACH_M,
            seed ^ 0xD72B,
            density=0.46,
            cell_size=4,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    selected = eligible(xy)
    if not selected.any():
        return
    xy, marks = xy[selected], marks[selected]
    patches = patch_density(cover.source, xy, seed ^ 0xFC58, scale=2.2)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    fade = 1.0 - smooth_ramp(distance, 20.0, TWIG_REACH_M)
    present = marks[:, 2] < (0.18 + 0.55 * patches**1.5) * fade
    rooted = rooted_open_sites(
        cover,
        surfaces,
        eye[:2],
        TWIG_REACH_M,
        xy[present],
        marks[present],
        materials=materials,
    )
    if rooted is None:
        return
    xy, marks, _, clearance = rooted
    length = 0.12 + 1.31 * np.mod(17 * marks[:, 0], 1) ** 2.4
    fits = clearance > 0.73 * length + 0.05
    if not fits.any():
        return
    xy, marks, length = xy[fits], marks[fits], length[fits]
    ground = planting_surface(surfaces, eye[:2], materials, reach=TWIG_REACH_M + 4)
    sample = indexed_surface_elevations(ground)
    angle = 2 * np.pi * marks[:, 1]
    main, front, radius = twig_axes(sample, xy, angle, length, marks)
    supported = np.isfinite(main).all(axis=(1, 2))
    pale = np.mod(11 * marks[:, 0], 1) < 0.46
    branches = MeshBuffers()
    for colour, phase in ((WEATHERED_TWIG, pale), (DAMP_TWIG, ~pale)):
        group = phase & supported
        if not group.any():
            continue
        twig_tubes(branches, colour, main[group], radius[group], front[group])
        fork = group & (length > 0.40) & (np.mod(23 * marks[:, 1], 1) > 0.48)
        add_forks(
            branches, colour, sample, main[fork], angle[fork], length[fork], marks[fork]
        )
    for name, (vertices, faces) in branches.items():
        yield name, np.asarray(vertices), np.asarray(faces)


def twig_axes(sample, xy, angle, length, marks):
    stations = np.linspace(0.0, 1.0, 8)
    front = np.column_stack((np.cos(angle), np.sin(angle)))
    across = np.column_stack((-front[:, 1], front[:, 0]))
    bend = (np.mod(13 * marks[:, 1], 1) - 0.5) * 0.36
    longitudinal = length[:, None] * (stations - 0.5)
    lateral = length[:, None] * bend[:, None] * np.sin(stations * 2 * np.pi)
    contact = (
        xy[:, None, :]
        + longitudinal[..., None] * front[:, None, :]
        + lateral[..., None] * across[:, None, :]
    )
    floor = sample(contact.reshape(-1, 2)).reshape(contact.shape[:2])
    profile = (1.0 - stations) ** 0.8 * 0.85 + 0.15
    radius = (0.003 + 0.026 * length[:, None]) * profile
    radius *= 1 + 0.12 * np.sin(13 * stations + angle[:, None])
    arch = length[:, None] * 0.043 * np.sin(np.pi * stations) ** 2
    height = floor + radius * 0.79 + arch
    return np.concatenate((contact, height[..., None]), axis=2), front, radius


def add_forks(meshes, colour, sample, main, angle, length, marks):
    if not len(main):
        return
    bearing = angle + np.where(marks[:, 1] < 0.5, -1, 1) * (0.54 + 0.81 * marks[:, 0])
    length = length * (0.23 + 0.11 * marks[:, 1])
    front = np.column_stack((np.cos(bearing), np.sin(bearing)))
    roots = main[:, 4]
    centre = roots[:, :2] + 0.5 * length[:, None] * front
    axes, front, radius = twig_axes(sample, centre, bearing, length, marks)
    valid = np.isfinite(axes).all(axis=(1, 2))
    axes[:, 0] = roots
    twig_tubes(meshes, colour, axes[valid], radius[valid], front[valid])


def twig_tubes(meshes, material, axes, radius, front):
    if not len(axes):
        return
    count, rings = axes.shape[:2]
    across = np.column_stack((-front[:, 1], front[:, 0], np.zeros(count)))
    lateral = np.repeat(across, rings, axis=0)
    links = np.arange(count * rings - 1) % rings < rings - 1
    tube(
        meshes,
        material,
        axes.reshape(-1, 3),
        radius.ravel(),
        sides=6,
        lateral=lateral,
        links=links,
    )
