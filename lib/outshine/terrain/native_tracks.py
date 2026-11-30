"""Wear and rut relief on unpaved routes made from the surrounding ground."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.aeolian_sand import mapped_sand
from outshine.vegetation.plant_sites import patch_density

from .ground_surface import (
    at_grade_width,
    carriageway_surface,
    clip_route_areas,
    margin_weights,
    path_material,
    route_area,
)

NATIVE_SURFACES = {"unpaved", "ground", "dirt", "earth", "sand"}
NATIVE_ROAD = "native wheel track"
NATIVE_TREAD = "compacted native soil"
DRY_ROAD_MATERIALS = {
    soil: f"{soil} with wheel ruts"
    for soil in (
        "ground",
        "dry savanna soil",
        "mojave gravelly sand",
        "patagonian gravel soil",
        "sonoran gravelly soil",
    )
}
DRY_TREAD_MATERIALS = {
    road: f"compacted {soil}" for soil, road in DRY_ROAD_MATERIALS.items()
}
NATIVE_SOIL_ROADS = frozenset((NATIVE_ROAD, *DRY_TREAD_MATERIALS))
TYRE_OFFSET_M = 0.79
TYRE_CORE_M = 0.12
TYRE_MARGIN_M = 0.38
SAND_RIM_M = 0.26
SAND_RUT_WIDTHS = (TYRE_CORE_M, 0.19, SAND_RIM_M, 0.32, TYRE_MARGIN_M)


def sand_track_pressure(source, xy, seed):
    drift = patch_density(source, xy, seed ^ 0xBA37, scale=1.3)
    local = patch_density(source, xy, seed ^ 0x5D91, scale=0.32)
    return 0.68 * drift + 0.32 * local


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

    def breaks(self, widths=(TYRE_CORE_M, TYRE_MARGIN_M)):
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
                for width in widths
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
        exposure = np.where(wear > 0, wear, -grass)
        shoulder = margin_weights(self.footprint.boundary, vertices, 0.42)
        return (exposure * (1 - shoulder) - shoulder).astype("f4")

    def soil_relief(self, vertices, pressure):
        """Depress the compacted soil inside each wheel corridor."""
        if self.tyres.is_empty:
            return np.zeros(len(vertices))
        xy = np.asarray(vertices)[:, :2]
        points = shapely.points(xy)
        distance = shapely.distance(points, self.tyres)
        width = 0.20 + 0.13 * pressure
        depression = np.clip(1 - distance / width, 0, 1)
        depression = depression**2 * (3 - 2 * depression)
        wear = np.clip((pressure - 0.28) / 0.55, 0, 1)
        depth = 0.008 + 0.066 * wear**2 * (3 - 2 * wear)
        return -self._boundary_fade(xy, points) * depth * depression

    def sand_relief(self, vertices, pressure):
        """Cut shallow ruts and deposit sand along their edges."""
        if self.tyres.is_empty:
            return np.zeros(len(vertices))
        xy = np.asarray(vertices)[:, :2]
        points = shapely.points(xy)
        distance = shapely.distance(points, self.tyres)
        width = 0.10 + 0.15 * pressure
        depression = np.clip(1 - distance / width, 0, 1)
        depression = depression**2 * (3 - 2 * depression)
        rim_centre = np.minimum(width + 0.07, SAND_RIM_M + 0.045)
        rim = np.clip(1 - np.abs(distance - rim_centre) / 0.075, 0, 1)
        rim *= np.clip((TYRE_MARGIN_M - distance) / 0.025, 0, 1)
        depth = np.clip((pressure - 0.28) / 0.55, 0, 1)
        depth = 0.055 + 0.945 * depth**2 * (3 - 2 * depth)
        return (
            self._boundary_fade(xy, points) * depth * (0.021 * rim - 0.045 * depression)
        )

    def wheel_wear(self, xy, pressure):
        """Keep visual compaction inside worn tyre lanes and off the shoulders."""
        contact = self._boundary_fade(xy, shapely.points(xy))
        pressure = np.clip((pressure - 0.18) / 0.63, 0, 1)
        return (self.wear(xy) * contact * pressure).astype("f4")

    def _boundary_fade(self, xy, points):
        margin = shapely.distance(points, self.footprint.boundary)
        fade = np.clip((margin - 2e-6) / 0.08, 0, 1)
        return fade * shapely.intersects_xy(self.footprint, *xy.T)


def native_tracks(features, carriageway, *, allow_generic_roads=True):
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
        surface = carriageway_surface(tags)
        if (
            not allow_generic_roads
            and surface == "unpaved"
            and tags["class"] != "track"
        ):
            imported.append(route_area(geometry, width))
            continue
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


def sandy_tracks(features, carriageway, landcover, *, sand_area=None):
    sand = mapped_sand(landcover) if sand_area is None else sand_area
    if sand.is_empty or not sand.intersects(carriageway):
        return None
    rock = shapely.union_all(
        [
            shapely.make_valid(geometry)
            for layer, geometry, tags in landcover
            if layer == "landcover" and tags.get("class") == "rock"
        ]
    )
    loose_ground = sand.difference(rock).intersection(carriageway)
    return native_tracks(features, loose_ground)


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
