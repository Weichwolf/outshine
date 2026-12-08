import shapely

from outshine.contracts import SourceFeature

from .buildings.building_footprints import (
    UNTYPED_BUILDING_FIELDS,
    BuildingFootprintAlias,
)
from .transport.bus_station_access import SLAB_DEPTH_M

OUTLINE_TOLERANCE_M = 0.50


def station_enclosure_aliases(forms, tags, stations, features):
    if not stations:
        return {}
    outlines = {}
    for name, geometry, attrs in features:
        if name == "transportation" and attrs.get("class") == "bridge":
            key = attrs.get("layer", 0), attrs.get("id")
            if key[1] is not None and geometry.geom_type in {"Polygon", "MultiPolygon"}:
                outlines.setdefault(key, []).append(geometry)
    seats = []
    for deck, concourse, entry in stations:
        mapped = outlines.get((deck.outline_layer, deck.outline_id), ())
        if mapped:
            boundary = shapely.union_all(mapped).buffer(OUTLINE_TOLERANCE_M)
            seats.append((deck.footprint, boundary, concourse, entry))
    aliases = {}
    for form, attrs in zip(forms, tags, strict=True):
        if (
            attrs.keys() - UNTYPED_BUILDING_FIELDS
            or attrs.get("building") not in (None, "yes")
            or form.minimum_height != 0
            or form.passages
            or form.station is not None
            or form.polygon.interiors
        ):
            continue
        for covering, boundary, concourse, entry in seats:
            if not boundary.covers(form.polygon):
                continue
            if abs(form.top - entry.floor.elevation) > SLAB_DEPTH_M:
                continue
            interior = form.polygon.buffer(OUTLINE_TOLERANCE_M)
            if not shapely.covers(
                interior,
                [entry.floor.footprint, concourse.footprint, *concourse.upper_walks],
            ).all():
                continue
            identifier = attrs.get("id")
            aliases[form.polygon] = BuildingFootprintAlias(
                SourceFeature(
                    f"building:{identifier}" if identifier else "building",
                    form.polygon,
                    attrs,
                ),
                covering,
            )
            break
    return aliases
