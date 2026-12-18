"""Place sedges and emergent reeds on natural ground next to solved water."""

import numpy as np
import shapely

from outshine.terrain.rock_support import rock_support
from outshine.vegetation.bank_graminoids import REED_FORMS, bank_form
from outshine.vegetation.plant_sites import (
    patch_density,
    scatter_mesh,
    site_rank,
    tile_sites,
)
from outshine.water.connected_water import OPEN_CHANNEL, STILL_WATER

BANK_REACH_M = 155.0
WET_MARGIN_M = 5.5


def freshwater(body):
    return (
        body.water_class in STILL_WATER | OPEN_CHANNEL
        and not body.intermittent
        and body.control is None
    )


def bank_plants(surfaces, source, shore, eye, seed, *, grass, exclusion=None):
    if not shore.contacts or grass <= 0:
        return
    centre = eye[:2]
    index, owners = shore.coast_segments
    nearby = index.query(
        shapely.Point(centre), predicate="dwithin", distance=BANK_REACH_M + WET_MARGIN_M
    )
    if not any(freshwater(shore.bodies[i]) for i in np.unique(owners[nearby])):
        return
    # Only sample the narrow strip along actual water contacts.
    strip = shapely.union_all(index.geometries[nearby]).buffer(WET_MARGIN_M + 0.2)
    sites = list(
        tile_sites(
            source,
            centre,
            BANK_REACH_M,
            seed ^ 589,
            density=6.8,
            cell_size=4,
            footprint=strip,
        )
    )
    if not sites:
        return
    xy = np.concatenate([points for points, _ in sites])
    marks = np.concatenate([values for _, values in sites])
    reserved = shapely.union_all(
        [
            shore.protection.footprint,
            exclusion,
            shore.revetments,
            *(body.footprint for body in shore.bodies),
        ]
    )
    support = rock_support(
        surfaces, centre, BANK_REACH_M + 2, reserved, sites=xy, site_radius_m=2.0,
    )
    if support is None:
        return
    height_at, domain = support
    shapely.prepare(domain)
    allowed = shapely.contains_xy(domain, *xy.T)
    xy, marks = xy[allowed], marks[allowed]
    matches, near_water = index.query_nearest(
        shapely.points(xy),
        max_distance=WET_MARGIN_M,
        all_matches=False,
        return_distance=True,
    )
    points, contacts = matches
    if not len(points):
        return
    xy, marks = xy[points], marks[points]
    lake = np.zeros(len(xy), dtype=bool)
    level = np.full(len(xy), np.nan)
    body_ids = owners[contacts]
    for i in np.unique(body_ids):
        use = body_ids == i
        body = shore.bodies[i]
        if not freshwater(body):
            continue
        level[use] = body.heights(source, xy[use])
        lake[use] = body.water_class in STILL_WATER
    height = height_at(xy)
    above_water = height - level
    anchors = np.column_stack((xy, height - 0.014))
    patches = patch_density(source, xy, seed ^ 7831)
    distance = np.linalg.norm(xy - centre, axis=1)
    fade = np.clip((BANK_REACH_M - distance) / 24, 0, 1)
    moisture = np.clip(1 - (near_water / WET_MARGIN_M) ** 2, 0, 1)
    moisture *= np.clip(1 - (above_water / 0.92) ** 2, 0, 1)
    active = (
        (above_water >= 0.012)
        & (above_water < 0.1 + 0.5 * near_water)
        & (marks[:, 2] < fade * grass * moisture * (0.24 + 0.67 * patches))
    )
    tall = lake & (patches > 0.54) & (near_water < 2.8) & (above_water < 0.61)
    if not active.any():
        return
    angles = 2 * np.pi * marks[active, 0]
    sizes = 0.70 + 0.52 * marks[active, 1] + 0.22 * patches[active]
    roots = anchors[active]
    forms = (site_rank(source, roots[:, :2], seed ^ 0xEC73) * REED_FORMS).astype(int)
    forms[~tall[active]] = -1
    detailed = distance[active] < 24 + 16 * site_rank(
        source, roots[:, :2], seed ^ 0xFE91
    )
    clearance = shapely.distance(domain.boundary, shapely.points(roots[:, :2]))
    for form in np.unique(forms):
        # Use the same clearance at both resolutions so the root cannot pop in or out.
        levels, radius = bank_form(int(form))
        group = (forms == form) & (clearance > sizes * radius)
        for meshes, use in zip(
            levels, (group & detailed, group & ~detailed), strict=True
        ):
            if use.any():
                for name, mesh in meshes.items():
                    yield name, *scatter_mesh(mesh, roots[use], angles[use], sizes[use])
