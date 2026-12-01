"""Ground cover and transition edges over solved route footprints."""

from dataclasses import dataclass

import shapely
from shapely.geometry.base import BaseGeometry

from outshine.geometry.polygons import polygons

from .ground_surface import (
    MEADOW_MARGIN_M,
    TRAIL_LITTER_REACH_M,
    TRAIL_SHOULDER_M,
    forest_trail_edges,
    grassland_material,
    shared_edges,
)


@dataclass(frozen=True, slots=True)
class GroundCoverPlan:
    materials: dict[str, BaseGeometry]
    breaks: tuple[BaseGeometry, ...] = ()
    trail_litter_edges: BaseGeometry | None = None
    meadow_woodland_edges: BaseGeometry | None = None


def plan_ground_cover(
    features, extent, footprints, names, path, *, woodland_prior=None, woodland_openings=None
):
    trail_litter_edges = meadow_woodland_edges = None
    breaks = []
    woodland = [] if woodland_prior is None else [woodland_prior]
    cover = {"meadow": [], "grass": [], "forest floor": woodland}
    for layer, geometry, properties in features:
        if layer != "landcover":
            continue
        material = (
            "forest floor"
            if properties.get("class") == "wood"
            else grassland_material(properties)
        )
        if material:
            cover[material].extend(polygons(shapely.make_valid(geometry)))
    cover = {
        name: shapely.union_all(areas).intersection(extent)
        for name, areas in cover.items()
    }
    if woodland_openings is not None:
        cover["forest floor"] = cover["forest floor"].difference(woodland_openings)
    meadow, grass, woodland = cover.values()
    if not woodland.is_empty and not (path.is_empty and meadow.is_empty):
        forest = woodland.difference(meadow.union(grass))
        if forest.is_empty:
            return GroundCoverPlan(cover)
        protected = shapely.union_all(
            [
                extent.boundary,
                *(
                    geom
                    for label, geom in footprints.items()
                    if names[label] != "unpaved path"
                ),
            ]
        )
        if not path.is_empty:
            edges = forest_trail_edges(path, forest, protected)
            if not edges.is_empty:
                trail_litter_edges = edges
                breaks.extend(
                    edges.buffer(width, quad_segs=4).boundary.intersection(path)
                    for width in (
                        TRAIL_SHOULDER_M / 2,
                        TRAIL_SHOULDER_M,
                        TRAIL_LITTER_REACH_M,
                    )
                )
        if not meadow.is_empty:
            occupied = protected.union(path)
            edges = shared_edges(meadow, forest.difference(occupied), occupied)
            if not edges.is_empty:
                meadow_woodland_edges = edges
                breaks.append(
                    edges.buffer(MEADOW_MARGIN_M, quad_segs=4).boundary.intersection(
                        meadow
                    )
                )
    return GroundCoverPlan(
        cover, tuple(breaks), trail_litter_edges, meadow_woodland_edges
    )
