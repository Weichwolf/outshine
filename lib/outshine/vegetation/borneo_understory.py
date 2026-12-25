"""Broad-leaved herbs on the shaded floor of Borneo's lowland rain forests."""

from functools import cache

import numpy as np
import shapely
from scipy.spatial.transform import Rotation

from outshine.terrain.ground_surface import surface_elevations

from .axis_surface import axis_mesh
from .blade_surface import Blade
from .curve_frame import arc_frame
from .plant_sites import patch_density, scatter_mesh, tile_sites
from .understory import fern, low_cover_tuft

BORNEO_LOWLAND_RAIN_FORESTS = 219
SUNDA_SHELF_MANGROVES = 322
REACH_M = 27.0


def forest_evidence(cover, xy):
    lon, lat = cover.coordinates(xy)
    observed, region = cover.atlas.land_cells(lat, lon)
    return np.isin(region, (BORNEO_LOWLAND_RAIN_FORESTS, SUNDA_SHELF_MANGROVES)) & (observed == 10)


@cache
def aroid():
    vertices, faces, start = [], [], 0
    for index in range(5):
        azimuth = index * 2.399
        length = 0.43 + 0.10 * np.sin(index * 3.17 + 0.4)
        petiole_length = 0.42 + 0.11 * np.sin(index * 2.17 + 0.6)
        rise = Rotation.from_euler("ZX", (azimuth, 1.14 + 0.13 * np.cos(index)))
        petiole = axis_mesh(petiole_length, 0.10, 0.006, 0.003, 3, 5)
        tip = rise.apply(arc_frame(petiole_length, 0.10, 0, 1)[0])
        blade = Blade(
            length=length,
            width=0.66 * length,
            widest=0.38,
            lobes=1,
            base_fill=0.25,
            lobe_depth=0.08,
            bend=-0.46,
            fold=0.19,
            twist=0.13 * np.sin(index * 2.9),
            petiole=0,
        ).mesh(6, 2)
        tilt = Rotation.from_euler("ZX", (azimuth, 0.18 + 0.24 * np.sin(index * 1.7)))
        for part, points in (
            (petiole, rise.apply(petiole["vertices"])),
            (blade, tilt.apply(blade["vertices"]) + tip),
        ):
            vertices.append(points)
            faces.append(part["faces"] + start)
            start += len(points)
    return np.concatenate(vertices), np.concatenate(faces)


@cache
def broad_sedge():
    vertices, faces, start = [], [], 0
    for index in range(8):
        length = 0.40 + 0.13 * np.cos(index * 3.1)
        blade = Blade(
            length=length,
            width=length * 0.20,
            widest=0.47,
            lobes=0,
            lobe_depth=0,
            bend=-1.06,
            fold=0.17,
            petiole=0,
        ).mesh(5, 1)
        rotation = Rotation.from_euler(
            "ZX", (index * 2.399, 0.72 + 0.29 * np.sin(index * 1.9))
        )
        points = rotation.apply(blade["vertices"])
        vertices.append(points)
        faces.append(blade["faces"] + start)
        start += len(points)
    return np.concatenate(vertices), np.concatenate(faces)


def understory_batches(cover, mesh, domain, eye, seed, *, scatter=None):
    scatter = scatter or scatter_mesh
    if domain is None or domain.is_empty:
        return
    window = shapely.Point(eye[:2]).buffer(REACH_M + 1.6)
    domain = domain.intersection(window)
    sites = list(
        tile_sites(
            cover.source, eye[:2], REACH_M, seed ^ 0xD1A6, density=3.4, cell_size=4
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(cols) for cols in zip(*sites, strict=True))
    in_forest = shapely.contains_xy(domain, *xy.T) & forest_evidence(cover, xy)
    if not in_forest.any():
        return
    xy, marks = xy[in_forest], marks[in_forest]
    higher = patch_density(cover.source, xy, seed ^ 0x702B, scale=1.25)
    lower = patch_density(cover.source, xy, seed ^ 0x8D39, scale=0.55)
    fade = np.clip((REACH_M - np.linalg.norm(xy - eye[:2], axis=1)) / 9, 0, 1)
    planted = marks[:, 2] < fade * np.clip(0.08 + 0.90 * lower, 0, 1)
    xy, marks, higher, lower = (
        values[planted] for values in (xy, marks, higher, lower)
    )
    heights = surface_elevations(mesh, xy)
    clearance = shapely.distance(shapely.points(xy), domain.boundary)
    angles = marks[:, 0] * (2 * np.pi)
    forms = np.select((higher > 0.58, lower > 0.56, higher < 0.22), (0, 1, 2), 3)
    scale = (0.57 + 0.68 * marks[:, 1]) * np.where(forms == 3, 1.28, 1)
    for form, (name, template) in enumerate(
        (
            ("borneo aroid", aroid()),
            ("borneo forest sedge", broad_sedge()),
            ("woodland ferns", fern()),
            ("woodland low leaves", low_cover_tuft()),
        )
    ):
        reach = np.linalg.norm(template[0][:, :2], axis=1).max()
        uses = (forms == form) & np.isfinite(heights) & (clearance > reach * scale)
        if uses.any():
            roots = np.column_stack((xy[uses], heights[uses] - 0.006))
            yield name, *scatter(template, roots, angles[uses], scale[uses])
