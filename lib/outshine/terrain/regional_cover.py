"""Assign regional ground classes on the metric tile plane."""

from dataclasses import dataclass
from functools import cached_property

import shapely

from outshine.sources.vector_geometry import metric_polygons

from .ground_surface import clip_route_areas, clip_route_surface
from .land_cover import (
    COVER_LAYERS,
    COVER_PRIORITY,
    GENERIC_OPEN_COVER,
    PARCEL_SURFACES,
    cover_material,
)

REGIONAL_LAND = (
    "regional soil",
    "grass",
    "regional wood",
    "regional water",
    "regional deck",
    "meadow",
    *PARCEL_SURFACES,
)
REGIONAL_CODES = {name: i for i, name in enumerate(REGIONAL_LAND)}
REGIONAL_GROUND = set(REGIONAL_LAND) - {"regional water", "regional deck"}


@dataclass(frozen=True)
class WoodlandCover:
    """Share one dissolved footprint across the mesh and transition grids."""

    prior: shapely.Geometry | None

    @cached_property
    def surface(self):
        # Match the ring order of the former per-tile union. Distant
        # point queries still use the original, undissolved prior.
        return shapely.union_all([self.prior]) if self.prior is not None else None


def mapped_cover_features(data, *, procedural_open=False):
    for layer in COVER_LAYERS:
        if layer not in data:
            continue
        group = data[layer]
        for feature in group["features"]:
            name = cover_material(layer, feature["properties"], feature.get("id"))
            if name is not None and not (procedural_open and name in GENERIC_OPEN_COVER):
                yield name, group["extent"], feature


def regional_cover_footprints(
    data, nw, se, domain, woodland, woodland_openings,
    *, infer_floodplain_wood, procedural_open=False,
):
    """Resolve mapped cover priority on the regional terrain's vector plane."""
    by_cover = {}
    for name, extent, feature in mapped_cover_features(data, procedural_open=procedural_open):
        by_cover.setdefault(name, {}).setdefault(extent, []).append(feature)
    footprints = {}

    for name in sorted(by_cover, key=COVER_PRIORITY.__getitem__, reverse=True):
        shapes = [
            geometry
            for extent, features in by_cover[name].items()
            for geometry in metric_polygons(
                {"extent": extent, "features": features}, nw, se, lambda _: 1,
            )[0]
        ]
        footprint = clip_route_areas(shapely.make_valid(shapes), domain)
        if not footprint.area:
            continue
        footprints["regional wood" if name == "wood" else name] = footprint
        domain = domain.difference(footprint)

    if woodland.surface is not None:
        inferred = clip_route_surface(woodland.surface, domain)
        if infer_floodplain_wood and (wetland := footprints.get("wetland")) is not None:
            inferred = inferred.union(clip_route_surface(woodland.surface, wetland))
            footprints["wetland"] = wetland.difference(inferred)
        if inferred.area:
            footprints["regional wood"] = shapely.union_all(
                [footprints.get("regional wood"), inferred],
            )
    if woodland_openings is not None and (wood := footprints.get("regional wood")) is not None:
        footprints["regional wood"] = wood.difference(woodland_openings)
    return {REGIONAL_CODES[name]: area for name, area in footprints.items() if area.area}
