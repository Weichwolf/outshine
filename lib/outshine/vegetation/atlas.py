"""Offline source layers and habitat evidence on a shared geographic grid."""

import hashlib
import io
import json
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from math import isfinite
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import Point

from ..terrain.land_cover import COVER_PRIORITY, cover_material
from .species_catalog import load_species_catalog

TILE_CELLS = 240
CELLS_PER_DEGREE = 12_000
TILES_PER_DEGREE = CELLS_PER_DEGREE // TILE_CELLS
SOIL_LAYERS = ("sand", "silt", "clay", "cfvo", "soc")
NO_SOIL = -32768
MANGROVE_COVER = 95
MANGROVE_EXTENT_SOURCE = "global_mangrove_watch"
COVER_CLASSES = {
    10: "wood",
    20: "scrub",
    30: "grass",
    40: "cropland",
    50: "settlement",
    60: "sparse",
    70: "ice",
    80: "water",
    90: "wetland",
    MANGROVE_COVER: "mangrove",
    100: "moss and lichen",
}
MAPPED_CLASSES = frozenset(COVER_CLASSES.values()) | {
    "meadow",
    "orchard",
    "vineyard",
    "sand",
    "scree",
    "bare rock",
    "quarry",
}
CROP_SURFACES = {"green crop", "dry crop", "field soil"}
GROWTH_FORMS = {
    "wood": ("trees", "shrubs", "herbs", "graminoids"),
    "scrub": ("shrubs", "herbs", "graminoids"),
    "grass": ("graminoids", "herbs"),
    "meadow": ("graminoids", "herbs"),
    "wetland": ("wetland graminoids", "wetland herbs"),
    "mangrove": ("mangrove trees", "wetland herbs"),
    "moss and lichen": ("mosses and lichens",),
    "sparse": ("sparse herbs", "sparse shrubs"),
}
DESERT_BIOME = 13
WOODED_BIOMES = {
    1: ("evergreen broadleaf trees", "lianas", "ferns", "shade herbs"),
    2: ("drought-deciduous trees", "dry woodland shrubs", "herbs"),
    3: ("conifers", "broadleaf trees", "herbs"),
    4: ("deciduous broadleaf trees", "shrubs", "herbs", "graminoids"),
    5: ("conifers", "broadleaf trees", "ferns", "shrubs"),
    6: ("boreal conifers", "dwarf shrubs", "mosses"),
    7: ("open woodland trees", "shrubs", "graminoids"),
    12: ("sclerophyll trees", "sclerophyll shrubs", "herbs"),
}
RASTER_DTYPES = {
    "cover": np.dtype("u1"),
    "ecoregion": np.dtype("<u2"),
    "botanical": np.dtype("<u2"),
    **dict.fromkeys(SOIL_LAYERS, np.dtype("<i2")),
}
COMMUNITY_DTYPE = np.dtype("<u2")
OBSERVATION_DTYPE = np.dtype("<u2")
GEOLOGY_DTYPE = np.dtype("<u2")


def tile_bounds(key):
    x, y = key
    return (
        x / TILES_PER_DEGREE - 180,
        90 - (y + 1) / TILES_PER_DEGREE,
        (x + 1) / TILES_PER_DEGREE - 180,
        90 - y / TILES_PER_DEGREE,
    )


def _window_tile_keys(bounds):
    west, south, east, north = bounds
    first, _ = grid_cell(min(90, north), (west + 180) % 360 - 180)
    last, _ = grid_cell(max(-90, south), (east + 180) % 360 - 180)
    columns = 360 * TILES_PER_DEGREE
    count = columns if east - west >= 360 else (last[0] - first[0]) % columns + 1
    for offset in range(count):
        x = (first[0] + offset) % columns
        for y in range(first[1], last[1] + 1):
            yield x, y


def grid_indices(latitude, longitude):
    latitude, longitude = np.broadcast_arrays(
        np.asarray(latitude, dtype=float), np.asarray(longitude, dtype=float)
    )
    if not (
        np.isfinite(latitude).all()
        and np.isfinite(longitude).all()
        and (np.abs(latitude) <= 90).all()
        and (np.abs(longitude) <= 180).all()
    ):
        raise ValueError("latitude and longitude outside the atlas grid")
    x = np.floor((longitude + 180) * CELLS_PER_DEGREE + 1e-8).astype(np.int32)
    y = np.minimum(
        np.floor((90 - latitude) * CELLS_PER_DEGREE + 1e-8).astype(np.int32),
        180 * CELLS_PER_DEGREE - 1,
    )
    return x % (360 * CELLS_PER_DEGREE), y


def grid_cell(latitude, longitude):
    x, y = map(int, grid_indices(latitude, longitude))
    return (x // TILE_CELLS, y // TILE_CELLS), (y % TILE_CELLS, x % TILE_CELLS)


def tile_name(key):
    return f"{key[0]}-{key[1]}"


@dataclass(frozen=True, slots=True)
class SoilPrior:
    sand_g_kg: int | None
    silt_g_kg: int | None
    clay_g_kg: int | None
    coarse_fragments_pct: float | None
    organic_carbon_g_kg: float | None


@dataclass(frozen=True, slots=True)
class VegetationObservation:
    map_unit: str
    label: str
    height_class: int
    density_class: int
    map_year: int | None = None
    canopy_taxa: tuple[tuple[str, int], ...] = ()
    herb_cover_pct: int | None = None
    shrub_cover_pct: int | None = None
    shrub_height_dm: int | None = None
    shrub_formation: str | None = None
    cover: str | None = None
    growth_forms: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "canopy_taxa", tuple(map(tuple, self.canopy_taxa)))
        object.__setattr__(self, "growth_forms", tuple(self.growth_forms))
        if self.cover is not None and self.cover not in MAPPED_CLASSES:
            raise ValueError(f"unknown observed vegetation cover {self.cover!r}")


@dataclass(frozen=True, slots=True)
class GeologyObservation:
    map_unit: str
    label: str
    lithology: str
    surface_form: str | None = None


@dataclass(frozen=True, slots=True)
class RecordedTree:
    source: str
    asset_id: str
    taxon: str
    longitude: float
    latitude: float
    height_m: float
    canopy_ns_m: float | None
    dbh_m: float | None
    girth_m: float | None = None
    lee_heading_deg: float | None = None

    def __post_init__(self):
        if self.lee_heading_deg is not None and not 0 <= self.lee_heading_deg < 360:
            raise ValueError("tree lee heading must be in [0, 360) degrees")


@dataclass(frozen=True, slots=True)
class HabitatSample:
    cover: str | None
    cover_source: str | None
    worldcover_code: int | None
    ecoregion_id: int | None
    biome_id: int | None
    botanical_region: str | None
    growth_forms: tuple[str, ...]
    native_candidates: tuple[str, ...]
    introduced_candidates: tuple[str, ...]
    soil: SoilPrior | None
    potential_community: str | None = None
    observed_vegetation: VegetationObservation | None = None
    geology: GeologyObservation | None = None


def soil_prior(values):
    sand, silt, clay, fragments, carbon = (
        None if value == NO_SOIL else value for value in values
    )
    if all(value is None for value in (sand, silt, clay, fragments, carbon)):
        return None
    return SoilPrior(
        sand,
        silt,
        clay,
        None if fragments is None else fragments / 10,
        None if carbon is None else carbon / 10,
    )


def mapped_cover_at(features, xy):
    point = Point(xy)
    covers = set()
    for layer, geometry, props in features:
        if layer == "water":
            if geometry.covers(point):
                return "water"
        elif layer == "building":
            if geometry.covers(point):
                covers.add("settlement")
        elif layer in ("landcover", "landuse"):
            name = cover_material(layer, props)
            if name and geometry.covers(point):
                covers.add(name)
    if "settlement" in covers:
        return "settlement"
    name = max(covers, key=COVER_PRIORITY.__getitem__, default=None)
    return "cropland" if name in CROP_SURFACES else name


@dataclass(frozen=True)
class CoastalBoulder:
    """Photo-constrained footprint axes and exposed height on a solved support."""

    identifier: int
    longitude: float
    latitude: float
    radius_along_m: float
    radius_across_m: float
    height_m: float
    bearing_deg: float
    roundness: float
    fluting: float
    intertidal: bool
    profile: str = "granite"
    lake_source_id: str | None = None

    def __post_init__(self):
        values = (
            self.longitude, self.latitude, self.radius_along_m, self.radius_across_m,
            self.height_m, self.bearing_deg, self.roundness, self.fluting,
        )
        if (
            not isinstance(self.identifier, int)
            or self.identifier <= 0
            or not all(map(isfinite, values))
            or abs(self.longitude) > 180
            or abs(self.latitude) > 90
            or min(self.radius_along_m, self.radius_across_m, self.height_m) <= 0
            or max(self.radius_along_m, self.radius_across_m, self.height_m) > 75
            or not 0 <= self.roundness <= 1
            or not 0 <= self.fluting <= 1
            or self.profile not in ("granite", "septarian")
            or (
                self.lake_source_id is not None
                and (
                    not isinstance(self.lake_source_id, str)
                    or not self.lake_source_id
                    or self.profile != "granite"
                )
            )
        ):
            raise ValueError(f"invalid coastal boulder observation {self.identifier}")


class VegetationAtlas:
    """Read versioned tiles and report evidence separately from planting decisions."""

    def __init__(self, root):
        self.root = Path(root)
        self.manifest = json.loads(
            (self.root / "atlas.json").read_text(encoding="utf-8")
        )
        if self.manifest["format"] != "outshine-vegetation-atlas-1":
            raise ValueError("unsupported vegetation atlas format")
        species_digest = self.manifest["sources"]["species"]["catalog_sha256"]
        if species_digest is None:
            raise ValueError("atlas requires a matching species catalogue")
        self.species = load_species_catalog(species_digest)
        self.communities = tuple(self.manifest.get("potential_communities", ("",)))
        self.community_indices = {
            code: index for index, code in enumerate(self.communities) if code
        }
        self.observations = (
            None,
            *(
                VegetationObservation(**row)
                for row in self.manifest.get("observations", ())
            ),
        )
        self.observation_indices = {}
        for index, record in enumerate(self.observations[1:], 1):
            self.observation_indices.setdefault(record.map_unit, []).append(index)
        self.woodland_indices = tuple(
            index
            for index, record in enumerate(self.observations[1:], 1)
            if record.cover == "wood"
        )
        self.geology = (
            None,
            *(GeologyObservation(**row) for row in self.manifest.get("geology", ())),
        )
        self.geology_indices = {
            row.map_unit: index for index, row in enumerate(self.geology[1:], 1)
        }
        forms = {}
        for index, row in enumerate(self.geology[1:], 1):
            if row.surface_form is not None:
                forms.setdefault(row.surface_form, []).append(index)
        self.geology_forms = {form: tuple(indices) for form, indices in forms.items()}
        self.coastal_boulders = tuple(
            CoastalBoulder(**row) for row in self.manifest.get("coastal_boulders", ())
        )
        if len({row.identifier for row in self.coastal_boulders}) != len(self.coastal_boulders):
            raise ValueError("duplicate coastal boulder observation")
        self._density_classes = np.array(
            [0, *(row.density_class for row in self.observations[1:])], dtype=np.uint8
        )
        self.shore_substrates = {
            tuple(row["water_key"]): row["profile"]
            for row in self.manifest.get("shore_substrates", ())
        }
        self.water_optics = tuple(self.manifest.get("water_optics", ()))
        self.dry_pans = {}
        for row in self.manifest.get("dry_pans", ()):
            for tile in row["tiles"]:
                self.dry_pans.setdefault(tuple(tile), {})[row["landcover_id"]] = (
                    row.get("standing_dead")
                )
        self.sand_tiles = {}
        for row in self.manifest.get("sand_tiles", ()):
            for tile in row["tiles"]:
                self.sand_tiles.setdefault(tuple(tile), {}).update(
                    dict.fromkeys(row["landcover_ids"], row["profile"])
                )
        self.mineral_road_tiles = {}
        for row in self.manifest.get("mineral_road_tiles", ()):
            for tile in row["tiles"]:
                self.mineral_road_tiles.setdefault(tuple(tile), {}).update(
                    dict.fromkeys(row["road_ids"], row["profile"])
                )
        self._recorded_trees = {
            name: tuple(RecordedTree(**record) for record in rows)
            for name, rows in self.manifest.get("recorded_trees", {}).items()
        }
        self._shingle_beaches = {}
        for row in self.manifest.get("shingle_beaches", ()):
            point = row["longitude"], row["latitude"]
            key, _ = grid_cell(point[1], point[0])
            self._shingle_beaches.setdefault(key, []).append(point)
        self._tiles = lru_cache(maxsize=12)(self._load_tile)
        self.background_cover = tuple(self.manifest.get("background_cover", ()))
        self._background_windows = lru_cache(maxsize=4)(self._load_background_window)

    def recorded_trees(self, bounds):
        """Read individual tree records in a possibly wrapped geographic window."""
        west, south, east, north = bounds
        if not self._recorded_trees:
            return
        for key in _window_tile_keys(bounds):
            for tree in self._recorded_trees.get(tile_name(key), ()):
                if (tree.longitude - west) % 360 <= east - west and south <= tree.latitude <= north:
                    yield tree

    def shingle_beaches(self, bounds):
        """Read gravel observations that select mapped beaches within a window."""
        if not self._shingle_beaches:
            return
        west, south, east, north = bounds
        for key in _window_tile_keys(bounds):
            for lon, lat in self._shingle_beaches.get(key, ()):
                if (lon - west) % 360 <= east - west and south <= lat <= north:
                    yield lon, lat

    def sand_deposits(self, extent):
        yield from self._surface_shapes(extent, "sand_deposits", "sand deposit")

    def sand_vegetation(self, extent):
        yield from self._surface_shapes(extent, "sand_vegetation", "vegetation on mapped sand")

    def rock_outcrops(self, extent):
        yield from self._surface_shapes(extent, "rock_outcrops", "rock outcrop")

    def sandstone_slabs(self, bounds):
        west, south, east, north = bounds
        return (
            row for row in self.manifest.get("sandstone_slabs", ())
            if west <= row["longitude"] <= east and south <= row["latitude"] <= north
        )

    def mineral_surfaces(self, extent):
        yield from self._surface_shapes(extent, "mineral_surfaces", "mineral surface")

    def rocky_grasslands(self, extent):
        yield from self._surface_shapes(extent, "rocky_grasslands", "rocky grassland")

    def upland_heaths(self, extent):
        yield from self._surface_shapes(extent, "upland_heaths", "upland heath")

    def moraine_deposits(self, extent):
        yield from self._surface_shapes(extent, "moraine_deposits", "moraine deposit")

    def coastal_strands(self, extent):
        yield from self._surface_shapes(extent, "coastal_strands", "coastal strand")

    def coastal_habitats(self, extent):
        yield from self._surface_shapes(extent, "coastal_habitats", "coastal habitat")

    def forest_stands(self, extent):
        rows = {row["profile"]: row for row in self.manifest.get("forest_stands", ())}
        for profile, footprint in self._surface_shapes(extent, "forest_stands", "forest stand"):
            if extent.intersects(footprint):
                yield rows[profile], footprint

    def forest_structure(self, extent, year):
        records = self.manifest.get("forest_structures", ())
        if existing := self.manifest.get("forest_structure"):
            records = (*records, existing)
        record = next((
            row for row in records
            if year in row.get("camera_years", (row["year"],))
            and extent.intersects(shapely.box(*row["bounds"]))
        ), None)
        if record is None:
            return None
        digest = record["sha256"]
        data = (self.root / f"forest-structure-{digest}.npz").read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("changed forest structure window")
        with np.load(io.BytesIO(data), allow_pickle=False) as archive:
            return record["transform"], archive["height"], archive["cover"]

    def woodland_openings(self, extent, utc):
        """Use earlier, recent confirmed loss as an early-regrowth prior."""
        def recent(row):
            first = date.fromisoformat(row["first_month"] + "-01")
            months = 12 * (utc.year - first.year) + utc.month - first.month
            # Detection is precise to a month. The five-year regrowth window is a model default.
            return 0 < months <= 60

        for _, footprint in self._surface_shapes(
            extent, "woodland_openings", "woodland opening", select=recent,
        ):
            yield footprint.intersection(extent)

    def surveyed_woodland_openings(self, extent):
        for _, footprint in self._surface_shapes(
            extent, "surveyed_woodland_openings", "surveyed woodland opening",
        ):
            yield footprint.intersection(extent)

    def _surface_shapes(self, extent, field, label, *, select=None):
        for row in self.manifest.get(field, ()):
            if not extent.intersects(shapely.box(*row["bounds"])) or (select and not select(row)):
                continue
            profile, digest = row["profile"], row["sha256"]
            data = (self.root / f"{profile}-{digest}.wkb").read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"changed vegetation atlas {label} {profile}")
            yield profile, shapely.from_wkb(data)

    def _load_tile(self, name):
        record = self.manifest["tiles"].get(name)
        if record is None:
            return None
        digest = record["sha256"]
        data = (self.root / f"{name}-{digest}.npz").read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"changed vegetation atlas tile {name}")
        dtypes = RASTER_DTYPES
        if record.get("potential_community"):
            dtypes = dtypes | {"community": COMMUNITY_DTYPE}
        if record.get("observed_vegetation"):
            dtypes = dtypes | {"observation": OBSERVATION_DTYPE}
        if record.get("geology"):
            dtypes = dtypes | {"geology": GEOLOGY_DTYPE}
        if record.get("mangrove_extent"):
            dtypes = dtypes | {"mangrove_extent": np.dtype("u1")}
        with np.load(io.BytesIO(data), allow_pickle=False) as archive:
            layers = {layer: archive[layer] for layer in dtypes}
        if any(
            array.shape != (TILE_CELLS, TILE_CELLS) or array.dtype != dtypes[layer]
            for layer, array in layers.items()
        ):
            raise ValueError(f"invalid vegetation atlas tile {name}")
        if "community" in layers and layers["community"].max() >= len(self.communities):
            raise ValueError(
                f"unknown potential community in vegetation atlas tile {name}"
            )
        if "observation" in layers and layers["observation"].max() >= len(
            self.observations
        ):
            raise ValueError(f"unknown observed vegetation in atlas tile {name}")
        if "geology" in layers and layers["geology"].max() >= len(self.geology):
            raise ValueError(f"unknown geology in atlas tile {name}")
        if "mangrove_extent" in layers and layers["mangrove_extent"].max() > 1:
            raise ValueError(f"invalid mangrove extent in vegetation atlas tile {name}")
        return layers

    def land_cells(self, latitude, longitude):
        """Read cover codes and ecoregion IDs for broadcast geographic positions."""
        return self._cells(latitude, longitude, {"cover": "u1", "ecoregion": "<u2"})

    def _load_background_window(self, digest, shape):
        payload = (self.root / f"background-cover-{digest}.npz").read_bytes()
        if hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError("changed vegetation atlas background cover")
        with np.load(io.BytesIO(payload), allow_pickle=False) as archive:
            layers = archive["cover"], archive["forest"]
        if (
            any(layer.dtype != np.uint8 or layer.shape != shape for layer in layers)
            or layers[1].max() > 2
        ):
            raise ValueError("invalid vegetation atlas background cover")
        return layers

    def background_cells(self, latitude, longitude):
        """Read background cover and evergreen or broadleaf group evidence."""
        x, y = grid_indices(latitude, longitude)
        cover = np.zeros(x.shape, dtype=np.uint8)
        forest = np.zeros_like(cover)
        for record in self.background_cover:
            left, top = record["origin"]
            height, width = record["shape"]
            cols, rows = x - left, y - top
            inside = (cols >= 0) & (cols < width) & (rows >= 0) & (rows < height)
            if not inside.any():
                continue
            classes, groups = self._background_windows(record["sha256"], (height, width))
            index = rows[inside], cols[inside]
            cover[inside] = np.where(cover[inside], cover[inside], classes[index])
            forest[inside] = np.where(forest[inside], forest[inside], groups[index])
        return cover, forest

    def mangrove_cells(self, latitude, longitude):
        """Join positive mangrove extent evidence with the WorldCover fallback."""
        cover, regions, extent = self._cells(
            latitude, longitude, {"cover": "u1", "ecoregion": "<u2", "mangrove_extent": "u1"},
        )
        return (cover == MANGROVE_COVER) | (extent == 1), regions

    def native_mask(self, latitude, longitude, taxon, *, regional_fallback=None):
        """Use an explicit ecoregion crosswalk only where botanical coverage is missing."""
        regions = self.manifest["botanical_regions"]
        indices = self._cells(latitude, longitude, {"botanical": "<u2"})[0]
        native_indices = [
            index
            for index in np.unique(indices)
            if regions[index] and taxon in self.species.candidate_ids((regions[index],))
        ]
        native = np.isin(indices, native_indices)
        if regional_fallback and (missing := indices == 0).any():
            applicable = [
                ecoregion
                for ecoregion, region in regional_fallback.items()
                if taxon in self.species.candidate_ids((region,))
            ]
            (ecoregions,) = self._cells(latitude, longitude, {"ecoregion": "<u2"})
            native |= missing & np.isin(ecoregions, applicable)
        return native

    def community_mask(self, latitude, longitude, codes):
        """Select mapped potential communities. Missing coverage remains unknown."""
        accepted = [
            self.community_indices[code]
            for code in codes
            if code in self.community_indices
        ]
        if not accepted:
            return np.zeros(np.broadcast(latitude, longitude).shape, dtype=bool)
        (community,) = self._cells(latitude, longitude, {"community": COMMUNITY_DTYPE})
        return np.isin(community, accepted)

    def observed_cells(self, latitude, longitude):
        """Return indexed mapped observations and their source density classes."""
        (indices,) = self._cells(
            latitude, longitude, {"observation": OBSERVATION_DTYPE}
        )
        return indices, self._density_classes[indices]

    def observation_mask(self, indices, codes):
        return np.isin(
            indices,
            [
                index
                for code in codes
                for index in self.observation_indices.get(code, ())
            ],
        )

    def observed_woodland(self, latitude, longitude):
        """Use inventory woodland in tree cells and where satellite cover is missing."""
        cover, observed = self._cells(
            latitude, longitude, {"cover": "u1", "observation": OBSERVATION_DTYPE}
        )
        return np.isin(observed, self.woodland_indices) & np.isin(cover, (0, 10))

    def geology_cells(self, latitude, longitude):
        return self._cells(latitude, longitude, {"geology": GEOLOGY_DTYPE})[0]

    def organic_carbon_cells(self, latitude, longitude):
        """Return SoilGrids organic carbon in g/kg, with missing windows as NaN."""
        (carbon,) = self._cells(latitude, longitude, {"soc": "<i2"}, fill=NO_SOIL)
        return np.where(carbon == NO_SOIL, np.nan, carbon / 10)

    def geology_mask(self, indices, codes):
        return np.isin(
            indices,
            [
                self.geology_indices[code]
                for code in codes
                if code in self.geology_indices
            ],
        )

    def community_windows(self, bounds):
        """Report available tiles without reading their raster payloads."""
        return self.evidence_windows(bounds, "potential_community")

    def evidence_windows(self, bounds, field):
        for _, tile in self._evidence_tiles(bounds, field):
            yield tile

    def contains_ecoregions(self, bounds, regions):
        """Check ecoregions in the WorldCover tiles that intersect the window."""
        return any(
            np.isin(self._tiles(name)["ecoregion"], regions).any()
            for name, _ in self._evidence_tiles(bounds, "worldcover")
        )

    def contains_observations(self, bounds, codes):
        return any(
            self.observation_mask(self._tiles(name)["observation"], codes).any()
            for name, _ in self._evidence_tiles(bounds, "observed_vegetation")
        )

    def contains_communities(self, bounds, codes):
        indices = [self.community_indices[code] for code in codes if code in self.community_indices]
        return bool(indices) and any(
            np.isin(self._tiles(name)["community"], indices).any()
            for name, _ in self._evidence_tiles(bounds, "potential_community")
        )

    def _evidence_tiles(self, bounds, field):
        west, south, east, north = bounds
        for name, record in self.manifest["tiles"].items():
            if not record.get(field):
                continue
            tile = tile_bounds(tuple(map(int, name.split("-"))))
            if (
                tile[0] < east
                and tile[2] > west
                and tile[1] < north
                and tile[3] > south
            ):
                yield name, tile

    def _cells(self, latitude, longitude, fields, *, fill=0):
        x, y = grid_indices(latitude, longitude)
        values = tuple(np.full(x.shape, fill, dtype=dtype) for dtype in fields.values())
        keys, owners = np.unique(
            np.column_stack((x.ravel(), y.ravel())) // TILE_CELLS,
            axis=0,
            return_inverse=True,
        )
        owners = owners.ravel()
        order = np.argsort(owners, kind="stable")
        stops = np.r_[0, np.cumsum(np.bincount(owners, minlength=len(keys)))]
        for (column, row), first, stop in zip(keys, stops[:-1], stops[1:], strict=True):
            layers = self._tiles(tile_name((column, row)))
            if layers is None:
                continue
            rows = order[first:stop]
            cells = y.ravel()[rows] % TILE_CELLS, x.ravel()[rows] % TILE_CELLS
            for name, result in zip(fields, values, strict=True):
                if name in layers:
                    result.ravel()[rows] = layers[name][cells]
        return values

    def sample(self, latitude, longitude, *, mapped_cover=None):
        if mapped_cover is not None and mapped_cover not in MAPPED_CLASSES:
            raise ValueError(f"unknown mapped cover {mapped_cover!r}")
        key, cell = grid_cell(latitude, longitude)
        layers = self._tiles(tile_name(key))
        code = ecoregion = region = soil = community = observation = geology = None
        if layers is not None:
            code = int(layers["cover"][cell]) or None
            ecoregion = int(layers["ecoregion"][cell]) or None
            region_index = int(layers["botanical"][cell])
            region = self.manifest["botanical_regions"][region_index] or None
            soil = soil_prior(int(layers[layer][cell]) for layer in SOIL_LAYERS)
            if "community" in layers:
                community = self.communities[layers["community"][cell]] or None
            if "observation" in layers:
                observation = self.observations[layers["observation"][cell]]
            if "geology" in layers:
                geology = self.geology[layers["geology"][cell]]
        cover = COVER_CLASSES.get(code)
        source = "worldcover" if cover else None
        if mapped_cover is not None:
            cover, source = mapped_cover, "mapped"
        elif (
            layers is not None and "mangrove_extent" in layers and layers["mangrove_extent"][cell]
        ):
            cover, source = "mangrove", MANGROVE_EXTENT_SOURCE
        elif (
            observation is not None
            and observation.cover == "wood"
            and code in (None, 10)
        ):
            cover, source = "wood", observation.map_unit
        regions = (region,) if region else ()
        ecoregion_info = self.manifest["ecoregions"].get(str(ecoregion))
        biome = int(ecoregion_info[1]) if ecoregion_info else None
        forms = GROWTH_FORMS.get(cover, ())
        if cover == "wood":
            forms = WOODED_BIOMES.get(biome, forms)
            if observation is not None and observation.cover == cover:
                forms = observation.growth_forms or forms
        return HabitatSample(
            cover,
            source,
            code,
            ecoregion,
            biome,
            region,
            forms,
            self.species.candidate_ids(regions),
            self.species.candidate_ids(regions, introduced=True),
            soil,
            community,
            observation,
            geology,
        )

    def sample_local(self, source, xy):
        """Join the regional layers with the Python scene's mapped footprint."""
        longitude, latitude = np.asarray(xy) / source.metres + [source.lon, source.lat]
        return self.sample(
            latitude, longitude, mapped_cover=mapped_cover_at(source.features, xy)
        )
