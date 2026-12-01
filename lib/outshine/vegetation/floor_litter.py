"""Fit curled broadleaf litter to the solved woodland floor and trail shoulder."""

from functools import cache

import numpy as np
import shapely

from outshine.materials.leaf_litter import FALLEN_LEAF_SURFACES
from outshine.terrain.ground_surface import (
    TRAIL_LITTER_REACH_M,
    indexed_surface_elevations,
)
from outshine.terrain.woodland_floor import (
    TROPICAL_MOIST_BROADLEAF_BIOME,
    trail_litter_weights,
)
from outshine.vegetation import Blade
from outshine.vegetation.landscape_cover import smooth_ramp
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.woodland_prior import TREE_COVER

LITTER_REACH_M = 15.0
FULL_LITTER_REACH_M = 9.0
MAX_LEAF_RADIUS_M = 0.105
TRAIL_LEAF_RANGE_M = (0.017, 0.042)
LEAF_FORMS = (
    (0.48, 0.39, 0.51, 0.39, -0.17),
    (0.38, 0.52, -0.36, 0.59, 0.31),
    (0.62, 0.44, 0.24, -0.30, 0.22),
    (0.53, 0.33, 0.80, 0.31, -0.37),
)


@cache
def curled_leaf(form):
    width, widest, bend, fold, twist = LEAF_FORMS[form]
    blade = Blade(
        length=1.0,
        width=width,
        widest=widest,
        lobes=4,
        lobe_depth=0.11,
        base_fill=0.04,
        bend=bend,
        fold=fold,
        twist=twist,
        petiole=0,
    ).mesh(4)
    points = blade["vertices"]
    points[:, 1] -= (points[:, 1].min() + points[:, 1].max()) / 2
    points[:, 2] = 0.68 * (points[:, 2] - points[:, 2].min())
    return points, blade["faces"]


def broadleaf_litter(cover, surfaces, woodland, eye, seed, *, trail_edges=None):
    """Generate near ground scatter over the fine-grained litter material."""
    if woodland is None or woodland.is_empty:
        return
    centre = eye[:2]
    reach = LITTER_REACH_M + MAX_LEAF_RADIUS_M
    lon, lat = cover.coordinates(np.array([centre - reach, centre + reach]))
    moist_regions = [
        int(key)
        for key, value in cover.atlas.manifest["ecoregions"].items()
        if int(value[1]) == TROPICAL_MOIST_BROADLEAF_BIOME
    ]
    if not moist_regions or not cover.atlas.contains_ecoregions(
        (lon[0], lat[0], lon[1], lat[1]), moist_regions
    ):
        return
    edge = trail_edges
    ground_names = ("forest floor",)
    sample_tread = None
    if (
        edge is not None
        and (
            tread := planting_surface(surfaces, centre, ("unpaved path",), reach=reach)
        )
        is not None
    ):
        sample_tread = indexed_surface_elevations(tread)
        ground_names += ("unpaved path",)
    ground = planting_surface(surfaces, centre, ground_names, reach=reach)
    if ground is None:
        return

    source = cover.source
    sample = indexed_surface_elevations(ground)
    for xy, marks in tile_sites(
        source,
        centre,
        LITTER_REACH_M,
        seed ^ 0x1A72,
        density=11,
        cell_size=2,
    ):
        land, regions = cover.land_cells(xy, include_wood=True)
        eligible = (land == TREE_COVER) & np.isin(regions, moist_regions)
        contact = shapely.intersects_xy(woodland, *xy.T).astype("f4")
        if sample_tread is not None:
            on_trail = np.isfinite(sample_tread(xy))
            points = xy[on_trail]
            weights = trail_litter_weights(edge, points, source, seed)
            outside_shoulder = shapely.distance(shapely.points(points), edge) > (
                TRAIL_LITTER_REACH_M - MAX_LEAF_RADIUS_M
            )
            weights[outside_shoulder] = 0
            contact[on_trail] = weights
        eligible &= contact > 0
        if cover.exclusion is not None:
            eligible &= ~shapely.dwithin(
                shapely.points(xy), cover.exclusion, MAX_LEAF_RADIUS_M
            )
        if not eligible.any():
            continue
        xy, marks = xy[eligible], marks[eligible]
        pockets = patch_density(source, xy, seed ^ 0xC692, scale=0.19)
        density = np.clip((pockets - 0.21) * 1.32, 0, 1) * contact[eligible]
        distance = np.linalg.norm(xy - centre, axis=1)
        fade = 1 - smooth_ramp(distance, FULL_LITTER_REACH_M, LITTER_REACH_M)
        rank = marks[:, 2]
        present = rank < density * fade
        # Let each blade disappear into the material layer at its own threshold.
        size = np.sqrt(
            (density[present] * fade[present] - rank[present])
            / (density[present] - rank[present])
        )
        yield from fitted_leaves(sample, xy[present], marks[present], size)


def rooted_trail_litter(source, surfaces, trails, roots, eye, seed, *, exclusion=None):
    """Collect small, partly decomposed leaves on dirt and over shallow roots."""
    near = 9.0
    centre = eye[:2]
    if not trails or not any(
        shapely.dwithin(trail.footprint, shapely.Point(centre), near)
        for trail in trails
    ):
        return
    footprint = shapely.union_all([trail.footprint for trail in trails])
    if exclusion is not None:
        footprint = footprint.difference(exclusion.buffer(TRAIL_LEAF_RANGE_M[1]))
    axes = shapely.union_all([trail.axis for trail in trails])
    forest = planting_surface(
        surfaces, centre, ("unpaved path", "forest floor"), reach=near
    )
    if forest is None:
        return
    vertices, triangles = zip(forest, *roots, strict=True)
    starts = np.cumsum([0, *map(len, vertices[:-1])])
    mesh = (
        np.concatenate(vertices),
        np.concatenate(
            [faces + start for faces, start in zip(triangles, starts, strict=True)]
        ),
    )
    sample = indexed_surface_elevations(mesh)
    for xy, marks in tile_sites(
        source,
        centre,
        near,
        seed ^ 0xAF52,
        density=156,
        cell_size=0.75,
        footprint=footprint,
    ):
        verge = shapely.distance(shapely.points(xy), axes)
        pockets = patch_density(source, xy, seed ^ 0xC6B2, scale=0.17)
        retained = 0.08 + 0.57 * smooth_ramp(verge, 0.21, 0.95)
        density = (0.14 + 0.86 * pockets) * retained
        fade = 1 - smooth_ramp(np.linalg.norm(xy - centre, axis=1), 4.0, near)
        rank = marks[:, 2]
        keep = rank < density * fade
        size = np.sqrt(
            (density[keep] * fade[keep] - rank[keep]) / (density[keep] - rank[keep])
        )
        yield from fitted_leaves(
            sample, xy[keep], marks[keep], size, leaf_range=TRAIL_LEAF_RANGE_M
        )


def fitted_leaves(sample, xy, marks, size, *, leaf_range=(0.052, 0.190)):
    forms = (marks[:, 0] * len(LEAF_FORMS)).astype(int)
    short, long = leaf_range
    sizes = np.mod(marks[:, 0] * len(LEAF_FORMS), 1) ** 1.3
    lengths = size * (short + (long - short) * sizes)
    tones = np.searchsorted((0.39, 0.77), np.mod(marks[:, 1] * 21, 1))
    for tone, name in enumerate(FALLEN_LEAF_SURFACES):
        batches = []
        for form in range(len(LEAF_FORMS)):
            keep = (forms == form) & (tones == tone)
            if not keep.any():
                continue
            template = curled_leaf(form)
            anchors = np.column_stack((xy[keep], np.zeros(keep.sum())))
            points, _ = scatter_mesh(
                template, anchors, 2 * np.pi * marks[keep, 1], lengths[keep]
            )
            floor = sample(points[:, :2]).reshape(len(anchors), -1)
            supported = np.isfinite(floor).all(axis=1)
            if not supported.any():
                continue
            points = points.reshape(-1, len(template[0]), 3)[supported]
            points[:, :, 2] += floor[supported] + 0.0015
            offsets = len(template[0]) * np.arange(len(points))
            triangles = template[1] + offsets[:, None, None]
            batches.append((points.reshape(-1, 3), triangles.reshape(-1, 3)))
        if batches:
            vertices, faces = zip(*batches, strict=True)
            offsets = np.cumsum([0, *map(len, vertices[:-1])])
            yield (
                name,
                np.concatenate(vertices),
                np.concatenate(
                    [
                        triangles + offset
                        for triangles, offset in zip(faces, offsets, strict=True)
                    ]
                ),
            )
