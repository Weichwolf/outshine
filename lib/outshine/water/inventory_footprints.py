"""Additional geographic water footprints from a documented inventory."""

import numpy as np
import shapely
from shapely.geometry import shape

from outshine.water.connected_water import OPEN_CHANNEL, STILL_WATER


def inventory_water_features(source, records, domain, mapped):
    """Provide coverage gaps to the same water-body solver as mapped water."""
    occupied = shapely.union_all(mapped)
    names = set()
    for record in records:
        key = record["source_id"]
        category = record["water_class"]
        geographic = shape(record["geometry"])
        bounds = np.array(geographic.bounds)
        if (
            not key or key in names or not record["source"]
            or category not in OPEN_CHANNEL | STILL_WATER
            or geographic.geom_type not in ("Polygon", "MultiPolygon")
            or geographic.is_empty or not geographic.is_valid
            or not np.isfinite(bounds).all() or np.any(abs(bounds) > [180, 90, 180, 90])
            or np.any(bounds[2:] - bounds[:2] > 0.2)
        ):
            raise ValueError("invalid documented water footprint")
        names.add(key)
        local = shapely.transform(
            geographic, lambda xy: source.metric(xy[:, 0], xy[:, 1]),
        )
        if not local.intersects(domain):
            continue
        gap = local.difference(occupied)
        if gap.area:
            occupied = occupied.union(gap)
            yield "water", gap, {"class": category, "id": key, "inventory": True}
