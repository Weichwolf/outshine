"""Additional geographic water footprints from a documented inventory."""

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.water.connected_water import OPEN_CHANNEL, STILL_WATER


def documented_water_footprint(source, record, classes):
    geographic = shape(record["geometry"])
    bounds = np.array(geographic.bounds)
    if (
        not record["source_id"] or not record["source"]
        or record["water_class"] not in classes
        or geographic.geom_type not in ("Polygon", "MultiPolygon")
        or geographic.is_empty or not geographic.is_valid
        or not np.isfinite(bounds).all() or np.any(abs(bounds) > [180, 90, 180, 90])
        or np.any(bounds[2:] - bounds[:2] > 0.2)
    ):
        raise ValueError("invalid documented water footprint")
    return shapely.transform(geographic, lambda xy: source.metric(xy[:, 0], xy[:, 1]))


def inventory_water_features(source, records, domain, mapped):
    """Provide coverage gaps to the same water-body solver as mapped water."""
    occupied = shapely.union_all(mapped)
    names = set()
    for record in records:
        key = record["source_id"]
        if key in names:
            raise ValueError("invalid documented water footprint")
        names.add(key)
        local = documented_water_footprint(source, record, OPEN_CHANNEL | STILL_WATER)
        if not local.intersects(domain):
            continue
        gap = local.difference(occupied)
        if gap.area:
            occupied = occupied.union(gap)
            yield "water", gap, {"class": record["water_class"], "id": key, "inventory": True}
