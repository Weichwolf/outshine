"""Vegetation corpus definitions and pinned Python reference views."""

import json
from pathlib import Path

from ..vienna.catalog import ROOT, available_views
from .aerial_registration import read_open_water_observation

MANIFEST = Path(__file__).with_name("pilot.json")
DEVELOPMENT = MANIFEST.with_name("development.json")
HOLDOUTS = MANIFEST.with_name("holdouts.json")
SOURCE_CACHE = ROOT / "build/vegetation-pilot-sources"

CONTINENTS = (
    "Africa",
    "Asia",
    "Europe",
    "North America",
    "Oceania",
    "South America",
)


def read_site_records(path):
    document = json.loads(path.read_text())
    if document["version"] != 1:
        raise ValueError(f"unsupported vegetation corpus version in {path.name}")
    return document["sites"]


def load_sites(*, pilot_only=False):
    records = read_site_records(MANIFEST)
    if not pilot_only:
        records.extend(read_site_records(DEVELOPMENT))
    sites = {site["id"]: site for site in records}
    if len(sites) != len(records):
        raise ValueError("duplicate vegetation development site ID")
    return sites


def load_holdout_anchors():
    return read_site_records(HOLDOUTS)


def load_holdout_captures():
    records = [
        capture
        for site in load_holdout_anchors()
        for capture in (site, *site.get("replays", ()))
        if "capture" in capture
    ]
    captures = {site["id"]: site for site in records}
    if len(captures) != len(records):
        raise ValueError("duplicate vegetation holdout or replay ID")
    return captures


def read_capture(path):
    config = json.loads(path.read_text())
    windows = []
    for capture in (config, *config["places"], *config.get("comparison_views", ())):
        terrain = capture.get("terrain_detail_raster")
        while terrain is not None:
            elevation = terrain["elevation"]
            windows.extend(elevation.get("windows", (elevation,)))
            terrain = terrain.get("base")
        if tidal := capture.get("tidal_exposure"):
            windows.append(tidal["elevation"])
        for key in ("observed_green_cover", "canopy_height_raster"):
            if observation := capture.get(key):
                windows.append(observation)
    for window in windows:
        if snapshot := window.get("window_snapshot"):
            window["window_snapshot"] = str((path.parent / snapshot).resolve())
    return config


def site_views(site, vienna):
    config = vienna
    if "capture" in site:
        path = MANIFEST.parent / site["capture"]
        config = read_capture(path)
        config["source_pins"] = json.loads(
            path.with_name(config["source_pins"]).read_text()
        )
        config["source_cache"] = str(SOURCE_CACHE)
    if site.get("partition") == "development":
        open_water = [
            read_open_water_observation(record, reference)
            for record in site.get("aerial_references", ())
            if (reference := record.get("open_water_observation"))
        ]
        if open_water:
            config = config | {"observed_open_water": open_water}
    by_id = {view["id"]: view for view in available_views(config)}
    return [(by_id[name], config) for name in site["views"]]
