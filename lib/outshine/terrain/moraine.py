"""Dry glacial till on a mapped deposit and its fitted surface."""

import numpy as np
import shapely

from .mapped_scree import SCREE_MARGIN_M, mineral_deposit

MORAINE_PROFILE = "glacial-till"
MORAINE_CLAST = "moraine clast"
MORAINE_GRAVEL = "moraine gravel"
MORAINE_SURFACES = {
    name: f"{name} with moraine gravel"
    for name in ("ground", "regional soil", "grass", "meadow", "scrub", "scree", "bare rock")
}
MORAINE_BLENDS = dict.fromkeys(MORAINE_SURFACES.values(), MORAINE_GRAVEL)


def mapped_moraine(atlas, source, domain, seed, *, water_plan, sand=None):
    records = getattr(atlas, "moraine_deposits", None)
    if records is None:
        return None
    window = domain.buffer(SCREE_MARGIN_M)
    bounds = np.asarray(window.bounds).reshape(2, 2) / source.metres + [source.lon, source.lat]
    geographic = shapely.box(*bounds.ravel())
    polygons = [
        shapely.transform(area, lambda xy: source.metric(*xy.T))
        for profile, area in records(geographic)
        if profile == MORAINE_PROFILE and area.intersects(geographic)
    ]
    if not polygons:
        return None
    footprint = shapely.union_all(polygons)
    apron = footprint.buffer(SCREE_MARGIN_M)
    excluded = [body.footprint for body in water_plan if body.footprint.intersects(apron)]
    excluded.extend(
        geometry for layer, geometry, tags in source.features
        if layer == "landcover" and tags.get("class") == "ice"
    )
    return mineral_deposit(
        footprint, [*excluded, sand], (), source, seed,
    )
