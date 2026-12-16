"""Resolve frontage use from unambiguous building occupants."""

from collections import defaultdict

import numpy as np
import shapely

DINING_USES = frozenset({"cafe", "restaurant", "beer", "fast_food"})
SHOP_TYPES = {
    "gift": "gift",
    "pottery": "gift",
    "interior_decoration": "gift",
    "sports": "sports",
    "outdoor": "sports",
    "convenience": "grocery",
    "supermarket": "grocery",
}
RETAIL_USES = frozenset({"shop", "grocery", "pharmacy", *SHOP_TYPES.values()})
STOREFRONT_USES = DINING_USES | RETAIL_USES


def occupants_by_building(index, observations):
    """Exclude points on walls or inside more than one candidate outline."""
    points = np.asarray([point for point, _ in observations], dtype=object)
    sites, hosts = index.query(points, "within")
    matches = np.bincount(sites)
    tenants = defaultdict(list)
    for site, host in zip(sites, hosts, strict=True):
        if matches[site] == 1:
            tenants[host].append(observations[site])
    return dict(tenants)


def _station(tags):
    return (
        tags["class"] == "railway"
        and tags.get("subclass") == "station"
        and all(tags.get(key) in (None, "", 0, "0") for key in ("layer", "level"))
    )


def building_uses(footprints, parents, features):
    occupants = [
        (point, tags)
        for layer, point, tags in features
        if layer == "poi" and isinstance(point, shapely.Point) and tags.get("class")
    ]
    if not any(t["class"] in ("school", "office") or _station(t) for _, t in occupants):
        return {}
    owners = [
        polygon
        for i, (polygon, tags) in enumerate(footprints)
        if i not in parents and not tags.get("render_min_height")
    ]
    tenants = occupants_by_building(shapely.STRtree(owners), occupants)
    uses = {}
    for building, entries in tenants.items():
        classes = {tags["class"] for _, tags in entries}
        if any(_station(tags) for _, tags in entries):
            uses[owners[building]] = "train_station"
        elif classes == {"school"}:
            uses[owners[building]] = "school"
        elif classes == {"office"} and (
            any(tags.get("subclass") == "government" for _, tags in entries)
            or len({point for point, _ in entries}) > 1
        ):
            uses[owners[building]] = "office"
    return uses


def frontage_tags(tags, use):
    if not use or tags.get("building") not in (None, "yes"):
        return tags
    if any(tags.get(key) for key in ("amenity", "shop", "tourism", "historic")):
        return tags
    if use == "train_station" and any(
        tags.get(key) for key in ("building:use", "railway", "public_transport")
    ):
        return tags
    return tags | {"building": use}
