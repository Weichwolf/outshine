"""Material wear on unpaved routes made from the surrounding ground."""

from dataclasses import dataclass

import numpy as np
import shapely

from .ground_surface import (
    at_grade_width,
    clip_route_areas,
    margin_weights,
    path_material,
    route_area,
)

NATIVE_SURFACES = {"unpaved", "ground", "dirt", "earth", "sand"}
MONGOLIAN_MANCHURIAN_GRASSLAND = 734
NATIVE_ROAD = "native wheel track"
NATIVE_TREAD = "compacted native soil"
TYRE_OFFSET_M = 0.79
TYRE_CORE_M = 0.12
TYRE_MARGIN_M = 0.38


@dataclass(frozen=True, slots=True)
class NativeTracks:
    footprint: shapely.Geometry
    tyres: shapely.Geometry
    axis: shapely.Geometry

    def plantable_ground(self):
        """Keep regrowth away from both wheel corridors and the open junctions."""
        if self.tyres.is_empty:
            return self.tyres
        reserve = self.tyres.buffer(TYRE_MARGIN_M + 0.08, quad_segs=4)
        # Avoid unpaired line ends, where the actual tyre paths are ambiguous.
        tips = shapely.get_parts(shapely.boundary(shapely.get_parts(self.axis)))
        reserve = reserve.union(shapely.union_all(shapely.buffer(tips, 1.0)))
        return self.footprint.difference(reserve)

    def breaks(self):
        if self.tyres.is_empty:
            return (self.footprint.boundary,)
        return (
            self.footprint.boundary,
            self.axis,
            self.tyres,
            *(
                self.tyres.buffer(width, quad_segs=2).boundary.intersection(
                    self.footprint
                )
                for width in (TYRE_CORE_M, TYRE_MARGIN_M)
            ),
        )

    def wear(self, vertices, margin=TYRE_MARGIN_M):
        if self.tyres.is_empty:
            return np.zeros(len(vertices), dtype="f4")
        weight = margin_weights(self.tyres, vertices, margin)
        return np.minimum(weight * (margin / (margin - TYRE_CORE_M)), 1).astype("f4")

    def vegetation_blend(self, vertices, pressure):
        """Pack tyre wear as positive weights and grass cover as negative weights."""
        margin = TYRE_MARGIN_M + 0.34 * (pressure - 0.5)
        wear = self.wear(vertices, margin)
        if self.axis.is_empty:
            return wear
        points = shapely.points(np.asarray(vertices)[:, :2])
        offset = shapely.distance(points, self.axis)
        outer = np.clip((offset - TYRE_OFFSET_M - margin) / 0.75, 0, 1)
        centre = np.clip(1 - offset / (TYRE_OFFSET_M - margin), 0, 1)
        regrowth = np.clip((0.70 - pressure) / 0.22, 0, 1)
        regrowth = regrowth**2 * (3 - 2 * regrowth)
        grass = np.maximum(outer, centre * regrowth)
        return np.where(wear > 0, wear, -grass).astype("f4")


def native_tracks(features, carriageway):
    if carriageway.is_empty:
        return None
    native, imported, axes = [], [], []
    for geometry, tags in features:
        width = at_grade_width(tags)
        if (
            width is None
            or tags["class"] == "path"
            or not geometry.intersects(carriageway)
        ):
            continue
        surface = tags.get("surface")
        if surface not in NATIVE_SURFACES:
            if surface in {"compacted", "fine_gravel", "gravel", "pebblestone"}:
                imported.append(route_area(geometry, width))
            continue
        native.append(route_area(geometry, width))
        if geometry.geom_type.endswith("LineString"):
            axes.append(geometry)
    footprint = clip_route_areas(native, carriageway).difference(
        shapely.union_all(imported)
    )
    if footprint.is_empty:
        return None
    network = shapely.line_merge(shapely.union_all(axes))
    tyres = shapely.union_all(
        [
            shapely.offset_curve(network, offset, quad_segs=2)
            for offset in (-TYRE_OFFSET_M, TYRE_OFFSET_M)
        ]
    ).intersection(footprint)
    return NativeTracks(footprint, tyres, network.intersection(footprint))


def native_footpaths(features, unpaved):
    areas = [
        route_area(geometry, width)
        for geometry, tags in features
        if (width := at_grade_width(tags)) is not None
        and tags["class"] == "path"
        and path_material(tags) == "unpaved path"
        and tags.get("surface") in NATIVE_SURFACES | {None}
        and geometry.intersects(unpaved)
    ]
    return clip_route_areas(areas, unpaved)
