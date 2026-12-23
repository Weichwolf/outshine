"""Coarse rooted woodland crowns for the regional views."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import cache

import numpy as np
import shapely
from scipy.spatial import ConvexHull

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.canopy_material import CANOPY_VIEW_MIN_COSINE, canopy_ray_path
from outshine.materials.far_vegetation import CROWN_BY_WOOD_SPECIES
from outshine.terrain.cover_cache import root_heights
from outshine.terrain.ground_surface import ground_heights
from outshine.vegetation import floodplain_forest as floodplain
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.borneo_trees import (
    BORNEO_CROWN_WIDTHS,
    BORNEO_TREE,
    borneo_forms,
)
from outshine.vegetation.cliff_heath import HEATH_FORMS, heath_geometry
from outshine.vegetation.coastal_scrub import SCRUB_BATCH, scrub_geometry
from outshine.vegetation.deciduous_season import DECIDUOUS_WOODLAND_FORMS
from outshine.vegetation.eucalypt import (
    EUCALYPT_HEIGHT_M,
    EUCALYPT_PROFILE,
    eucalypt_geometry,
)
from outshine.vegetation.eucalypt import (
    ROOT_SINK_M as EUCALYPT_ROOT_SINK_M,
)
from outshine.vegetation.forest_inventory import (
    CONIFER_RECIPES,
    FUJI_CONIFERS,
    MONTANE_FULL_PIXELS,
    MONTANE_MIN_PIXELS,
    MONTANE_RECIPES,
    SCANFI_RECIPES,
    inventoried_forms,
)
from outshine.vegetation.guinean_forest import (
    CROWN_WIDTHS_M as GUINEAN_WIDTHS_M,
)
from outshine.vegetation.guinean_forest import (
    GUINEAN_TREE,
    guinean_forms,
)
from outshine.vegetation.mangroves import (
    MANGROVE_HEIGHT,
    MANGROVE_PROFILE,
    mangrove_crown,
)
from outshine.vegetation.montane_trees import (
    SPRAY_WIDTH_M,
    conifer_sites,
    needle_sprays,
)
from outshine.vegetation.mountain_birch import ROOT_SINK_M
from outshine.vegetation.needle_sprays import coastal_crown_sprays, tiered_conifer_crown
from outshine.vegetation.plant_sites import patch_density, site_rank
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.plants.betula.pubescens import (
    BIRCH_HEIGHT,
    BIRCH_PROFILE,
    birch_crown,
)
from outshine.vegetation.plants.juniperus.virginiana import (
    REDCEDAR,
    REDCEDAR_HEIGHTS,
    redcedar_plan,
    redcedar_sprays,
)
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.picea import abies
from outshine.vegetation.plants.pinus import sylvestris
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.plants.sequoia.sempervirens import (
    HEIGHT,
    REDWOOD_PROFILE,
    redwood_geometry,
)
from outshine.vegetation.plants.vachellia.erioloba import (
    CAMELTHORN_TAXON,
    dead_geometry,
)
from outshine.vegetation.redwood import redwood_forms
from outshine.vegetation.sparse_canopy import SPARSE_TREE_RECIPES, sparse_tree_variant
from outshine.vegetation.upland_heath import UPLAND_HEATH_RECIPES
from outshine.vegetation.wood_pasture import (
    OAK_HEIGHTS,
    WOOD_PASTURE_PROFILE,
    oak_geometry,
)
from outshine.vegetation.wood_pasture import ROOT_SINK_M as OAK_ROOT_SINK_M
from outshine.vegetation.woodland import (
    DISTANT_LEAF_STEP,
    REGIONAL_CLUSTER_FOLD,
    REGIONAL_LEAF_STEP,
    WOODLAND_BROADLEAF_FORMS,
    broadleaf_foliage_step,
    crown_leaf_frames,
    geometry,
    scaffold_parts,
    stand_plan,
)
from outshine.vegetation.woodland_leaves import grouped_blades, leaf_area_centre
from outshine.vegetation.woodland_sites import (
    CANOPY_CANDIDATES_PER_M2,
    CANOPY_SCALE,
    MIN_STEM_SPACING_M,
    WOODLAND_SCALE_SAMPLES,
)
from outshine.vegetation.woodland_stem import lean_tree

CROWN_HEIGHT_M = 14.0
MIN_CROWN_PIXELS = 12.0
FULL_CROWN_PIXELS = 16.0
WOODLAND_MIN_PIXELS = 1.05
WOODLAND_FULL_PIXELS = 2.65
WOODLAND_FORMS = ("oak", "beech", "spruce", sylvestris.SPECIES, kawakamii.SPECIES, *SCANFI_RECIPES)
# Representative horizontal diameters of the regional crown templates.
WOODLAND_WIDTH_M = 5.5
WOODLAND_SPECIES_WIDTH_M = {
    abies.SPECIES: 5.2, sylvestris.SPECIES: 5.7, kawakamii.SPECIES: 4.0,
    "jack pine": 4.2, "black spruce": 2.5,
}


@dataclass(frozen=True)
class CrownView:
    eye: np.ndarray
    ground_height: Callable[[np.ndarray], np.ndarray]
    habitat_height: Callable[[np.ndarray], np.ndarray] | None = None
    habitat_key: tuple | None = None

    def distance(self, xy):
        """Slant range to the representative crown centre in the local frame."""
        horizontal = np.linalg.norm(xy - self.eye[:2], axis=1)
        crown_z = self.ground_height(xy) + 0.5 * CROWN_HEIGHT_M
        vertical = np.where(np.isfinite(crown_z), crown_z - self.eye[2], 0.)
        return np.hypot(horizontal, vertical)

    def ground_path(self, xy, probe, side_ratio, *, middle=None):
        """Project each upright crown over the locally sloping ground."""
        to_eye = self.eye[:2] - xy
        horizontal = np.linalg.norm(to_eye, axis=1)
        along = to_eye / np.maximum(horizontal[:, None], 1.e-9)
        step = along * probe
        height = self.habitat_height if self.habitat_height is not None else self.ground_height
        if middle is None:
            middle, forward, back = height(np.concatenate((xy, xy + step, xy - step))).reshape(3, -1)
        else:
            forward, back = height(np.concatenate((xy + step, xy - step))).reshape(2, -1)
        grade = np.where(np.isfinite(forward) & np.isfinite(back), (forward - back) / (2 * probe), 0.)
        vertical = self.eye[2] - middle
        length = np.maximum(1.e-9, np.hypot(horizontal, vertical))
        cosine = vertical / length
        projected_ground = np.abs(cosine - grade * horizontal / length)
        path = canopy_ray_path(
            np.abs(cosine), side_ratio, CANOPY_VIEW_MIN_COSINE, ground_projection=projected_ground,
        )
        return np.where(np.isfinite(middle) & ((horizontal > 0) | (vertical != 0)), path, 1.)


def crown_reach(focal):
    return focal * CROWN_HEIGHT_M * CANOPY_SCALE[1] / MIN_CROWN_PIXELS


def woodland_crown_reach(focal):
    return max(crown_reach(focal), min(8000, 7.75 * focal))


def woodland_visibility(width_m, distance, focal, *, coverage_distance=None):
    pixels = focal * width_m / np.maximum(distance, 1.0)
    visible = np.clip(
        (pixels - WOODLAND_MIN_PIXELS) / (WOODLAND_FULL_PIXELS - WOODLAND_MIN_PIXELS),
        0, 1,
    )
    reach = woodland_crown_reach(focal)
    source_range = distance if coverage_distance is None else coverage_distance
    edge = np.clip((reach - source_range) / (0.25 * reach), 0, 1)
    return visible**2 * (3 - 2 * visible) * edge**2 * (3 - 2 * edge)


def unresolved_woodland_share(
    distance, focal, species=None, *, sizes=WOODLAND_SCALE_SAMPLES, coverage_distance=None,
):
    # Average the same projected-size test across the ordinary stand's size prior.
    width = WOODLAND_SPECIES_WIDTH_M.get(species, WOODLAND_WIDTH_M)
    if species == kawakamii.SPECIES:
        sizes = np.interp(sizes, CANOPY_SCALE, kawakamii.ADULT_SCALE)
    source_range = None if coverage_distance is None else coverage_distance[..., None]
    visibility = woodland_visibility(
        width * sizes, distance[..., None], focal, coverage_distance=source_range,
    )
    return 1 - np.average(visibility, axis=-1, weights=sizes**2)


def hull_mesh(vertices):
    hull = ConvexHull(vertices)
    faces = hull.simplices.copy()
    a, b, c = vertices[faces].transpose(1, 0, 2)
    inverted = np.sum(np.cross(b - a, c - a) * hull.equations[:, :3], axis=1) < 0
    faces[inverted] = faces[inverted, ::-1]
    return vertices, faces


def needle_lobe(offset, profile):
    angle = np.arange(6) * (np.pi / 3)
    rings = []
    for level, (height, radius) in enumerate(profile):
        if not radius:
            rings.append(np.array([[0.12 * level, 0, height]]))
            continue
        phase = angle + 0.31 * level
        radial = radius * np.array([0.94, 1.12, 0.89, 1.04, 0.93, 1.09])
        rings.append(
            np.c_[np.cos(phase) * radial, np.sin(phase) * radial, np.full(6, height)]
        )
    return hull_mesh(np.vstack(rings) + offset)


def broadleaf_crown(species, form, *, leaf_area=1.0):
    oak = species == "oak"
    plan = stand_plan(species, form)
    if species in WOODLAND_BROADLEAF_FORMS and leaf_area > 0.0:
        vertices, faces = geometry(
            plan, REGIONAL_LEAF_STEP, has_stem=False, species=species, leaf_area_ratio=leaf_area,
        )["foliage"]
        vertices = np.asarray(vertices)
        vertices[:, 2] *= min(1, CROWN_HEIGHT_M / vertices[:, 2].max())
        return vertices, np.asarray(faces)
    rows = plan.tables(sum(plan.axis_counts), sum(plan.leaf_counts))
    frames = crown_leaf_frames(rows, plan.seed, oak=oak)
    areas = np.array([blade.area() for blade in plan.blades])
    centres = None
    step = REGIONAL_LEAF_STEP
    if species == reticulata.SPECIES:
        properties = [
            leaf_area_centre(**reticulata.pinnate_leaf(blade, variant, 2))
            for variant, blade in enumerate(plan.blades)
        ]
        areas, centres = map(np.asarray, zip(*properties))
        step = 192
    elif species == nitida.SPECIES:
        step = 384
        # Calibrate the projected area of overlapping tiny blades when a
        # cluster is flattened into a coarse sheet.
        areas *= 2.0
    # A regional sheet represents a 3D cluster of many individual blades.
    clusters = tuple(
        replace(blade, fold=REGIONAL_CLUSTER_FOLD) for blade in plan.blades
    )
    vertices, faces = grouped_blades(
        rows, clusters, frames, areas * leaf_area, step, parent_levels=2, centres=centres
    )
    vertices = lean_tree(plan, vertices, oak=oak)
    if species not in (BORNEO_TREE, GUINEAN_TREE, nitida.SPECIES, floodplain.SPECIES):
        vertices[:, 2] *= min(1, CROWN_HEIGHT_M / vertices[:, 2].max())
    return vertices, faces


def redcedar_crown(form):
    plant = redcedar_plan(form)
    sprays, _ = redcedar_sprays(plant, 32)
    base, top = sprays[:, 2].min(), sprays[:, 2].max()
    height = top - base
    fraction = (sprays[:, 2] - base) / height
    # The low-poly hull fills gaps between sprays. Match their projected coverage.
    radius = (0.91, 0.85)[form] * np.linalg.norm(sprays[:, :2], axis=1)
    skirt = np.quantile(radius[fraction < 0.37], 0.91)
    shoulder = np.quantile(radius[(fraction >= 0.37) & (fraction < 0.68)], 0.92)
    profile = ((0, 0), (0.18 * height, skirt), (0.52 * height, shoulder), (height, 0))
    return needle_lobe((0, 0, base), profile)


def pine_crown(form, *, compact=False):
    plant = sylvestris.pine_plan(form)
    sprays, _ = needle_sprays(plant, 32, spray_width=sylvestris.SPRAY_WIDTH_M)
    sprays = lean_tree(plant.wood, sprays, oak=False)
    if form == 1:
        return open_pine_crown(sprays, compact=compact)
    base, top = sprays[:, 2].min(), sprays[:, 2].max()
    rise = top - base
    fractions = (sprays[:, 2] - base) / rise
    radius = np.linalg.norm(sprays[:, :2], axis=1)
    lower = 0.93 * np.quantile(radius[fractions < 0.55], 0.89)
    upper = 0.93 * np.quantile(radius[fractions >= 0.55], 0.89)
    return needle_lobe(
        (0, 0, base), ((0, 0), (0.27 * rise, lower), (0.67 * rise, upper), (rise, 0)),
    )


def open_pine_crown(sprays, *, compact):
    # The two crossed quads per spray have eight vertices. Fit separate
    # lobes to their clusters to retain the open spaces in the mature crown.
    sprays = sprays.reshape(-1, 8, 3)
    centres = sprays.mean(axis=1)
    quadrant = (centres[:, 0] >= 0).astype(int) + 2 * (centres[:, 1] >= 0)
    bands = quadrant if compact else quadrant + 4 * (centres[:, 2] > np.median(centres[:, 2]))
    fill = 0.93 if compact else 0.97
    directions = np.concatenate((np.eye(3), -np.eye(3)))
    vertices, faces, offset = [], [], 0
    for label in np.unique(bands):
        points = sprays[bands == label].reshape(-1, 3)
        origin = points.mean(axis=0)
        _, axes = np.linalg.eigh(np.cov(points.T))
        lo, hi = np.quantile((points - origin) @ axes, [0.03, 0.97], axis=0)
        lobes = ((lo + hi) / 2 + fill * directions * (hi - lo) / 2) @ axes.T + origin
        points, triangles = hull_mesh(lobes)
        vertices.append(points)
        faces.append(triangles + offset)
        offset += len(points)
    return np.concatenate(vertices), np.concatenate(faces)


@cache
def crown_template(species, form):
    if species == abies.SPECIES:
        wood = abies.spruce_plan(1).wood
        axis = wood.axis(())
        stem = axis_mesh(axis.length, axis.bend, *wood.radii(()), 2, 4)
        rooted = lean_tree(wood, stem["vertices"] @ axis.frame.T + axis.origin, oak=False)
        return abies.regional_crown(1, False), (rooted, stem["faces"])
    if (conifer_recipe := CONIFER_RECIPES.get(species)) is not None:
        plant = conifer_recipe.plan(form)
        axis = plant.wood.axis(())
        stem = axis_mesh(axis.length, axis.bend, *plant.wood.radii(()), 4, 5)
        rooted = lean_tree(plant.wood, stem["vertices"] @ axis.frame.T + axis.origin, oak=False)
        if species in SCANFI_RECIPES:
            crown = tiered_conifer_crown(conifer_recipe, plant)
        elif (regional_foliage := getattr(conifer_recipe, "regional_foliage_mesh", None)) is not None:
            vertices, faces = regional_foliage(plant)
            crown = lean_tree(plant.wood, vertices, oak=False), faces
        else:
            sprays, _ = conifer_recipe.foliage_mesh(plant, 32)
            crown = coastal_crown_sprays(
                lean_tree(plant.wood, sprays, oak=False),
                conifer_recipe.CROWN_SPRAY_FILL,
                sectors=getattr(conifer_recipe, "CROWN_SPRAY_SECTORS", 6),
                bands=getattr(conifer_recipe, "CROWN_SPRAY_BANDS", 10),
                closed=species == kawakamii.SPECIES,
            )
        return crown, (rooted, stem["faces"])
    if species in (BORNEO_TREE, GUINEAN_TREE, reticulata.SPECIES, nitida.SPECIES, floodplain.SPECIES):
        plan = stand_plan(species, form)
        axis = plan.axis(())
        stem = axis_mesh(axis.length, axis.bend, *plan.radii(()), 4, 4)
        rooted = lean_tree(plan, stem["vertices"] @ axis.frame.T + axis.origin, oak=False)
        return broadleaf_crown(species, form), (rooted, stem["faces"])
    if species == REDCEDAR:
        crown = redcedar_crown(form)
        level = redcedar_plan(form).wood.levels[0]
        stem = axis_mesh(level.length, 0.025, level.base_radius, level.tip_radius, 2, 3)
    elif species == sylvestris.SPECIES:
        crown = pine_crown(form)
        level = sylvestris.pine_plan(form).wood.levels[0]
        stem = axis_mesh(level.length, 0.025, level.base_radius, level.tip_radius, 2, 4)
    else:
        crown = broadleaf_crown(species, form)
        stem = axis_mesh(7.0, 0.04, 0.28, 0.09, 2, 3)
    upright = stem["vertices"][:, (0, 2, 1)] * (1, -1, 1)
    if species == sylvestris.SPECIES:
        upright = lean_tree(sylvestris.pine_plan(form).wood, upright, oak=False)
    return crown, (upright, stem["faces"])


@cache
def compact_woodland_crown(species, form):
    if species == abies.SPECIES:
        return abies.regional_crown(1, True)
    if species == sylvestris.SPECIES:
        return pine_crown(form, compact=True)
    if species in (kawakamii.SPECIES, *SCANFI_RECIPES):
        recipe = CONIFER_RECIPES[species]
        return tiered_conifer_crown(recipe, recipe.plan(form), compact=True)
    crown, _ = crown_template(species, form)
    vertices, _ = crown
    centre = vertices[:, :2].mean(axis=0)
    bottom, top = vertices[:, 2].min(), vertices[:, 2].max()
    height = top - bottom
    fraction = (vertices[:, 2] - bottom) / height
    radius = np.linalg.norm(vertices[:, :2] - centre, axis=1)
    shoulder = np.quantile(radius[(fraction >= 0.2) & (fraction <= 0.8)], 0.85)
    return needle_lobe(
        (*centre, bottom),
        ((0, 0), (0.33 * height, shoulder), (0.68 * height, 0.88 * shoulder), (height, 0)),
    )


@cache
def aspen_crown(form, season):
    species = tremuloides.SPECIES
    plan = tremuloides.plan(form)
    # The coarse folded blades represent a volume of different leaf attitudes.
    clusters = replace(plan, blades=tuple(replace(blade, fold=0.75) for blade in plan.blades))
    meshes = geometry(clusters, 384, has_stem=False, species=species, season=season)
    axis = plan.axis(())
    stem = axis_mesh(axis.length, axis.bend, *plan.radii(()), 4, 5)
    rooted = lean_tree(plan, stem["vertices"] @ axis.frame.T + axis.origin, oak=False)
    meshes.add(tremuloides.BARK, rooted, stem["faces"])
    if tremuloides.SEASON_FOLIAGE[season] is None:
        for vertices, faces in list(scaffold_parts(plan, 512, species))[::2]:
            meshes.add(tremuloides.BARK, vertices, faces)
    return meshes


@cache
def ordinary_crown_projection():
    """Mean overhead and side silhouette areas of ordinary compact crowns."""
    areas = []
    for species in ("oak", "beech", "spruce"):
        for form in (0, 1):
            vertices, faces = compact_woodland_crown(species, form)
            projected = []
            for axes in ((0, 1), (0, 2), (1, 2)):
                triangles = shapely.polygons(vertices[:, axes][faces])
                triangles = triangles[shapely.area(triangles) > 0]
                projected.append(shapely.union_all(triangles).area)
            areas.append(projected)
    overhead, *sides = np.mean(areas, axis=0)
    return overhead, np.mean(sides)


@cache
def ordinary_crown_normal_lengths():
    """Mean upward normal components of projected broadleaf and needle crowns."""
    lengths = []
    for species_group in (("oak", "beech"), (abies.SPECIES,)):
        area = projected_cosine = 0.0
        for species in species_group:
            for form in (0, 1):
                vertices, faces = compact_woodland_crown(species, form)
                a, b, c = vertices[faces].transpose(1, 0, 2)
                normals = np.cross(b - a, c - a)
                projected = normals[:, 2] > 0
                facing_area = normals[projected, 2]
                area += facing_area.sum()
                projected_cosine += np.sum(facing_area**2 / np.linalg.norm(normals[projected], axis=1))
        # The crown instances rotate about the stem, cancelling horizontal components.
        lengths.append(projected_cosine / area)
    return tuple(lengths)


def ordinary_crown_area():
    """Mean overhead silhouette area of the ordinary compact crown templates."""
    return ordinary_crown_projection()[0]


@cache
def ordinary_crown_height():
    """Mean top height of the same compact templates used for crown area."""
    return np.mean([
        compact_woodland_crown(species, form)[0][:, 2].max()
        for species in ("oak", "beech", abies.SPECIES)
        for form in (0, 1)
    ])


@cache
def ordinary_crown_depth():
    """Expected overhead crown area per square metre of fully stocked woodland."""
    low, high = CANOPY_SCALE
    mean_size_squared = (low**2 + low * high + high**2) / 3
    exclusion_area = np.pi * MIN_STEM_SPACING_M**2
    # Approximate local inhibition by competition among independent ranked candidates.
    accepted_density = -np.expm1(-CANOPY_CANDIDATES_PER_M2 * exclusion_area) / exclusion_area
    return ordinary_crown_area() * mean_size_squared * accepted_density


class StandRows:
    """Group a stand by tile row, preserving the original order of its sites."""

    def __init__(self, xy, marks):
        self.xy = xy
        self.marks = marks
        self.rows = {}

    def select(self, bounds):
        (west, south), (east, north) = np.asarray(bounds, dtype=float).reshape(2, 2)
        key = south, north
        if key not in self.rows:
            y = self.xy[:, 1]
            self.rows[key] = np.flatnonzero((y >= south) & (y < north))
        row = self.rows[key]
        x = self.xy[row, 0]
        owned = row[(x >= west) & (x < east)]
        return self.xy[owned], self.marks[owned]


def rooted_crowns(
    source,
    receipt,
    data,
    forest,
    focal,
    seed,
    stand,
    bounds,
    *,
    profile=None,
    redcedar=None,
    borneo=None,
    guinean=None,
    floodplain_forest=None,
    coihue=None,
    polylepis=None,
    boreal=None,
    inventory=None,
    eye_xy=(0, 0),
    distant_woodland=False,
    crown_view=None,
):
    if not isinstance(stand, StandRows):
        stand = StandRows(*stand)
    xy, marks = stand.select(bounds)
    if not len(xy):
        return
    cedars = (
        redcedar(xy, marks[:, 0])
        if redcedar is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    scale = marks[:, 2]
    surveyed = np.full(len(xy), "", dtype="<U24")
    if inventory is not None and profile is None:
        surveyed, scale = inventory.classify(xy, marks, True)
    distance = np.linalg.norm(xy, axis=1)
    canopy_height = np.where(cedars, REDCEDAR_HEIGHTS[1], CROWN_HEIGHT_M)
    if inventory is not None and inventory.fuji_lava is not None:
        for recipe in FUJI_CONIFERS:
            canopy_height[surveyed == recipe.SPECIES] = recipe.HEIGHTS_M[1]
    tropical = (
        borneo(xy)
        if borneo is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    tropical_forms = borneo_forms(marks[:, 0], canopy=True)
    canopy_height[tropical] = np.asarray(BORNEO_CROWN_WIDTHS)[tropical_forms[tropical]]
    guineans = (
        guinean(xy)
        if guinean is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    guinean_cohorts = guinean_forms(marks[:, 0], canopy=True)
    canopy_height[guineans] = np.asarray(GUINEAN_WIDTHS_M)[guinean_cohorts[guineans]]
    floodplain_stand = (
        floodplain_forest.contains(xy) & (surveyed == "")
        if floodplain_forest is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    floodplain_cohorts = floodplain.forms(marks[:, 0], canopy=True)
    canopy_height[floodplain_stand] = np.asarray(floodplain.CROWN_WIDTHS_M)[
        floodplain_cohorts[floodplain_stand]
    ]
    scale = np.where(floodplain_stand, floodplain.site_scale(scale, canopy=True), scale)
    coihues = (
        coihue(xy, marks[:, 1])
        if coihue is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    coihue_cohorts = nitida.cohort(marks[:, 0], canopy=True)
    canopy_height[coihues] = np.asarray(nitida.CROWN_WIDTHS_M)[coihue_cohorts[coihues]]
    scale = np.where(coihues, nitida.site_scale(scale), scale)
    andean = (
        polylepis(xy)
        if polylepis is not None and profile is None
        else np.zeros(len(xy), dtype=bool)
    )
    forms = (marks[:, 0] * 4).astype(int) % 2
    canopy_height[andean] = np.asarray(reticulata.HEIGHTS_M)[forms[andean]]
    minimum, full = MIN_CROWN_PIXELS, FULL_CROWN_PIXELS
    if profile == REDWOOD_PROFILE:
        canopy_height = HEIGHT[redwood_forms(marks)]
    elif profile == MANGROVE_PROFILE:
        canopy_height = 0.9 + np.asarray(MANGROVE_HEIGHT)[marks[:, 0].astype(int)]
        minimum, full = 2.7, 4.8
    elif profile == BIRCH_PROFILE:
        canopy_height = np.asarray(BIRCH_HEIGHT)[marks[:, 0].astype(int)]
        minimum, full = 3.5, 7.1
    elif profile == EUCALYPT_PROFILE:
        canopy_height = np.asarray(EUCALYPT_HEIGHT_M)[marks[:, 0].astype(int)]
    elif profile == WOOD_PASTURE_PROFILE:
        canopy_height = np.asarray(OAK_HEIGHTS)[marks[:, 0].astype(int)]
        minimum, full = 9.0, 13.0
    if floodplain_stand.any():
        minimum = np.where(floodplain_stand, floodplain.MIN_PIXELS, minimum)
        full = np.where(floodplain_stand, floodplain.FULL_PIXELS, full)
    if inventory is not None and inventory.montane:
        inventory_forms = inventoried_forms(surveyed, marks)
        for recipe in MONTANE_RECIPES:
            members = surveyed == recipe.SPECIES
            canopy_height[members] = np.asarray(recipe.CROWN_WIDTHS_M)[inventory_forms[members]]
            distance[members] = np.linalg.norm(xy[members] - eye_xy, axis=1)
            minimum = np.where(members, MONTANE_MIN_PIXELS, minimum)
            full = np.where(members, MONTANE_FULL_PIXELS, full)
    ordinary = np.zeros(len(xy), dtype=bool)
    if distant_woodland and profile is None:
        ordinary = ~(cedars | tropical | guineans | floodplain_stand | coihues | andean)
        ordinary &= np.isin(surveyed, ("", *WOODLAND_FORMS))
        # Stature recipes can reduce ordinary anchors to the low coastal canopy.
        ordinary &= (marks[:, 2] >= CANOPY_SCALE[0]) | np.isin(surveyed, tuple(SCANFI_RECIPES))
    projected = focal * canopy_height * scale / np.maximum(distance, 1.0)
    visibility = np.clip((projected - minimum) / (full - minimum), 0, 1)
    compact = ordinary.copy()
    if ordinary.any():
        known = surveyed[ordinary]
        width = np.full(len(known), WOODLAND_WIDTH_M)
        for species, diameter in WOODLAND_SPECIES_WIDTH_M.items():
            width[known == species] = diameter
        # Only projected size follows the eye. The outer support fade stays
        # centred on the regional data window.
        view_range = source_range = distance[ordinary]
        if crown_view is not None:
            source_range = np.linalg.norm(xy[ordinary], axis=1)
            view_range = crown_view.distance(xy[ordinary])
        visibility[ordinary] = woodland_visibility(
            width * scale[ordinary], view_range, focal, coverage_distance=source_range,
        )
        rank = patch_density(source, xy[ordinary], seed ^ 0x20FA, scale=0.125)
        compact[ordinary] = projected[ordinary] < 10 + 4 * rank
    # The replacement material assumes that a visible share retains the
    # same fraction of roots. Interpolated patch noise biases that fraction.
    keep = np.empty(len(xy), dtype=bool)
    keep[ordinary] = site_rank(source, xy[ordinary], seed ^ 0x397C) < visibility[ordinary]
    special = ~ordinary
    keep[special] = patch_density(source, xy[special], seed ^ 0x397C, scale=0.125) < visibility[special]
    if not keep.any():
        return
    cedars = cedars[keep]
    tropical, tropical_forms = tropical[keep], tropical_forms[keep]
    guineans, guinean_cohorts = guineans[keep], guinean_cohorts[keep]
    floodplain_stand, floodplain_cohorts = floodplain_stand[keep], floodplain_cohorts[keep]
    coihues, coihue_cohorts = coihues[keep], coihue_cohorts[keep]
    andean, forms = andean[keep], forms[keep]
    surveyed = surveyed[keep]
    compact = compact[keep]
    height = root_heights(source, forest, xy, keep, ground_heights)
    xy, marks, scale = xy[keep], marks[keep], scale[keep]
    keep = np.isfinite(height)
    if not keep.any():
        return
    cedars = cedars[keep]
    tropical, tropical_forms = tropical[keep], tropical_forms[keep]
    guineans, guinean_cohorts = guineans[keep], guinean_cohorts[keep]
    floodplain_stand, floodplain_cohorts = floodplain_stand[keep], floodplain_cohorts[keep]
    coihues, coihue_cohorts = coihues[keep], coihue_cohorts[keep]
    andean, forms = andean[keep], forms[keep]
    surveyed = surveyed[keep]
    compact = compact[keep]
    xy, marks, scale, height = xy[keep], marks[keep], scale[keep], height[keep]
    bury = {
        REDWOOD_PROFILE: 0.12,
        MANGROVE_PROFILE: 0.035,
        BIRCH_PROFILE: ROOT_SINK_M,
        EUCALYPT_PROFILE: EUCALYPT_ROOT_SINK_M,
        WOOD_PASTURE_PROFILE: OAK_ROOT_SINK_M,
    }.get(profile, 0.10)
    anchors = np.c_[xy, height - bury]
    placements = np.c_[anchors, 2 * np.pi * marks[:, 1], scale].astype(np.float32)
    if profile in (
        REDWOOD_PROFILE, MANGROVE_PROFILE, BIRCH_PROFILE, EUCALYPT_PROFILE,
        WOOD_PASTURE_PROFILE,
    ):
        forms = (
            redwood_forms(marks)
            if profile == REDWOOD_PROFILE
            else marks[:, 0].astype(int)
        )
        for form in np.unique(forms):
            yield (profile, int(form)), placements[forms == form]
        return
    conifers = conifer_sites(source, xy, height, marks[:, 0])
    pines = np.zeros(len(xy), dtype=bool)
    if boreal is not None and profile is None:
        pines, spruces = boreal(xy, marks[:, 0])
        pines &= ~(cedars | andean)
        conifers |= spruces
    conifers &= ~(pines | cedars | andean)

    def batches(species, form, selected):
        if species == abies.SPECIES and crown_view is not None:
            # A camera near the local boundary can stand beside a regional
            # tree. Resolve individual sprays while they span a pixel.
            ids = np.flatnonzero(selected)
            sizes = scale[ids]
            horizontal = np.linalg.norm(xy[ids] - crown_view.eye[:2], axis=1)
            eye_z = crown_view.eye[2] - height[ids]
            middle = 0.5 * abies.HEIGHTS_M[form] * sizes
            close = np.hypot(horizontal, eye_z - middle) <= SPRAY_WIDTH_M * sizes * focal
            if close.any():
                steps = np.array([
                    abies.foliage_step(form, sizes[i], horizontal[i], eye_z[i], focal)
                    for i in np.flatnonzero(close)
                ])
                resolved = ids[close]
                for step in np.unique(steps):
                    yield (species, form, int(step)), placements[resolved[steps == step]]
                selected = selected.copy()
                selected[resolved] = False
        simple = selected & compact
        detailed = selected & ~compact
        if species in WOODLAND_BROADLEAF_FORMS and distant_woodland and crown_view is not None:
            placed = placements[selected]
            plan = stand_plan(species, form)
            horizontal = np.linalg.norm(placed[:, :2] - crown_view.eye[:2], axis=1)
            steps = np.maximum(DISTANT_LEAF_STEP, broadleaf_foliage_step(
                plan, scale[selected], horizontal, crown_view.eye[2] - height[selected],
                focal, marks[selected, 1],
            ))
            use_compact = (steps == REGIONAL_LEAF_STEP) & compact[selected]
            if use_compact.any():
                yield (species, form, "compact"), placed[use_compact]
            for step in np.unique(steps[~use_compact]):
                yield (species, form, int(step)), placed[~use_compact & (steps == step)]
            return
        if simple.any():
            yield (species, form, "compact"), placements[simple]
        if detailed.any():
            yield (species, form), placements[detailed]

    inventoried = surveyed != ""
    if inventoried.any():
        inventory_forms = inventoried_forms(surveyed, marks)
        for species in np.unique(surveyed[inventoried]):
            selected = surveyed == species
            if species == tremuloides.SPECIES:
                forms_by_season = (
                    inventory_forms[selected] * len(tremuloides.SEASON_FOLIAGE)
                    + inventory.aspen_season(xy[selected])
                )
                for form in np.unique(forms_by_season):
                    yield (species, int(form)), placements[selected][forms_by_season == form]
                continue
            for form in np.unique(inventory_forms[selected]):
                yield from batches(species, int(form), selected & (inventory_forms == form))
    tropical &= ~inventoried
    guineans &= ~inventoried
    coihues &= ~inventoried
    for form in np.unique(tropical_forms[tropical]):
        yield (BORNEO_TREE, int(form)), placements[tropical & (tropical_forms == form)]
    for form in np.unique(guinean_cohorts[guineans]):
        yield (GUINEAN_TREE, int(form)), placements[guineans & (guinean_cohorts == form)]
    for form in np.unique(floodplain_cohorts[floodplain_stand]):
        yield (floodplain.SPECIES, int(form)), placements[
            floodplain_stand & (floodplain_cohorts == form)
        ]
    for form in np.unique(coihue_cohorts[coihues]):
        yield (nitida.SPECIES, int(form)), placements[coihues & (coihue_cohorts == form)]
    oak = marks[:, 0] < 0.5
    forms[conifers | pines | cedars] = 1
    for species, selected in (
        ("oak", ~(conifers | pines | cedars) & oak),
        ("beech", ~(conifers | pines | cedars) & ~oak),
        ("spruce", conifers),
        (sylvestris.SPECIES, pines),
        (REDCEDAR, cedars),
        (reticulata.SPECIES, andean),
    ):
        for form in (0, 1):
            retained = (
                selected
                & ~(tropical | guineans | coihues | inventoried | floodplain_stand)
                & (forms == form)
            )
            if species != reticulata.SPECIES:
                retained &= ~andean
            if retained.any():
                yield from batches(species, form, retained)


@cache
def regional_deciduous_crown(species, form, compact, leaf_area):
    plan = stand_plan(species, form)
    axis = plan.axis(())
    stem = axis_mesh(axis.length, axis.bend, *plan.radii(()), 3, 4)
    rooted = lean_tree(plan, stem["vertices"] @ axis.frame.T + axis.origin, oak=species == "oak")
    meshes = MeshBuffers()
    bark = f"{species} bark"
    meshes.add(bark, rooted, stem["faces"])
    branches = tuple(scaffold_parts(plan, 512, species))
    for vertices, faces in branches[::2 if compact else 1]:
        meshes.add(bark, vertices, faces)
    if leaf_area > 0:
        meshes.add("foliage", *broadleaf_crown(species, form, leaf_area=leaf_area))
    return meshes


@cache
def regional_broadleaf_geometry(species, form, step, leaf_area):
    meshes = geometry(
        stand_plan(species, form), step, has_stem=True, species=species, leaf_area_ratio=leaf_area,
    )
    meshes.probe_family = species, form, leaf_area
    meshes.probe_step = step
    return meshes


def crown_batches(sites, *, deciduous_leaf_area=1.0):
    groups = {}
    for key, placements in sites:
        groups.setdefault(key, []).append(placements)
    for (species, form, *detail), placements in groups.items():
        if species == abies.SPECIES and detail and isinstance(detail[0], int):
            yield (
                f"Regional {species} {form} with needle groups of {detail[0]}",
                geometry(abies.spruce_plan(form), detail[0], has_stem=True, species=species),
                np.concatenate(placements),
            )
            continue
        if detail and isinstance(detail[0], int):
            yield (
                f"Regional {species} {form} with leaf groups of {detail[0]}",
                regional_broadleaf_geometry(species, form, detail[0], deciduous_leaf_area),
                np.concatenate(placements),
            )
            continue
        if deciduous_leaf_area < 1 and species in DECIDUOUS_WOODLAND_FORMS:
            yield (
                f"Regional {species} {form} with seasonal foliage",
                regional_deciduous_crown(species, form, bool(detail), deciduous_leaf_area),
                np.concatenate(placements),
            )
            continue
        if species == abies.SPECIES:
            anchors = np.concatenate(placements)
            # Interleave crown variants around the compass so each can face any bearing.
            variants = np.floor(anchors[:, 3] * (33 / (2 * np.pi))).astype(int) % 3
            for variant in np.unique(variants):
                meshes = {abies.CROWN: abies.regional_crown(int(variant), bool(detail))}
                if not detail:
                    meshes[abies.BARK] = crown_template(species, form)[1]
                yield f"Regional {species} {form} variant {variant}", meshes, anchors[variants == variant]
            continue
        if detail:
            material = CROWN_BY_WOOD_SPECIES.get(species, "foliage")
            yield (
                f"Distant {species} {form}",
                {material: compact_woodland_crown(species, form)},
                np.concatenate(placements),
            )
            continue
        if species in SPARSE_TREE_RECIPES:
            yield (
                f"Regional {SPARSE_TREE_RECIPES[species].SPECIES} {form}",
                sparse_tree_variant(species, form),
                np.concatenate(placements),
            )
            continue
        if species in HEATH_FORMS:
            yield f"Clifftop {species} {form}", heath_geometry(species, form), np.concatenate(placements)
            continue
        if isinstance(species, tuple) and species[0] in UPLAND_HEATH_RECIPES:
            taxon, leaf_on = species
            lod, variant = divmod(form, 4)
            meshes = UPLAND_HEATH_RECIPES[taxon].geometry(variant, lod, leaf_on)
            yield f"Upland heath {taxon} {form} {leaf_on}", meshes, np.concatenate(placements)
            continue
        if species == SCRUB_BATCH:
            yield (
                f"{species} {form}", scrub_geometry(form), np.concatenate(placements)
            )
            continue
        if species == CAMELTHORN_TAXON:
            yield (
                f"Regional camelthorn {form}",
                dead_geometry(form),
                np.concatenate(placements),
            )
            continue
        if species == BIRCH_PROFILE:
            yield (
                f"Regional {species} {form}",
                birch_crown(form),
                np.concatenate(placements),
            )
            continue
        if species == MANGROVE_PROFILE:
            yield (
                f"Regional {species} {form}",
                mangrove_crown(form),
                np.concatenate(placements),
            )
            continue
        if species == REDWOOD_PROFILE:
            yield (
                f"Regional {species} {form}",
                redwood_geometry(form, False, True),
                np.concatenate(placements),
            )
            continue
        if species == EUCALYPT_PROFILE:
            yield (
                f"Regional {species} {form}",
                eucalypt_geometry(form, False, regional=True),
                np.concatenate(placements),
            )
            continue
        if species == WOOD_PASTURE_PROFILE:
            yield (
                f"Regional {species} {form}",
                oak_geometry(form, 512),
                np.concatenate(placements),
            )
            continue
        if species == tremuloides.SPECIES:
            outline, season = divmod(form, len(tremuloides.SEASON_FOLIAGE))
            yield (
                f"Regional {species} {outline} season {season}",
                aspen_crown(outline, season),
                np.concatenate(placements),
            )
            continue
        crown, stem = crown_template(species, form)
        if species in (*CONIFER_RECIPES, reticulata.SPECIES, nitida.SPECIES, sylvestris.SPECIES):
            material = CROWN_BY_WOOD_SPECIES.get(species, f"{species} foliage")
            meshes = MeshBuffers({material: crown, f"{species} bark": stem})
            if species == sylvestris.SPECIES:
                meshes.surface_blends[sylvestris.BARK] = sylvestris.bark_transition(
                    stem[0], sylvestris.HEIGHTS_M[form],
                )
            yield (
                f"Regional {species} {form}",
                meshes,
                np.concatenate(placements),
            )
            continue
        canopy = (
            f"{REDCEDAR} crown"
            if species == REDCEDAR
            else "foliage"
        )
        bark = (
            f"{species} bark"
            if species in (BORNEO_TREE, GUINEAN_TREE, floodplain.SPECIES)
            else "shrub wood"
        )
        yield (
            f"Regional {species} {form}",
            {canopy: crown, bark: stem},
            np.concatenate(placements),
        )
