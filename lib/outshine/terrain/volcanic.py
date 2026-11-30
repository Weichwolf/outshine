"""Exposed ground on mapped volcanic deposits."""

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.vegetation.atlas import CELLS_PER_DEGREE

from .native_tracks import DRY_ROAD_MATERIALS
from .open_trails import TRAIL_BLEND_TARGETS

SCORIA_FORM = "scoria"
BASALT_FORM = "basalt"
BLOCK_LAVA_FORM = "block lava"
PAHOEHOE_FORM = "pahoehoe"
SCORIA_GROUND = "volcanic cinders"
SCORIA_TREAD = "compacted volcanic cinders"
BASALT_GROUND = "basaltic ground"
BASALT_TREAD = "compacted basaltic ground"
PAHOEHOE_GROUND = "pahoehoe lava crust"
VOLCANIC_GRAVEL_DETAIL = "volcanic gravel"
PAHOEHOE_DETAIL = "folded lava crust"
VOLCANIC_PATHS = (
    "unpaved path",
    *TRAIL_BLEND_TARGETS,
    "sonoran footpath",
    "mojave footpath",
)
VOLCANIC_TRACKS = tuple(DRY_ROAD_MATERIALS.values())
VOLCANIC_MATERIALS = {
    SCORIA_FORM: (SCORIA_GROUND, SCORIA_TREAD),
    BASALT_FORM: (BASALT_GROUND, BASALT_TREAD),
    PAHOEHOE_FORM: (PAHOEHOE_GROUND, PAHOEHOE_GROUND),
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


def coherent_lava_footprint(atlas, source, radius):
    """Return the observed crust cells in the local metric frame."""
    forms = atlas.geology_forms.get(PAHOEHOE_FORM, ())
    if not forms:
        return shapely.GeometryCollection()
    origin = np.array([source.lon, source.lat])
    lower, upper = origin + np.array([[-radius], [radius]]) / source.metres
    west, east = np.floor((np.array([lower[0], upper[0]]) + 180) * CELLS_PER_DEGREE).astype(int)
    north, south = np.floor((90 - np.array([upper[1], lower[1]])) * CELLS_PER_DEGREE).astype(int)
    x, y = np.meshgrid(np.arange(west, east + 1), np.arange(north, south + 1))
    lon = (x + 0.5) / CELLS_PER_DEGREE - 180
    lat = 90 - (y + 0.5) / CELLS_PER_DEGREE
    selected = np.isin(atlas.geology_cells(lat, (lon + 180) % 360 - 180), forms)
    lonlat = np.stack((lon, lat), axis=-1)
    lo = (lonlat[selected] - (0.5 / CELLS_PER_DEGREE) - origin) * source.metres
    hi = lo + source.metres / CELLS_PER_DEGREE
    return shapely.union_all(shapely.box(*lo.T, *hi.T), grid_size=1e-5)
