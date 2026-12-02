"""Mangrove stands rooted in mapped coastal habitat and solved ground."""

from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants._mangrove import GENERIC_FORMS, root_guides
from outshine.vegetation.plants._mangrove import (
    mangrove_crown as regional_crown,
)
from outshine.vegetation.plants._mangrove import (
    mangrove_geometry as crown_geometry,
)
from outshine.vegetation.plants._mangrove import (
    mangrove_roots as anchored_roots,
)
from outshine.vegetation.plants.avicennia import alba, germinans, marina
from outshine.vegetation.plants.rhizophora import apiculata, mangle, mucronata
from outshine.vegetation.woodland_prior import atlas_cover_regions, coherent_cover
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.water.connected_water import is_open_waterway

BAHAMIAN_ANTILLEAN_MANGROVES = 612
MANGROVE_PROFILE = "Mangrove"
MANGROVE_MARGIN = "mangrove margin"
MANGROVE_GROUND = (*SOIL_MATERIALS, "wetland", "scrub", "sand")
MANGROVE_RECIPES = (mangle, germinans, apiculata, alba, marina)
GENERIC_START = 2 * len(MANGROVE_RECIPES)
MUCRONATA_START = GENERIC_START + len(GENERIC_FORMS)
MANGROVE_FORMS = (
    tuple(form for recipe in MANGROVE_RECIPES for form in recipe.FORMS)
    + GENERIC_FORMS
    + mucronata.FORMS
)
MANGROVE_HEIGHT = tuple(form.height for form in MANGROVE_FORMS)
MANGROVE_SPACING_M = 1.95
FORM_SPACING_M = np.array((MANGROVE_SPACING_M,) * MUCRONATA_START + mucronata.SPACING_M)
MANGROVE_REACH_M = 480
STILT_RECRUITS_PER_M2 = 0.90
STILT_CLOSED_SPACING = 0.70
OPEN_CHANNEL_STEM_MARGIN_M = 1.5
BARK = (mangle.BARK, germinans.BARK)
LEAVES = (mangle.FOLIAGE, germinans.FOLIAGE)


def mangrove_coordinates(source, xy):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    return lat, (lon + 180) % 360 - 180


def mangrove_footprint(atlas, source):
    def mangrove_cells(latitude, longitude):
        return atlas.mangrove_cells(latitude, longitude)[0]

    return atlas_cover_regions(atlas, source, MANGROVE_REACH_M, "worldcover", mangrove_cells)


def stilt_thicket_footprint(atlas, source, reach):
    if mucronata.TAXON_ID not in atlas.species.records:
        return shapely.Polygon()

    def thickets(latitude, longitude):
        mapped, _ = atlas.mangrove_cells(latitude, longitude)
        return (
            coherent_cover(mapped)
            & atlas.native_mask(latitude, longitude, mucronata.TAXON_ID)
            & ~atlas.native_mask(latitude, longitude, apiculata.TAXON_ID)
        )

    return atlas_cover_regions(atlas, source, reach, "worldcover", thickets)


def mangrove_mask(atlas, source, xy):
    return atlas.mangrove_cells(*mangrove_coordinates(source, xy))[0]


def mangrove_margin(atlas, source, xy):
    offsets = np.array(((0, 0), (3.6, 0), (-3.6, 0), (0, 3.6), (0, -3.6)))
    points = (xy[:, None, :] + offsets).reshape(-1, 2)
    return mangrove_mask(atlas, source, points).reshape(-1, 5) @ [
        0.36,
        0.16,
        0.16,
        0.16,
        0.16,
    ]


def mangrove_reservations(features, extent, fitted_water=(), observed_water=()):
    blocked, shores = [], []
    for layer, geometry, tags in features:
        if layer == "water":
            if tags.get("class") == "ocean":
                part = shapely.make_valid(geometry).intersection(extent)
                if not part.is_empty:
                    shores.append(part)
            blocked.append(shapely.make_valid(geometry).intersection(extent))
        elif layer == "waterway" and is_open_waterway(tags) and extent.intersects(geometry):
            blocked.append(geometry.buffer(OPEN_CHANNEL_STEM_MARGIN_M).intersection(extent))
        elif layer == "building":
            blocked.append(
                shapely.make_valid(geometry).buffer(0.4).intersection(extent)
            )
        elif layer == "transportation" and tags.get("brunnel") != "tunnel":
            if (width := at_grade_width(tags)) is not None:
                blocked.append(route_area(geometry, width).intersection(extent))
            elif tags.get("brunnel") == "bridge":
                blocked.append(geometry.buffer(1.4).intersection(extent))
        elif layer == "landcover" and tags.get("subclass") == "pitch":
            blocked.append(shapely.make_valid(geometry).intersection(extent))
    blocked.extend(
        footprint.intersection(extent)
        for footprint in (*observed_water, *(body.footprint for body in fitted_water))
        if footprint.intersects(extent)
    )
    return shapely.union_all(blocked), shapely.union_all(shores)


def mangrove_sites(
    atlas, source, features, reach, seed, receipts, *, fitted_water=(), observed_water=(),
):
    reach = min(reach, MANGROVE_REACH_M)
    halo = reach + MANGROVE_SPACING_M
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x5D8F,
            density=0.16,
            cell_size=12,
            receipts=receipts,
        )
    )
    thickets = stilt_thicket_footprint(atlas, source, halo)
    if not thickets.is_empty:
        shapely.prepare(thickets)
        candidates.extend(
            tile_sites(
                source, np.zeros(2), np.sqrt(2) * halo, seed ^ 0xB6CA,
                density=STILT_RECRUITS_PER_M2, cell_size=12, receipts=receipts,
                footprint=thickets,
            )
        )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    relevant = np.all(np.abs(xy) < halo, axis=1)
    xy, marks = xy[relevant], marks[relevant]
    relevant, regions = atlas.mangrove_cells(*mangrove_coordinates(source, xy))
    xy, marks = xy[relevant], marks[relevant]
    if not len(xy):
        return xy, marks
    extent = shapely.box(-halo - 16, -halo - 16, halo + 16, halo + 16)
    blocked, sea = mangrove_reservations(features, extent, fitted_water, observed_water)
    points = shapely.points(xy)
    wet = (
        np.exp(-shapely.distance(points, sea) / 50)
        if not sea.is_empty
        else np.zeros(len(xy))
    )
    patch = patch_density(source, xy, seed ^ 0xFBD9, scale=10)
    scale = (0.68 + 0.37 * marks[:, 2]) * (0.85 + 0.24 * patch)
    form = mangrove_forms(atlas, source, xy, marks, regions[relevant], wet)
    forms, indices = np.unique(form, return_inverse=True)
    extent_by_form = np.array([mangrove_reach(index) for index in forms])
    clearance = extent_by_form[indices] * scale + 0.12
    dense = shapely.contains_xy(thickets, *xy.T)
    establishment = np.where(dense, 0.80 + 0.20 * patch, 0.40 + 0.60 * patch**1.25)
    keep = (marks[:, 2] < establishment) & ~shapely.dwithin(
        blocked, points, clearance
    )
    xy, marks = xy[keep], marks[keep]
    form, scale, dense = form[keep], scale[keep], dense[keep]
    # Selection order in closed stands is independent of each species' share.
    rank = np.where(dense, np.mod(marks[:, 1] * 493, 1), marks[:, 0])
    spacing = FORM_SPACING_M[form] * np.where(dense, STILT_CLOSED_SPACING, 1.0)
    retained = spaced_sites(xy, rank, spacing)
    retained &= np.all(np.abs(xy) < reach, axis=1)
    placements = np.column_stack((form, np.mod(marks[:, 1] * 17, 1), scale))
    return xy[retained], placements[retained]


def mangrove_forms(atlas, source, xy, marks, ecoregions, wet):
    atlantic = ecoregions == BAHAMIAN_ANTILLEAN_MANGROVES
    red_share = 0.16 + 0.83 * wet
    forms = np.where(marks[:, 0] < red_share, 0, 2) + (marks[:, 1] > 0.53)
    other = ~atlantic
    if other.any():
        lat, lon = mangrove_coordinates(source, xy[other])
        # Keep the established Sunda Shelf mix where both stilt-rooted species
        # occur. Elsewhere Rhizophora mucronata supplies the stilt-rooted cohort.
        moisture = wet[other]
        apiculata_native = atlas.native_mask(lat, lon, apiculata.TAXON_ID)
        loop_root_share = (0.60 + 0.25 * moisture) * np.where(apiculata_native, 0.20, 1.0)
        shares = np.column_stack(
            (
                red_share[other], 1 - red_share[other], 0.55 - 0.16 * moisture,
                0.27 + 0.09 * moisture, 0.18 + 0.07 * moisture, loop_root_share,
            )
        )
        for index, recipe in enumerate((*MANGROVE_RECIPES, mucronata)):
            native = apiculata_native if recipe is apiculata else atlas.native_mask(lat, lon, recipe.TAXON_ID)
            shares[:, index] *= native
        cumulative = np.cumsum(shares, axis=1)
        rank = marks[other, 0] * cumulative[:, -1]
        species = np.sum(cumulative <= rank[:, None], axis=1)
        anonymous = GENERIC_START + 2 * (marks[other, 0] >= 0.5)
        start = np.where(species < len(MANGROVE_RECIPES), 2 * species, MUCRONATA_START)
        start = np.where(cumulative[:, -1] > 0, start, anonymous)
        forms[other] = start + (marks[other, 1] > 0.72)
    return forms


@cache
def mangrove_reach(form):
    recipe = MANGROVE_FORMS[form]
    _, feet, radii = root_guides(recipe)
    spread = np.linalg.norm(feet, axis=1)
    root = (spread + radii).max() if recipe.prop_roots else 1.22 * spread.max() + 0.013
    return max(root, *(mangrove_geometry(form, detail)[1] for detail in (True, False)))


def mangrove_geometry(form, detailed):
    return crown_geometry(MANGROVE_FORMS[form], detailed)


def mangrove_crown(form):
    return regional_crown(MANGROVE_FORMS[form])


def mangrove_roots(form, placements, sample):
    return anchored_roots(MANGROVE_FORMS[form], placements, sample)


def mangrove_batches(surfaces, sites, eye, radius, *, eye_route=None, eye_z=None):
    xy, marks = sites
    active = np.all(np.abs(xy) < radius, axis=1)
    xy, marks = xy[active], marks[active]
    if not len(xy):
        return
    ground = planting_surface(surfaces, np.zeros(2), MANGROVE_GROUND, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    height = sample(xy)
    poses = np.column_stack(
        (xy, height - 0.035, marks[:, 1] * (2 * np.pi), marks[:, 2])
    )
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    forms = marks[:, 0].astype(int)
    root_distance = distance
    if eye_z is not None:
        top = height + np.asarray(MANGROVE_HEIGHT)[forms] * marks[:, 2]
        vertical = np.maximum(0, np.maximum(height - eye_z, eye_z - top))
        root_distance = np.hypot(distance, eye_z - height)
        distance = np.hypot(distance, vertical)
    for form in np.unique(forms):
        valid = (forms == form) & np.isfinite(height)
        close = distance < 22
        middle = distance < 68
        for detailed, selected in (
            (True, valid & close),
            (False, valid & middle & ~close),
        ):
            if selected.any():
                geometry, _ = mangrove_geometry(form, detailed)
                yield MANGROVE_PROFILE, form, geometry, poses[selected]
        far = valid & ~middle
        if far.any():
            yield MANGROVE_PROFILE, form, mangrove_crown(form), poses[far]
        roots = mangrove_roots(form, poses[valid & (root_distance < 52)], sample)
        if roots:
            yield "mangrove roots", None, roots, np.array([[0, 0, 0, 0, 1]])
