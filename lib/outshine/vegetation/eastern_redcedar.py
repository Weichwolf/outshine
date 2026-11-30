"""Place eastern redcedar using the mapped limestone woodland."""

REDCEDAR_WOODLAND = ("STRI-VMI:7124", "STRI-VMI:7124x")


def redcedar_sites(atlas, source, xy, rank):
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    observations, _ = atlas.observed_cells(lat, lon)
    wooded = atlas.observation_mask(observations, REDCEDAR_WOODLAND)
    return wooded & (rank < 0.82)
