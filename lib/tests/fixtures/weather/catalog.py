"""Weather comparisons composed from the pinned Place and vegetation cameras."""

import json
from pathlib import Path

from ..vegetation.catalog import site_views as vegetation_views
from ..vienna.catalog import available_views

PILOT = Path(__file__).with_name("pilot.json")
DEVELOPMENT = PILOT.with_name("development.json")
HOLDOUTS = PILOT.with_name("holdouts.json")


def load_sites():
    document = json.loads(PILOT.read_text())
    if document["version"] != 1:
        raise ValueError("unsupported weather corpus version")
    records = document["sites"]
    sites = {record["id"]: record for record in records}
    if len(sites) != len(records):
        raise ValueError("duplicate weather site ID")
    return sites


def load_anchors(partition):
    """Read the geodetic inventory for one partition of the weather corpus."""
    path = {"development": DEVELOPMENT, "holdout": HOLDOUTS}[partition]
    document = json.loads(path.read_text())
    if document["version"] != 1 or document["partition"] != partition:
        raise ValueError(f"invalid weather anchor manifest {path.name}")
    records = document["sites"]
    if partition == "development":
        records.extend(
            {
                key: site[key]
                for key in ("id", "continent", "latitude", "longitude", "stratum")
            }
            | {"source": "weather-pilot"}
            for site in load_sites().values()
        )
    anchors = {record["id"]: record for record in records}
    if len(anchors) != len(records):
        raise ValueError(f"duplicate {partition} weather anchor ID")
    return anchors


def site_views(site, vienna, vegetation):
    for case in site["cases"]:
        camera = case.get("camera", site["camera"])
        if site_id := camera.get("vegetation_site"):
            entries = vegetation_views(vegetation[site_id], vienna)
        else:
            entries = ((view, vienna) for view in available_views(vienna))
        view, config = {view["id"]: (view, config) for view, config in entries}[
            camera["view"]
        ]
        yield (
            view
            | {
                "id": case["id"],
                "utc": case["utc"],
                "weather": case["weather"],
                "surface_weather": case.get("surface_weather"),
            },
            config | {"utc": case["utc"]},
        )
