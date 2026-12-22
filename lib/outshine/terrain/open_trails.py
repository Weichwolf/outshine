"""Blend footpath shoulders and resolve recorded wear within unpaved paths."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.materials.aeolian_sand import SAND_PROFILES
from outshine.vegetation.plant_sites import patch_density

from .ground_surface import (
    ROAD_WIDTH,
    TRAIL_SHOULDER_M,
    at_grade_width,
    partition_triangles,
    path_material,
    route_area,
    shared_edges,
)
from .native_tracks import NATIVE_SURFACES, native_footpaths

OPEN_SOIL_FOOTPATH = "footpath on mineral soil"
TRAIL_BLEND_TARGETS = {
    "footpath adjoining meadow": "meadow",
    "footpath adjoining grass": "grass",
    OPEN_SOIL_FOOTPATH: "ground",
}
ROCKY_FOOTPATH = "rocky footpath"
ROCKY_TRAIL_SURFACES = {
    "unpaved path": ROCKY_FOOTPATH,
    **{name: f"rocky {name}" for name in TRAIL_BLEND_TARGETS},
}
DUNE_TRAIL_SHOULDERS = {
    (profile.sand, material): f"{material} on {profile.sand}"
    for profile in SAND_PROFILES.values()
    if profile.vegetation_margin_m and profile.tread_transition_m
    for material, target in TRAIL_BLEND_TARGETS.items()
    if target in profile.vegetation_surfaces
}
DUNE_TRAIL_SURFACES = frozenset(DUNE_TRAIL_SHOULDERS.values())
NATIVE_BREAKS_M = (0.34, 0.74)
GRAVEL_BREAKS_M = (0.16, 0.35)
TRAIL_TREAD_OFFSET_M = 0.45
TRAIL_TREAD_MARGIN_M = 0.24
TRAIL_WEAR_FADE_M = 9.0
FINE_GRAVEL = "compacted fine gravel"
OBSERVED_GRAVEL_TRAIL = "observed fine gravel footpath"
GRAVEL_OBSERVATION_FADE_M = 6.0
GRAVEL_AXIS_REACH_M = ROAD_WIDTH["path"] * 0.5 + 0.03
GRAVEL_AXIS_FADE_M = 0.72


@dataclass(frozen=True, slots=True)
class TrailObservation:
    axis: shapely.Geometry
    anchor: shapely.Point
    reach_m: float
    verge_rock: str | None = None
    tread_rock: str | None = None

    @property
    def footprint(self):
        return self.axis.buffer(GRAVEL_AXIS_REACH_M + GRAVEL_AXIS_FADE_M).intersection(
            self.anchor.buffer(self.reach_m)
        )

    def weight(self, vertices):
        xy = shapely.points(np.asarray(vertices)[:, :2])
        distance = shapely.distance(xy, self.anchor)
        along = np.clip((self.reach_m - distance) / GRAVEL_OBSERVATION_FADE_M, 0, 1)
        lateral = shapely.distance(xy, self.axis) - GRAVEL_AXIS_REACH_M
        across = np.clip(1 - lateral / GRAVEL_AXIS_FADE_M, 0, 1)
        return along * across


def observed_trail_finishes(source, features, observations, *, native_only=False):
    """Match observed surface finish to the closest unpaved at-grade path."""
    if not observations:
        return ()
    paths = [
        geom
        for geom, tags in features
        if (
            tags.get("class") == "path"
            and at_grade_width(tags) is not None
            and path_material(tags) == "unpaved path"
            and (not native_only or tags.get("surface") in NATIVE_SURFACES | {None})
            and geom.geom_type.endswith("LineString")
        )
    ]
    axes = shapely.get_parts(shapely.line_merge(shapely.union_all(paths)))
    if not len(axes):
        return ()
    result = []
    for record in observations:
        anchor = shapely.Point(source.metric(record["longitude"], record["latitude"]))
        reach = float(record["reach_m"])
        if not np.isfinite(reach) or reach <= GRAVEL_OBSERVATION_FADE_M:
            raise ValueError("A trail observation must include its transition distance")
        distance = shapely.distance(axes, anchor)
        index = np.argmin(distance)
        if distance[index] <= 2.0:
            result.append(
                TrailObservation(
                    axes[index], anchor, reach, record.get("verge_rock"),
                    record.get("tread_rock"),
                )
            )
    return tuple(result)


def gravel_trail_draws(vertices, faces, trails):
    footprints = [trail.footprint for trail in trails]
    breaks = [
        trail.anchor.buffer(
            trail.reach_m - GRAVEL_OBSERVATION_FADE_M
        ).boundary.intersection(footprint)
        for trail, footprint in zip(trails, footprints, strict=True)
    ]
    return partition_triangles(
        np.asarray(vertices),
        np.asarray(faces, dtype=int),
        np.zeros(len(faces), dtype=int),
        ("unpaved path", OBSERVED_GRAVEL_TRAIL),
        {1: shapely.union_all(footprints)},
        breaks=breaks,
    )


@dataclass(frozen=True, slots=True)
class PairedTrail:
    footprint: shapely.Geometry
    treads: shapely.Geometry
    observation: shapely.Point
    reach_m: float

    def breaks(self):
        return (
            self.footprint.boundary,
            self.treads.intersection(self.footprint),
            self.treads.buffer(0.11).boundary.intersection(self.footprint),
            self.treads.buffer(TRAIL_TREAD_MARGIN_M).boundary.intersection(
                self.footprint
            ),
        )

    def regrowth(self):
        return self.footprint.difference(
            self.treads.buffer(TRAIL_TREAD_MARGIN_M + 0.025)
        )

    def influence(self, points):
        distance = shapely.distance(points, self.observation)
        fade = np.clip((self.reach_m - distance) / TRAIL_WEAR_FADE_M, 0, 1)
        return fade**2 * (3 - 2 * fade)

    def fields(self, source, xy):
        """Return depression, turf fraction and observation weight at world positions."""
        depression, turf, weight = np.zeros((3, len(xy)))
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        points = shapely.points(xy[inside])
        distance = shapely.distance(points, self.treads)
        variation = patch_density(source, xy[inside], 0xCF0, scale=0.64)
        width = 0.16 + 0.08 * variation
        tread = np.clip((width - distance) / (width - 0.055), 0, 1)
        tread = tread**2 * (3 - 2 * tread)
        weight[inside] = self.influence(points)
        edge = np.clip(shapely.distance(points, self.footprint.boundary) / 0.11, 0, 1)
        depression[inside] = -0.027 * tread * edge * weight[inside]
        turf[inside] = 1 - tread
        return depression, turf, weight


def paired_trails(source, features, path, observations, reserved):
    """Match photographed paired wear to a nearby native, at-grade path."""
    axes = [
        geometry
        for geometry, tags in features
        if tags.get("class") == "path"
        and not tags.get("brunnel")
        and at_grade_width(tags) is not None
        and path_material(tags) == "unpaved path"
        and tags.get("surface") in NATIVE_SURFACES | {None}
        and geometry.geom_type.endswith("LineString")
    ]
    axes = shapely.get_parts(shapely.line_merge(shapely.union_all(axes)))
    if not len(axes):
        return ()
    usable = path.difference(reserved)
    results = []
    for observation in observations:
        lonlat = np.array([observation["longitude"], observation["latitude"]])
        point = shapely.Point((lonlat - [source.lon, source.lat]) * source.metres)
        distances = shapely.distance(axes, point)
        closest = np.argmin(distances)
        if distances[closest] > 12.0:
            continue
        axis = axes[closest]
        reach = float(observation["reach_m"])
        window = point.buffer(reach, quad_segs=16)
        footprint = (
            route_area(axis, ROAD_WIDTH["path"])
            .intersection(usable)
            .intersection(window)
        )
        if footprint.area > 0:
            treads = shapely.union_all(
                [
                    shapely.offset_curve(axis, offset)
                    for offset in (-TRAIL_TREAD_OFFSET_M, TRAIL_TREAD_OFFSET_M)
                ]
            )
            results.append(PairedTrail(footprint, treads, point, reach))
    return tuple(results)


@dataclass(frozen=True, slots=True)
class OpenTrailShoulders:
    edges: shapely.Geometry
    native: shapely.Geometry

    def breaks(self, path):
        native = self.edges.intersection(self.native)
        gravel = self.edges.difference(self.native)
        return [
            edge.buffer(width, quad_segs=4).boundary.intersection(path)
            for edge, widths in ((native, NATIVE_BREAKS_M), (gravel, GRAVEL_BREAKS_M))
            if not edge.is_empty
            for width in widths
        ]

    def weights(self, vertices, wear, *, turf=None):
        xy = np.asarray(vertices)[:, :2]
        distance = shapely.distance(shapely.points(xy), self.edges)
        native = shapely.intersects_xy(self.native, *xy.T)
        width = np.where(native, 0.52 + 0.20 * wear, 0.20 + 0.15 * wear)
        if turf is not None:
            width += turf * np.where(native, 0.11, 0.23)
        return np.clip(1 - distance / width, 0, 1).astype("f4")


def trail_shoulders(path, features, reserved, vegetation, *, sand=None, links=None):
    margin = TRAIL_SHOULDER_M + NATIVE_BREAKS_M[-1]
    protected = reserved.buffer(margin, quad_segs=4)
    cover = shapely.union_all(list(vegetation.values()))
    soil_reserve = protected.union(cover.buffer(margin, quad_segs=4))
    if links is not None:
        # The fitted link already cleared obstacles. Keep its lateral edges
        # soft up to the paved end, preserving the actual material joint.
        vicinity = links.buffer(0.05, quad_segs=2)
        joint = reserved.intersection(vicinity).buffer(0.04, quad_segs=2)
        sides = links.buffer(1e-5).difference(joint)
        protected = protected.difference(sides)
        soil_reserve = soil_reserve.difference(sides.difference(cover))
    meadow = vegetation["meadow"]
    neighbours = {
        "meadow": meadow,
        "grass": vegetation["grass"].difference(meadow),
    }
    edges = {
        ground: shared_edges(path, area.difference(path), protected)
        for ground, area in neighbours.items()
    }
    edges["ground"] = path.boundary.difference(soil_reserve)
    if sand is not None:
        edges = {name: edge.difference(sand) for name, edge in edges.items()}
    if all(edge.is_empty for edge in edges.values()):
        return {}
    native = native_footpaths(features, path)
    if links is not None:
        native = native.union(links)
    native = native.buffer(1e-5, quad_segs=2)
    return {
        material: OpenTrailShoulders(edges[target], native)
        for material, target in TRAIL_BLEND_TARGETS.items()
        if not edges[target].is_empty
    }
