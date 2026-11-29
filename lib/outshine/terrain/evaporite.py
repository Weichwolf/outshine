"""Surface evidence for exposed evaporite-bearing sedimentary terrain."""

from scipy.ndimage import gaussian_filter

EVAPORITE_UNIT = "CHL-1M:OM1c"
EVAPORITE_GROUND = "evaporite sediment"
EVAPORITE_TREAD = "evaporite compacted sediment"
EVAPORITE_ROAD = "evaporite wheel track"
EVAPORITE_PATH = "evaporite footpath"
EVAPORITE_SURFACES = {
    name: f"{name} with evaporite sediment"
    for name in ("ground", "regional soil", "bare rock", "scree")
}
EVAPORITE_BLENDS = dict.fromkeys(EVAPORITE_SURFACES.values(), EVAPORITE_GROUND)


def evaporite_weights(atlas, source, points):
    lon, lat = (points / source.metres + [source.lon, source.lat]).transpose(2, 0, 1)
    unit = atlas.geology_cells(lat, lon) == atlas.geology_indices[EVAPORITE_UNIT]
    cover, _ = atlas.land_cells(lat, lon)
    # Bare cells select the mineral matrix. Bright efflorescence is procedural.
    exposed = unit & (cover == 60)
    return gaussian_filter(exposed.astype("f4"), 1.15, mode="constant")
