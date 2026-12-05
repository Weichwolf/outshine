"""Build the pilot's versioned atlas from cached or explicitly acquired layers."""

import argparse
import csv
import hashlib
import io
import json
import shutil
import sqlite3
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from math import ceil, floor
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import urlencode
from urllib.request import urlopen
from zipfile import ZipFile
from zlib import crc32

import mapbox_vector_tile
import numpy as np
import rasterio
import shapefile
import shapely
from outshine.sources.raster import pinned_raster_window
from outshine.sources.tiles import tile_geography
from outshine.terrain.evaporite import EVAPORITE_UNIT
from outshine.terrain.glacial_blocks import LETTERFRACK_GRANODIORITE
from outshine.terrain.moraine import MORAINE_PROFILE
from outshine.terrain.quartzite import BALDIM_NAMESPACE, BALDIM_SOURCE
from outshine.terrain.ravine_blocks import RAVINE_GRANITE_FORM
from outshine.terrain.sandstone import (
    COASTAL_STRATA_UNITS,
    KORBOUS_SANDSTONE_UNIT,
    PENINSULA_SANDSTONE_UNIT,
    SANDSTONE_UNIT,
    SERRA_OUTCROP,
    SERRA_SANDSTONE_UNIT,
    WADI_SANDSTONE_UNIT,
)
from outshine.terrain.volcanic import (
    BASALT_BANK_FORM,
    BASALT_FORM,
    BLOCK_LAVA_FORM,
    PAHOEHOE_FORM,
    SCORIA_FORM,
    SLAB_LAVA_FORM,
)
from outshine.vegetation.atlantic_bog import (
    ATLANTIC_BLANKET_BOG,
    IRISH_PEAT_BOUNDS,
    MOUNTAIN_BLANKET_BOG,
)
from outshine.vegetation.atlas import (
    CELLS_PER_DEGREE,
    MANGROVE_EXTENT_SOURCE,
    NO_SOIL,
    SOIL_LAYERS,
    TILE_CELLS,
    TILES_PER_DEGREE,
    grid_cell,
    tile_bounds,
    tile_name,
)
from outshine.vegetation.cliff_heath import WA_CLIFF_HEATH
from outshine.vegetation.coastal_scrub import VIC_OPEN_UNITS, VIC_WOODLAND_STATURE
from outshine.vegetation.florida_wetlands import NWI_CYPRESS_SCRUB
from outshine.vegetation.forest_inventory import LANDFIRE_RECIPES
from outshine.vegetation.fynbos import COMMUNITY_PREFIX as SANBI_VEGMAP
from outshine.vegetation.hawaiian_cliffs import NATIVE_WET_CLIFF
from outshine.vegetation.plants.adansonia.digitata import TAXON_ID as BAOBAB_TAXON
from outshine.vegetation.plants.howea.forsteriana import TAXON_ID as KENTIA_TAXON
from outshine.vegetation.plants.picea.rubens import TAXON_ID as RED_SPRUCE_TAXON
from outshine.vegetation.plants.quercus import rotundifolia, suber
from outshine.vegetation.species_catalog import (
    load_species_catalog,
    species_catalog_digest,
)
from outshine.vegetation.stand_habitat import polygon_components
from outshine.vegetation.wax_palm_pasture import PALM_PASTURE, PALM_PASTURE_WAY
from outshine.vegetation.wood_pasture import DEHESA_UNIT
from rasterio.features import rasterize
from rasterio.features import shapes as raster_shapes
from rasterio.transform import Affine, array_bounds, from_bounds
from rasterio.warp import (
    Resampling,
    reproject,
    transform,
    transform_bounds,
    transform_geom,
)
from rasterio.windows import Window
from shapely.geometry import Polygon, box, shape

from ..vienna.catalog import ROOT, load_catalog
from .catalog import load_holdout_captures, load_sites, site_views
from .mangrove_extent import ARCHIVE_NAME as MANGROVE_ARCHIVE
from .mangrove_extent import SOURCE as MANGROVE_SOURCE
from .mangrove_extent import mangrove_window
from .sentinel_vereda import jalapao_observations, jalapao_sand_cover

RESOLVE = {
    "url": "https://storage.googleapis.com/teow2016/Ecoregions2017.zip",
    "release": "Ecoregions2017",
    "license": "CC-BY-4.0",
    "sha256": "be36d6209e443038d02e309f0447c6e7f2a62f5fe60c605ffe90d064952f2a60",
}
TDWG_REVISION = "f68afd99aa94adadaa3e0328e4aadda75ecc4215"
TDWG = {
    "url": f"https://raw.githubusercontent.com/tdwg/wgsrpd/{TDWG_REVISION}/geojson/level3.geojson",
    "release": TDWG_REVISION,
    "license": "TDWG metadata specifies no use constraints. Original boundaries © 1992–1997 ESRI, GMi, used with permission.",
    "sha256": "c172bcf6aba20e19477adc60aebf0023068f0175dca8480f0760b090dcf64840",
}
BC_BOTANICAL_BOUNDARY = "bc_botanical_boundary"
STATCAN_PROVINCES = {
    "url": "https://data.source.coop/dataforcanada/d4c-datapkg-statistical/archive/statcan/boundaries/2021/lpr_000b21a_e.zip",
    "reference_url": "https://www150.statcan.gc.ca/n1/pub/92-160-g/92-160-g2021002-eng.htm",
    "release": "2021 Census, cartographic provincial boundaries, PRUID 59",
    "attribution": "Statistics Canada",
    "license": "Open Government Licence - Canada",
    "sha256": "d28bbb15d7b49e3d1828755a5f1b4ebcee699ad70efe8b0f1b902d29ebffd20b",
    "use": "Fill unassigned WGSRPD cells on mapped land in British Columbia (BRC)",
}
BRITISH_COLUMBIA_EXTENT = box(-140, 48, -114, 60.01)
BC_VRI = {
    "url": "https://openmaps.gov.bc.ca/geo/pub/WHSE_FOREST_VEGETATION.VEG_COMP_LYR_R1_POLY/ows",
    "metadata_url": "https://open.canada.ca/data/en/dataset/2ebb35d8-c82f-4a17-9c96-612ac3532d55",
    "release": "BC Vegetation Resources Inventory, Forest Vegetation Composite Rank 1 (2025)",
    "license": "Open Government Licence - British Columbia",
    "attribution": "British Columbia Forest Analysis and Inventory Branch",
    "wfs_bounds": [-123.025, 49.337, -123.011, 49.351],
    "sha256": "adfa7b5a7ed7b104840ab86fa5ef84492cf1a37e63ce91c8d3691c7abfeee9c4",
}
LANDFIRE_EVT_BOUNDS = (-940755, 1834845, -930555, 1845045)
LANDFIRE_EVT = {
    "url": (
        "https://lfps.usgs.gov/arcgis/rest/services/Landfire_LF2023/LF2023_EVT_CONUS/"
        "ImageServer/exportImage?bbox=-940755,1834845,-930555,1845045&bboxSR=5070&imageSR=5070"
        "&size=340,340&format=tiff&pixelType=S16&interpolation=RSP_NearestNeighbor"
        "&renderingRule=%7B%22rasterFunction%22%3A%22None%22%7D&f=image"
    ),
    "metadata_url": "https://www.landfire.gov/vegetation/evt",
    "release": "LANDFIRE 2023 Existing Vegetation Type, CONUS",
    "attribution": "USGS and USDA Forest Service, LANDFIRE",
    "license": "United States government public domain",
    "sha256": "ba93c2be6a22a8867579f44c958620353631fdeb7f07cda38509fa1c9ef4a464",
    "crs": "EPSG:5070",
    "bounds": LANDFIRE_EVT_BOUNDS,
    "resolution_m": 30,
}
WORLDCOVER = {
    "url": "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/",
    "release": "2021 v200",
    "license": "CC-BY-4.0",
    "attribution": "© ESA WorldCover project / Contains modified Copernicus Sentinel data (2021) processed by ESA WorldCover consortium",
    "grid_degrees": 1 / CELLS_PER_DEGREE,
}
WORLDCOVER_INDEX = {
    "url": "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/esa_worldcover_grid.geojson",
    "sha256": "eeb5074bf182c411b3872b2494f6514401ecd9ba8ba0c353fe282f1e2b822f5b",
}
SOILGRID = {
    "url": "https://maps.isric.org/",
    "release": "SoilGrids 2.0, 0–5 cm, mean",
    "license": "CC-BY-4.0",
    "resolution_m": 250,
}
SOIL_VRT_ROOT = "https://files.isric.org/soilgrids/latest/data/"
SYDNEY_TREE_SOURCE = "city-of-sydney-tree-register"
BEAR_ROCKS_SPRUCE_SHA256 = "1865f5175ca785fcdcea91d1d7b02153110b6ae6b42761db3394e21c2e1fabba"
KUBU_TREE_SOURCE = "slotta-2017-kubu-table-1"
KUBU_BAOBABS = {
    "url": "https://doi.org/10.3112/erdkunde.2017.01.02",
    "release": "Field survey, June 2011, Table 1",
    "sha256": "3f42ae23079fbb609da982d2275e0fc46f101c0c958f8d168fc127f0b7ace23d",
    "adaptation": "One measured individual per distinguishable coordinate group. "
    "Adansonia digitata is used as the regional working identification.",
}
ALERCE_ABUELO_SOURCE = "alerce-costero-gran-abuelo"
ALERCE_ABUELO = {
    "url": "https://api.openstreetmap.org/api/0.6/node/3855696279/16.json",
    "release": "OpenStreetMap node 3855696279 version 16, 12 June 2026",
    "license": "ODbL-1.0",
    "attribution": "© OpenStreetMap contributors",
    "sha256": "b688871f5244f0d8f879621ae53ce7fd3f484258ed85290a6c399d27194d8e62",
    "dimensions_reference": "https://doi.org/10.1007/s10531-026-03277-0",
}
SYDNEY_KENTIA = {
    "url": "https://services1.arcgis.com/cNVyNtjGVZybOQWZ/ArcGIS/rest/services/Trees/FeatureServer/0",
    "release": "2026-11-29, species query for Howea forsteriana",
    "attribution": "City of Sydney",
    "license": "CC-BY-4.0",
    "sha256": "c8ba482099f1c0d6c9d1cecd6fd205f4da416055e3c82f52d82c1641726998f4",
    "query": {
        "where": "SpeciesName = 'Howea forsteriana'",
        "outFields": (
            "asset_id,TreeType,SpeciesName,TreeHeight,TreeCanopyNS,Tree_Status,"
            "Tree_Age,DBH_in_cm"
        ),
        "orderByFields": "asset_id",
        "outSR": 4326,
        "f": "geojson",
    },
}
CHILE_COMMUNITIES = {
    "url": "https://geoportal.cl/geoportal/catalog/download/d9aca777-8e22-35ee-96a1-c8cfe7d8019a",
    "release": "Pisos vegetacionales de Luebert y Pliscoff 2017",
    "attribution": "Chile, Ministerio del Medio Ambiente",
    "license": "Public download from Geoportal de Chile; catalog entry specifies no license.",
    "sha256": "8234bfcee6a936b6811da379ac33ea254faabf4e040eda6cecd0675e84189f5d",
}
CHILE_EXTENT = box(-75.70, -55.99, -66.41, -17.49)
CHILE_CRS = "EPSG:5360"
SANBI_VEGMAP_WINDOWS = {
    "FFs9": (
        (18.312232, -34.35785, 18.490823, -33.933201),
        "c3c4a4f91ec37de87508911ae882a8f5568d4a0f2a3defe4443009feb87e7b4e",
    ),
    "FFg3": (
        (18.307590, -34.357216, 18.520046, -33.919820),
        "75d2f1aabdf009711b14b781c3f335a0a16b95cbff7f66e9628fdba93ee8f178",
    ),
    "FFh11": (
        (18.408387, -33.999699, 18.473590, -33.936361),
        "5b94cfdbab7039e8ebaf0fb68abf809b98cdb4afcb524127cfc608b3fc3807a2",
    ),
    "FS2": (
        (17.845760, -33.251793, 18.233304, -32.712679),
        "8d1e270c7fade6b45b5c8029829b5209d9fe2cf758d9c0952891288dc44e4e2e",
    ),
    "FS4": (
        (17.849622, -33.185251, 18.205059, -32.731439),
        "b84530020f361f042e137892542c88142c96189798e9424fac28265d94b1542f",
    ),
}
CONAF_R14 = {
    "url": "https://ide.minagri.gob.cl/wp-content/uploads/DESCARGAS/CAPAS/PLANIFICACION_CATASTRAL/CAMBIO_USO_TIERRA_CONAF/cut_2001_2023_r14.rar",
    "release": "CONAF Los Ríos land-use change 2001–2023, published 2025-02-27",
    "sha256": "c9665276498af2033b8d4409caadc8c6e53e5aa253b34d6c04d34f19c4b050e1",
    "attribution": "Corporación Nacional Forestal (CONAF), Gobierno de Chile",
    "terms": "The official catalog asks users to credit the provider and lists no dataset-specific license.",
    "mapping_scale": 50000,
    "crs": "EPSG:32718",
    "bounds_wgs84": (-73.7254, -40.6809, -71.593, -39.2875),
}
CONAF_R14_ARCHIVE = "cut_2001_2023_r14"
STRI_EXTENT = box(-86.4437, 35.8495, -86.4078, 35.8927)
STRI_OBSERVATIONS = {
    "url": "https://irma.nps.gov/DataStore/DownloadFile/569307?Reference=2233396",
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2233396",
    "title": "Stones River National Battlefield Vegetation Mapping Inventory Project",
    "sha256": "02533e7ce9e60985f5e36825fef4dfa59aa6aaaee3ae82e6044ab16dcc612daa",
    "layer": "STRI_VegPolys",
    "attribution": "National Park Service",
    "bounds_wgs84": STRI_EXTENT.bounds,
}
JOTR_EXTENT = box(-116.20, 33.98, -116.14, 34.04)
JOTR_OBSERVATIONS = {
    "url": (
        "https://services2.arcgis.com/Uq9r85Potqm3MfRV/ArcGIS/rest/services/"
        "biosds730_fpu/FeatureServer/0/query?f=geojson&where=1%3d1"
        "&geometry=-116.20%2c33.98%2c-116.14%2c34.04&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&outFields=OBJECTID%2cPI%2cHEIGHT%2cDENSITY%2cMapUnit"
        "&orderByFields=OBJECTID"
    ),
    "metadata_url": "https://filelib.wildlife.ca.gov/public/BDB/GIS/BIOS/metadata/DS0730.html",
    "release": "Vegetation - Joshua Tree National Park - 2012 [ds730], edition 2",
    "attribution": "National Park Service and Aerial Information Systems via CDFW BIOS",
    "license": "Public CDFW BIOS service. Source metadata specifies use limitations and disclaimers; no standard license named.",
    "sha256": "aefa240e85803e3d19bb6687729d09305623de8b76611da521bd6dec5cd41540",
    "bounds_wgs84": JOTR_EXTENT.bounds,
    "source_schema": {
        "map_unit": "PI",
        "height_class": "HEIGHT",
        "density_class": "DENSITY",
    },
}
JOTR_GEOLOGY = {
    "url": "https://irma.nps.gov/DataStore/DownloadFile/678003?Reference=2209598",
    "release": "NPS Geologic Resources Inventory JOTR GeoPackage 2022",
    "attribution": "National Park Service, after Powell, Matti and Cossette (USGS OFR 2015-1175)",
    "license": "Public NPS GeoPackage. See publication metadata for use limitations.",
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2209598",
    "sha256": "54ff10725a894f46fba612c191a71024c27d3d7c5ec0ad2bfff7e1b3b8f9cd4c",
    "bounds_wgs84": JOTR_EXTENT.bounds,
    "table": "JOTR_Geologic_Units",
    "crs": "EPSG:26911",
}
INFERNO_EXTENT = box(-113.625875, 43.374904, -113.500846, 43.499922)
INFERNO_GEOLOGY = {
    "url": "https://irma.nps.gov/DataStore/DownloadFile/711283?Reference=2306759",
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2306759",
    "release": "NPS Geologic Resources Inventory INCO GeoPackage 2024",
    "attribution": "National Park Service, after Kuntz, Lefebvre and Champion (USGS GQ-1632)",
    "license": "Public NPS GeoPackage. See publication metadata for use limitations.",
    "sha256": "fe5cffbeaf3c29d9b249dd15aee06606da86ca868af83d4d8a196f5b716ff83e",
    "bounds_wgs84": INFERNO_EXTENT.bounds,
    "table": "INCO_Geologic_Units",
    "crs": "EPSG:26912",
    "map_scale": 24000,
    "horizontal_accuracy_m": 12.2,
}
FOGO_FLOW_EXTENT = box(-24.387, 14.923, -24.353, 14.980)
FOGO_FLOW_GEOLOGY = {
    "url": "https://zenodo.org/records/4718520/files/lava_2014-15.zip?download=1",
    "metadata_url": "https://doi.org/10.5281/zenodo.4718520",
    "release": "Vieira et al., 2016 UAV delineation of the 2014–2015 lava field",
    "attribution": "Vieira, Mora, Pina, Ramalho and Fernandes (2021)",
    "license": "CC BY 4.0",
    "sha256": "fbf2e576a2311400c7a52f50016f52cab509b82e4d239987cd57acd7fcac2759",
    "bounds_wgs84": FOGO_FLOW_EXTENT.bounds,
}
SUNSET_CRATER_EXTENT = box(-111.55, 35.345, -111.48, 35.40)
SUNSET_CRATER_GEOLOGY = {
    "url": "https://ngmdb.usgs.gov/docs/gis/NGMDB_103857_shp.zip",
    "metadata_url": "https://pubs.usgs.gov/publication/ds961",
    "release": "USGS Data Series 961, May 2024 NGMDB shapefile conversion",
    "attribution": "U.S. Geological Survey, Bard et al. (2016), after Moore and Wolfe",
    "license": "United States government public domain",
    "sha256": "c1062254538195e1f852b7344f85b5d028f3b45328da3a32d6e9b8a270df2f3a",
    "bounds_wgs84": SUNSET_CRATER_EXTENT.bounds,
    "crs": "EPSG:26749",
    "map_scale": 50000,
}
BONITO_FLOW_INTERIOR = shapely.Point(-111.53, 35.376)
CRMO_EXTENT = box(-114.041, 42.669, -113.053, 43.604)
CRMO_OBSERVATIONS = {
    "url": "https://irma.nps.gov/DataStore/DownloadFile/610643?Reference=2233271",
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2233271",
    "release": "NPS Vegetation Mapping Inventory for Craters of the Moon",
    "attribution": "National Park Service Vegetation Mapping Inventory",
    "license": "Public NPS survey archive. See source metadata.",
    "sha256": "2b153574cc140c7a8fcf959b840fb1cd4957e186de890f293f9b9184f5846dcf",
    "bounds_wgs84": CRMO_EXTENT.bounds,
    "layer": "CRMO_VegPolys",
    "crs": "EPSG:26912",
    "minimum_unit_ha": 0.5,
}
HAWAII_CAH_EXTENT = box(-159.6500, 22.1470, -159.6400, 22.1565)
HAWAII_CAH_FILE = "hawaii-cah-kalalau-2015.geojson"
HAWAII_CAH = {
    "url": (
        "https://geodata.hawaii.gov/arcgis/rest/services/LandUseLandCover/MapServer/16/query?"
        + urlencode({
            "f": "geojson",
            "where": "1=1",
            "geometry": "-159.6500,22.1470,-159.6400,22.1565",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "outSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "objectid,detailed_lc_unit,general_lc_unit,moisture_zone,habitat_status",
            "orderByFields": "objectid",
            "geometryPrecision": "8",
            "returnGeometry": "true",
        })
    ),
    "metadata_url": "https://files.hawaii.gov/dbedt/op/gis/data/lulc_cah_land_cover.html",
    "doi": "https://doi.org/10.5066/F7DB80B9",
    "release": "Carbon Assessment of Hawaiʻi Land Cover Map 2015",
    "attribution": "U.S. Geological Survey and Hawaiʻi Statewide GIS Program",
    "license": "Public state GIS service. See the linked data-use metadata.",
    "sha256": "efc1689298f4e0a92d99634da2c46238fb0f60e96b97262da080777986305784",
    "bounds_wgs84": HAWAII_CAH_EXTENT.bounds,
    "source_cell_size_m": 30,
}
FLORIDA_CLC_EXTENT = box(-81.160, 25.862, -81.144, 25.875)
FLORIDA_CLC_SERVICE = (
    "https://gis.myfwc.com/hosting/rest/services/Open_Data/Cooperative_Land_Cover/"
    "MapServer/1"
)
FLORIDA_CLC = {
    "url": (
        f"{FLORIDA_CLC_SERVICE}/query?f=geojson&where=1%3D1"
        "&geometry=-81.160,25.862,-81.144,25.875&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&outFields=OBJECTID,SITE,NAME_SITE"
        "&orderByFields=OBJECTID&geometryPrecision=7"
    ),
    "metadata_url": "https://myfwc.com/research/gis/wildlife/cooperative-land-cover/",
    "release": "Florida Cooperative Land Cover v4.0, November 2025",
    "attribution": "Florida Fish and Wildlife Conservation Commission and Florida Natural Areas Inventory",
    "license": "Public FWC map service. See source metadata for use limitations.",
    "sha256": "fbce86f681787e781673cf745ffafea413ecea63cdd97f53f6a35b9fd2d17896",
    "bounds_wgs84": FLORIDA_CLC_EXTENT.bounds,
    "source_schema": {"map_unit": "SITE", "label": "NAME_SITE"},
}
FLORIDA_NWI = {
    "url": (
        "https://fwspublicservices.wim.usgs.gov/wetlandsmapservice/rest/services/"
        "Wetlands/MapServer/0/query?where=1%3D1"
        "&geometry=-81.160%2C25.862%2C-81.144%2C25.875"
        "&geometryType=esriGeometryEnvelope&inSR=4326&outSR=4326"
        "&outFields=OBJECTID%2CATTRIBUTE%2CWETLAND_TYPE&orderByFields=OBJECTID"
        "&geometryPrecision=7&f=geojson"
    ),
    "metadata_url": "https://www.fws.gov/program/national-wetlands-inventory/wetlands-data",
    "release": "USFWS NWI wetland polygons, Kirby Storter window",
    "attribution": "U.S. Fish and Wildlife Service, National Wetlands Inventory",
    "license": "Public federal map service. See source metadata for use limitations.",
    "sha256": "8aac983025b0c3f5b339e81fbb60a18bae5d32754c941363c57c72c102ad20ba",
    "bounds_wgs84": FLORIDA_CLC_EXTENT.bounds,
    "source_schema": {"wetland_code": "ATTRIBUTE"},
}
EXTREMADURA_DEHESA = {
    "bounds_wgs84": (-6.445, 39.038, -6.401, 39.065),
    "url": (
        "https://services1.arcgis.com/nCKYwcSONQTkPA4K/arcgis/rest/services/"
        "Mapa_Forestal_de_Extremadura/FeatureServer/1/query?f=geojson&where=1%3D1"
        "&geometry=-6.445,39.038,-6.401,39.065&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&outFields=objectid,tipo_estru,fccarb,especie1,"
        "especie2,o1,o2,fccmat,fccher,formarbust,hmmat"
        "&geometryPrecision=6&maxAllowableOffset=0.000015"
        "&orderByFields=objectid"
    ),
    "sha256": "ae949e3453e077366bc20e4654a2dc69a85d89110550dcef39bfee2d015cffa8",
    "attribution": "© Ministerio para la Transición Ecológica y el Reto Demográfico",
    "mapping_scale": 25000,
    "map_year": 2018,
}
COCORA_EXTENT = box(-75.490, 4.630, -75.468, 4.644)
COCORA_PASTURE = {
    "url": f"https://api.openstreetmap.org/api/0.6/way/{PALM_PASTURE_WAY}/full.json",
    "metadata_url": f"https://www.openstreetmap.org/way/{PALM_PASTURE_WAY}/history",
    "release": "OpenStreetMap grassland way version 11 and member nodes",
    "license": "ODbL 1.0",
    "attribution": "© OpenStreetMap contributors",
    "sha256": "2763de974a49746606b8e95d9db50b6fc4f27e34480a553b589d8f0e39a8d539",
    "bounds_wgs84": COCORA_EXTENT.bounds,
    "habitat_reference": "https://revistas.udistrital.edu.co/index.php/colfor/article/view/3959",
}
PINACATE_GEOLOGY_EXTENT = box(-114, 31, -112, 32)
PINACATE_GEOLOGY = {
    "url": (
        "https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/espanol/"
        "bvinegi/productos/geografia/tematicas/Geologia_hist/1_250_000/702825675424_s.zip"
    ),
    "metadata_url": "https://www.inegi.org.mx/programas/geol/",
    "release": "INEGI Geología Serie I, H1201 Puerto Peñasco, 2017 archive",
    "attribution": "Instituto Nacional de Estadística y Geografía (INEGI), Mexico",
    "license": "Términos de Libre Uso de la Información del INEGI",
    "license_url": "https://www.inegi.org.mx/inegi/terminos.html",
    "sha256": "5b740bfa9945cac31e830fd6990e9abd04183930ec715eb7b1e6d256f513591d",
    "bounds_wgs84": PINACATE_GEOLOGY_EXTENT.bounds,
    "map_scale": 250000,
    "crs": "EPSG:26712",
}
KAKADU_GEOLOGY_EXTENT = box(132.90, -12.47, 133.04, -12.35)
KAKADU_GEOLOGY = {
    "url": (
        "https://services.ga.gov.au/gis/rest/services/GA_Surface_Geology/MapServer/11/"
        "query?f=geojson&where=1%3D1&geometry=132.90%2C-12.47%2C133.04%2C-12.35"
        "&geometryType=esriGeometryEnvelope&inSR=4326&outSR=4326"
        "&outFields=objectid%2Cname%2Cmapsymbol%2Clithology%2Cresscale&orderByFields=objectid"
    ),
    "metadata_url": "https://services.ga.gov.au/gis/rest/services/GA_Surface_Geology/MapServer/11",
    "release": "Surface Geology of Australia 1:1M, 2012 edition",
    "attribution": "© Commonwealth of Australia (Geoscience Australia) 2016",
    "license": "CC-BY-4.0",
    "sha256": "d2e72e43ef21fe8a19915ed88cb6cbf8a13f2778c76ecaa0d1dc942c940d94b1",
    "bounds_wgs84": KAKADU_GEOLOGY_EXTENT.bounds,
}
KALBARRI_GEOLOGY_EXTENT = box(114.085, -27.85, 114.145, -27.79)
KALBARRI_GEOLOGY = {
    **KAKADU_GEOLOGY,
    "url": KAKADU_GEOLOGY["url"].replace(
        "132.90%2C-12.47%2C133.04%2C-12.35", "114.085%2C-27.85%2C114.145%2C-27.79",
    ),
    "sha256": "5af9932431e68fbafddb861db22530dc37f39ead757b86cf21420f81d638649d",
    "bounds_wgs84": KALBARRI_GEOLOGY_EXTENT.bounds,
}
GARIWERD_EXTENT = box(142.495, -37.175, 142.535, -37.145)
BALDIM_EXTENT = box(-43.65, -19.45, -43.52, -19.34)
BALDIM_GEOLOGY = {
    "url": (
        "https://geoportal.sgb.gov.br/server/rest/services/geologia/"
        "litoestratigrafia_100000/MapServer/0/query?where=1%3D1"
        "&geometry=-43.65,-19.45,-43.52,-19.34&geometryType=esriGeometryEnvelope"
        "&spatialRel=esriSpatialRelIntersects&inSR=4326&outSR=4326"
        "&geometryPrecision=6&maxAllowableOffset=0.000025&returnGeometry=true"
        "&outFields=OBJECTID,SIGLA,NOME,LITOTIPOS,MAPA&orderByFields=OBJECTID&f=geojson"
    ),
    "metadata_url": "https://rigeo.sgb.gov.br/handle/doc/10915",
    "release": "Carta geológica da folha Baldim SE.23-Z-C-III, 1:100,000",
    "attribution": "Serviço Geológico do Brasil / CPRM, Tuller et al. (2010)",
    "sha256": "d15089d03cd056e0ed7181adaa75b0cca51920a86ac21a7b226cb04f5f83b862",
    "digest_input": "Sorted GeoJSON features without the response envelope",
    "bounds_wgs84": BALDIM_EXTENT.bounds,
}
GARIWERD_GEOLOGY = {
    "url": (
        "https://gsv.vic.gov.au/web-mapping_vsdl/wfs?service=WFS&version=1.0.0"
        "&request=GetFeature&typeName=gsv:GSV_SG_50K_GEOLUNIT"
        "&outputFormat=application%2Fjson&srsName=EPSG%3A4326"
        "&bbox=142.49,-37.185,142.54,-37.135,EPSG%3A4326"
    ),
    "metadata_url": "https://discover.data.vic.gov.au/dataset/geological-units-represented-as-two-dimensional-polygons-1-50000",
    "release": "Geological Survey of Victoria Seamless Geology 1:50,000",
    "attribution": "Geological Survey of Victoria, State of Victoria",
    "license": "CC-BY-4.0",
    "sha256": "7f4845d9a830e795cc37d608bb0946d6cddcbec84bc907b890cc6ec79e8c7550",
    "digest_input": "Sorted WFS features without the response envelope",
    "bounds_wgs84": GARIWERD_EXTENT.bounds,
}
GARIWERD_OUTCROPS = {
    "url": (
        "https://services-ap1.arcgis.com/P744lA0wf4LlBZ84/ArcGIS/rest/services/"
        "Vicmap_Elevation_STATEWIDE_10_to_20_metre/FeatureServer/3/query"
        "?f=geojson&where=1%3D1&geometry=142.495%2C-37.175%2C142.535%2C-37.145"
        "&geometryType=esriGeometryEnvelope&inSR=4326&outSR=4326&outFields=*"
        "&orderByFields=OBJECTID&geometryPrecision=7"
    ),
    "metadata_url": "https://discover.data.vic.gov.au/dataset/vicmap-elevation-ground-type-polygon",
    "release": "Vicmap Elevation 10–20 m Contours & Relief, Ground Type Area 1:25,000",
    "attribution": "Department of Transport and Planning, State of Victoria",
    "license": "CC-BY-4.0",
    "sha256": "500ca3b25c6a5baf8091d81db1a36ce67e3e6e0054221a810f2fa4785077b884",
    "bounds_wgs84": GARIWERD_EXTENT.bounds,
}
PARACAS_GEOLOGY_EXTENT = box(-76.340, -13.940, -76.282, -13.883)
ICELAND_BEDROCK_EXTENT = box(-21.16, 64.22, -21.08, 64.30)
ICELAND_BEDROCK_SERVICE = (
    "https://services3.arcgis.com/HRuPlEcokYlz4mdz/arcgis/rest/services/"
    "Iceland_Bedrock_Geology/FeatureServer/0"
)
ICELAND_BEDROCK = {
    "url": (
        f"{ICELAND_BEDROCK_SERVICE}/query?f=geojson&where=1%3D1"
        "&geometry=-21.16,64.22,-21.08,64.30&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&spatialRel=esriSpatialRelIntersects"
        "&outFields=OBJECTID%2CJARDLOG_%2CJARDLOG_ID%2CFLOKKUR%2CFLOKKUR_1"
        "%2CmagnKisilo%2CjardmLandm%2CjardmLan_1"
        "&geometryPrecision=7&orderByFields=OBJECTID"
    ),
    "metadata_url": "https://www.natt.is/en/resources/geospatial-data/geological-maps",
    "release": "Bedrock Geology of Iceland, 2014 edition",
    "attribution": "Haukur Jóhannesson, Natural Science Institute of Iceland",
    "license": "CC-BY-4.0",
    "license_url": "https://www.natt.is/en/resources/open-data",
    "sha256": "4b3f1573efe77f2d848e7e6c4fd716d29db7df42c77cba949136f57dd6f958a0",
    "bounds_wgs84": ICELAND_BEDROCK_EXTENT.bounds,
    "map_scale": 600000,
}
PARACAS_MAP_SERVICE = (
    "https://geocatminnube.ingemmet.gob.pe/arcgis/rest/services/"
    "SERV_GEOLOGIA_50K_INTEGRADA/MapServer"
)
PARACAS_GEOLOGY = {
    "url": (
        f"{PARACAS_MAP_SERVICE}/7/query?f=geojson&where=1%3D1"
        "&geometry=-76.340,-13.940,-76.282,-13.883&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&outFields=objectid%2Cetiqueta%2Cunidad%2Clitologia"
        "&orderByFields=objectid&geometryPrecision=7"
    ),
    "metadata_url": f"{PARACAS_MAP_SERVICE}/7",
    "release": "Carta Geológica Nacional, geología integrada, cuadrante 28k3",
    "attribution": "Instituto Geológico, Minero y Metalúrgico (INGEMMET), Perú",
    "license": "Use authorized by INGEMMET with attribution",
    "license_url": (
        "https://catalogo.geoidep.gob.pe/metadatos/srv/api/records/"
        "4ab8c1f8-638d-4a58-9768-3692c4d3119e?language=all"
    ),
    "sha256": "76afee21f82c5fcbada4f772d3feb971b6c95eadf7df21f2d22258d67a5231b6",
    "bounds_wgs84": PARACAS_GEOLOGY_EXTENT.bounds,
    "map_scale": 50000,
    "crs": "EPSG:4326",
}
KORBOUS_GEOLOGY_EXTENT = box(10.540, 36.793, 10.595, 36.854)
KORBOUS_GEOLOGY = {
    "url": (
        "https://macrostrat.org/api/v2/geologic_units/map?"
        "lat=36.81308&lng=10.56532&format=geojson"
    ),
    "metadata_url": "https://macrostrat.org/maps/147",
    "release": "IGME 5000 via Macrostrat API v2",
    "attribution": "Asch, K. (2003), BGR, via Macrostrat",
    "license": "CC-BY-4.0 (Macrostrat API)",
    "sha256": "e4c2186ef4c25ce4c42fc8c4daaea7b3e6317857d412ae15175d56af6cf67267",
    "bounds_wgs84": KORBOUS_GEOLOGY_EXTENT.bounds,
    "map_scale": 5000000,
    "map_id": 3151143,
    "source_id": 147,
    "reference_url": "https://www.geoecotrop.be/uploads/publications/pub_444_10.pdf",
    "interpretation": "Regional prior for sandstone-bearing Oligocene terrain on the Korbous ridge.",
}
CHILE_EVAPORITE_EXTENT = box(-68.377, -23.061, -68.178, -22.734)
CHILE_GEOLOGY = {
    "url": (
        "https://lineasdebasepublicas.mma.gob.cl/datos_abiertos/dataset/"
        "fe09e3df-c26e-41c8-bd7d-ac9605b1b0aa/resource/"
        "44d0cc33-0059-4b65-88b0-f73bc46a3fdb/download/geologia-base_geojson.zip"
    ),
    "metadata_url": "https://lineasdebasepublicas.mma.gob.cl/datos_abiertos/dataset/geologia-base",
    "release": "Geología Base 1:1,000,000, published 21 April 2026",
    "attribution": "Servicio Nacional de Geología y Minería, Chile",
    "license": "CC0",
    "sha256": "7fd897d55a314e89069b355f7ab0fa42a46d3f7bb4ba4209c17dd2431c2aac21",
    "objectid": 2373,
    "bounds_wgs84": CHILE_EVAPORITE_EXTENT.bounds,
}
JAPAN_OBSERVATIONS = {
    "url": "https://www.biodic.go.jp/kiso/vg/tile/veg2024vector/{z}/{x}/{y}.pbf",
    "metadata_url": "https://www.biodic.go.jp/kiso/vg/vg_kiso.html",
    "license_url": "https://www.biodic.go.jp/copyright/terms_of_service.html",
    "release": "Actual Vegetation Map, veg2024",
    "attribution": "Biodiversity Center of Japan, Ministry of the Environment",
    "license": "Public Data License 1.0. Clipped and rasterized for the Outshine atlas.",
}
REDW_EXTENT = box(-124.06, 41.32, -123.98, 41.42)
REDW_OBSERVATIONS = {
    "url": (
        "https://services1.arcgis.com/fBc8EJBxQRMcHlei/arcgis/rest/services/"
        "REDW_Vegetation_Ae/FeatureServer/0/query?f=geojson&where=1%3D1"
        "&geometry=-124.06,41.32,-123.98,41.42&geometryType=esriGeometryEnvelope"
        "&inSR=4326&outSR=4326&orderByFields=OBJECTID"
        "&outFields=OBJECTID%2CForestType%2CForestTypeSpecific%2CForestTypeSpecies"
    ),
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2316675",
    "release": "REDW Park Atlas, Old-Growth Coniferous Forest, layer 0",
    "sha256": "05464b1c5224128d11e460d55a8cba77e8b94e303a59967f747b08c86653847b",
    "attribution": "National Park Service, Redwood National and State Parks GIS Program",
    "license": "Public NPS GIS service. See metadata for use limitations.",
    "bounds_wgs84": REDW_EXTENT.bounds,
}
WHSA_EXTENT = box(-106.47963, 32.6563034, -106.136909, 32.87312)
WHSA_OBSERVATIONS = {
    "url": "https://irma.nps.gov/DataStore/DownloadFile/636521?Reference=2253430",
    "metadata_url": "https://irma.nps.gov/DataStore/Reference/Profile/2253430",
    "release": "WHSA Vegetation Mapping Inventory, final 2018 geodatabase",
    "attribution": "National Park Service, Inventory and Monitoring Division",
    "sha256": "ee7cbf43d2826df36e75d05fb77ff308f2460f42cc1f47aebb9157a7c5eecc7c",
    "bounds_wgs84": WHSA_EXTENT.bounds,
    "layer": "WHSAVegMapClassification",
}
WHSA_GDB = "whsa_geodatabase_rev3/whsa_geodatabase_rev3/WHSA_Final_Deliverables2018.gdb"
WHSA_GYPSUM_UNITS = ("1A", "1B", "1C", "2A", "2B", "2C", "2D", "2E", "2F", "8B", "9A")
HOMOLOSINE = "+proj=igh +ellps=WGS84 +units=m"
SOIL_CRS = "http://www.opengis.net/def/crs/EPSG/0/152160"
IRISH_PEAT_EXTENT = box(*IRISH_PEAT_BOUNDS)
IRISH_PEAT = {
    "url": "https://osf.io/download/jwg6f/",
    "metadata_url": "https://data.gov.ie/dataset/irish-peat-soil-map",
    "release": "Irish Peat Soils Map 2024, IPSM_soiltype, Gilet et al.",
    "license": "CC-BY-4.0",
    "sha256": "052207e4aaa165b58f24ba36a45da414a211074cd94575f5a5744c92eca7076a",
    "native_cell_m": 100,
}
LETTERFRACK_EXTENT = box(-9.962, 53.524, -9.901, 53.572)
GSI_BEDROCK_SERVICE = (
    "https://gsi.geodata.gov.ie/server/rest/services/Bedrock/"
    "IE_GSI_Bedrock_Geology_Datasets_100K_IE26_ITM/MapServer/"
)
GSI_LETTERFRACK_QUERY = {
    "where": "1=1",
    "geometry": ",".join(map(str, LETTERFRACK_EXTENT.bounds)),
    "geometryType": "esriGeometryEnvelope",
    "inSR": 4326,
    "outSR": 4326,
    "spatialRel": "esriSpatialRelIntersects",
    "outFields": "*",
    "returnGeometry": "true",
    "f": "geojson",
}
GSI_LETTERFRACK_OUTCROP = {
    "url": GSI_BEDROCK_SERVICE
    + "1/query?"
    + urlencode(GSI_LETTERFRACK_QUERY | {"orderByFields": "OBJECTID_1"}),
    "metadata_url": "https://data.gov.ie/dataset/gsi-bedrock-outcrop",
    "release": "GSI Bedrock Outcrops 1:100,000, Letterfrack subset",
    "license": "CC-BY-4.0",
    "sha256": "63f315ee7f4d988563697aa8553ab6c6bf2905490968666299053194ba5cf316",
}
GSI_LETTERFRACK_GEOLOGY = {
    "url": GSI_BEDROCK_SERVICE
    + "3/query?"
    + urlencode(GSI_LETTERFRACK_QUERY | {"orderByFields": "OBJECTID_12"}),
    "metadata_url": "https://data.gov.ie/dataset/bedrock-geology-1100000-ireland-roi-itm",
    "release": "GSI Bedrock Geology 1:100,000, Letterfrack subset",
    "license": "CC-BY-4.0",
    "sha256": "d556bb03f40eed936f44d0492fc19692b983830141d785cdcb24a76838df473b",
}


def write_bytes(path, payload):
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(payload)
        temporary = Path(stream.name)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def pinned_source(root, name, source, fetch, *, normalize=None):
    path = root / name
    if not path.is_file() and fetch:
        with (
            urlopen(source["url"], timeout=90) as response,
            NamedTemporaryFile(dir=root, delete=False) as stream,
        ):
            temporary = Path(stream.name)
            try:
                if normalize is None:
                    shutil.copyfileobj(response, stream)
                else:
                    stream.write(normalize(response))
                stream.flush()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != source["sha256"]:
        raise ValueError(f"changed atlas source {path}")
    return path


def extract_shapes(archive, cache):
    with ZipFile(archive) as source:
        for suffix in ("dbf", "shp", "shx"):
            path = cache / f"Ecoregions2017.{suffix}"
            info = source.getinfo(path.name)
            if path.is_file():
                with path.open("rb") as stream:
                    checksum = 0
                    for block in iter(lambda: stream.read(1024**2), b""):
                        checksum = crc32(block, checksum)
                if checksum == info.CRC:
                    continue
            with (
                source.open(info) as packed,
                NamedTemporaryFile(dir=cache, delete=False) as stream,
            ):
                temporary = Path(stream.name)
                try:
                    shutil.copyfileobj(packed, stream)
                    stream.flush()
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)


def worldcover_window(bounds, path, fetch, coverage=None):
    west, south, east, north = bounds
    latitude = 3 * floor((south + north) / 6)
    longitude = 3 * floor((west + east) / 6)
    name = f"{'N' if latitude >= 0 else 'S'}{abs(latitude):02d}"
    name += f"{'E' if longitude >= 0 else 'W'}{abs(longitude):03d}"
    uri = f"{WORLDCOVER['url']}ESA_WorldCover_10m_2021_v200_{name}_Map.tif"
    if coverage is not None and name not in coverage:
        return np.zeros((TILE_CELLS, TILE_CELLS), dtype="u1"), {
            "url": uri,
            "window": bounds,
            "missing": True,
            "coverage_index": WORLDCOVER_INDEX,
        }
    if fetch and not path.is_file():
        with (
            rasterio.Env(
                GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="20"
            ),
            rasterio.open(uri) as raster,
        ):
            if (
                raster.crs is None
                or raster.crs.to_epsg() != 4326
                or not np.allclose(
                    raster.res, (1 / CELLS_PER_DEGREE,) * 2, rtol=0, atol=1e-12
                )
            ):
                raise ValueError(f"unexpected WorldCover grid {uri}")
            column = round((west - raster.bounds.left) * CELLS_PER_DEGREE)
            row = round((raster.bounds.top - north) * CELLS_PER_DEGREE)
            window = Window(column, row, TILE_CELLS, TILE_CELLS)
            values = raster.read(1, window=window)
        if values.shape != (TILE_CELLS, TILE_CELLS):
            raise ValueError(f"incomplete WorldCover window {bounds}")
        write_bytes(path, values.tobytes())
    payload = path.read_bytes()
    return np.frombuffer(payload, dtype="u1").reshape(TILE_CELLS, TILE_CELLS), {
        "url": uri,
        "window": bounds,
        "pixel_sha256": hashlib.sha256(payload).hexdigest(),
    }


def worldcover_coverage(cache, keys, fetch):
    if all((cache / f"{tile_name(key)}-cover.u8").is_file() for key in keys):
        return None
    path = pinned_source(
        cache, "esa-worldcover-2021-grid.geojson", WORLDCOVER_INDEX, fetch
    )
    return frozenset(
        feature["properties"]["ll_tile"]
        for feature in json.loads(path.read_bytes())["features"]
    )


def background_cover_window(source, cache, output, fetch):
    def read(recipe):
        if not fetch and not (cache / "surveys" / recipe["sha256"]).is_file():
            raise FileNotFoundError(f"uncached background cover window {recipe['url']}")
        return pinned_raster_window(recipe, cache, max_dimension=8192)

    values, affine, crs = read(source["cover"])
    pitch = 1 / CELLS_PER_DEGREE
    origin = np.array((affine.c + 180, 90 - affine.f)) * CELLS_PER_DEGREE
    if (
        crs.to_epsg() != 4326 or affine.b or affine.d
        or not np.allclose((affine.a, affine.e), (pitch, -pitch), rtol=0, atol=1e-12)
        or not np.allclose(origin, np.rint(origin), rtol=0, atol=1e-6)
    ):
        raise ValueError("background cover requires the native geographic atlas grid")
    cover = np.nan_to_num(values, nan=0).astype("u1")
    forest = np.zeros(cover.shape, dtype="u1")
    if recipe := source.get("tree_groups"):
        groups, group_affine, group_crs = read(recipe)
        classified = np.zeros(groups.shape, dtype="u1")
        classified[np.isin(groups, source["evergreen_classes"])] = 1
        classified[np.isin(groups, source["broadleaf_classes"])] = 2
        reproject(
            source=classified, destination=forest, src_transform=group_affine,
            src_crs=group_crs, dst_transform=affine, dst_crs=crs,
            resampling=Resampling.nearest,
        )
    stream = io.BytesIO()
    np.savez_compressed(stream, cover=cover, forest=forest)
    payload = stream.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"background-cover-{digest}.npz", payload)
    return {"origin": np.rint(origin).astype(int).tolist(), "shape": list(cover.shape), "sha256": digest}


def soil_window(bounds, layer, path, fetch, *, webdav=True):
    west, south, east, north = bounds
    x, y = transform(
        "EPSG:4326", HOMOLOSINE, [west, east] * 2, [south] * 2 + [north] * 2
    )
    lo_x, hi_x = 250 * floor(min(x) / 250) - 250, 250 * ceil(max(x) / 250) + 250
    lo_y, hi_y = 250 * floor(min(y) / 250) - 250, 250 * ceil(max(y) / 250) + 250
    query = [
        ("map", f"/map/{layer}.map"),
        ("SERVICE", "WCS"),
        ("VERSION", "2.0.1"),
        ("REQUEST", "GetCoverage"),
        ("COVERAGEID", f"{layer}_0-5cm_mean"),
        ("FORMAT", "GEOTIFF_INT16"),
        ("SUBSET", f"X({lo_x},{hi_x})"),
        ("SUBSET", f"Y({lo_y},{hi_y})"),
        ("SUBSETTINGCRS", SOIL_CRS),
        ("OUTPUTCRS", SOIL_CRS),
    ]
    url = SOILGRID["url"] + "mapserv?" + urlencode(query)
    if fetch and not path.is_file():
        if webdav:
            retain_soil_window(path, layer, (lo_x, lo_y, hi_x, hi_y))
            payload = path.read_bytes()
        else:
            with urlopen(url, timeout=40) as response:
                payload = response.read()
    else:
        payload = path.read_bytes()
    target = np.full((TILE_CELLS, TILE_CELLS), NO_SOIL, dtype="<i2")
    with rasterio.MemoryFile(payload) as source, source.open() as raster:
        url = raster.tags().get("soilgrids_vrt", url)
        values = raster.read(1, masked=True).filled(NO_SOIL)
        values[values < 0] = NO_SOIL
        reproject(
            values,
            target,
            src_transform=raster.transform,
            src_crs=raster.crs,
            src_nodata=NO_SOIL,
            dst_transform=from_bounds(*bounds, TILE_CELLS, TILE_CELLS),
            dst_crs="EPSG:4326",
            dst_nodata=NO_SOIL,
            resampling=Resampling.nearest,
        )
    if fetch and not path.is_file():
        write_bytes(path, payload)
    return target, {"url": url, "sha256": hashlib.sha256(payload).hexdigest()}


def retain_soil_window(path, layer, bounds):
    uri = f"{SOIL_VRT_ROOT}{layer}/{layer}_0-5cm_mean.vrt"
    with (
        rasterio.Env(
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
            CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".vrt,.tif",
            GDAL_HTTP_TIMEOUT="30",
        ),
        rasterio.open(f"/vsicurl/{uri}") as source,
        rasterio.MemoryFile() as retained,
    ):
        if source.res != (250.0, 250.0) or source.dtypes != ("int16",):
            raise ValueError(f"unexpected SoilGrids source {uri}")
        window = source.window(*bounds).round_offsets().round_lengths()
        values = source.read(1, window=window, masked=True)
        if values.shape != (int(window.height), int(window.width)):
            raise ValueError(f"incomplete SoilGrids window {bounds}")
        with retained.open(
            driver="GTiff",
            width=values.shape[1],
            height=values.shape[0],
            count=1,
            dtype="int16",
            nodata=NO_SOIL,
            crs=source.crs,
            transform=source.window_transform(window),
        ) as output:
            output.write(values.filled(NO_SOIL), 1)
            output.update_tags(soilgrids_vrt=uri)
        write_bytes(path, retained.read())


def polygon_layer(features, bounds):
    polygons = [
        (polygon, code)
        for geometry, code in features
        for polygon in polygon_components(geometry)
    ]
    if not polygons:
        return np.zeros((TILE_CELLS, TILE_CELLS), dtype="<u2")
    return rasterize(
        sorted(polygons, key=lambda feature: feature[1], reverse=True),
        out_shape=(TILE_CELLS, TILE_CELLS),
        transform=from_bounds(*bounds, TILE_CELLS, TILE_CELLS),
        dtype="uint16",
    )


def british_columbia_boundary_windows(cache, keys, fetch, code, wgsrpd):
    windows = {key: box(*tile_bounds(key)) for key in keys}
    shapely.prepare(wgsrpd)
    windows = {
        key: window
        for key, window in windows.items()
        if BRITISH_COLUMBIA_EXTENT.intersects(window) and not wgsrpd.covers(window)
    }
    if not windows:
        return {}
    archive = pinned_source(cache, "lpr_000b21a_e.zip", STATCAN_PROVINCES, fetch)
    with shapefile.Reader(str(archive), encoding="latin-1") as reader:
        row = next(
            row for row in reader.iterRecords(fields=["PRUID"]) if row["PRUID"] == "59"
        )
        province = shape(reader.shape(row.oid).__geo_interface__)

    def geographic(coords):
        x, y = transform("EPSG:3347", "EPSG:4326", coords[:, 0], coords[:, 1])
        return np.column_stack((x, y))

    parts = shapely.get_parts(shapely.transform(province, geographic))
    index = shapely.STRtree(parts)
    return {
        key: [
            (shapely.make_valid(shapely.clip_by_rect(parts[i], *window.bounds)), code)
            for i in index.query(window)
        ]
        for key, window in windows.items()
    }


def fill_botanical_land(botanical, cover, boundary, bounds):
    supplement = polygon_layer(boundary, bounds)
    fill = (botanical == 0) & (supplement != 0) & ~np.isin(cover, (0, 70, 80))
    botanical[fill] = supplement[fill]
    return bool(fill.any())


def bc_forest_stands(output, keys):
    # The retained features are whole inventory polygons around the WFS window.
    extent = box(-123.15, 49.29, -123.00, 49.38)
    windows = [box(*tile_bounds(key)) for key in keys]
    selection = shapely.union_all([window for window in windows if extent.intersects(window)])
    if selection.is_empty:
        return []
    path = Path(__file__).with_name("bc-lynn-vri.geojson")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != BC_VRI["sha256"]:
        raise ValueError(f"changed forest inventory source {path}")
    stands = []
    for feature in json.loads(payload)["features"]:
        footprint = shapely.make_valid(shape(feature["geometry"]))
        if not selection.intersects(footprint):
            continue
        profile = f"bc-vri-{feature['id']}"
        geometry = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(geometry).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", geometry)
        stands.append({
            "profile": profile, "bounds": list(footprint.bounds), "sha256": digest,
            **feature["properties"],
        })
    return stands


def landfire_evt_stands(cache, output, keys, fetch):
    crs = LANDFIRE_EVT["crs"]
    bounds = LANDFIRE_EVT_BOUNDS
    extent = box(*transform_bounds(crs, "EPSG:4326", *bounds))
    if not any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return []
    path = pinned_source(cache, "landfire-2023-maroon-evt-5070.tif", LANDFIRE_EVT, fetch)
    classes = tuple(LANDFIRE_RECIPES)
    with rasterio.open(path) as raster:
        if str(raster.crs) != crs or tuple(raster.bounds) != bounds or raster.res != (30, 30):
            raise ValueError("LANDFIRE EVT window does not retain the native grid")
        values = raster.read(1)
        return forest_class_shapes(
            output, values, np.isin(values, classes), crs, raster.transform,
            "landfire-2023-evt", "landfire_evt",
        )


def forest_class_shapes(output, values, mask, crs, transform, namespace, key):
    by_class = defaultdict(list)
    for geometry, code in raster_shapes(values, mask=mask, transform=transform):
        projected = shape(transform_geom(crs, "EPSG:4326", geometry))
        by_class[int(code)].append(shapely.make_valid(projected))
    stands = []
    for code, patches in sorted(by_class.items()):
        footprint = shapely.normalize(shapely.union_all(patches))
        profile = f"{namespace}-{code}"
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", payload)
        stands.append({
            "profile": profile, "bounds": list(footprint.bounds), "sha256": digest,
            key: code,
        })
    return stands


def dlr_evidence_recipe(keys):
    source = json.loads(
        (Path(__file__).parent / "development/hornisgrinde-forest-evidence.json").read_text()
    )
    width, height = source["species_groups"]["window"][2:]
    bounds = array_bounds(height, width, Affine(*source["transform"]))
    extent = box(*transform_bounds(source["crs"], "EPSG:4326", *bounds))
    if any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return source
    return None


def dlr_forest_evidence(cache, output, keys, fetch):
    if (source := dlr_evidence_recipe(keys)) is None:
        return None
    geo = {key: source[key] for key in ("crs", "transform")}
    width, height = source["species_groups"]["window"][2:]
    affine = Affine(*geo["transform"])
    crs = f"EPSG:{geo['crs']}"

    def read(key):
        recipe = source[key]
        if not fetch and not (cache / "surveys" / recipe["sha256"]).is_file():
            raise FileNotFoundError(f"uncached DLR forest window {recipe['url']}; use --fetch")
        values, _, _ = pinned_raster_window(recipe | geo, cache, max_dimension=2400)
        if values.shape != (height, width):
            raise ValueError("DLR forest windows must share one native grid")
        return values

    classes = read("species_groups")
    stands = forest_class_shapes(
        output, classes, np.isin(classes, np.arange(10)), crs, affine,
        "dlr-2022-tree-group", "dlr_tree_species",
    )
    loss, confidence = read("monthly_loss"), read("loss_confidence")
    openings = forest_class_shapes(
        output, loss, (confidence == 1) & (loss >= 1) & (loss <= source["last_reliable_loss_code"]),
        crs, affine, "dlr-monthly-canopy-loss", "loss_code",
    )
    first = date.fromisoformat(source["first_loss_month"] + "-01")
    for opening in openings:
        year, month = divmod(first.year * 12 + first.month - 2 + opening.pop("loss_code"), 12)
        opening["first_month"] = f"{year:04d}-{month + 1:02d}"
    return stands, openings, source


def dlr_structure_recipe(keys):
    source = json.loads(
        (Path(__file__).parent / "development/hornisgrinde-forest-structure.json").read_text()
    )
    extent = box(*source["bounds"])
    if any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return source
    return None


def dlr_forest_structure(cache, output, keys, fetch):
    if (source := dlr_structure_recipe(keys)) is None:
        return None
    grid = {key: source[key] for key in ("crs", "transform")}
    bands = {}
    for name, recipe in source["assets"].items():
        if not fetch and not (cache / "surveys" / recipe["sha256"]).is_file():
            raise FileNotFoundError(f"uncached forest structure {recipe['url']}; use --fetch")
        bands[name] = pinned_raster_window(recipe | grid, cache, max_dimension=2400)[0]
    if bands["cover"].shape != bands["height"].shape or grid["crs"] != 4326:
        raise ValueError("forest structure requires matching geographic bands")
    stream = io.BytesIO()
    np.savez_compressed(stream, **bands)
    payload = stream.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"forest-structure-{digest}.npz", payload)
    return {
        "bounds": source["bounds"], "year": source["year"],
        "transform": grid["transform"], "sha256": digest,
    }, source


def scanfi_forest_evidence(cache, output, keys, fetch):
    source = json.loads(
        Path(__file__).with_name("holdout").joinpath("artery-scanfi-2025.json").read_text()
    )
    extent = box(*source["bounds"])
    if not any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return None
    grid = {key: source[key] for key in ("crs", "transform")}
    bands = {}
    for name, recipe in source["assets"].items():
        if not fetch and not (cache / "surveys" / recipe["sha256"]).is_file():
            raise FileNotFoundError(f"uncached SCANFI window {recipe['url']}; use --fetch")
        values, native_transform, crs = pinned_raster_window(recipe | grid, cache)
        geographic = from_bounds(*extent.bounds, *values.shape[::-1])
        bands[name] = np.full_like(values, np.nan)
        reproject(
            source=values, destination=bands[name], src_transform=native_transform,
            src_crs=crs, src_nodata=np.nan, dst_transform=geographic, dst_crs="EPSG:4326",
            dst_nodata=np.nan, resampling=Resampling.nearest,
        )

    cover, height = bands["att_closure"], bands["att_height"]
    pine, spruce = bands["spsCC_jackPine"], bands["spsCC_blackSpruce"]
    valid = (
        (height >= 2) & (cover >= 10) & (pine + spruce >= 0.56 * cover)
        & (bands["spsCC_broadleaf"] < 0.40 * cover)
    )
    stands = []
    for species, mask in (("jack pine", pine >= spruce), ("black spruce", spruce > pine)):
        cells = valid & mask
        footprints = [shape(row) for row, _ in raster_shapes(
            cells.astype("u1"), mask=cells, transform=geographic,
        )]
        footprint = shapely.normalize(shapely.union_all(footprints))
        if footprint.is_empty:
            continue
        profile = f"scanfi-{species.replace(' ', '-')}"
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", payload)
        stands.append({
            "profile": profile, "bounds": footprint.bounds, "sha256": digest,
            "scanfi_species": species, "camera_years": source["camera_years"],
        })

    stream = io.BytesIO()
    np.savez_compressed(stream, height=height, cover=cover)
    payload = stream.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"forest-structure-{digest}.npz", payload)
    return stands, {
        "bounds": source["bounds"], "year": source["year"],
        "camera_years": source["camera_years"], "transform": tuple(geographic)[:6],
        "sha256": digest,
    }, source


def taiwan_vegetation_evidence(cache, output, keys, fetch):
    source = json.loads(
        (Path(__file__).parent / "development/hehuanshan-vegetation-evidence.json").read_text()
    )
    extent = box(*source["bounds"])
    if not any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return None
    path = pinned_source(cache, "taiwan-natural-vegetation-hehuanshan.geojson", source, fetch)
    classes = defaultdict(list)
    for feature in json.loads(path.read_text())["features"]:
        properties = feature["properties"]
        code = properties["code"]
        formation = {1: "亞高山針葉林", 30: "亞高山－上部山地－山地草本植群"}.get(code)
        # Natural bare ground also uses numeric code 1 in this source.
        if formation and properties["formation"] == formation:
            footprint = shapely.make_valid(shape(feature["geometry"])).intersection(extent)
            classes[code].append(footprint)
    rows = []
    for code, areas in sorted(classes.items()):
        footprint = shapely.normalize(shapely.union_all(areas))
        profile = f"taiwan-natural-vegetation-{code}"
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", payload)
        rows.append({
            "profile": profile, "bounds": footprint.bounds, "sha256": digest,
            "taiwan_formation": code,
        })
    return rows, source


def chile_communities(cache, keys, fetch):
    selection = [box(*tile_bounds(key)) for key in keys]
    relevant = [tile for tile in selection if tile.intersects(CHILE_EXTENT)]
    if not relevant:
        return [""], [], {}
    archive = pinned_source(
        cache, "pisos-vegetacionales-2017.zip", CHILE_COMMUNITIES, fetch
    )
    region = shapely.union_all(relevant)
    bounds = transform_bounds("EPSG:4326", CHILE_CRS, *region.bounds)
    polygons = []
    with (
        ZipFile(archive) as source,
        shapefile.Reader(
            shp=io.BytesIO(source.read("PisosVegetacionalesPliscoff2017.shp")),
            shx=io.BytesIO(source.read("PisosVegetacionalesPliscoff2017.shx")),
            dbf=io.BytesIO(source.read("PisosVegetacionalesPliscoff2017.dbf")),
            encoding="latin-1",
        ) as reader,
    ):
        for entry in reader.iterShapeRecords(bbox=bounds):
            code = entry.record["codigo"]
            if not code:
                continue
            projected = transform_geom(
                CHILE_CRS, "EPSG:4326", entry.shape.__geo_interface__
            )
            clipped = shapely.make_valid(shape(projected)).intersection(region)
            if not clipped.is_empty:
                polygons.append((clipped, f"CHL-2017:{code}"))
    codes = ["", *sorted({code for _, code in polygons})]
    indices = {code: index for index, code in enumerate(codes)}
    return (
        codes,
        [(polygon, indices[code]) for polygon, code in polygons],
        {"chile_potential_vegetation": CHILE_COMMUNITIES},
    )


def sanbi_vegmap_source(code, bounds, digest):
    url = (
        "https://gis.westerncape.gov.za/server2/rest/services/SpatialDataWarehouse/"
        "Conservation/MapServer/20/query?"
        + urlencode({
            "where": f"MAPCODE18='{code}'",
            "outFields": "OBJECTID,MAPCODE18,Name_18",
            "orderByFields": "OBJECTID ASC",
            "outSR": 4326,
            "geometryPrecision": 6,
            "f": "geojson",
        })
    )
    return {
        "url": url,
        "sha256": digest,
        "release": "SANBI National Vegetation Map 2018, Western Cape publication",
        "attribution": "South African National Biodiversity Institute",
        "meaning": "Potential or historical ecological vegetation unit at landscape scale",
        "bounds_wgs84": bounds,
    }


def sanbi_vegmap_communities(cache, keys, fetch, codes, polygons, sources):
    tiles = [box(*tile_bounds(key)) for key in keys]
    for code, (bounds, digest) in SANBI_VEGMAP_WINDOWS.items():
        extent = box(*bounds)
        window = shapely.union_all([tile for tile in tiles if tile.intersects(extent)])
        if window.is_empty:
            continue
        source = sanbi_vegmap_source(code, bounds, digest)
        path = pinned_source(cache, f"sanbi-vegmap-2018-{code}.geojson", source, fetch)
        collection = json.loads(path.read_bytes())
        features = collection["features"]
        if (
            collection.get("type") != "FeatureCollection"
            or not features
            or collection.get("exceededTransferLimit")
            or any(row["properties"]["MAPCODE18"] != code for row in features)
        ):
            raise ValueError(f"incomplete SANBI vegetation unit {code}")
        clipped = [
            shapely.make_valid(shape(row["geometry"])).intersection(window) for row in features
        ]
        matched = [(footprint, len(codes)) for footprint in clipped if footprint.area]
        if matched:
            codes.append(SANBI_VEGMAP + code)
            polygons.extend(matched)
            sources["sanbi_vegmap_2018_" + code] = source


def lachay_study_community(keys, codes, polygons, sources):
    path = Path(__file__).with_name("lachay-study-area.geojson")
    payload = path.read_bytes()
    feature = json.loads(payload)
    footprint = shape(feature["geometry"])
    if not any(footprint.intersects(box(*tile_bounds(key))) for key in keys):
        return
    reference = feature["properties"]
    polygons.append((footprint, len(codes)))
    codes.append(reference["community"])
    sources["lachay_plot_envelope"] = reference | {
        "sha256": hashlib.sha256(payload).hexdigest(),
        "scale": "Plot envelope from published figure",
    }


def jotr_observations(cache, keys, fetch):
    window = shapely.union_all(
        [
            tile.intersection(JOTR_EXTENT)
            for key in keys
            if (tile := box(*tile_bounds(key))).intersects(JOTR_EXTENT)
        ]
    )
    if window.is_empty or window.area == 0:
        return [], [], {}
    file = pinned_source(
        cache, "jotr-hidden-valley-2012.geojson", JOTR_OBSERVATIONS, fetch
    )
    document = json.loads(file.read_bytes())
    if document.get("type") != "FeatureCollection" or document.get(
        "exceededTransferLimit"
    ):
        raise ValueError("incomplete Joshua Tree observation window")
    rows = []
    for feature in document["features"]:
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(window)
        if polygon.is_empty or polygon.area == 0:
            continue
        props = feature["properties"]
        row = (
            f"JOTR-2012:{props['PI']}",
            props["MapUnit"],
            props["HEIGHT"],
            props["DENSITY"],
        )
        rows.append((polygon, row))
    fields = ("map_unit", "label", "height_class", "density_class")
    records = sorted({row for _, row in rows})
    indices = {row: index for index, row in enumerate(records, 1)}
    return (
        [dict(zip(fields, row, strict=True)) for row in records],
        [(polygon, indices[row]) for polygon, row in rows],
        {"jotr_observed_vegetation": JOTR_OBSERVATIONS},
    )


def japan_vector_window(path, tile, window):
    layer = mapbox_vector_tile.decode(
        path.read_bytes(), default_options={"y_coord_down": True}
    )["veg2024"]
    for feature in layer["features"]:
        geometry = shapely.make_valid(shape(feature["geometry"]))
        lon_lat = shapely.transform(
            geometry,
            lambda xy: np.column_stack(tile_geography(xy, layer["extent"], tile)[::-1]),
        )
        clipped = lon_lat.intersection(window)
        if clipped.is_empty or clipped.area == 0:
            continue
        props = feature["properties"]
        year = props["作成年度"]
        yield (
            clipped,
            (
                f"JP-MOE-2024:{props['凡例コード']}",
                props["凡例名"],
                int(year) if year else 0,
            ),
        )


def japan_observations(cache, keys, fetch, offset):
    pins = json.loads(
        Path(__file__).with_name("japan-vegetation-pins.json").read_text()
    )
    windows = [box(*tile_bounds(key)) for key in keys]
    rows, used = [], {}
    for name, digest in pins.items():
        tile = tuple(map(int, name.split("-")))
        lat, lon = tile_geography([[0, 1], [1, 0]], 1, tile)
        footprint = box(lon[0], lat[0], lon[1], lat[1])
        window = shapely.union_all(
            [
                extent.intersection(footprint)
                for extent in windows
                if extent.intersects(footprint)
            ]
        )
        if window.is_empty or window.area == 0:
            continue
        z, x, y = tile
        folder = cache / "jp-veg2024"
        folder.mkdir(exist_ok=True)
        source = {
            "url": JAPAN_OBSERVATIONS["url"].format(z=z, x=x, y=y),
            "sha256": digest,
        }
        path = pinned_source(folder, f"{name}.pbf", source, fetch)
        used[name] = digest
        rows.extend(japan_vector_window(path, tile, window))
    records = sorted({row for _, row in rows})
    indices = {row: index for index, row in enumerate(records, offset + 1)}
    return (
        [
            {
                "map_unit": unit,
                "label": label,
                "height_class": 0,
                "density_class": 0,
                "map_year": year or None,
            }
            for unit, label, year in records
        ],
        [(polygon, indices[row]) for polygon, row in rows],
        {"japan_observed_vegetation": JAPAN_OBSERVATIONS | {"xyz_sha256": used}}
        if used
        else {},
    )


def redwood_observations(cache, keys, fetch, offset):
    window = shapely.union_all(
        [
            tile.intersection(REDW_EXTENT)
            for key in keys
            if (tile := box(*tile_bounds(key))).intersects(REDW_EXTENT)
        ]
    )
    if window.area == 0:
        return [], [], {}
    path = pinned_source(
        cache, "nps-prairie-creek-old-growth.geojson", REDW_OBSERVATIONS, fetch
    )
    document = json.loads(path.read_bytes())
    if document.get("type") != "FeatureCollection" or document.get(
        "exceededTransferLimit"
    ):
        raise ValueError(
            "incomplete Redwood National and State Parks observation window"
        )
    rows = []
    for feature in document["features"]:
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(window)
        if polygon.area == 0:
            continue
        props = feature["properties"]
        row = (f"REDW-OG:{props['ForestTypeSpecies']}", props["ForestTypeSpecific"])
        rows.append((polygon, row))
    records = sorted({row for _, row in rows})
    indices = {row: index for index, row in enumerate(records, offset + 1)}
    return (
        [
            {"map_unit": unit, "label": label, "height_class": 0, "density_class": 0}
            for unit, label in records
        ],
        [(polygon, indices[row]) for polygon, row in rows],
        {"redwood_observed_vegetation": REDW_OBSERVATIONS},
    )


def white_sands_observations(cache, output, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(WHSA_EXTENT) for key in keys]
    )
    if region.area == 0:
        return [], [], {}, []

    from pyogrio.raw import read

    archive = pinned_source(
        cache, "nps-white-sands-vegetation.zip", WHSA_OBSERVATIONS, fetch
    )
    description, _, wkb, fields = read(
        f"/vsizip/{archive.resolve()}/{WHSA_GDB}",
        layer=WHSA_OBSERVATIONS["layer"],
        columns=["Level_1_2", "MapUnitName"],
    )
    attributes = dict(zip(description["fields"], fields, strict=True))
    units, labels = attributes["Level_1_2"], attributes["MapUnitName"]
    source_crs = description["crs"]
    geometries = shapely.make_valid(shapely.from_wkb(wkb))
    projected_window = box(*transform_bounds("EPSG:4326", source_crs, *region.bounds))
    rows = []
    for index in np.flatnonzero(shapely.intersects(geometries, projected_window)):
        geometry = geometries[index].intersection(projected_window)
        projected = transform_geom(source_crs, "EPSG:4326", geometry.__geo_interface__)
        polygon = shapely.make_valid(shape(projected)).intersection(region)
        if polygon.area > 0:
            rows.append((polygon, (f"WHSA-VMI:{units[index]}", labels[index])))
    records = sorted({record for _, record in rows})
    indices = {row: index for index, row in enumerate(records, offset + 1)}

    dune_units = geometries[np.isin(units, WHSA_GYPSUM_UNITS)]
    deposit = shapely.simplify(shapely.union_all(dune_units, grid_size=0.10), 5.0)
    projected = transform_geom(source_crs, "EPSG:4326", deposit.__geo_interface__)
    deposit = shapely.normalize(shapely.make_valid(shape(projected)))
    payload = shapely.to_wkb(deposit, byte_order=1)
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"gypsum-dune-{digest}.wkb", payload)
    return (
        [
            {"map_unit": unit, "label": label, "height_class": 0, "density_class": 0}
            for unit, label in records
        ],
        [(polygon, indices[row]) for polygon, row in rows],
        {"white_sands_observed_vegetation": WHSA_OBSERVATIONS},
        [{"profile": "gypsum-dune", "bounds": deposit.bounds, "sha256": digest}],
    )


def stones_river_observations(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(STRI_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}

    from pyogrio.raw import read

    archive = pinned_source(cache, "stri-vegetation.zip", STRI_OBSERVATIONS, fetch)
    metadata, _, wkb, fields = read(
        f"/vsizip/{archive.resolve()}/strigeodata/strigeodata.gdb",
        layer=STRI_OBSERVATIONS["layer"],
        columns=["MapUnit_ID", "MapUnit_Name"],
    )
    attributes = dict(zip(metadata["fields"], fields, strict=True))
    units, labels = attributes["MapUnit_ID"], attributes["MapUnit_Name"]
    glade_units = ("3938", "4340", "4346", "5131", "7124", "7124x")
    rows = []
    for raw, unit, label in zip(wkb, units, labels, strict=True):
        if unit not in glade_units:
            continue
        polygon = shapely.make_valid(shapely.from_wkb(raw))
        geometry = transform_geom(
            metadata["crs"], "EPSG:4326", polygon.__geo_interface__
        )
        clipped = shapely.make_valid(shape(geometry)).intersection(region)
        if clipped.area:
            rows.append((clipped, (f"STRI-VMI:{unit}", label)))
    records = sorted({record for _, record in rows})
    indices = {row: index for index, row in enumerate(records, offset + 1)}
    return (
        [
            {"map_unit": unit, "label": label, "height_class": 0, "density_class": 0}
            for unit, label in records
        ],
        [(polygon, indices[row]) for polygon, row in rows],
        {"stones_river_observed_vegetation": STRI_OBSERVATIONS},
    )


def geopackage_shape(blob):
    if blob[:2] != b"GP":
        raise ValueError("expected a GeoPackage geometry")
    envelope = (blob[3] >> 1) & 7
    if envelope > 4:
        raise ValueError("unsupported GeoPackage envelope")
    header = 8 + (0, 32, 48, 48, 64)[envelope]
    return shapely.from_wkb(blob[header:])


def craters_observations(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(CRMO_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}

    from pyogrio.raw import read

    archive = pinned_source(cache, "nps-crmo-vegetation.zip", CRMO_OBSERVATIONS, fetch)
    crs = CRMO_OBSERVATIONS["crs"]
    metadata, _, wkb, fields = read(
        f"/vsizip/{archive.resolve()}/crmogeodata/crmogeodata.gdb",
        layer=CRMO_OBSERVATIONS["layer"],
        bbox=transform_bounds("EPSG:4326", crs, *region.bounds),
        columns=["MapUnit_ID", "MapUnit_Name"],
    )
    if metadata["crs"] != crs:
        raise ValueError("unexpected CRS in the Craters of the Moon vegetation map")
    attributes = dict(zip(metadata["fields"], fields, strict=True))
    rows = []
    for raw, unit, label in zip(
        wkb, attributes["MapUnit_ID"], attributes["MapUnit_Name"], strict=True
    ):
        polygon = shapely.make_valid(shapely.from_wkb(raw))
        geometry = transform_geom(crs, "EPSG:4326", polygon.__geo_interface__)
        clipped = shapely.make_valid(shape(geometry)).intersection(region)
        if clipped.area:
            rows.append((clipped, (f"CRMO-VMI:{unit}", label)))
    records = sorted({record for _, record in rows})
    indices = {record: index for index, record in enumerate(records, offset + 1)}
    return (
        [
            {"map_unit": unit, "label": label, "height_class": 0, "density_class": 0}
            for unit, label in records
        ],
        [(polygon, indices[row]) for polygon, row in rows],
        {"craters_observed_vegetation": CRMO_OBSERVATIONS},
    )


def wetland_features(path, inventory, region):
    document = json.loads(path.read_bytes())
    if document.get("type") != "FeatureCollection" or document.get(
        "exceededTransferLimit"
    ):
        raise ValueError(f"incomplete {inventory} window")
    for feature in document["features"]:
        geometry = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if geometry.area:
            yield geometry, feature["properties"]


def ontario_peatland_observations(keys, offset):
    bounds = box(-78.378, 45.581, -78.360, 45.596)
    region = shapely.union_all([
        box(*tile_bounds(key)).intersection(bounds) for key in keys
    ])
    if not region.area:
        return [], [], {}
    path = Path(__file__).with_name("ontario-algonquin-wetlands.geojson")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != "87e030491e6163e379f66f57dc4d284c7b4d2372579efc760346c4d3ddddf12d":
        raise ValueError("changed Ontario wetland inventory window")
    categories = ("Fen", "Swamp")
    indices = {kind: index for index, kind in enumerate(categories, offset + 1)}
    shapes = [
        (geometry, indices[attrs["WETLAND_TYPE"]])
        for geometry, attrs in wetland_features(path, "Ontario Wetland", region)
        if attrs["WETLAND_TYPE"] in indices
    ]
    records = [
        {"map_unit": f"CA-ON-WETLAND:{kind}", "label": f"Ontario {kind.lower()}",
         "height_class": 0, "density_class": 0}
        for kind in categories
    ]
    return records, shapes, {
        "ontario_wetland_inventory": {
            "url": "https://data.ontario.ca/en/dataset/wetlands",
            "license": "Open Government Licence – Ontario",
            "sha256": digest,
            "window": path.name,
        },
    }


def hawaiian_cliff_observations(cache, keys, fetch, offset):
    region = shapely.union_all([
        box(*tile_bounds(key)).intersection(HAWAII_CAH_EXTENT) for key in keys
    ])
    if not region.area:
        return [], [], {}
    path = pinned_source(cache, HAWAII_CAH_FILE, HAWAII_CAH, fetch)
    label = "Native wet cliff community"
    shapes = [
        (geometry, offset + 1)
        for geometry, attributes in wetland_features(path, "Hawaiʻi CAH land cover", region)
        if attributes["detailed_lc_unit"] == label
    ]
    if not shapes:
        return [], [], {}
    return [{
        "map_unit": NATIVE_WET_CLIFF,
        "label": label,
        "height_class": 0,
        "density_class": 0,
        "map_year": 2014,
        "cover": "scrub",
    }], shapes, {"hawaii_cah_land_cover": HAWAII_CAH}


def florida_wetland_observations(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(FLORIDA_CLC_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}

    path = pinned_source(cache, "florida-clc-kirby-storter.geojson", FLORIDA_CLC, fetch)
    nwi_path = pinned_source(
        cache, "florida-nwi-kirby-storter.geojson", FLORIDA_NWI, fetch
    )
    scrub = [
        (geometry, properties["ATTRIBUTE"])
        for geometry, properties in wetland_features(nwi_path, "USFWS NWI", region)
        if properties["ATTRIBUTE"] in NWI_CYPRESS_SCRUB
    ]
    rows = []
    for geometry, properties in wetland_features(
        path, "Florida Cooperative Land Cover", region
    ):
        unit = str(properties["SITE"])
        if not unit.startswith(("21", "22")):
            continue
        label = properties["NAME_SITE"]
        if unit in ("2112", "2125"):
            for wetland, code in scrub:
                overlap = geometry.intersection(wetland)
                if overlap.area:
                    joint_unit = f"FL-CLC-4:{unit}|USFWS-NWI:{code}"
                    rows.append((overlap, (joint_unit, f"{label} / {code}")))
                    geometry = geometry.difference(wetland)
        if geometry.area:
            rows.append((geometry, (f"FL-CLC-4:{unit}", label)))
    records = sorted({record for _, record in rows})
    indices = {record: index for index, record in enumerate(records, offset + 1)}
    return (
        [
            {"map_unit": unit, "label": label, "height_class": 0, "density_class": 0}
            for unit, label in records
        ],
        [(geometry, indices[record]) for geometry, record in rows],
        {"florida_wetland_observations": FLORIDA_CLC, "florida_nwi": FLORIDA_NWI},
    )


def cocora_pasture_observations(keys, offset):
    windows = [box(*tile_bounds(key)).intersection(COCORA_EXTENT) for key in keys]
    region = shapely.union_all(windows)
    if not region.area:
        return [], [], {}
    path = pinned_source(
        Path(__file__).with_name("development"),
        "cocora-osm-palm-pasture.json",
        COCORA_PASTURE,
        fetch=False,
    )
    elements = json.loads(path.read_bytes())["elements"]
    (way,) = (
        entry
        for entry in elements
        if entry["type"] == "way" and entry["id"] == PALM_PASTURE_WAY
    )
    points = {
        entry["id"]: (entry["lon"], entry["lat"])
        for entry in elements
        if entry["type"] == "node"
    }
    outline = Polygon([points[node] for node in way["nodes"]])
    if not outline.is_valid or way["tags"]["natural"] != "grassland":
        raise ValueError("invalid mapped Cocora pasture")
    geometry = outline.intersection(region)
    if not geometry.area:
        return [], [], {}
    record = {
        "map_unit": PALM_PASTURE,
        "label": way["tags"]["name"],
        "height_class": 0,
        "density_class": 0,
    }
    return [record], [(geometry, offset + 1)], {"cocora_pasture": COCORA_PASTURE}


def mungo_pct_observations(keys, offset):
    extent = box(143.048, -33.746, 143.132, -33.7295)
    region = shapely.union_all(
        [box(*tile_bounds(key)) for key in keys if extent.intersects(box(*tile_bounds(key)))]
    )
    if region.is_empty:
        return [], [], {}
    path = Path(__file__).parent / "development/mungo-vegetation-pct.geojson"
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != "3b0b1bdf187f482c7857e3f74dd6ce777f86361646d4b12bf1819feaf0a04027":
        raise ValueError("Mungo vegetation fixture digest changed")
    document = json.loads(raw)
    records, polygons, indices = [], [], {}
    for feature in document["features"]:
        footprint = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if not footprint.area:
            continue
        props = feature["properties"]
        code = props["PCTID"]
        if code not in indices:
            indices[code] = offset + len(records) + 1
            records.append(
                {
                    "map_unit": f"NSW-SVTM:{code}",
                    "label": props["PCTName"],
                    "height_class": 0,
                    "density_class": 0,
                }
            )
        polygons.append((footprint, indices[code]))
    return records, polygons, {"nsw_mungo_pct": document["source"] | {"fixture_sha256": digest}}


LINDIS_TUSSOCK_EXTENT = box(169.57, -44.64, 169.71, -44.54)
LINDIS_TUSSOCK = {
    "url": "https://gis.gns.cri.nz/server/rest/services/LCDB/LandCover/MapServer/0/query?"
    + urlencode({
        "where": "Class_2012=43",
        "geometry": "169.57,-44.64,169.71,-44.54",
        "geometryType": "esriGeometryEnvelope",
        "inSR": "4326",
        "outSR": "4326",
        "outFields": "OBJECTID,LCDB_UID,Class_2012,Name_2012",
        "orderByFields": "OBJECTID",
        "f": "geojson",
    }),
    "sha256": "4f83e502ac7fe0c4efdb6dfe04c09a668997902d3027b864ac25113ee9a0f4b5",
    "citation": "Manaaki Whenua Landcare Research, LCDB v5.0, mainland New Zealand",
    "reference": "https://lris.scinfo.org.nz/layer/104400-lcdb-v50-land-cover-database-version-50-mainland-new-zealand-deprecated/",
    "license": "CC BY New Zealand",
    "map_year": 2012,
}


def lindis_tussock_observations(cache, keys, fetch, offset):
    if not any(LINDIS_TUSSOCK_EXTENT.intersects(box(*tile_bounds(key))) for key in keys):
        return [], [], {}
    path = pinned_source(cache, "nz-lindis-lcdb5-tall-tussock.geojson", LINDIS_TUSSOCK, fetch)
    features = json.loads(path.read_bytes())["features"]
    if not features or any(
        feature["properties"]["Class_2012"] != 43 for feature in features
    ):
        raise ValueError("LCDB v5 tall tussock evidence required")
    extent = shapely.union_all([
        shapely.make_valid(shape(row["geometry"])).intersection(LINDIS_TUSSOCK_EXTENT)
        for row in features
    ])
    records = [{
        "map_unit": "LCDB5:43",
        "label": "Tall Tussock Grassland",
        "height_class": 0,
        "density_class": 0,
        "map_year": LINDIS_TUSSOCK["map_year"],
    }]
    return (
        records,
        [(part, offset + 1) for part in polygon_components(extent)],
        {"nz_lindis_lcdb5": LINDIS_TUSSOCK},
    )


def extremadura_dehesa_observations(cache, keys, fetch, offset):
    extent = box(*EXTREMADURA_DEHESA["bounds_wgs84"])
    if not any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return [], [], {}
    path = pinned_source(
        cache, "mfe-extremadura-wood-pasture.geojson", EXTREMADURA_DEHESA, fetch
    )
    records, polygons, indices = [], [], {}
    # The southwest Iberian inventory uses the broad Quercus ilex name for encina.
    taxa = {"Quercus ilex": rotundifolia.TAXON_ID, "Quercus suber": suber.TAXON_ID}
    for feature in json.loads(path.read_bytes())["features"]:
        props = feature["properties"]
        if props["tipo_estru"] != "Bosque Adehesado":
            continue
        shares = tuple(
            sorted(
                (taxa[props[f"especie{n}"]], 10 * props[f"o{n}"])
                for n in (1, 2)
                if props[f"especie{n}"] in taxa and props[f"o{n}"] > 0
            )
        )
        canopy = props["fccarb"]
        footprint = shapely.make_valid(shape(feature["geometry"])).intersection(extent)
        if not shares or not canopy or not footprint.area:
            continue
        herb_cover = props["fccher"]
        shrubs = props["fccmat"], props["hmmat"], props["formarbust"]
        key = canopy, shares, herb_cover, shrubs
        if key not in indices:
            indices[key] = offset + len(records) + 1
            records.append(
                {
                    "map_unit": DEHESA_UNIT,
                    "label": props["tipo_estru"],
                    "height_class": 0,
                    "density_class": canopy,
                    "map_year": EXTREMADURA_DEHESA["map_year"],
                    "canopy_taxa": shares,
                    "herb_cover_pct": herb_cover,
                    "shrub_cover_pct": shrubs[0],
                    "shrub_height_dm": shrubs[1],
                    "shrub_formation": shrubs[2],
                }
            )
        polygons.append((footprint, indices[key]))
    return records, polygons, {"extremadura_dehesa": EXTREMADURA_DEHESA}


def conaf_forest_observations(cache, keys, fetch, offset):
    extent = box(*CONAF_R14["bounds_wgs84"])
    windows = [box(*tile_bounds(key)) for key in keys]
    region = shapely.union_all(
        [window for window in windows if window.intersects(extent)]
    )
    if region.is_empty:
        return [], [], {}
    archive = pinned_source(cache, f"{CONAF_R14_ARCHIVE}.rar", CONAF_R14, fetch)
    bsdtar = shutil.which("bsdtar") or (
        "/usr/bin/tar" if sys.platform == "darwin" else None
    )
    if bsdtar is None:
        raise RuntimeError("bsdtar is required to read the pinned CONAF forest archive")
    basename = f"{CONAF_R14_ARCHIVE}/{CONAF_R14_ARCHIVE}"
    crs = CONAF_R14["crs"]
    projected = transform_bounds("EPSG:4326", crs, *region.bounds)
    rows = []
    records = {}
    with TemporaryDirectory(prefix="outshine-conaf-") as directory:
        subprocess.run(
            [
                bsdtar, "-xf", str(archive.resolve()), "-C", directory,
                *(f"{basename}.{suffix}" for suffix in ("shp", "shx", "dbf")),
            ],
            check=True,
        )
        with shapefile.Reader(Path(directory) / basename, encoding="utf-8") as source:
            for item in source.iterShapeRecords(bbox=projected):
                row = item.record
                if (row["ID_USO_23"], row["ID_SUB_23"], row["T_F_23"]) != (
                    "04", "02", "Siempreverde",
                ):
                    continue
                geometry = shape(
                    transform_geom(crs, "EPSG:4326", item.shape.__geo_interface__)
                )
                footprint = shapely.make_valid(geometry).intersection(region)
                if not footprint.area:
                    continue
                unit = f"CONAF-R14:{row['CL_2023']}"
                records[unit] = {
                    "map_unit": unit,
                    "label": f"{row['EST_23']} / {row['T_F_23']} / {row['S_TF_23']}",
                    "height_class": 0,
                    "density_class": 0,
                    "map_year": 2023,
                }
                if row["ID_EST_23"] in ("01", "02", "03"):
                    records[unit].update(
                        cover="wood",
                        growth_forms=("evergreen broadleaf trees", "conifers", "shrubs", "ferns"),
                    )
                rows.append((footprint, unit))
    units = sorted(records)
    indices = {unit: index for index, unit in enumerate(units, offset + 1)}
    return (
        [records[unit] for unit in units],
        [(footprint, indices[unit]) for footprint, unit in rows],
        {"conaf_los_rios_forest": CONAF_R14},
    )


def sydney_recorded_trees(keys):
    path = Path(__file__).parent / "development/sydney-kentia-inventory.geojson"
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != SYDNEY_KENTIA["sha256"]:
        raise ValueError("changed City of Sydney tree inventory")
    tiles = set(keys)
    records = defaultdict(list)
    for feature in json.loads(payload)["features"]:
        info = feature["properties"]
        if info["SpeciesName"] != "Howea forsteriana" or info["Tree_Status"] != "Tree":
            continue
        lon, lat = feature["geometry"]["coordinates"]
        tile, _ = grid_cell(lat, lon)
        if tile not in tiles:
            continue
        height, canopy, dbh = (info[k] for k in (
            "TreeHeight", "TreeCanopyNS", "DBH_in_cm",
        ))
        if any(not value or value < 0 for value in (height, canopy, dbh)):
            continue
        records[tile_name(tile)].append({
            "source": SYDNEY_TREE_SOURCE,
            "asset_id": info["asset_id"],
            "taxon": KENTIA_TAXON,
            "longitude": lon,
            "latitude": lat,
            "height_m": height,
            "canopy_ns_m": canopy,
            "dbh_m": dbh / 100,
        })
    return dict(records)


def alerce_recorded_tree(keys):
    tree = {
        "source": ALERCE_ABUELO_SOURCE,
        "asset_id": "osm-node-3855696279",
        "taxon": "outshine:taxon:wcvp:385383",
        "longitude": -73.4511986,
        "latitude": -40.1951633,
        "height_m": 30.0,
        "canopy_ns_m": None,
        "dbh_m": 4.70,
    }
    tile, _ = grid_cell(tree["latitude"], tree["longitude"])
    return {tile_name(tile): [tree]} if tile in keys else {}


def kubu_recorded_trees(keys):
    path = Path(__file__).parent / "development/kubu-baobab-survey.json"
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != KUBU_BAOBABS["sha256"]:
        raise ValueError("changed Kubu baobab survey transcription")
    tiles = set(keys)
    records = defaultdict(list)
    for tree in json.loads(payload)["trees"]:
        tile, _ = grid_cell(tree["latitude"], tree["longitude"])
        if tile in tiles:
            records[tile_name(tile)].append(tree | {
                "source": KUBU_TREE_SOURCE,
                "taxon": BAOBAB_TAXON,
                "canopy_ns_m": None,
                "dbh_m": None,
            })
    return dict(records)


def bear_rocks_spruce_crowns(keys):
    path = Path(__file__).parent / "development/bear-rocks-spruce-crowns.json"
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != BEAR_ROCKS_SPRUCE_SHA256:
        raise ValueError("changed Bear Rocks spruce crown interpretation")
    document = json.loads(payload)
    source = document["source"] | {"sha256": BEAR_ROCKS_SPRUCE_SHA256}
    records = defaultdict(list)
    for tree in document["trees"]:
        tile, _ = grid_cell(tree["latitude"], tree["longitude"])
        if tile in keys:
            records[tile_name(tile)].append(tree | {
                "source": source["id"], "taxon": RED_SPRUCE_TAXON, "dbh_m": None,
                "lee_heading_deg": document["lee_heading_deg"],
            })
    return dict(records), source["id"], source


def jotr_geology(cache, keys, fetch):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(JOTR_EXTENT) for key in keys]
    )
    if region.is_empty or region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "jotr-geology-gpkg.zip", JOTR_GEOLOGY, fetch)
    units, polygons = gri_geology_polygons(
        archive, "jotr_geology.gpkg", JOTR_GEOLOGY, "JOTR", region
    )
    records, shapes = geology_records(units, polygons, "JOTR-GRI", 0, {})
    return records, shapes, {"jotr_geology": JOTR_GEOLOGY}


def gri_geology_polygons(archive, member, metadata, unit_prefix, region):
    crs = metadata["crs"]
    table = metadata["table"]
    west, south, east, north = transform_bounds("EPSG:4326", crs, *region.bounds)
    polygons = []
    with (
        TemporaryDirectory() as directory,
        ZipFile(archive) as package,
    ):
        path = Path(package.extract(member, directory))
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as database:
            rows = database.execute(
                f"""
                select Unit_Symbol, Unit_Name, Major_Lithology
                from {unit_prefix}_Geologic_Unit_Information_Table_short_version
                """
            )
            units = {symbol: (name, lithology) for symbol, name, lithology in rows}
            rows = database.execute(
                f"""
                select Unit_Symbol, Shape from {table} where OBJECTID in (
                    select id from rtree_{table}_Shape
                    where minx < ? and maxx > ? and miny < ? and maxy > ?
                )
                """,
                (east, west, north, south),
            )
            for symbol, blob in rows:
                source = geopackage_shape(blob)
                projected = transform_geom(crs, "EPSG:4326", source.__geo_interface__)
                polygon = shapely.make_valid(shape(projected)).intersection(region)
                if polygon.area > 0:
                    polygons.append((polygon, symbol))
    return units, polygons


def geology_records(units, polygons, namespace, offset, forms):
    symbols = sorted({symbol for _, symbol in polygons})
    indices = {symbol: index for index, symbol in enumerate(symbols, offset + 1)}
    records = []
    for symbol in symbols:
        name, lithology = units[symbol]
        record = {
            "map_unit": f"{namespace}:{symbol}",
            "label": name,
            "lithology": lithology,
        }
        if symbol in forms:
            record["surface_form"] = forms[symbol]
        records.append(record)
    return (
        records,
        [(polygon, indices[symbol]) for polygon, symbol in polygons],
    )


FUJI_GEOLOGY = {
    "url": "https://www.gsj.jp/data/MISC/VCT/GSJ_MAP_MISC_012_2016_V03.zip",
    "metadata_url": "https://www.gsj.jp/Map/EN/docs/misc_doc/misc_12_2nd.html",
    "release": "Takada et al. (2016), Geological Map of Fuji Volcano, 2nd ed., 1:50,000, vector V03",
    "license": "GSJ Terms of Use, CC BY 4.0 compatible. Clipped and rasterized for Outshine.",
    "sha256": "b1cf5b8961feb8e92fe8c81f0dc4259c357971d42b8c22d9328b54d29074340b",
}
AOKIGAHARA_FLOW = "Sd-Aog"
AOKIGAHARA_GEOGRAPHIC_EXTENT = box(138.5948, 35.4235, 138.6998, 35.5028)


def fuji_geology(cache, keys, fetch, offset):
    region = shapely.union_all([
        box(*tile_bounds(key)).intersection(AOKIGAHARA_GEOGRAPHIC_EXTENT)
        for key in keys
    ])
    if region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "gsj-fuji-geology.zip", FUJI_GEOLOGY, fetch)
    polygons = []
    units = {}
    with ZipFile(archive) as source:
        parts = {
            suffix: io.BytesIO(source.read(f"shp/geo_A.{suffix}"))
            for suffix in ("shp", "shx", "dbf")
        }
        with shapefile.Reader(**parts, encoding="cp932") as layer:
            bounds = transform_bounds("EPSG:4326", "EPSG:4612", *region.bounds)
            for row in layer.iterShapeRecords(bbox=bounds):
                # The pyroclastic subunit shares SYMBOL01 with the lava flow.
                if row.record["SYMBOL02"] != AOKIGAHARA_FLOW:
                    continue
                geometry = transform_geom("EPSG:4612", "EPSG:4326", row.shape.__geo_interface__)
                polygon = shapely.make_valid(shape(geometry)).intersection(region)
                if polygon.area > 0:
                    polygons.append((polygon, AOKIGAHARA_FLOW))
                    units[AOKIGAHARA_FLOW] = (row.record["LEGEND03E"], row.record["LEGEND05E"])
    records, shapes = geology_records(
        units, polygons, "GSJ-Fuji-V03", offset, {AOKIGAHARA_FLOW: SLAB_LAVA_FORM},
    )
    return records, shapes, {"fuji_geology": FUJI_GEOLOGY}


GSJ_YAKUSHIMA_EXTENT = box(130.35, 30.20, 130.67, 30.48)
GSJ_SEAMLESS_GEOLOGY = {
    "url": "https://gbank.gsj.jp/seamless/download/seamlessV2.zip",
    "metadata_url": "https://gbank.gsj.jp/seamless/use_en.html",
    "release": (
        "Geological Survey of Japan, AIST, Seamless Digital Geological Map of Japan V2 "
        "1:200,000, Original Edition, May 10, 2026"
    ),
    "license": "Government of Japan Standard Terms of Use 2.0. Clipped and rasterized.",
    "sha256": "e2b31d0e062dd78c9f3a7030bb98f9e336b9c9b749ddb49802a5a1457006674f",
}


def yakushima_geology(cache, keys, fetch, offset):
    region = shapely.union_all([
        box(*tile_bounds(key)).intersection(GSJ_YAKUSHIMA_EXTENT) for key in keys
    ])
    if not region.area:
        return [], [], {}
    archive = pinned_source(cache, "gsj-seamless-v2-2026.zip", GSJ_SEAMLESS_GEOLOGY, fetch)
    units = {}
    polygons = []
    with ZipFile(archive) as bundle:
        legend = {
            row["symbol"]: (row["formationAge_en"], row["lithology_en"])
            for row in csv.DictReader(bundle.read("legend.tsv").decode("utf-8").splitlines(), delimiter="\t")
            if row["lithology_en"].startswith("massive granite ")
        }
        parts = {suffix: bundle.open(f"seamlessV2_poly.{suffix}") for suffix in ("shp", "shx", "dbf")}
        with shapefile.Reader(**parts, encoding="utf-8") as layer:
            bounds = transform_bounds("EPSG:4326", "EPSG:4612", *region.bounds)
            for row in layer.iterShapeRecords(bbox=bounds, fields=("symbol",)):
                symbol = row.record["symbol"]
                if symbol in legend:
                    world = transform_geom("EPSG:4612", "EPSG:4326", row.shape.__geo_interface__)
                    granite = shapely.make_valid(shape(world)).intersection(region)
                    if granite.area:
                        polygons.append((granite, symbol))
                        units[symbol] = legend[symbol]
    records, shapes = geology_records(
        units, polygons, "GSJ-Seamless-V2", offset, dict.fromkeys(units, RAVINE_GRANITE_FORM),
    )
    return records, shapes, {"gsj_yakushima_geology": GSJ_SEAMLESS_GEOLOGY}


def inferno_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(INFERNO_EXTENT) for key in keys]
    )
    if region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "inco-geology-gpkg.zip", INFERNO_GEOLOGY, fetch)
    units, polygons = gri_geology_polygons(
        archive, "inco_geology.gpkg", INFERNO_GEOLOGY, "COTM", region
    )
    # The survey identifies loose cinders on these cones. Keep flow units and
    # the separate ash overlay distinct from the cone material.
    forms = dict.fromkeys(
        ("Qc1", "Qca1", "Qca3", "Qca4", "Qca5", "Qcc3", "Qcd1"), SCORIA_FORM
    )
    forms.update(
        (symbol, BLOCK_LAVA_FORM)
        for symbol, (label, _) in units.items()
        if "block-a'a" in label.casefold()
    )
    forms.update(
        (symbol, PAHOEHOE_FORM)
        for symbol, (label, _) in units.items()
        if ", pahoehoe " in label.casefold() and "a'a" not in label.casefold()
    )
    records, shapes = geology_records(units, polygons, "INCO-GRI", offset, forms)
    return records, shapes, {"inferno_geology": INFERNO_GEOLOGY}


def fogo_flow_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(FOGO_FLOW_EXTENT) for key in keys]
    )
    if region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "fogo-2014-15-flow.zip", FOGO_FLOW_GEOLOGY, fetch)
    with ZipFile(archive) as package:
        parts = {suffix: io.BytesIO(package.read(f"Flows.{suffix}")) for suffix in ("shp", "shx", "dbf")}
    with shapefile.Reader(**parts) as layer:
        # The archived .prj and coordinates are geographic WGS 84.
        polygons = [
            (shapely.make_valid(shape(row.__geo_interface__)).intersection(region), "2014-15")
            for row in layer.iterShapes(bbox=region.bounds)
        ]
    units = {"2014-15": ("Chã das Caldeiras 2014–2015 lava", "Mafic lava flow")}
    records, shapes = geology_records(
        units, [(part, code) for part, code in polygons if part.area > 0], "FOGO-UAV", offset,
        {"2014-15": BASALT_FORM},
    )
    return records, shapes, {"fogo_flow_geology": FOGO_FLOW_GEOLOGY}


def sunset_crater_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(SUNSET_CRATER_EXTENT) for key in keys]
    )
    if region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "usgs-ds961-shapefiles.zip", SUNSET_CRATER_GEOLOGY, fetch)
    crs = SUNSET_CRATER_GEOLOGY["crs"]
    forms = {"Qbsb": BASALT_FORM, "Qbsbp": SCORIA_FORM, "Qbsb-Bonito": BLOCK_LAVA_FORM}
    units, polygons = {}, []
    with ZipFile(archive) as package:
        parts = {suffix: io.BytesIO(package.read(f"geounits.{suffix}")) for suffix in ("shp", "shx", "dbf")}
    with shapefile.Reader(**parts, encoding="utf-8") as layer:
        for row in layer.iterShapeRecords(bbox=transform_bounds("EPSG:4326", crs, *region.bounds)):
            symbol = row.record["UNIT"]
            if symbol not in forms or row.shape.shapeType == shapefile.NULL:
                continue
            projected = transform_geom(crs, "EPSG:4326", row.shape.__geo_interface__)
            geographic = shapely.make_valid(shape(projected))
            name = row.record["UNIT_DMU"]
            if symbol == "Qbsb" and geographic.covers(BONITO_FLOW_INTERIOR):
                symbol = "Qbsb-Bonito"
                name = "Bonito Lava Flow, western Qbsb polygon"
            polygon = geographic.intersection(region)
            if polygon.area > 0:
                lithology = "Basaltic tephra" if symbol == "Qbsbp" else "Basaltic lava"
                units[symbol] = name, lithology
                polygons.append((polygon, symbol))
    records, shapes = geology_records(units, polygons, "USGS-DS961", offset, forms)
    return records, shapes, {"sunset_crater_geology": SUNSET_CRATER_GEOLOGY}


def pinacate_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(PINACATE_GEOLOGY_EXTENT) for key in keys]
    )
    if region.area == 0:
        return [], [], {}
    archive = pinned_source(cache, "inegi-h1201-geology.zip", PINACATE_GEOLOGY, fetch)
    crs = PINACATE_GEOLOGY["crs"]
    query = transform_bounds("EPSG:4326", crs, *region.bounds)
    units, polygons = {}, []
    with ZipFile(archive) as package:
        data = io.BytesIO(package.read("conjunto_de_datos/cdgv_1_250_000_serie1.zip"))
    with ZipFile(data) as package:
        files = {
            suffix: io.BytesIO(package.read(f"h1201pg.{suffix}"))
            for suffix in ("shp", "shx", "dbf")
        }
    with shapefile.Reader(**files, encoding="latin1") as layer:
        for row in layer.iterShapeRecords(bbox=query):
            if row.shape.shapeType == shapefile.NULL:
                continue
            projected = transform_geom(crs, "EPSG:4326", row.shape.__geo_interface__)
            polygon = shapely.make_valid(shape(projected)).intersection(region)
            if polygon.area <= 0:
                continue
            symbol, kind = row.record["CLAVE"], row.record["TIPO"]
            units[symbol] = kind, kind
            polygons.append((polygon, symbol))
    records, shapes = geology_records(
        units, polygons, "INEGI-H1201", offset, {"Q(B)": BASALT_FORM}
    )
    return records, shapes, {"pinacate_geology": PINACATE_GEOLOGY}


def kakadu_geology(cache, keys, fetch, offset):
    return australian_sedimentary_geology(
        cache, keys, fetch, offset, "kakadu", KAKADU_GEOLOGY, (SANDSTONE_UNIT,),
    )


def australian_sedimentary_geology(cache, keys, fetch, offset, site, metadata, units):
    extent = box(*metadata["bounds_wgs84"])
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(extent) for key in keys]
    )
    if not region.area:
        return [], [], {}
    source = pinned_source(cache, f"{site}-geology.geojson", metadata, fetch)
    polygons = []
    records = {}
    for feature in json.loads(source.read_text())["features"]:
        row = feature["properties"]
        unit = f"GA-1M:{row['mapsymbol']}"
        if unit not in units:
            continue
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if polygon.area:
            if unit not in records:
                records[unit] = (offset + len(records) + 1, {
                    "map_unit": unit, "label": row["name"], "lithology": row["lithology"],
                })
            polygons.append((polygon, records[unit][0]))
    return [record for _, record in records.values()], polygons, {f"{site}_geology": metadata}


def normalized_wfs_features(response):
    features = sorted(json.load(response)["features"], key=lambda row: row["id"])
    return json.dumps(features, sort_keys=True, separators=(",", ":")).encode()


def baldim_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(BALDIM_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    path = pinned_source(
        cache,
        "sgb-baldim-100k-features.json",
        BALDIM_GEOLOGY,
        fetch,
        normalize=normalized_wfs_features,
    )
    units, polygons = {}, []
    for feature in json.loads(path.read_text()):
        props = feature["properties"]
        if props["MAPA"] != "Carta geológica da folha Baldim":
            continue
        symbol = props["SIGLA"]
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if polygon.area:
            units[symbol] = (props["NOME"], props["LITOTIPOS"])
            polygons.append((polygon, symbol))
    records, shapes = geology_records(units, polygons, BALDIM_NAMESPACE, offset, {})
    return records, shapes, {BALDIM_SOURCE: BALDIM_GEOLOGY}


def gariwerd_geology(cache, output, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(GARIWERD_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}, []
    geology = pinned_source(
        cache,
        "gariwerd-gsv-features.json",
        GARIWERD_GEOLOGY,
        fetch,
        normalize=normalized_wfs_features,
    )
    survey = pinned_source(
        cache, "gariwerd-vicmap-outcrops.geojson", GARIWERD_OUTCROPS, fetch
    )
    member = SERRA_SANDSTONE_UNIT.split(":")[1]
    features = [
        row
        for row in json.loads(geology.read_text())
        if row["properties"]["genericsymbolizer"] == member
    ]
    bed = shapely.union_all(
        [shapely.make_valid(shape(row["geometry"])) for row in features]
    ).intersection(region)
    if not bed.area:
        return [], [], {}, []
    row = features[0]["properties"]
    record = {
        "map_unit": SERRA_SANDSTONE_UNIT,
        "label": row["name"],
        "lithology": row["lithology"].strip(),
    }
    mapped = shapely.union_all(
        [
            shapely.make_valid(shape(row["geometry"]))
            for row in json.loads(survey.read_text())["features"]
            if row["properties"]["feature_type_code"] == "rock_outcrop"
        ]
    ).intersection(bed)
    footprint = shapely.normalize(shapely.union_all(polygon_components(mapped)))
    outcrops = []
    if footprint.area:
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{SERRA_OUTCROP}-{digest}.wkb", payload)
        outcrops.append(
            {"profile": SERRA_OUTCROP, "bounds": footprint.bounds, "sha256": digest}
        )
    sources = {"gariwerd_geology": GARIWERD_GEOLOGY, "gariwerd_outcrops": GARIWERD_OUTCROPS}
    return [record], [(bed, offset + 1)], sources, outcrops


def paracas_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(PARACAS_GEOLOGY_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    source = pinned_source(cache, "ingemmet-paracas-geology.geojson", PARACAS_GEOLOGY, fetch)
    units, polygons = {}, []
    for feature in json.loads(source.read_text())["features"]:
        row = feature["properties"]
        symbol = row.get("etiqueta")
        if not symbol:
            continue
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if polygon.area:
            units[symbol] = row["unidad"], row.get("litologia") or row["unidad"]
            polygons.append((polygon, symbol))
    records, shapes = geology_records(units, polygons, "INGEMMET-50K", offset, {})
    return records, shapes, {"paracas_geology": PARACAS_GEOLOGY}


def iceland_bedrock(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(ICELAND_BEDROCK_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    source = pinned_source(cache, "is-bedrock-thingvellir.geojson", ICELAND_BEDROCK, fetch)
    units, polygons = {}, []
    labels = {"bold": "Prehistoric lava", "hraun": "Holocene lava"}
    for feature in json.loads(source.read_text())["features"]:
        row = feature["properties"]
        group = row["FLOKKUR"]
        if group not in labels or row["magnKisilo"] != "basisur":
            continue
        polygon = shapely.make_valid(shape(feature["geometry"])).intersection(region)
        if polygon.area:
            symbol = str(row["OBJECTID"])
            units[symbol] = labels[group], "basic lava"
            polygons.append((polygon, symbol))
    records, shapes = geology_records(
        units, polygons, "IS-BEDROCK", offset, dict.fromkeys(units, BASALT_BANK_FORM)
    )
    return records, shapes, {"iceland_bedrock": ICELAND_BEDROCK}


def irish_blanket_peat(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(IRISH_PEAT_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    archive = pinned_source(cache, "irish-peat-soils-2024.zip", IRISH_PEAT, fetch)
    with ZipFile(archive) as source:
        raster = source.read("IPSM_shared_june24/raster_dataset/IPSM_soiltype.tif")
    units = {
        2: (ATLANTIC_BLANKET_BOG, "Lowland Atlantic blanket bog"),
        3: (MOUNTAIN_BLANKET_BOG, "Mountain blanket bog"),
    }
    polygons = []
    with rasterio.io.MemoryFile(raster) as memory, memory.open() as dataset:
        extent = transform_bounds("EPSG:4326", dataset.crs, *region.bounds)
        extent = tuple(
            value + padding
            for value, padding in zip(extent, (-100, -100, 100, 100), strict=True)
        )
        window = dataset.window(*extent).round_offsets().round_lengths()
        full = Window(0, 0, dataset.width, dataset.height)
        if rasterio.windows.intersect(window, full):
            window = window.intersection(full)
            values = dataset.read(1, window=window)
            for form, code in raster_shapes(
                values,
                mask=np.isin(values, tuple(units)),
                transform=dataset.window_transform(window),
            ):
                polygon = shape(transform_geom(dataset.crs, "EPSG:4326", form))
                polygon = shapely.make_valid(polygon).intersection(region)
                if polygon.area:
                    polygons.append((polygon, offset + int(code) - 1))
    records = [
        {"map_unit": unit, "label": label, "lithology": "peat"}
        for unit, label in units.values()
    ]
    return records, polygons, {"irish_peat": IRISH_PEAT}


def letterfrack_outcrops(cache, output, keys, fetch):
    if not any(LETTERFRACK_EXTENT.intersects(box(*tile_bounds(key))) for key in keys):
        return [], {}
    geology = pinned_source(
        cache, "gsi-letterfrack-bedrock.geojson", GSI_LETTERFRACK_GEOLOGY, fetch
    )
    survey = pinned_source(
        cache, "gsi-letterfrack-outcrops.geojson", GSI_LETTERFRACK_OUTCROP, fetch
    )
    granite = shapely.union_all(
        [
            shapely.make_valid(shape(row["geometry"])).intersection(LETTERFRACK_EXTENT)
            for row in json.loads(geology.read_text())["features"]
            if row["properties"]["NEWCODE"] == "IDLEGR" and row["geometry"]
        ]
    )
    mapped = shapely.union_all(
        [
            shapely.make_valid(shape(row["geometry"])).intersection(granite)
            for row in json.loads(survey.read_text())["features"]
            if row["geometry"]
        ]
    )
    footprint = shapely.normalize(shapely.union_all(polygon_components(mapped)))
    payload = shapely.to_wkb(footprint, byte_order=1)
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"{LETTERFRACK_GRANODIORITE}-{digest}.wkb", payload)
    return [
        {
            "profile": LETTERFRACK_GRANODIORITE,
            "bounds": footprint.bounds,
            "sha256": digest,
        }
    ], {
        "gsi_letterfrack_geology": GSI_LETTERFRACK_GEOLOGY,
        "gsi_letterfrack_outcrops": GSI_LETTERFRACK_OUTCROP,
    }


NZ_TASMAN_TILL_EXTENT = box(170.11, -43.735, 170.25, -43.63)
NZ_TASMAN_TILL = {
    "url": (
        "https://gis.gns.cri.nz/server/rest/services/NZL_GNS_250K_Geology_2023/"
        "NZL_GNS_250K_geology_FeatureService_NZ/FeatureServer/55/query?"
        "where=mapsymbol%3D%27Q1.tilgvl%27&geometry=170.11%2C-43.735%2C170.25%2C-43.63"
        "&geometryType=esriGeometryEnvelope&inSR=4326&outSR=4326"
        "&outFields=objectid%2Cmapsymbol%2Cmapname%2Cdescr%2Cposacc_m&orderByFields=objectid&f=geojson"
    ),
    "sha256": "8c1c17121128276625c24b4ac00878648a5a36a447c3c9e781c5e7d7397eb1ac",
    "citation": "Heron (custodian), Geological Map of New Zealand 1:250 000, 4th ed.",
    "reference": "https://doi.org/10.21420/5XTJ-5718",
    "license": "CC BY 4.0, © GNS Science 2023",
}


def nz_tasman_till(cache, output, keys, fetch):
    if not any(NZ_TASMAN_TILL_EXTENT.intersects(box(*tile_bounds(key))) for key in keys):
        return []
    source = pinned_source(cache, "nz-tasman-qmap-till.geojson", NZ_TASMAN_TILL, fetch)
    mapped = shapely.union_all([
        shapely.make_valid(shape(row["geometry"])).intersection(NZ_TASMAN_TILL_EXTENT)
        for row in json.loads(source.read_text())["features"]
        if row["properties"]["mapsymbol"] == "Q1.tilgvl" and row["geometry"]
    ])
    footprint = shapely.normalize(shapely.union_all(polygon_components(mapped)))
    payload = shapely.to_wkb(footprint, byte_order=1)
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"{MORAINE_PROFILE}-{digest}.wkb", payload)
    return [{"profile": MORAINE_PROFILE, "bounds": footprint.bounds, "sha256": digest}]


def coastal_boulder_observations(keys):
    path = Path(__file__).with_name("coastal-boulders.json")
    surveys = json.loads(path.read_text())
    tiles = set(keys)
    records, evidence = [], {}
    for survey in surveys:
        selected = [
            row for row in survey["boulders"]
            if grid_cell(row["latitude"], row["longitude"])[0] in tiles
        ]
        if selected:
            records.extend(selected)
            evidence[survey["id"]] = survey["evidence"]
    return records, evidence


def shingle_beach_observations(keys):
    payload = Path(__file__).with_name("shingle-beaches.json").read_bytes()
    document = json.loads(payload)
    if document["format"] != "outshine-shingle-beach-observations-1":
        raise ValueError("unsupported shingle beach observations")
    tiles = set(keys)
    records = [
        row for row in document["observations"]
        if grid_cell(row["latitude"], row["longitude"])[0] in tiles
    ]
    evidence = {
        "fixture_sha256": hashlib.sha256(payload).hexdigest(),
        "records": {row["source"]: document["sources"][row["source"]] for row in records},
    }
    return records, evidence


VIC_COASTAL_EXTENT = box(146.246, -39.058, 146.347, -39.006)
VIC_COASTAL_EVC = {
    "url": "https://opendata.maps.vic.gov.au/geoserver/wfs?" + urlencode({
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "open-data-platform:nv2005_evcbcs",
        "outputFormat": "application/json",
        "srsName": "EPSG:4326",
        "bbox": "146.246,-39.058,146.347,-39.006,urn:ogc:def:crs:OGC:1.3:CRS84",
        "count": 500,
    }),
    "sha256": "2a1f5317b8acc44bae37e7f98dceded9402741fa89442896fe90511ca0534517",
    "reference": (
        "https://discover.data.vic.gov.au/dataset/native-vegetation-modelled-2005-"
        "ecological-vegetation-classes-with-bioregional-conservation-sta"
    ),
    "citation": "Victoria, NV2005_EVCBCS modelled 2005 extent, local 1:100,000 polygons",
    "license": "CC BY 4.0, © State of Victoria (DEECA)",
}


def normalize_vic_evc(source):
    document = json.load(source)
    if document["numberMatched"] != len(document["features"]):
        raise ValueError("incomplete Victoria EVC window")
    document.pop("timeStamp", None)
    document["features"].sort(key=lambda feature: feature["id"])
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def victoria_coastal_habitats(cache, output, keys, fetch):
    if not any(VIC_COASTAL_EXTENT.intersects(box(*tile_bounds(key))) for key in keys):
        return []
    path = pinned_source(
        cache, "vic-nv2005-evc-leonard-bay.geojson", VIC_COASTAL_EVC, fetch, normalize=normalize_vic_evc,
    )
    areas = defaultdict(list)
    for area, props in wetland_features(path, "Victoria EVC", VIC_COASTAL_EXTENT):
        code = props["evc"]
        if props["bioregion_code"] == "WPro" and (
            code in VIC_OPEN_UNITS or f"vic-evc-{code}" in VIC_WOODLAND_STATURE
        ):
            areas[code].extend(polygon_components(area))
    records = []
    for code, parts in sorted(areas.items()):
        if not parts:
            continue
        profile = f"vic-evc-{code}"
        footprint = shapely.normalize(shapely.union_all(parts))
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", payload)
        records.append({"profile": profile, "bounds": footprint.bounds, "sha256": digest})
    return records


KALBARRI_HEATH_EXTENT = box(114.095, -27.855, 114.165, -27.785)
KALBARRI_HEATH = {
    "url": (
        "https://public-services.slip.wa.gov.au/public/rest/services/"
        "SLIP_Public_Services/Environment_WFS/MapServer/18/query"
        "?f=geojson&where=system_ass%20IN%20%28%27ZUYTDORP_402%27%2C%27ZUYTDORP_440%27%29"
        "&geometry=114.095%2C-27.855%2C114.165%2C-27.785"
        "&geometryType=esriGeometryEnvelope&inSR=4326&outSR=4326"
        "&outFields=objectid%2Csystem_ass%2Cstruct_des%2Cflor_desc&orderByFields=objectid"
    ),
    "metadata_url": "https://catalogue.data.wa.gov.au/en/dataset/pre-european-dpird-006",
    "release": "DPIRD-006 Pre-European Vegetation, Beard 1:250,000",
    "license": "CC-BY-4.0",
    "attribution": "State of Western Australia, Department of Primary Industries and Regional Development",
    "sha256": "51e449bb63a9a87ca2a49af11f387650264339e40266c235d917607cacf17720",
    "habitat_observation": "https://avh.ala.org.au/occurrences/141fb8f9-e7c0-4def-aedd-7cded018bc9f",
}


def kalbarri_cliff_habitats(cache, output, keys, fetch):
    if not any(KALBARRI_HEATH_EXTENT.intersects(box(*tile_bounds(key))) for key in keys):
        return []
    path = pinned_source(cache, "wa-dpird-kalbarri-heath.geojson", KALBARRI_HEATH, fetch)
    footprint = shapely.normalize(shapely.union_all([
        area for area, _ in wetland_features(path, "DPIRD-006", KALBARRI_HEATH_EXTENT)
    ]))
    if footprint.is_empty:
        raise ValueError("missing Zuytdorp heath")
    payload = shapely.to_wkb(footprint, byte_order=1)
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"{WA_CLIFF_HEATH}-{digest}.wkb", payload)
    return [{"profile": WA_CLIFF_HEATH, "bounds": footprint.bounds, "sha256": digest}]


def coastal_fractional_cover(cache, output, keys, fetch, extent, region):
    if not any(extent.intersects(box(*tile_bounds(key))) for key in keys):
        return None
    source = json.loads(
        (Path(__file__).parent / f"development/{region}-fractional-cover.json").read_text()
    )
    geo = {key: source[key] for key in ("crs", "transform")}

    def read_band(asset, window):
        if not fetch and not (cache / "surveys" / asset["sha256"]).is_file():
            raise FileNotFoundError(f"uncached fractional cover window {asset['url']}; use --fetch")
        return pinned_raster_window(asset | geo | {"window": window}, cache)[0]

    width, height = source["observations"][0]["window"][2:]
    coverage = np.zeros((2, height, width), dtype=np.float64)
    weight = np.zeros((height, width), dtype=np.float64)
    missing = np.ones_like(weight)
    for acquisition in source["observations"]:
        bands = {
            name: read_band(asset, acquisition["window"])
            for name, asset in acquisition["assets"].items()
        }
        # The matching Fmask screens water, cloud, shadow and Landsat scan gaps.
        fractions = np.clip(np.stack([bands[name] for name in ("pv", "npv", "bs")]), 0, 100)
        combined = fractions.sum(axis=0)
        clear = (bands["oa_fmask"] == 1) & (combined > 0) & np.isfinite(bands["ue"])
        confidence = np.where(clear, np.clip((36 - bands["ue"]) / 18, 0, 1), 0)
        normalized = np.divide(
            fractions[[0, 2]], combined, out=np.zeros_like(coverage), where=clear,
        )
        coverage += normalized * confidence
        weight += confidence
        missing *= 1 - confidence
    confidence = 1 - missing
    np.divide(coverage, weight, out=coverage, where=weight > 0)
    fields = np.concatenate((coverage * confidence, confidence[None, ...]))
    stream = io.BytesIO()
    np.savez_compressed(stream, cover=np.rint(255 * fields).astype(np.uint8))
    data = stream.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    write_bytes(output / f"fractional-cover-{digest}.npz", data)
    return {"bounds": source["bounds"], "sha256": digest, **geo}, source


def observed_surface_shapes(output, keys, layer, *, profile_field="profile"):
    document = json.loads(Path(__file__).with_name(f"{layer}s.json").read_text())
    if document["format"] != f"outshine-{layer}-1":
        raise ValueError(f"unsupported {layer} observations")
    extent = shapely.union_all([box(*tile_bounds(key)) for key in keys])
    areas, evidence = defaultdict(list), {}
    for feature in document["features"]:
        profile = feature.get(profile_field)
        if profile is None:
            continue
        footprint = shape(feature["geometry"]).intersection(extent)
        if footprint.area:
            areas[profile].append(footprint)
            evidence[feature["source"]] = document["sources"][feature["source"]]
    records = []
    for profile, parts in sorted(areas.items()):
        footprint = shapely.normalize(shapely.union_all(parts))
        payload = shapely.to_wkb(footprint, byte_order=1)
        digest = hashlib.sha256(payload).hexdigest()
        write_bytes(output / f"{profile}-{digest}.wkb", payload)
        records.append({"profile": profile, "bounds": footprint.bounds, "sha256": digest})
    return records, evidence


def korbous_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(KORBOUS_GEOLOGY_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    path = pinned_source(
        cache, "macrostrat-korbous-point.geojson", KORBOUS_GEOLOGY, fetch
    )
    features = json.loads(path.read_text())["success"]["data"]["features"]
    (feature,) = (
        item
        for item in features
        if item["properties"]["map_id"] == KORBOUS_GEOLOGY["map_id"]
        and item["properties"]["source_id"] == KORBOUS_GEOLOGY["source_id"]
    )
    polygon = shapely.make_valid(shape(feature["geometry"])).intersection(region)
    if not polygon.area:
        return [], [], {}
    record = {
        "map_unit": KORBOUS_SANDSTONE_UNIT,
        "label": "Korbous Oligocene sandstone-bearing terrain (regional prior)",
        "lithology": "sandstone and fine sedimentary interbeds",
    }
    return (
        [record],
        [(polygon, offset + 1)],
        {"korbous_sandstone_prior": KORBOUS_GEOLOGY},
    )

PENINSULA_GEOLOGY = {
    "url": (
        "https://dpmegis.dpme.gov.za/arcgis/rest/services/Geology/MapServer/5/query?"
        + urlencode({
            "where": "GEOLOGY_ID=84",
            "geometry": "18.375,-33.998,18.456,-33.925",
            "geometryType": "esriGeometryEnvelope",
            "inSR": 4326,
            "outSR": 4326,
            "outFields": "OBJECTID,GEOLOGY_ID,STRAT_NAME,LITHO_1",
            "orderByFields": "OBJECTID ASC",
            "geometryPrecision": 6,
            "f": "geojson",
        })
    ),
    "sha256": "2548776bf31efec84128b6665f0b456451d90b8f5f12c5bc345f4584c08430b8",
    "bounds_wgs84": (18.375, -33.998, 18.456, -33.925),
    "release": "Council for Geoscience 1:1,000,000 geology, DPME service",
}


def peninsula_geology(cache, keys, fetch, offset):
    extent = box(*PENINSULA_GEOLOGY["bounds_wgs84"])
    region = shapely.union_all([box(*tile_bounds(key)).intersection(extent) for key in keys])
    if not region.area:
        return [], [], {}
    path = pinned_source(cache, "cgs-cape-peninsula-arenite.geojson", PENINSULA_GEOLOGY, fetch)
    data = json.loads(path.read_bytes())
    if data.get("type") != "FeatureCollection" or data.get("exceededTransferLimit"):
        raise ValueError("incomplete Cape Peninsula geology window")
    polygons = [
        shapely.make_valid(shape(row["geometry"])).intersection(region)
        for row in data["features"] if row["properties"]["GEOLOGY_ID"] == 84
    ]
    observed = [(polygon, offset + 1) for polygon in polygons if polygon.area]
    if not observed:
        return [], [], {}
    return (
        [{"map_unit": PENINSULA_SANDSTONE_UNIT, "label": "Peninsula Formation",
          "lithology": "quartz arenite sandstone"}],
        observed,
        {"peninsula_sandstone_geology": PENINSULA_GEOLOGY},
    )


def chile_evaporite_geology(cache, keys, fetch, offset):
    region = shapely.union_all(
        [box(*tile_bounds(key)).intersection(CHILE_EVAPORITE_EXTENT) for key in keys]
    )
    if not region.area:
        return [], [], {}
    path = pinned_source(cache, "chile-geology-base.zip", CHILE_GEOLOGY, fetch)
    with ZipFile(path) as archive:
        files = {
            extension: io.BytesIO(archive.read(f"Geología Base.{extension}"))
            for extension in ("shp", "shx", "dbf")
        }
    with shapefile.Reader(**files, encoding="latin-1") as source:
        feature = next(
            (
                row
                for row in source.iterShapeRecords(bbox=region.bounds)
                if row.record["objectid"] == CHILE_GEOLOGY["objectid"]
            ),
            None,
        )
    if feature is None:
        return [], [], {}
    polygon = shapely.make_valid(shape(feature.shape.__geo_interface__)).intersection(
        region
    )
    if not polygon.area:
        return [], [], {}
    record = {
        "map_unit": EVAPORITE_UNIT,
        "label": feature.record["lithostrat"],
        "lithology": feature.record["lithology"],
    }
    return [record], [(polygon, offset + 1)], {"chile_geology": CHILE_GEOLOGY}


def wadi_surfaces(output, keys, offset):
    path = Path(__file__).with_name("wadi-rum-surface.geojson")
    payload = path.read_bytes()
    document = json.loads(payload)
    geometry = {
        row["properties"]["unit"]: shape(row["geometry"])
        for row in document["features"]
    }
    deposit = geometry["JO-WR:VALLEY_SAND"]
    outcrops = geometry[WADI_SANDSTONE_UNIT]
    observed = deposit.union(outcrops)
    if not any(observed.intersects(box(*tile_bounds(key))) for key in keys):
        return [], [], {}, []
    sand = shapely.to_wkb(shapely.normalize(deposit), byte_order=1)
    digest = hashlib.sha256(sand).hexdigest()
    write_bytes(output / f"wadi-valley-{digest}.wkb", sand)
    reference = {
        "release": document["name"],
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bounds_wgs84": observed.bounds,
        "references": document["sources"],
        "reference_window": document["reference_window"],
        "method": "Outshine interpretation of two Sentinel-2 views and local geology references at landform scale",
    }
    return (
        [
            {
                "map_unit": WADI_SANDSTONE_UNIT,
                "label": "Interpreted sandstone exposures",
                "lithology": "sandstone",
            }
        ],
        [(outcrops, offset + 1)],
        {"wadi_surface_interpretation": reference},
        [{"profile": "wadi-valley", "bounds": deposit.bounds, "sha256": digest}],
    )


def ecoregion_windows(source, keys):
    regions = {key: [] for key in keys}
    if not regions:
        return regions
    windows = [box(*tile_bounds(key)) for key in keys]
    index = shapely.STRtree(windows)
    for entry in source.iterShapeRecords(bbox=shapely.total_bounds(windows)):
        code = int(entry.record["ECO_ID"])
        if code <= 0:
            continue
        overlapping = index.query(box(*entry.shape.bbox))
        if not overlapping.size:
            continue
        polygon = shapely.make_valid(shape(entry.shape.__geo_interface__))
        for window_id in overlapping:
            footprint = polygon.intersection(windows[window_id])
            regions[keys[window_id]].append((footprint, code))
    return regions


def build_tile(
    key,
    cache,
    output,
    fetch,
    region_polygons,
    botanical,
    communities,
    observations,
    geology,
    vrt_layers=SOIL_LAYERS,
    worldcover_index=None,
    botanical_boundary=(),
    mangrove_archive=None,
):
    name = tile_name(key)
    bounds = tile_bounds(key)
    extent = box(*bounds)
    cover, worldcover = worldcover_window(
        bounds, cache / f"{name}-cover.u8", fetch, worldcover_index
    )
    botanical_polygons = [
        (polygon.intersection(extent), index)
        for index, polygon in botanical
        if polygon.intersects(extent)
    ]
    layers = {
        "cover": cover,
        "ecoregion": polygon_layer(region_polygons, bounds),
        "botanical": polygon_layer(botanical_polygons, bounds),
    }
    flags = {}
    if mangrove_archive is not None and (extent_data := mangrove_window(bounds, *mangrove_archive)):
        layers["mangrove_extent"], flags["mangrove_extent"] = extent_data
    if botanical_boundary and fill_botanical_land(
        layers["botanical"], cover, botanical_boundary, bounds
    ):
        flags["botanical_boundary"] = BC_BOTANICAL_BOUNDARY
    for layer, field, shapes in (
        ("community", "potential_community", communities),
        ("observation", "observed_vegetation", observations),
        ("geology", "geology", geology),
    ):
        clipped = [
            (polygon.intersection(extent), code)
            for polygon, code in shapes
            if polygon.intersects(extent)
        ]
        if clipped:
            layers[layer] = polygon_layer(clipped, bounds)
            flags[field] = True
    soil = {}
    water_or_ice = np.isin(cover, (70, 80))
    for layer in SOIL_LAYERS:
        values, soil[layer] = soil_window(
            bounds,
            layer,
            cache / f"{name}-{layer}.tif",
            fetch,
            webdav=layer in vrt_layers,
        )
        layers[layer] = values
    # The WCS can return zero-filled pixels without a declared nodata value.
    no_texture = (layers["sand"] == 0) & (layers["silt"] == 0) & (layers["clay"] == 0)
    for layer in SOIL_LAYERS:
        layers[layer][water_or_ice | no_texture] = NO_SOIL
    stream = io.BytesIO()
    np.savez_compressed(stream, **layers)
    payload = stream.getvalue()
    digest = hashlib.sha256(payload).hexdigest()
    write_bytes(output / f"{name}-{digest}.npz", payload)
    return name, {"sha256": digest, "worldcover": worldcover, "soil": soil, **flags}


def covering_keys(positions, *, padding=1):
    return sorted(
        {
            ((x + dx) % (360 * TILES_PER_DEGREE), y + dy)
            for latitude, longitude in positions
            for (x, y), _ in (grid_cell(latitude, longitude),)
            for dx in range(-padding, padding + 1)
            for dy in range(-padding, padding + 1)
            if 0 <= y + dy < 180 * TILES_PER_DEGREE
        }
    )


def site_keys(sites):
    vienna = load_catalog()
    keys = set()
    for site in sites:
        positions = (
            (view["latitude"], view["longitude"])
            for view, _ in site_views(site, vienna)
        )
        keys.update(
            covering_keys(positions, padding=site.get("atlas_padding_tiles", 1))
        )
    return sorted(keys)


def pilot_keys():
    return site_keys(load_sites(pilot_only=True).values())


def development_keys():
    pilot = load_sites(pilot_only=True)
    return site_keys(
        site for site_id, site in load_sites().items() if site_id not in pilot
    )


def background_cover_sources(sites):
    files = {
        name
        for site in sites
        if (name := site.get("atlas_replay", {}).get("background_cover")) is not None
    }
    root = Path(__file__).parent / "development"
    return [json.loads((root / name).read_text()) for name in sorted(files)]


def replay_atlas(site):
    """Prepare the pinned atlas for a reference site's complete set of views."""
    settings = site["atlas_replay"]
    inventory = json.loads(Path(__file__).with_name(settings["tile_pins"]).read_text())
    keys = site_keys((site,))
    pins = {tile_name(key): inventory[tile_name(key)] for key in keys}
    root = ROOT / "build/vegetation-atlas"
    output = root / site["id"]
    atlas = output / "atlas.json"
    layers = settings["required_layers"]
    background = background_cover_sources((site,))
    if atlas.is_file():
        manifest = json.loads(atlas.read_text(encoding="utf-8"))
        if (
            all(manifest.get(layer) for layer in layers)
            and manifest["sources"]["species"]["catalog_sha256"] == species_catalog_digest()
            and source_pins(manifest) == pins
            and manifest["sources"].get("background_cover", []) == background
            and manifest["sources"].get("dlr_forest_evidence") == dlr_evidence_recipe(keys)
            and manifest["sources"].get("dlr_forest_structure") == dlr_structure_recipe(keys)
            and all(
                (output / f"background-cover-{row['sha256']}.npz").is_file()
                for row in manifest.get("background_cover", ())
            )
            and all(
                (output / f"{name}-{tile['sha256']}.npz").is_file()
                for name, tile in manifest["tiles"].items()
            )
        ):
            return output
    manifest = build_atlas(
        root / "sources", output, keys, fetch=True, pinned=pins, background_cover=background,
    )
    missing = [layer for layer in layers if not manifest.get(layer)]
    if missing:
        raise ValueError(f"{site['id']}: atlas replay needs {', '.join(missing)}")
    return output


def build_atlas(
    cache, output, keys, *, fetch, pinned=None, global_mangrove_watch=False, background_cover=(),
):
    cache.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    archive = pinned_source(cache, "Ecoregions2017.zip", RESOLVE, fetch)
    countries = pinned_source(cache, "wgsrpd-level3.geojson", TDWG, fetch)
    extract_shapes(archive, cache)
    resolve_path = cache / "Ecoregions2017.shp"
    with shapefile.Reader(resolve_path, encoding="latin-1") as source:
        ecoregions = {
            str(row["ECO_ID"]): [row["ECO_NAME"], row["BIOME_NUM"], row["REALM"]]
            for row in source.iterRecords()
        }
        regions = ecoregion_windows(source, keys)
    features = json.loads(countries.read_text(encoding="utf-8"))["features"]
    codes = ["", *sorted({row["properties"]["LEVEL3_COD"] for row in features})]
    indices = {code: index for index, code in enumerate(codes)}
    botanical = [
        (
            indices[row["properties"]["LEVEL3_COD"]],
            shapely.make_valid(shape(row["geometry"])),
        )
        for row in features
    ]
    bc_code = indices["BRC"]
    bc_boundary = british_columbia_boundary_windows(
        cache,
        keys,
        fetch,
        bc_code,
        next(polygon for code, polygon in botanical if code == bc_code),
    )
    community_codes, communities, regional_sources = chile_communities(
        cache, keys, fetch
    )
    lachay_study_community(keys, community_codes, communities, regional_sources)
    sanbi_vegmap_communities(
        cache, keys, fetch, community_codes, communities, regional_sources
    )
    observation_records, observations, observation_sources = jotr_observations(
        cache, keys, fetch
    )
    japan_records, japan_shapes, japan_sources = japan_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(japan_records)
    observations.extend(japan_shapes)
    observation_sources.update(japan_sources)
    redwood_records, redwood_shapes, redwood_sources = redwood_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(redwood_records)
    observations.extend(redwood_shapes)
    observation_sources.update(redwood_sources)
    whsa_records, whsa_shapes, whsa_sources, sand_deposits = white_sands_observations(
        cache, output, keys, fetch, len(observation_records)
    )
    observation_records.extend(whsa_records)
    observations.extend(whsa_shapes)
    observation_sources.update(whsa_sources)
    stri_records, stri_shapes, stri_sources = stones_river_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(stri_records)
    observations.extend(stri_shapes)
    observation_sources.update(stri_sources)
    crmo_records, crmo_shapes, crmo_sources = craters_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(crmo_records)
    observations.extend(crmo_shapes)
    observation_sources.update(crmo_sources)
    florida_records, florida_shapes, florida_sources = florida_wetland_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(florida_records)
    observations.extend(florida_shapes)
    observation_sources.update(florida_sources)
    cocora_records, cocora_shapes, cocora_sources = cocora_pasture_observations(
        keys, len(observation_records)
    )
    observation_records.extend(cocora_records)
    observations.extend(cocora_shapes)
    observation_sources.update(cocora_sources)
    mungo_records, mungo_shapes, mungo_sources = mungo_pct_observations(
        keys, len(observation_records)
    )
    observation_records.extend(mungo_records)
    observations.extend(mungo_shapes)
    observation_sources.update(mungo_sources)
    dehesa_records, dehesa_shapes, dehesa_sources = extremadura_dehesa_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(dehesa_records)
    observations.extend(dehesa_shapes)
    observation_sources.update(dehesa_sources)
    tussock_records, tussock_shapes, tussock_sources = lindis_tussock_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(tussock_records)
    observations.extend(tussock_shapes)
    observation_sources.update(tussock_sources)
    conaf_records, conaf_shapes, conaf_sources = conaf_forest_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(conaf_records)
    observations.extend(conaf_shapes)
    observation_sources.update(conaf_sources)
    peatland_records, peatland_shapes, peatland_sources = ontario_peatland_observations(
        keys, len(observation_records)
    )
    observation_records.extend(peatland_records)
    observations.extend(peatland_shapes)
    observation_sources.update(peatland_sources)
    cliff_records, cliff_shapes, cliff_sources = hawaiian_cliff_observations(
        cache, keys, fetch, len(observation_records)
    )
    observation_records.extend(cliff_records)
    observations.extend(cliff_shapes)
    observation_sources.update(cliff_sources)
    vereda_records, vereda_shapes, vereda_sources = jalapao_observations(
        keys, len(observation_records)
    )
    observation_records.extend(vereda_records)
    observations.extend(vereda_shapes)
    observation_sources.update(vereda_sources)
    geology_records, geology, geology_sources = jotr_geology(cache, keys, fetch)
    kakadu_records, kakadu_shapes, kakadu_sources = kakadu_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(kakadu_records)
    geology.extend(kakadu_shapes)
    geology_sources.update(kakadu_sources)
    coast_records, coast_shapes, coast_sources = australian_sedimentary_geology(
        cache, keys, fetch, len(geology_records), "kalbarri", KALBARRI_GEOLOGY, COASTAL_STRATA_UNITS,
    )
    geology_records.extend(coast_records)
    geology.extend(coast_shapes)
    geology_sources.update(coast_sources)
    chile_records, chile_shapes, chile_sources = chile_evaporite_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(chile_records)
    geology.extend(chile_shapes)
    geology_sources.update(chile_sources)
    wadi_records, wadi_shapes, wadi_sources, wadi_deposits = wadi_surfaces(
        output, keys, len(geology_records)
    )
    geology_records.extend(wadi_records)
    geology.extend(wadi_shapes)
    geology_sources.update(wadi_sources)
    inferno_records, inferno_shapes, inferno_sources = inferno_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(inferno_records)
    geology.extend(inferno_shapes)
    geology_sources.update(inferno_sources)
    for load_geology in (fogo_flow_geology, sunset_crater_geology):
        records, shapes, sources = load_geology(cache, keys, fetch, len(geology_records))
        geology_records.extend(records)
        geology.extend(shapes)
        geology_sources.update(sources)
    fuji_records, fuji_shapes, fuji_sources = fuji_geology(cache, keys, fetch, len(geology_records))
    geology_records.extend(fuji_records)
    geology.extend(fuji_shapes)
    geology_sources.update(fuji_sources)
    granite_records, granite_shapes, granite_sources = yakushima_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(granite_records)
    geology.extend(granite_shapes)
    geology_sources.update(granite_sources)
    pinacate_records, pinacate_shapes, pinacate_sources = pinacate_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(pinacate_records)
    geology.extend(pinacate_shapes)
    geology_sources.update(pinacate_sources)
    korbous_records, korbous_shapes, korbous_sources = korbous_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(korbous_records)
    geology.extend(korbous_shapes)
    geology_sources.update(korbous_sources)
    peninsula_records, peninsula_shapes, peninsula_sources = peninsula_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(peninsula_records)
    geology.extend(peninsula_shapes)
    geology_sources.update(peninsula_sources)
    peat_records, peat_shapes, peat_sources = irish_blanket_peat(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(peat_records)
    geology.extend(peat_shapes)
    geology_sources.update(peat_sources)
    paracas_records, paracas_shapes, paracas_sources = paracas_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(paracas_records)
    geology.extend(paracas_shapes)
    geology_sources.update(paracas_sources)
    iceland_records, iceland_shapes, iceland_sources = iceland_bedrock(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(iceland_records)
    geology.extend(iceland_shapes)
    geology_sources.update(iceland_sources)
    rock_outcrops, outcrop_sources = letterfrack_outcrops(cache, output, keys, fetch)
    serra_records, serra_shapes, serra_sources, serra_outcrops = gariwerd_geology(
        cache, output, keys, fetch, len(geology_records)
    )
    geology_records.extend(serra_records)
    geology.extend(serra_shapes)
    geology_sources.update(serra_sources)
    rock_outcrops.extend(serra_outcrops)
    observed_outcrops, observed_outcrop_sources = observed_surface_shapes(output, keys, "rock-outcrop")
    rock_outcrops.extend(observed_outcrops)
    outcrop_sources.update(observed_outcrop_sources)
    baldim_records, baldim_shapes, baldim_sources = baldim_geology(
        cache, keys, fetch, len(geology_records)
    )
    geology_records.extend(baldim_records)
    geology.extend(baldim_shapes)
    geology_sources.update(baldim_sources)
    sand_deposits.extend(wadi_deposits)
    observed_sand, sand_evidence = observed_surface_shapes(output, keys, "sand-deposit")
    sand_deposits.extend(observed_sand)
    sand_vegetation = []
    if (cover := jalapao_sand_cover(keys)) is not None:
        profile = "jalapao-dune"
        for geometry, records in zip(cover, (sand_deposits, sand_vegetation), strict=True):
            if geometry.is_empty:
                continue
            payload = shapely.to_wkb(shapely.normalize(geometry), byte_order=1)
            digest = hashlib.sha256(payload).hexdigest()
            write_bytes(output / f"{profile}-{digest}.wkb", payload)
            records.append({"profile": profile, "bounds": geometry.bounds, "sha256": digest})
    worldcover_index = worldcover_coverage(cache, keys, fetch)
    mangrove_archive = None
    if global_mangrove_watch:
        archive = pinned_source(cache, MANGROVE_ARCHIVE, MANGROVE_SOURCE, fetch)
        with ZipFile(archive) as packed:
            mangrove_archive = archive, frozenset(packed.namelist())
    with ThreadPoolExecutor(max_workers=6) as pool:
        tiles = dict(
            pool.map(
                lambda key: build_tile(
                    key,
                    cache,
                    output,
                    fetch,
                    regions[key],
                    botanical,
                    communities,
                    observations,
                    geology,
                    pinned_vrt_layers(pinned, key),
                    worldcover_index,
                    botanical_boundary=bc_boundary.get(key, ()),
                    mangrove_archive=mangrove_archive,
                ),
                keys,
            )
        )
    manifest = {
        "format": "outshine-vegetation-atlas-1",
        "sources": {
            "ecoregions": RESOLVE,
            "worldcover": WORLDCOVER,
            "botanical": TDWG,
            "soil": SOILGRID,
            "species": dict(load_species_catalog().document["source"])
            | {"catalog_sha256": species_catalog_digest()},
            **(
                {BC_BOTANICAL_BOUNDARY: STATCAN_PROVINCES}
                if any("botanical_boundary" in tile for tile in tiles.values())
                else {}
            ),
            **regional_sources,
            **observation_sources,
            **geology_sources,
            **outcrop_sources,
        },
        "botanical_regions": codes,
        "potential_communities": community_codes,
        "observations": observation_records,
        "geology": geology_records,
        "shore_substrates": json.loads(
            Path(__file__).with_name("shore-substrates.json").read_text()
        ),
        "water_optics": json.loads(
            Path(__file__).with_name("water-optics.json").read_text()
        ),
        "dry_pans": json.loads(Path(__file__).with_name("dry-pans.json").read_text()),
        "mineral_road_tiles": json.loads(
            Path(__file__).with_name("mineral-road-tiles.json").read_text()
        ),
        "sand_deposits": sand_deposits,
        "sand_tiles": json.loads(
            Path(__file__).with_name("sand-tiles.json").read_text()
        ),
        "ecoregions": ecoregions,
        "tiles": tiles,
    }
    if global_mangrove_watch:
        manifest["sources"][MANGROVE_EXTENT_SOURCE] = MANGROVE_SOURCE
    if rock_outcrops:
        manifest["rock_outcrops"] = rock_outcrops
    slabs = json.loads(Path(__file__).with_name("sandstone-slabs.json").read_text())
    if slabs["format"] != "outshine-sandstone-slabs-1":
        raise ValueError("unsupported sandstone slab observations")
    if slab_rows := [
        row for row in slabs["records"]
        if grid_cell(row["latitude"], row["longitude"])[0] in keys
    ]:
        manifest["sandstone_slabs"] = slab_rows
        manifest["sources"].update(slabs["sources"])
    upland_heaths, heath_sources = observed_surface_shapes(output, keys, "upland-heath")
    if upland_heaths:
        manifest["upland_heaths"] = upland_heaths
        manifest["sources"].update(heath_sources)
    mineral_surfaces, mineral_surface_sources = observed_surface_shapes(output, keys, "mineral-surface")
    if mineral_surfaces:
        manifest["mineral_surfaces"] = mineral_surfaces
        manifest["sources"].update(mineral_surface_sources)
        rocky_grasslands, _ = observed_surface_shapes(
            output, keys, "mineral-surface", profile_field="herbaceous_profile"
        )
        if rocky_grasslands:
            manifest["rocky_grasslands"] = rocky_grasslands
    stack_rows = json.loads(Path(__file__).with_name("coastal-stacks.json").read_text())
    if stacks := [
        row for row in stack_rows
        if grid_cell(row["latitude"], row["longitude"])[0] in keys
    ]:
        manifest["coastal_stacks"] = stacks
    if moraines := nz_tasman_till(cache, output, keys, fetch):
        manifest["moraine_deposits"] = moraines
        manifest["sources"]["nz_tasman_qmap_till"] = NZ_TASMAN_TILL
    if coast := victoria_coastal_habitats(cache, output, keys, fetch):
        manifest["coastal_habitats"] = coast
        manifest["sources"]["vic_coastal_evc"] = VIC_COASTAL_EVC
    if coast := kalbarri_cliff_habitats(cache, output, keys, fetch):
        manifest.setdefault("coastal_habitats", []).extend(coast)
        manifest["sources"]["wa_dpird_kalbarri_heath"] = KALBARRI_HEATH
    for name, region, extent in (
        ("dea_fractional_cover", "squeaky", VIC_COASTAL_EXTENT),
        ("dea_kalbarri_fractional_cover", "kalbarri", KALBARRI_HEATH_EXTENT),
    ):
        if fractions := coastal_fractional_cover(cache, output, keys, fetch, extent, region):
            window, source = fractions
            manifest.setdefault("fractional_cover", []).append(window)
            manifest["sources"][name] = source
    if sand_vegetation:
        manifest["sand_vegetation"] = sand_vegetation
    if observed_sand:
        manifest["sources"]["sand_deposit_observations"] = sand_evidence
    if forest_stands := bc_forest_stands(output, keys):
        manifest["forest_stands"] = forest_stands
        manifest["sources"]["bc_forest_inventory"] = BC_VRI
    if forest_stands := landfire_evt_stands(cache, output, keys, fetch):
        manifest.setdefault("forest_stands", []).extend(forest_stands)
        manifest["sources"]["landfire_evt"] = LANDFIRE_EVT
    if evidence := dlr_forest_evidence(cache, output, keys, fetch):
        stands, openings, source = evidence
        manifest.setdefault("forest_stands", []).extend(stands)
        manifest["woodland_openings"] = openings
        manifest["sources"]["dlr_forest_evidence"] = source
    if structure := dlr_forest_structure(cache, output, keys, fetch):
        window, source = structure
        manifest["forest_structure"] = window
        manifest["sources"]["dlr_forest_structure"] = source
    if evidence := scanfi_forest_evidence(cache, output, keys, fetch):
        stands, window, source = evidence
        manifest.setdefault("forest_stands", []).extend(stands)
        manifest.setdefault("forest_structures", []).append(window)
        manifest["sources"]["scanfi_forest_evidence"] = source
    if evidence := taiwan_vegetation_evidence(cache, output, keys, fetch):
        formations, source = evidence
        manifest.setdefault("forest_stands", []).extend(
            row for row in formations if row["taiwan_formation"] == 1
        )
        manifest["surveyed_woodland_openings"] = [
            row for row in formations if row["taiwan_formation"] == 30
        ]
        manifest["sources"]["taiwan_natural_vegetation"] = source
    coastal_boulders, coastal_evidence = coastal_boulder_observations(keys)
    if coastal_boulders:
        manifest["coastal_boulders"] = coastal_boulders
        manifest["sources"]["coastal_boulder_observations"] = coastal_evidence
    shingle_beaches, shingle_evidence = shingle_beach_observations(keys)
    if shingle_beaches:
        manifest["shingle_beaches"] = shingle_beaches
        manifest["sources"]["shingle_beach_observations"] = shingle_evidence
    coastal_strands, strand_evidence = observed_surface_shapes(output, keys, "coastal-strand")
    if coastal_strands:
        manifest["coastal_strands"] = coastal_strands
        manifest["sources"]["coastal_strand_observations"] = strand_evidence
    recorded = {}
    for records, key, source in (
        (sydney_recorded_trees(keys), SYDNEY_TREE_SOURCE, SYDNEY_KENTIA),
        (alerce_recorded_tree(keys), ALERCE_ABUELO_SOURCE, ALERCE_ABUELO),
        (kubu_recorded_trees(keys), KUBU_TREE_SOURCE, KUBU_BAOBABS),
        bear_rocks_spruce_crowns(keys),
    ):
        if records:
            for tile, trees in records.items():
                recorded.setdefault(tile, []).extend(trees)
            manifest["sources"][key] = source
    if recorded:
        manifest["recorded_trees"] = recorded
    if background_cover:
        manifest["background_cover"] = [
            background_cover_window(source, cache, output, fetch) for source in background_cover
        ]
        manifest["sources"]["background_cover"] = list(background_cover)
    if pinned is not None:
        actual = source_pins(manifest)
        changed = sorted(
            key
            for key in actual.keys() | pinned.keys()
            if actual.get(key) != pinned.get(key)
        )
        if changed:
            raise ValueError(
                f"changed source windows in atlas tiles: {', '.join(changed)}"
            )
    write_bytes(
        output / "atlas.json",
        (
            json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
        ).encode(),
    )
    return manifest


def source_pins(manifest):
    pins = {}
    for name, tile in manifest["tiles"].items():
        evidence = {"worldcover": tile["worldcover"], "soil": tile["soil"]}
        if "mangrove_extent" in tile:
            evidence["mangrove_extent"] = tile["mangrove_extent"]
        digest = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
        vrt_layers = sorted(
            layer
            for layer, row in tile["soil"].items()
            if row["url"].startswith(SOIL_VRT_ROOT)
        )
        pins[name] = (
            {"sha256": digest, "vrt_layers": vrt_layers} if vrt_layers else digest
        )
    return pins


def pinned_vrt_layers(pinned, key):
    row = pinned.get(tile_name(key)) if pinned is not None else None
    if row is None:
        return SOIL_LAYERS
    return row["vrt_layers"] if isinstance(row, dict) else ()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--cache", type=Path, default=ROOT / "build/vegetation-atlas/sources"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check-pins", type=Path)
    parser.add_argument(
        "--global-mangrove-watch", action="store_true",
        help="add release-pinned Global Mangrove Watch 2020 extent",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--at", type=float, nargs=2, action="append", metavar=("LAT", "LON")
    )
    selection.add_argument(
        "--development",
        action="store_true",
        help="build every capture outside the pilot",
    )
    sites = load_sites()
    holdouts = load_holdout_captures()
    selection.add_argument("--site", action="append", choices=sites)
    selection.add_argument(
        "--holdout",
        action="append",
        choices=holdouts,
        help="build atlas windows for holdouts and archived replays",
    )
    args = parser.parse_args()
    pinned = json.loads(args.check_pins.read_text()) if args.check_pins else None
    default_output = "selection"
    site_records = []
    if args.site:
        site_records = [sites[site_id] for site_id in dict.fromkeys(args.site)]
        keys = site_keys(site_records)
    elif args.holdout:
        site_records = [holdouts[site_id] for site_id in dict.fromkeys(args.holdout)]
        keys = site_keys(site_records)
        default_output = "holdout"
    elif args.at:
        keys = covering_keys(args.at)
    elif args.development:
        keys = development_keys()
        site_records = sites.values()
        default_output = "development"
    else:
        keys = pilot_keys()
        default_output = "pilot"
    output = args.output or ROOT / "build/vegetation-atlas" / default_output
    manifest = build_atlas(
        args.cache, output, keys, fetch=args.fetch, pinned=pinned,
        global_mangrove_watch=args.global_mangrove_watch,
        background_cover=background_cover_sources(site_records),
    )
    print(f"Built {len(manifest['tiles'])} atlas tiles")


if __name__ == "__main__":
    main()
