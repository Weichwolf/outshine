"""Exposed ground on mapped volcanic deposits."""

import numpy as np
from scipy.ndimage import gaussian_filter

from .native_tracks import DRY_ROAD_MATERIALS
from .open_trails import OPEN_SOIL_FOOTPATH

SCORIA_FORM = "scoria"
BASALT_FORM = "basalt"
BLOCK_LAVA_FORM = "block lava"
SCORIA_GROUND = "volcanic cinders"
SCORIA_TREAD = "compacted volcanic cinders"
BASALT_GROUND = "basaltic ground"
BASALT_TREAD = "compacted basaltic ground"
VOLCANIC_GRAVEL_DETAIL = "volcanic gravel"
VOLCANIC_PATHS = (
    "unpaved path",
    OPEN_SOIL_FOOTPATH,
    "sonoran footpath",
    "mojave footpath",
)
VOLCANIC_TRACKS = tuple(DRY_ROAD_MATERIALS.values())
VOLCANIC_MATERIALS = {
    SCORIA_FORM: (SCORIA_GROUND, SCORIA_TREAD),
    BASALT_FORM: (BASALT_GROUND, BASALT_TREAD),
}
VOLCANIC_FORMS = frozenset((*VOLCANIC_MATERIALS, BLOCK_LAVA_FORM))
VOLCANIC_SURFACES = {
    form: {
        name: f"{name} with {ground}"
        for name in (
            "ground",
            "grass",
            "meadow",
            "scrub",
            "regional soil",
            "bare rock",
            "scree",
            "sidewalk",
            *(soil for soil in DRY_ROAD_MATERIALS if soil != "ground"),
            *VOLCANIC_TRACKS,
            *VOLCANIC_PATHS,
        )
    }
    for form, (ground, _) in VOLCANIC_MATERIALS.items()
}
VOLCANIC_BASES = {
    mixed: base
    for surfaces in VOLCANIC_SURFACES.values()
    for base, mixed in surfaces.items()
}
VOLCANIC_BASE_MATERIALS = frozenset(VOLCANIC_BASES.values())
VOLCANIC_BLENDS = {
    mixed: tread if base in VOLCANIC_PATHS else ground
    for form, (ground, tread) in VOLCANIC_MATERIALS.items()
    for base, mixed in VOLCANIC_SURFACES[form].items()
}
VOLCANIC_TRACK_BLENDS = frozenset(
    surfaces[name]
    for surfaces in VOLCANIC_SURFACES.values()
    for name in VOLCANIC_TRACKS
)


def volcanic_near(atlas, source, radius):
    indices = [
        index for form in VOLCANIC_FORMS for index in atlas.geology_forms.get(form, ())
    ]
    if not indices:
        return False
    axis = np.arange(-radius, radius + 1, 8)
    lon = source.lon + axis[None, :] / source.metres[0]
    lat = source.lat + axis[:, None] / source.metres[1]
    return np.isin(atlas.geology_cells(*np.broadcast_arrays(lat, lon)), indices).any()


def volcanic_weights(atlas, source, points):
    lon, lat = (points / source.metres + [source.lon, source.lat]).transpose(2, 0, 1)
    units = atlas.geology_cells(lat, lon)
    cover, _ = atlas.land_cells(lat, lon)
    mineral = np.isin(cover, (20, 30, 60))
    weights = {}
    for form in VOLCANIC_MATERIALS:
        indices = atlas.geology_forms.get(form, ())
        if form == BASALT_FORM:
            indices += atlas.geology_forms.get(BLOCK_LAVA_FORM, ())
        exposed = mineral & np.isin(units, indices)
        if exposed.any():
            weights[form] = gaussian_filter(exposed.astype("f4"), 1.2, mode="constant")
    return weights
