"""Compose photo-constrained coastal palms and shrubs on the solved shore."""

from dataclasses import dataclass
from types import SimpleNamespace

import numpy as np
import shapely

from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.observed_woody import ObservedPlant, rooted_woody_batches
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.cocos import nucifera
from outshine.vegetation.plants.scaevola import taccada

REACH_M = 194.0
SUPPORT_MATERIALS = (*SOIL_MATERIALS, "scrub", "sand")
PALM_STRAND = "western-indian-ocean-palm-strand"
SHRUB_STRAND = "western-indian-ocean-scrub-strand"
PALMS = ObservedPlant(
    nucifera.TAXON_ID,
    nucifera.PROFILE,
    frozenset((PALM_STRAND,)),
    nucifera.coconut_palm,
    REACH_M,
    3.8,
    0.105,
    2.8,
    42.0,
    0xC0C05,
    scale=(0.71, 1.21),
    burial_m=0.0,
)
SHRUBS = ObservedPlant(
    taccada.TAXON_ID,
    taccada.PROFILE,
    frozenset((SHRUB_STRAND,)),
    taccada.beach_naupaka,
    REACH_M,
    1.18,
    1.9,
    0.63,
    29.0,
    0x5CA3A,
    scale=(0.70, 1.24),
)


@dataclass(frozen=True, slots=True)
class StrandPlanting:
    batches: tuple
    replaced_woodland: shapely.Geometry


def strand_sites(source, plant, support, eye, seed):
    reach = plant.reach + 2 * plant.spacing
    sites = list(
        tile_sites(
            source,
            eye,
            reach,
            seed ^ plant.salt,
            density=plant.candidates_m2,
            cell_size=plant.spacing * 2.2,
            footprint=support,
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*sites, strict=True))
    field = patch_density(source, xy, seed ^ plant.salt, scale=plant.patch_m)
    density = 0.22 + 0.77 * field**1.10
    keep = marks[:, 2] < density
    return xy[keep], marks[keep], reach


def coastal_strand(atlas, source, surfaces, eye, seed, water, exclusion):
    if atlas is None:
        return None
    reach = (REACH_M + 12) / source.metres
    origin = np.array([source.lon, source.lat])
    centre = origin + eye / source.metres
    extent = shapely.box(*(centre - reach), *(centre + reach))
    areas = {
        name: shapely.transform(area, lambda xy: (xy - origin) * source.metres)
        for name, area in atlas.coastal_strands(extent)
    }
    if not areas:
        return None
    reserve = [body.footprint.buffer(1.25, quad_segs=2) for body in water]
    if exclusion is not None:
        reserve.append(exclusion)
    reserve.extend(
        geometry for layer, geometry, _ in source.features if layer == "building"
    )
    reserved = shapely.union_all(reserve)
    cover = SimpleNamespace(exclusion=reserved)
    replaced, batches = [], []
    for plant, name in ((PALMS, PALM_STRAND), (SHRUBS, SHRUB_STRAND)):
        if name not in areas or plant.taxon not in atlas.species.records:
            continue
        domain = areas[name].difference(reserved)
        palm = plant is PALMS
        sites = strand_sites(source, plant, domain, eye, seed)
        if sites is None:
            continue
        xy, marks, halo = sites
        layer = tuple(
            rooted_woody_batches(
                cover,
                plant,
                surfaces,
                eye,
                halo,
                xy,
                marks,
                habitat=domain,
                materials=SUPPORT_MATERIALS,
                overhang=palm,
                minimum_fit=None if palm else 0.61,
            )
        )
        batches.extend(layer)
        if palm and layer:
            roots = np.concatenate([instances[:, :2] for *_, instances in layer])
            replaced.extend(shapely.buffer(shapely.points(roots), 2.8, quad_segs=3))
    # The observed low fringe has no tall generic trunks. Keep the inland forest.
    if SHRUB_STRAND in areas:
        replaced.append(areas[SHRUB_STRAND])
    if PALM_STRAND in areas:
        replaced.append(reserved.intersection(areas[PALM_STRAND]))
    return StrandPlanting(tuple(batches), shapely.union_all(replaced))
