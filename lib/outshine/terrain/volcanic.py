"""Exposed ground on mapped volcanic deposits."""

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter

from outshine.geometry.normals import vertex_normals
from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.water.shore_grade import smoothstep

from .native_tracks import DRY_ROAD_MATERIALS
from .open_trails import TRAIL_BLEND_TARGETS

SCORIA_FORM = "scoria"
BASALT_FORM = "basalt"
BASALT_BANK_FORM = "basalt bank"
BASALT_BANK = "jointed basalt"
BLOCK_LAVA_FORM = "block lava"
PAHOEHOE_FORM = "pahoehoe"
SLAB_LAVA_FORM = "weathered slab lava"
SCORIA_GROUND = "volcanic cinders"
SCORIA_TREAD = "compacted volcanic cinders"
BASALT_GROUND = "basaltic ground"
BASALT_TREAD = "compacted basaltic ground"
PAHOEHOE_GROUND = "pahoehoe lava crust"
VOLCANIC_GRAVEL_DETAIL = "volcanic gravel"
PAHOEHOE_DETAIL = "folded lava crust"
EXPOSED_VOLCANIC_COVER = (20, 30, 60)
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
BASALT_BANK_SURFACES = {
    name: f"{name} with jointed basalt"
    for name in ("ground", "grass", "meadow", "scrub", "bare rock")
}
BASALT_BANK_BASES = {mixed: name for name, mixed in BASALT_BANK_SURFACES.items()}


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
    mineral = np.isin(cover, EXPOSED_VOLCANIC_COVER)
    weights = {}
    for form in VOLCANIC_MATERIALS:
        indices = atlas.geology_forms.get(form, ())
        if form == BASALT_FORM:
            indices += atlas.geology_forms.get(BLOCK_LAVA_FORM, ())
        exposed = mineral & np.isin(units, indices)
        if exposed.any():
            weights[form] = gaussian_filter(exposed.astype("f4"), 1.2, mode="constant")
    return weights


def basalt_bank_weights(atlas, source, vertices, faces, coast, *, parent_height=None):
    """Expose mapped lava on steep, solved shore faces."""
    weights = np.zeros(len(vertices), dtype="f4")
    up = np.abs(vertex_normals(vertices, faces)[:, 2])
    slope = smoothstep(np.clip((0.95 - up) / 0.25, 0, 1))
    near = np.flatnonzero(slope > 0) if parent_height is None else np.arange(len(vertices))
    if not len(near):
        return weights
    xy = vertices[near, :2]
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    basalt = np.isin(
        atlas.geology_cells(lat, (lon + 180) % 360 - 180),
        atlas.geology_forms[BASALT_BANK_FORM],
    )
    near = near[basalt]
    sites = shapely.points(vertices[near, :2])
    matches, distance = coast.query_nearest(
        sites, max_distance=17.0, return_distance=True, all_matches=False
    )
    selected = near[matches[0]]
    if parent_height is not None and len(selected):
        xy = vertices[selected, :2]
        parent_z = parent_height(xy)
        changed = np.isfinite(parent_z) & (np.abs(parent_z - vertices[selected, 2]) > 0.012)
        samples = xy[changed, None] + 0.65 * np.array([[1, 0], [-1, 0], [0, 1], [0, -1]])
        heights = parent_height(samples.reshape(-1, 2)).reshape(-1, 4)
        valid = np.isfinite(heights).all(axis=1)
        grade = np.linalg.norm(heights[valid, ::2] - heights[valid, 1::2], axis=1) / 1.3
        upward = 1 / np.sqrt(1 + grade**2)
        inherited = smoothstep(np.clip((0.95 - upward) / 0.25, 0, 1))
        rows = selected[changed][valid]
        slope[rows] = np.maximum(slope[rows], inherited)
    bank = 1 - smoothstep(np.clip((distance - 4.0) / 13.0, 0, 1))
    weights[selected] = slope[selected] * bank
    return weights


def coherent_lava_footprint(atlas, source, radius, *, form=PAHOEHOE_FORM, unit=None, land_classes=None):
    """Return the observed crust cells in the local metric frame."""
    forms = atlas.geology_forms.get(form, ())
    if unit is not None:
        forms = tuple(index for index in forms if index == atlas.geology_indices.get(unit))
    if not forms:
        return shapely.GeometryCollection()
    origin = np.array([source.lon, source.lat])
    lower, upper = origin + np.array([[-radius], [radius]]) / source.metres
    west, east = np.floor((np.array([lower[0], upper[0]]) + 180) * CELLS_PER_DEGREE).astype(int)
    north, south = np.floor((90 - np.array([upper[1], lower[1]])) * CELLS_PER_DEGREE).astype(int)
    x, y = np.meshgrid(np.arange(west, east + 1), np.arange(north, south + 1))
    lon = (x + 0.5) / CELLS_PER_DEGREE - 180
    lat = 90 - (y + 0.5) / CELLS_PER_DEGREE
    longitude = (lon + 180) % 360 - 180
    selected = np.isin(atlas.geology_cells(lat, longitude), forms)
    if land_classes is not None and selected.any():
        land, _ = atlas.land_cells(lat[selected], longitude[selected])
        selected[selected] = np.isin(land, land_classes)
    lonlat = np.stack((lon, lat), axis=-1)
    lo = (lonlat[selected] - (0.5 / CELLS_PER_DEGREE) - origin) * source.metres
    hi = lo + source.metres / CELLS_PER_DEGREE
    return shapely.union_all(shapely.box(*lo.T, *hi.T), grid_size=1e-5)
