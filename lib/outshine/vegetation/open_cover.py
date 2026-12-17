"""Place regional herbs on the solved ground using mapped and satellite cover."""

from functools import cache, cached_property

import numpy as np
import shapely

from outshine.geometry.polygons import polygons
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.sources.habitat_grid import CELLS_PER_DEGREE
from outshine.terrain.ground_surface import ROUTE_MATERIALS, surface_elevations
from outshine.terrain.land_cover import COVER_PRIORITY, cover_material
from outshine.vegetation import cerrado
from outshine.vegetation.eurasian_steppe import (
    KAZAKH_STEPPE,
    MONGOLIAN_MANCHURIAN_GRASSLAND,
    SELENGE_ORKHON_FOREST_STEPPE,
    STEPPE_ECOREGIONS,
    grass_fraction,
    straw_fraction,
    sward_fraction,
    track_pressure,
    track_turf_blend,
)
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.grass_cover import tuft as short_grass_tuft
from outshine.vegetation.japanese_open_ground import (
    OPEN_COMMUNITIES,
    community_types,
    open_ground_geometry,
)
from outshine.vegetation.patagonian_shrub import PATAGONIAN_COMMUNITIES
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.bouteloua import breviseta
from outshine.vegetation.plants.sporobolus import airoides

OPEN_COVER = {"grass", "meadow", "scrub"}
OPEN_SURFACES = ("ground", "grass", "meadow", CHANNEL_BANK)
MESH_FOOTPRINT_GRID_M = 1e-6
REACH_M = 95.0
SAVANNA = 1
TUSSOCK = 2
PATAGONIAN = 3
MOJAVE = 4
BOG_GRASS = 5
JAPANESE_SILVERGRASS = 6
GYP_GRAMA = 7
ALKALI_SACATON = 8
TOP_END_GRASS = 9
MONGOLIAN_GRASS = 10
KAZAKH_GRASS = 11
FOREST_STEPPE_GRASS = 12
CERRADO_GRASS = 13
STEPPE_GRASSES = (MONGOLIAN_GRASS, KAZAKH_GRASS, FOREST_STEPPE_GRASS)
ARNHEM_LAND_TROPICAL_SAVANNA = 181
CHIHUAHUAN_DESERT = 428
WHITE_SANDS_GRASS = (
    (
        GYP_GRAMA,
        breviseta.TAXON_ID,
        frozenset(("WHSA-VMI:1A", "WHSA-VMI:2A", "WHSA-VMI:2B", "WHSA-VMI:2C")),
    ),
    (
        ALKALI_SACATON,
        airoides.TAXON_ID,
        frozenset(
            (
                "WHSA-VMI:2D",
                "WHSA-VMI:2E",
                "WHSA-VMI:2F",
                "WHSA-VMI:3A",
                "WHSA-VMI:5A",
                "WHSA-VMI:5B",
            )
        ),
    ),
)
ACACIA_COMMIPHORA_BUSHLANDS = 57
NORTH_ISLAND_TEMPERATE_FORESTS = 171
MOJAVE_DESERT = 433
SONORAN_DESERT = 435
MOJAVE_BARREN = frozenset(("JOTR-2012:90200", "JOTR-2012:90600", "JOTR-2012:90900"))
TUFT_FORMS = {
    SAVANNA: (14, (1.30, 1.30, 0.69), 0.20, 0.12),
    TUSSOCK: (26, (1.95, 1.95, 1.55), 0.43, 0.31),
    PATAGONIAN: (24, (1.56, 1.56, 0.96), 0.24, 0.16),
    MOJAVE: (22, (1.20, 1.20, 0.58), 0.23, 0.09),
    BOG_GRASS: (30, (1.77, 1.77, 1.08), 0.35, 0.20),
    JAPANESE_SILVERGRASS: (32, (2.15, 2.15, 2.43), 0.52, 0.34),
    GYP_GRAMA: breviseta.TUFT_FORM,
    ALKALI_SACATON: airoides.TUFT_FORM,
    TOP_END_GRASS: (19, (1.65, 1.65, 1.34), 0.28, 0.19),
    MONGOLIAN_GRASS: (21, (1.34, 1.34, 0.83), 0.18, 0.10),
    KAZAKH_GRASS: (19, (1.12, 1.12, 1.36), 0.14, 0.09),
    FOREST_STEPPE_GRASS: (16, (1.25, 1.25, 0.48), 0.15, 0.08),
    CERRADO_GRASS: (12, (1.04, 1.04, 0.93), 0.17, 0.10),
}


def dry_savanna_season(time):
    return time.month in (2, 6, 7, 8, 9, 10)


class RegionalOpenCover:
    def __init__(self, atlas, source, time, *, exclusion=None, woodland_openings=None,
                 green_cover=None, low_mixture=False, water_plan=None):
        self.atlas = atlas
        self.source = source
        self.exclusion = exclusion
        self.green_cover = green_cover
        self.low_mixture = low_mixture
        self.dry_savanna = dry_savanna_season(time)
        self.cerrado_straw = cerrado.straw_fraction(time)
        self.dry_top_end = 4 <= time.month <= 10
        self.month = time.month
        covers = {}
        if water_plan is not None:
            covers["water"] = [body.footprint for body in water_plan]
        for layer, geometry, properties in source.features:
            name = None
            if layer == "water" and water_plan is None:
                name = "water"
            elif layer == "building":
                name = "settlement"
            elif layer in ("landcover", "landuse"):
                name = cover_material(layer, properties)
            if name is not None:
                covers.setdefault(name, []).append(shapely.make_valid(geometry))
        ordered = sorted(
            covers, key=lambda name: (name in ("water", "settlement"), COVER_PRIORITY.get(name, 0))
        )
        merged = {name: shapely.union_all(covers[name]) for name in ordered}
        if woodland_openings is not None and "wood" in merged:
            merged["wood"] = merged["wood"].difference(woodland_openings)
        self.overrides = tuple(merged.items())
        if exclusion is not None:
            self.overrides += ((None, exclusion),)
        for _, geometry in self.overrides:
            shapely.prepare(geometry)

    def coordinates(self, xy):
        return (
            np.array([self.source.lon, self.source.lat]) + xy / self.source.metres
        ).T

    def observed_green(self, xy):
        cover = self.green_cover
        if cover is None:
            return None
        lon, lat = self.coordinates(xy)
        pixels = cover.pixels(lon, lat)
        observed = cover.sample(pixels)
        edge = np.minimum(pixels, np.asarray(cover.shape)[:, None] - pixels).min(axis=0)
        confidence = np.where(np.isfinite(observed), np.clip(edge / 7, 0, 1), 0)
        if self.low_mixture:
            confidence *= cover.interpolate(cover.mask, pixels)
        return np.nan_to_num(observed), confidence

    def forb_share(self, xy, seed):
        if not self.low_mixture:
            return np.zeros(len(xy))
        _, confidence = self.observed_green(xy)
        patch = patch_density(self.source, xy, seed ^ 0x7AFE, scale=0.58)
        return confidence * (0.22 + 0.58 * patch)

    def land_cells(
        self,
        xy,
        *,
        include_wood=False,
        include_sand=False,
        include_rock=False,
        include_wetland=False,
    ):
        lon, lat = self.coordinates(xy)
        cover, ecoregion = self.atlas.land_cells(lat, lon)
        for name, geometry in self.overrides:
            if include_rock and name == "bare rock":
                continue
            selected = shapely.intersects_xy(geometry, xy[:, 0], xy[:, 1])
            if name == "wood" and not include_wood:
                cover[selected] = np.where(
                    ecoregion[selected] == ARNHEM_LAND_TROPICAL_SAVANNA, 10, 0
                )
                continue
            if name == "wetland":
                wet_grassland = selected & cerrado.open_savanna(cover, ecoregion)
                cover[wet_grassland] = 90
                selected &= ~wet_grassland
            inferred = (
                10
                if include_wood and name == "wood"
                else 90
                if name == "wetland"
                and (
                    include_wetland or (include_wood and self.has_japanese_open_ground)
                )
                else 60
                if include_sand and name == "sand"
                else 30
                if name in OPEN_COVER
                else 0
            )
            cover[selected] = inferred
        mojave = (ecoregion == MOJAVE_DESERT) & (cover != 0)
        if mojave.any() and getattr(self.atlas, "observation_indices", None):
            indices, _ = self.atlas.observed_cells(lat[mojave], lon[mojave])
            cover[mojave] = np.where(
                self.atlas.observation_mask(indices, MOJAVE_BARREN), 0, cover[mojave]
            )
        return cover, ecoregion

    def open_habitat(self, xy, codes=(20, 30)):
        cover, ecoregion = self.land_cells(xy)
        return np.isin(cover, codes), ecoregion

    @cached_property
    def steppe_ecoregion(self):
        _, ecoregion = self.atlas.land_cells(
            np.array([self.source.lat]), np.array([self.source.lon])
        )
        region = int(ecoregion[0])
        return region if region in STEPPE_ECOREGIONS else None

    @cached_property
    def steppe_straw(self):
        return straw_fraction(self.month, self.steppe_ecoregion)

    def steppe_density(self, xy, land, ecoregion, seed):
        density = grass_fraction(self.source, xy, land, ecoregion, seed)
        kazakh = (ecoregion == KAZAKH_STEPPE) & (density > 0)
        if not kazakh.any():
            return density
        points = xy[kazakh]
        pitch = self.source.metres / CELLS_PER_DEGREE
        cells = np.column_stack(self.coordinates(points)) * CELLS_PER_DEGREE
        inside = np.mod(cells, 1)
        margin = np.ones(len(points))
        for axis, direction in ((0, -1), (0, 1), (1, -1), (1, 1)):
            offset = np.zeros(2)
            offset[axis] = direction * pitch[axis]
            cover, region = self.land_cells(points + offset)
            neighbour = np.isin(cover, (20, 30, 60)) & (region == KAZAKH_STEPPE)
            distance = inside[:, axis] if direction < 0 else 1 - inside[:, axis]
            fade = np.clip(distance * pitch[axis] / 6.0, 0, 1)
            margin *= np.where(neighbour, 1, fade**2 * (3 - 2 * fade))
        density[kazakh] *= margin
        return density

    @property
    def has_japanese_open_ground(self):
        return not self.japanese_open_ground.is_empty

    @cached_property
    def japanese_open_ground(self):
        if OPEN_COMMUNITIES.intersection(
            getattr(self.atlas, "observation_indices", {})
        ):
            return open_ground_geometry(self.atlas, self.source, 255)
        return shapely.GeometryCollection()

    def japanese_woodland_exclusion(self, xy):
        bog, silvergrass = community_types(self.atlas, self.source, xy)
        return bog | silvergrass

    def japanese_communities(self, xy, cover):
        bog, silvergrass = community_types(self.atlas, self.source, xy)
        allowed = np.isin(cover, (10, 20, 30, 60, 90))
        return bog & allowed, silvergrass & allowed

    def steppe(self, xy, cover=None):
        if cover is None:
            cover, _ = self.land_cells(xy)
        eligible = np.isin(cover, (20, 30, 60))
        if eligible.any() and PATAGONIAN_COMMUNITIES.intersection(
            getattr(self.atlas, "community_indices", {})
        ):
            lon, lat = self.coordinates(xy[eligible])
            eligible[eligible] = self.atlas.community_mask(
                lat, lon, PATAGONIAN_COMMUNITIES
            )
            return eligible
        return np.zeros(len(xy), dtype=bool)

    def classify(self, xy):
        return self.groups(
            xy, *self.land_cells(xy, include_wood=self.has_japanese_open_ground)
        )

    def surveyed_dune_grasses(self, xy, groups, eligible):
        legend = getattr(self.atlas, "observation_indices", {})
        if not eligible.any() or not any(
            units.intersection(legend) for _, _, units in WHITE_SANDS_GRASS
        ):
            return
        candidates = np.flatnonzero(eligible)
        lon, lat = self.coordinates(xy[candidates])
        indices, _ = self.atlas.observed_cells(lat, lon)
        for group, taxon, units in WHITE_SANDS_GRASS:
            matches = self.atlas.observation_mask(indices, units)
            matches &= self.atlas.native_mask(lat, lon, taxon)
            groups[candidates[matches]] = group

    def groups(self, xy, cover, ecoregion):
        open_land = np.isin(cover, (20, 30))
        groups = np.zeros(len(xy), dtype=np.uint8)
        groups[open_land & (ecoregion == ACACIA_COMMIPHORA_BUSHLANDS)] = SAVANNA
        groups[
            (open_land | (cover == 10)) & (ecoregion == ARNHEM_LAND_TROPICAL_SAVANNA)
        ] = TOP_END_GRASS
        groups[(open_land | (cover == 60)) & (ecoregion == MOJAVE_DESERT)] = MOJAVE
        upslope = open_land & (ecoregion == NORTH_ISLAND_TEMPERATE_FORESTS)
        if upslope.any():
            elevation = self.source.height(xy[upslope]) + self.source.datum
            groups[upslope] = np.where(elevation >= 1000, TUSSOCK, 0)
        groups[self.steppe(xy, cover)] = PATAGONIAN
        groups[
            (open_land | (cover == 60)) & (ecoregion == MONGOLIAN_MANCHURIAN_GRASSLAND)
        ] = MONGOLIAN_GRASS
        groups[open_land & (ecoregion == SELENGE_ORKHON_FOREST_STEPPE)] = FOREST_STEPPE_GRASS
        groups[(open_land | (cover == 60)) & (ecoregion == KAZAKH_STEPPE)] = (
            KAZAKH_GRASS
        )
        if self.has_japanese_open_ground:
            bog, silvergrass = self.japanese_communities(xy, cover)
            groups[bog] = BOG_GRASS
            groups[silvergrass] = JAPANESE_SILVERGRASS
        self.surveyed_dune_grasses(
            xy, groups, (open_land | (cover == 60)) & (ecoregion == CHIHUAHUAN_DESERT)
        )
        groups[cerrado.open_savanna(cover, ecoregion)] = CERRADO_GRASS
        return groups

    def replaces(self, xy):
        return self.classify(xy) != 0

    def batches(self, surfaces, eye, seed, *, tracks=None):
        candidates = list(
            tile_sites(
                self.source, eye[:2], REACH_M, seed ^ 0x23A9, density=6.2, cell_size=3
            )
        )
        if not candidates:
            return
        xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
        land, ecoregion = self.land_cells(
            xy, include_wood=self.has_japanese_open_ground
        )
        groups = self.groups(xy, land, ecoregion)
        patch = patch_density(self.source, xy, seed, scale=6)
        savanna = groups == CERRADO_GRASS
        if savanna.any():
            patch[savanna] = cerrado.grass_patch(self.source, xy[savanna], seed)
        distance = np.linalg.norm(xy - eye[:2], axis=1)
        middle = np.clip((distance - 13) / 39, 0, 1)
        outer = np.clip((REACH_M - distance) / 23, 0, 1)
        distance_density = 1.0 - 0.84 * middle**2 * (3 - 2 * middle)
        savanna_cover = 0.29 + 0.70 * patch**1.4
        tussock_cover = 0.07 + 0.53 * patch**1.9
        steppe_cover = np.where(
            land == 60, 0.018 + 0.30 * patch**3.2, 0.15 + 0.78 * patch**1.25
        )
        desert_cover = np.where(land == 60, 0.13, 0.38) * patch**1.68
        bog_cover = 0.28 + 0.65 * patch**1.5
        silvergrass = 0.22 + 0.74 * patch**1.7
        grama = 0.012 + 0.34 * patch**2.5
        sacaton = 0.028 + 0.64 * patch**2.2
        top_end = np.where(
            land == 10, 0.055 + 0.48 * patch**1.8, 0.13 + 0.67 * patch**1.38
        )
        probability = np.select(
            (
                groups == SAVANNA,
                groups == TUSSOCK,
                groups == PATAGONIAN,
                groups == MOJAVE,
                groups == BOG_GRASS,
                groups == JAPANESE_SILVERGRASS,
                groups == GYP_GRAMA,
                groups == ALKALI_SACATON,
                groups == TOP_END_GRASS,
            ),
            (
                savanna_cover,
                tussock_cover,
                steppe_cover,
                desert_cover,
                bog_cover,
                silvergrass,
                grama,
                sacaton,
                top_end,
            ),
        )
        steppe = np.isin(groups, STEPPE_GRASSES)
        probability[savanna] = cerrado.grass_fraction(land[savanna], patch[savanna])
        if steppe.any():
            probability[steppe] = self.steppe_density(
                xy[steppe], land[steppe], ecoregion[steppe], seed
            )

        recovery = None
        if steppe.any() and tracks is not None:
            recovery = tracks.plantable_ground()
            apply_track_regrowth(tracks, self.source, xy, probability, steppe, seed)
        probability *= distance_density * outer
        savanna_fade = np.clip((62.0 - distance[savanna]) / 35.0, 0, 1)
        probability[savanna] *= savanna_fade**2 * (3 - 2 * savanna_fade)
        selected = (groups != 0) & (marks[:, 2] < probability)
        if not selected.any():
            return
        xy, marks, groups, patch, distance = (
            values[selected] for values in (xy, marks, groups, patch, distance)
        )
        materials = OPEN_SURFACES
        if np.isin(groups, (BOG_GRASS, JAPANESE_SILVERGRASS)).any():
            materials += ("wetland", "forest floor", "scrub")
        elif (groups == TOP_END_GRASS).any():
            materials += ("forest floor", "scrub")
        elif (groups == CERRADO_GRASS).any():
            materials += ("scrub", "wetland")
        if recovery is not None:
            materials += ("unpaved road",)
        mesh = planting_surface(surfaces, eye[:2], materials)
        if mesh is None:
            return
        heights = surface_elevations(mesh, xy)
        footprint = mesh_footprint(mesh)
        routes = planting_surface(surfaces, eye[:2], ROUTE_MATERIALS)
        if routes is not None:
            occupied = mesh_footprint(routes)
            if recovery is not None:
                occupied = occupied.difference(recovery)
            footprint = footprint.difference(occupied)
        if self.exclusion is not None:
            footprint = footprint.difference(self.exclusion)
        supported = np.isfinite(heights) & shapely.contains_xy(
            footprint, xy[:, 0], xy[:, 1]
        )
        if recovery is not None:
            supported &= np.isin(groups, STEPPE_GRASSES) | ~shapely.intersects_xy(
                recovery, *xy.T
            )
        if not supported.any():
            return
        xy, marks, groups, patch, distance, heights = (
            values[supported]
            for values in (xy, marks, groups, patch, distance, heights)
        )
        anchors = np.column_stack((xy, heights))
        clearance = shapely.distance(footprint.boundary, shapely.points(xy))
        scale = 0.62 + 0.58 * np.mod(marks[:, 0] * 19, 1) + 0.22 * patch
        savanna = groups == CERRADO_GRASS
        scale[savanna] = 0.41 + 1.13 * (
            np.mod(marks[savanna, 0] * 19, 1) ** 1.6
        ) + 0.25 * patch[savanna]
        if recovery is not None:
            on_track = shapely.intersects_xy(recovery, *xy.T)
            scale[on_track] = 0.38 + 0.14 * marks[on_track, 1]
        yield from draw_tufts(
            anchors,
            marks,
            groups,
            distance,
            scale,
            clearance,
            self.dry_savanna,
            dry_top_end=self.dry_top_end,
            steppe_straw=self.steppe_straw,
            cerrado_straw=self.cerrado_straw,
        )


def planting_surface(surfaces, centre, materials=OPEN_SURFACES, *, reach=REACH_M):
    parts = []
    for material in materials:
        if material in surfaces:
            vertices, faces = surfaces[material]
            if not len(faces):
                continue
            triangles = np.asarray(vertices)[np.asarray(faces)]
            keep = np.all(triangles[..., :2].max(axis=1) >= centre - reach - 1, axis=1)
            keep &= np.all(triangles[..., :2].min(axis=1) <= centre + reach + 1, axis=1)
            parts.append(triangles[keep].reshape(-1, 3))
    if not parts or not any(len(part) for part in parts):
        return None
    vertices = np.concatenate(parts)
    return vertices, np.arange(len(vertices), dtype=np.int32).reshape(-1, 3)


def mesh_footprint(mesh):
    vertices, faces = mesh
    polygons = shapely.polygons(vertices[faces][..., :2])
    # Remove round-off gaps between adjacent triangles before measuring clearance.
    panels = polygons[shapely.area(polygons) > 1e-10]
    try:
        return shapely.union_all(panels, grid_size=MESH_FOOTPRINT_GRID_M)
    except shapely.errors.GEOSException:
        # Narrow grade cuts can collapse while the fixed-precision union nodes
        # its edges. Resolve the topology first, then snap the outer rings.
        return shapely.set_precision(shapely.union_all(panels), MESH_FOOTPRINT_GRID_M)


def apply_track_regrowth(tracks, source, xy, density, eligible, seed):
    on_track = eligible & shapely.intersects_xy(tracks.footprint, *xy.T)
    if on_track.any():
        points = xy[on_track]
        pressure = track_pressure(source, points, seed)
        wear = tracks.vegetation_blend(points, pressure)
        blend = track_turf_blend(source, points, seed, wear)
        regrowth = np.maximum(-blend, 0)
        density[on_track] *= 0.75 * regrowth


def rooted_open_sites(
    cover, surfaces, eye_xy, halo, xy, marks, *, materials=OPEN_SURFACES, habitat=None,
    overhang=False, recovery=None,
):
    """Fit roots to exposed ground and measure the space available for crowns."""
    if not len(xy):
        return None
    ground = planting_surface(surfaces, eye_xy, materials, reach=halo + 4)
    if ground is None:
        return None
    domain = mesh_footprint(ground) if habitat is None else habitat
    routes = planting_surface(surfaces, eye_xy, ROUTE_MATERIALS, reach=halo + 4)
    route_footprint = mesh_footprint(routes) if routes is not None else None
    if route_footprint is not None:
        if recovery is not None:
            route_footprint = route_footprint.difference(recovery)
        domain = domain.difference(route_footprint)
    exclusion = cover.exclusion if cover is not None else None
    if exclusion is not None and not overhang:
        domain = domain.difference(exclusion)
    if domain.geom_type == "GeometryCollection":
        domain = shapely.union_all(list(polygons(domain)))
    heights = surface_elevations(ground, xy)
    supported = np.isfinite(heights) & shapely.contains_xy(domain, *xy.T)
    if exclusion is not None and overhang:
        # Overhanging plants still need exposed ground for their roots.
        supported &= ~shapely.intersects_xy(exclusion, *xy.T)
    if not supported.any():
        return None
    xy, marks, heights = (values[supported] for values in (xy, marks, heights))
    if overhang and (route_footprint is None or route_footprint.is_empty):
        clearance = np.full(len(xy), np.inf)
    else:
        barrier = route_footprint if overhang else domain.boundary
        clearance = shapely.distance(barrier, shapely.points(xy))
    return xy, marks, heights, clearance


@cache
def cerrado_tuft(width, height):
    vertices, faces = short_grass_tuft(width=width, height_scale=height, segments=2)
    vertices = vertices * (1.73, 1.73, 1.0)
    return (vertices, faces), np.linalg.norm(vertices[:, :2], axis=1).max()


def cerrado_turf(cover, surfaces, eye, seed, *, tracks=None, paired=()):
    reach = 18.0
    centre = eye[:2]
    lon, lat = cover.coordinates(np.array([centre - reach, centre + reach]))
    bounds = (lon[0], lat[0], lon[1], lat[1])
    if not cover.atlas.contains_ecoregions(bounds, cerrado.OPEN_SAVANNA_REGIONS):
        return
    candidates = list(
        tile_sites(cover.source, centre, reach, seed ^ 0x8CF3, density=62, cell_size=2)
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    land, regions = cover.land_cells(xy)
    open_land = cerrado.open_savanna(land, regions)
    xy, marks, land = (rows[open_land] for rows in (xy, marks, land))
    if not len(xy):
        return
    patch = cerrado.grass_patch(cover.source, xy, seed)
    density = cerrado.sward_fraction(cover.source, xy, land, patch, seed)

    recovery = None
    materials = OPEN_SURFACES + ("scrub", "wetland")
    if tracks is not None:
        recovery = tracks.plantable_ground()
        apply_track_regrowth(tracks, cover.source, xy, density, True, seed)
        materials += ("unpaved road",)

    if paired:
        verges = [trail.regrowth() for trail in paired]
        strength = np.zeros(len(xy))
        for trail, verge in zip(paired, verges, strict=True):
            growing = shapely.intersects_xy(verge, *xy.T)
            influence = trail.influence(shapely.points(xy[growing]))
            strength[growing] = np.maximum(strength[growing], influence)
        verge = shapely.union_all(verges)
        growing = shapely.intersects_xy(verge, *xy.T)
        density[growing] = np.maximum(0.62, density[growing]) * strength[growing]
        recovery = verge if recovery is None else recovery.union(verge)
        materials += ("unpaved path",)
    distance = np.linalg.norm(xy - centre, axis=1)
    fade = np.clip((reach - distance) / 11, 0, 1)
    present = marks[:, 2] < density * fade**2 * (3 - 2 * fade)
    marks = np.column_stack((marks, land))
    rooted = rooted_open_sites(
        cover,
        surfaces,
        centre,
        reach,
        xy[present],
        marks[present],
        materials=materials,
        recovery=recovery,
    )
    if rooted is None:
        return
    xy, marks, heights, clearance = rooted
    scale = 0.55 + 0.95 * np.mod(13 * marks[:, 0], 1)
    if recovery is not None:
        scale[shapely.intersects_xy(recovery, *xy.T)] *= 0.72
    anchors = np.column_stack((xy, heights - 0.006))
    dry = marks[:, 1] < cerrado.sward_straw(cover.cerrado_straw, marks[:, 3])
    for material, group, (geometry, radius) in (
        (cerrado.GREEN_BLADES, ~dry, cerrado_tuft(0.024, 0.95)),
        (cerrado.DRY_BLADES, dry, cerrado_tuft(0.016, 0.83)),
    ):
        fitted = np.minimum(scale, (clearance - 0.007) / radius)
        group &= fitted >= 0.35
        if group.any():
            yield (
                material,
                *scatter_mesh(
                    geometry, anchors[group], 2 * np.pi * marks[group, 0], fitted[group]
                ),
            )


def steppe_turf(cover, surfaces, eye, seed, *, tracks=None):
    if cover.steppe_ecoregion is None:
        return
    reach = 18.0
    candidates = list(
        tile_sites(cover.source, eye[:2], reach, seed ^ 0x5B20, density=42, cell_size=2)
    )
    if not candidates:
        return
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    land, ecoregion = cover.land_cells(xy)
    distance = np.linalg.norm(xy - eye[:2], axis=1)
    fade = np.clip((reach - distance) / (reach - 5), 0, 1)
    density = sward_fraction(
        cover.steppe_density(xy, land, ecoregion, seed), land, ecoregion
    )
    steppe = np.isin(ecoregion, STEPPE_ECOREGIONS)

    recovery = None
    materials = OPEN_SURFACES
    if tracks is not None:
        recovery = tracks.plantable_ground()
        apply_track_regrowth(tracks, cover.source, xy, density, steppe, seed)
        materials += ("unpaved road",)
    present = steppe & (marks[:, 2] < density * fade**2 * (3 - 2 * fade))
    # Keep the atlas region with each seed while fitting roots to the surface.
    marks = np.column_stack((marks, ecoregion))
    rooted = rooted_open_sites(
        cover, surfaces, eye[:2], reach, xy[present], marks[present],
        materials=materials, recovery=recovery,
    )
    if rooted is None:
        return
    xy, marks, heights, clearance = rooted
    scale = 0.70 + 0.53 * marks[:, 0]
    if recovery is not None:
        on_track = shapely.intersects_xy(recovery, *xy.T)
        scale[on_track] *= 0.84
    anchors = np.column_stack((xy, heights - 0.006))
    dry = marks[:, 1] < cover.steppe_straw
    forest_steppe = marks[:, 3] == SELENGE_ORKHON_FOREST_STEPPE
    for group, geometry in (
        (~forest_steppe, short_grass_tuft()),
        (forest_steppe, short_grass_tuft(width=0.005, height_scale=0.48, segments=2)),
    ):
        if not group.any():
            continue
        radius = np.linalg.norm(geometry[0][:, :2], axis=1).max()
        fitted = np.minimum(scale, (clearance - 0.01) / radius)
        for material, mask in (("steppe grass blades", ~dry), ("steppe straw blades", dry)):
            show = group & mask & (fitted >= 0.35)
            if show.any():
                yield (
                    material,
                    *scatter_mesh(
                        geometry, anchors[show],
                        2 * np.pi * marks[show, 0], fitted[show],
                    ),
                )


@cache
def tuft_geometry(profile, detailed, variant):
    blades, shape, spread, droop = TUFT_FORMS[profile]
    if not detailed:
        blades = (blades + 2) // 3
    seed = 0x9A43 + 113 * profile + 47 * variant
    segments = 5 if detailed else 3
    if profile == CERRADO_GRASS:
        segments -= 1
    mesh = graminoid_tuft_mesh(seed, blades, segments)
    vertices = mesh["vertices"] * shape
    rng = np.random.default_rng(seed ^ 128)
    splay = rng.uniform(0.1, 1.0, blades)[mesh["blade_index"]]
    radial_angle = mesh["blade_index"] * 2.39996 + rng.uniform(0, 2 * np.pi)
    directions = np.column_stack((np.cos(radial_angle), np.sin(radial_angle)))
    along = mesh["uv"][:, 1]
    offset = splay * (0.02 + spread * along)
    vertices[:, :2] += directions * offset[:, None]
    vertices[:, 2] -= droop * splay * along**2
    vertices[:, 2] = np.maximum(vertices[:, 2], -0.025)
    radius = np.linalg.norm(vertices[:, :2], axis=1).max()
    return (vertices, mesh["faces"]), radius


def draw_tufts(
    anchors,
    marks,
    groups,
    distance,
    scale,
    clearance,
    dry_savanna,
    *,
    dry_top_end=False,
    steppe_straw=0.58,
    cerrado_straw=0.12,
):
    dry_share = np.choose(
        groups,
        (
            0,
            0.82 if dry_savanna else 0.15,
            0.77,
            0.84,
            0.82,
            0.25,
            0.14,
            0.62,
            0.48,
            0.64 if dry_top_end else 0.19,
            steppe_straw,
            steppe_straw,
            steppe_straw,
            cerrado_straw,
        ),
    )
    dry = marks[:, 1] < dry_share
    angles = 2 * np.pi * marks[:, 0]
    variants = np.floor(np.mod(marks[:, 0] * 11, 1) * 3).astype(int)
    near = distance < 21 + 7 * marks[:, 1]
    savanna = groups == CERRADO_GRASS
    near[savanna] = distance[savanna] < 13 + 6 * marks[savanna, 1]
    for profile, green, straw in (
        (SAVANNA, "savanna grass blades", "savanna straw blades"),
        (TUSSOCK, "tussock green blades", "tussock straw blades"),
        (PATAGONIAN, "patagonian grass blades", "patagonian straw blades"),
        (MOJAVE, "mojave grass blades", "mojave straw blades"),
        (BOG_GRASS, "bog grass blades", "bog grass straw"),
        (JAPANESE_SILVERGRASS, "silvergrass blades", "silvergrass straw"),
        (GYP_GRAMA, "gyp grama blades", "gyp grama straw"),
        (ALKALI_SACATON, "alkali sacaton blades", "alkali sacaton straw"),
        (TOP_END_GRASS, "savanna grass blades", "savanna straw blades"),
        (MONGOLIAN_GRASS, "steppe grass blades", "steppe straw blades"),
        (KAZAKH_GRASS, "steppe grass blades", "steppe straw blades"),
        (FOREST_STEPPE_GRASS, "steppe grass blades", "steppe straw blades"),
        (CERRADO_GRASS, cerrado.GREEN_BLADES, cerrado.DRY_BLADES),
    ):
        for detailed in (False, True):
            for variant in range(3):
                group = (groups == profile) & (near == detailed) & (variants == variant)
                if not group.any():
                    continue
                geometry, radius = tuft_geometry(profile, detailed, variant)
                fitted = np.minimum(scale, (clearance - 0.015) / radius)
                group &= fitted >= 0.35
                for name, mask in ((green, group & ~dry), (straw, group & dry)):
                    if mask.any():
                        yield (
                            name,
                            *scatter_mesh(
                                geometry, anchors[mask], angles[mask], fitted[mask]
                            ),
                        )
