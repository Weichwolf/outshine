"""Wear and rut relief on unpaved routes made from the surrounding ground."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.partition_cache import cached_layout
from outshine.geometry.triangulation import split_edges
from outshine.materials.aeolian_sand import mapped_sand
from outshine.vegetation.plant_sites import patch_density

from .ground_surface import (
    UNPAVED_SURFACES,
    at_grade_width,
    carriageway_surface,
    clip_route_areas,
    margin_weights,
    path_material,
    route_area,
)
from .surface_partition import partition_tile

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
TRACK_SHOULDER_M = 0.42
TRACK_WEAR_REACH_M = 0.54
SAND_RIM_M = 0.26
SAND_RUT_WIDTHS = (TYRE_CORE_M, 0.19, SAND_RIM_M, 0.32, TYRE_MARGIN_M)
SAND_RUT_DRAW_REACH_M = 42.0
SAND_RUT_DRAW_ACROSS_M = 0.09
SAND_RUT_DRAW_ALONG_M = 0.48


def sand_rut_cross_section(offset, width):
    tread = np.clip(1 - offset / width, 0, 1)
    tread = tread**2 * (3 - 2 * tread)
    shoulder = np.clip(1 - abs(offset - width - 0.038) / 0.065, 0, 1)
    wear = np.clip((width + 0.05 - offset) / (0.66 * width), 0, 1)
    return tread, shoulder, wear


def _with_extrema(parts, near):
    """Keep the original envelope for GEOS precision selection."""
    bounds = shapely.bounds(parts)
    keep = np.zeros(len(parts), dtype=bool)
    keep[near] = True
    keep[bounds[:, :2].argmin(axis=0)] = True
    keep[bounds[:, 2:].argmax(axis=0)] = True
    return keep


@dataclass(frozen=True, slots=True)
class NativeTracks:
    footprint: shapely.Geometry
    tyres: shapely.Geometry
    axis: shapely.Geometry

    def plantable_ground(self):
        """Keep regrowth away from wheel corridors and unpaired line ends."""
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

    def meets_road(self, vertices, faces):
        return self.footprint.intersects(_road_bounds(vertices, faces))

    def for_road_meshes(self, meshes, *, visible_only=False):
        """Limit wear contours to complete track groups near fitted unpaved roads."""
        windows = [_road_bounds(v, f) for v, f in meshes if len(f)]
        if not windows:
            return None
        selected = self._road_groups(windows)
        if selected is None or not visible_only or not isinstance(selected.tyres, shapely.MultiLineString):
            return selected
        # A connected road network can cross an entire region. Only complete
        # tyre lines within wear reach can affect a visible road panel.
        tyres = selected.tyres
        if len(tyres.geoms) < 64 or shapely.get_precision(tyres) or shapely.get_precision(selected.footprint):
            return selected
        parts = shapely.get_parts(tyres)
        reach = max(TRACK_WEAR_REACH_M, TYRE_MARGIN_M) + 1e-6
        near = shapely.STRtree(parts).query(shapely.geometrycollections(windows), predicate="dwithin", distance=reach)
        keep = _with_extrema(parts, near)
        if keep.all():
            return selected
        return NativeTracks(selected.footprint, shapely.multilinestrings(parts[keep]), selected.axis)

    def _road_groups(self, windows):
        if not isinstance(self.footprint, shapely.MultiPolygon) or shapely.get_precision(self.footprint):
            return self
        parts = shapely.get_parts(self.footprint)
        tree = shapely.STRtree(parts)
        near = tree.query(shapely.geometrycollections(windows), predicate="dwithin", distance=TRACK_WEAR_REACH_M)
        if not len(near):
            return None

        # Follow touching tyre buffers beyond the window before constructing contours.
        used = _with_extrema(parts, near)
        pending = parts[used]
        while len(pending):
            if used.all():
                return self
            neighbours = tree.query(
                shapely.multipolygons(pending), predicate="dwithin", distance=2 * TYRE_MARGIN_M + 1e-6,
            )
            added = neighbours[~used[neighbours]]
            used[added] = True
            pending = parts[added]

        footprint = shapely.multipolygons(parts[used])

        def nearby_lines(lines):
            if not isinstance(lines, shapely.MultiLineString):
                return lines
            # Both networks were clipped to the footprint during construction.
            paths = shapely.get_parts(lines)
            keep = shapely.STRtree(paths).query(footprint, predicate="dwithin", distance=1e-6)
            return shapely.multilinestrings(paths[np.sort(keep)])

        return NativeTracks(footprint, nearby_lines(self.tyres), nearby_lines(self.axis))

    def partition_edges(self, *, cache=None):
        """Node wheel wear and shoulder contours once across fitted road meshes."""
        widths = (TYRE_CORE_M, TYRE_MARGIN_M)

        def build():
            inner = self.footprint.buffer(-TRACK_SHOULDER_M, quad_segs=2).boundary
            return shapely.union_all((*self.breaks(widths), inner))

        recipe = ("track-edges-v1", shapely.__version__, shapely.geos_version, widths, TRACK_SHOULDER_M)
        return cached_layout(cache, recipe, (self.footprint, self.tyres, self.axis), build)

    def wear(self, vertices, margin=TYRE_MARGIN_M):
        if self.tyres.is_empty:
            return np.zeros(len(vertices), dtype="f4")
        weight = margin_weights(self.tyres, vertices, margin)
        return np.minimum(weight * (margin / (margin - TYRE_CORE_M)), 1).astype("f4")

    def vegetation_blend(self, vertices, pressure, *, distances=None):
        """Pack tyre wear as positive weights and grass cover as negative weights."""
        if self.tyres.is_empty:
            return np.zeros(len(vertices), dtype="f4")
        use = np.clip((pressure - 0.18) / 0.52, 0, 1)
        use = use**2 * (3 - 2 * use)
        margin = 0.18 + 0.36 * use
        xy = np.asarray(vertices)[:, :2]
        if distances is None:
            points = shapely.points(xy)
            offset = shapely.distance(points, self.tyres)
            edge = shapely.distance(points, self.footprint.boundary)
        else:
            tyre_distance, edge_distance = distances
            offset = tyre_distance(xy, TRACK_WEAR_REACH_M)
            edge = edge_distance(xy, TRACK_SHOULDER_M)
        tread = np.clip((margin - offset) / (margin - 0.07), 0, 1)
        tread = tread**2 * (3 - 2 * tread)
        bare_ground = np.clip((pressure - 0.64) / 0.26, 0, 1)
        bare_ground = bare_ground**2 * (3 - 2 * bare_ground)
        exposure = (2 * use - 1) * tread - (1 - bare_ground) * (1 - tread)
        shoulder = np.clip(1 - edge / TRACK_SHOULDER_M, 0, 1)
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

    def sand_surface(self, vertices, source, seed):
        """Return tyre relief and ripple wear from the same wind and traffic pattern."""
        relief = np.zeros(len(vertices))
        wear = np.zeros(len(vertices), dtype="f4")
        if self.tyres.is_empty or self.axis.is_empty:
            return relief, wear
        xy = np.asarray(vertices)[:, :2]
        points = shapely.points(xy)
        distance = shapely.distance(points, self.tyres)
        close = distance < TYRE_MARGIN_M
        if not close.any():
            return relief, wear
        points, distance = points[close], distance[close]
        nearest = shapely.get_point(shapely.shortest_line(points, self.tyres), 1)
        feet = shapely.get_coordinates(nearest)
        axis_feet = shapely.get_coordinates(
            shapely.get_point(shapely.shortest_line(nearest, self.axis), 1)
        )
        normal = feet - axis_feet
        offset = np.linalg.norm(normal, axis=1)
        outward = shapely.distance(points, self.axis) >= offset
        signed = np.where(outward, distance, -distance)

        # Project a world-space displacement onto both sides of the same route.
        east = patch_density(source, axis_feet, seed ^ 0xB90F, scale=1.69)
        north = patch_density(source, axis_feet, seed ^ 0x93E5, scale=1.83)
        wander = np.column_stack((east - 0.5, north - 0.5))
        separation = np.einsum("ij,ij->i", wander, normal)
        separation /= np.maximum(offset, 1e-6)
        separation = 0.31 * np.tanh(6 * separation)

        broad = patch_density(source, feet, seed ^ 0xBA37, scale=1.21)
        drift = patch_density(source, feet, seed ^ 0x5D91, scale=0.42)
        pressure = 0.64 * broad + 0.36 * drift
        use = np.clip((pressure - 0.38) / 0.36, 0, 1)
        use = use**2 * (3 - 2 * use)
        width = 0.085 + 0.155 * pressure
        recent = sand_rut_cross_section(abs(signed + 0.15 * separation), width)

        abandoned = patch_density(source, feet, seed ^ 0xDE41, scale=1.54)
        old_use = np.clip((abandoned - 0.43) / 0.40, 0, 1)
        old_use = 0.62 * old_use**2 * (3 - 2 * old_use)
        older_width = 0.065 + 0.035 * broad
        older = sand_rut_cross_section(abs(signed - separation), older_width)

        trough, rim, compacted = np.maximum(np.asarray(recent) * use, np.asarray(older) * old_use)
        edge = np.clip((TYRE_MARGIN_M - distance) / 0.052, 0, 1)
        edge *= self._boundary_fade(xy[close], points)
        relief[close] = edge * (0.021 * rim * (1 - trough) - 0.052 * trough)
        wear[close] = edge * compacted
        return relief, wear

    def refine_sand_draw(self, vertices, faces, eye):
        """Resolve narrow rut features on the draw mesh close to the observer."""
        reach = SAND_RUT_DRAW_REACH_M
        east, north = eye[:2]
        area = shapely.box(east - reach, north - reach, east + reach, north + reach)
        tyres = self.tyres.intersection(area.buffer(TYRE_MARGIN_M))
        if tyres.is_empty:
            return vertices, faces
        shapely.prepare(tyres)
        for _ in range(5):
            corners = vertices[faces, :2]
            following = corners[:, [1, 2, 0]]
            midpoints = (corners + following) * 0.5
            radii = np.linalg.norm(following - corners, axis=2) * 0.5
            active = (radii > SAND_RUT_DRAW_ACROSS_M * 0.5) & (
                np.linalg.norm(midpoints - eye[:2], axis=2) < reach + radii
            )
            middle_distance = shapely.distance(tyres, shapely.points(midpoints[active]))
            within_ruts = middle_distance < TYRE_MARGIN_M + radii[active]
            active[active] = within_ruts
            if not active.any():
                break

            # Sample more densely across a groove than along it. The midpoint
            # detects edges crossing a rut with equidistant endpoints.
            start = shapely.distance(tyres, shapely.points(corners[active]))
            end = shapely.distance(tyres, shapely.points(following[active]))
            distances = np.stack((start, middle_distance[within_ruts], end))
            active[active] = (2 * radii[active] > SAND_RUT_DRAW_ALONG_M) | (
                np.ptp(distances, axis=0) > SAND_RUT_DRAW_ACROSS_M
            )
            if not active.any():
                break
            vertices, faces = split_edges(vertices, faces, active)
        return vertices, faces

    def wheel_wear(self, xy, pressure):
        """Keep visual compaction inside worn tyre lanes and off the shoulders."""
        contact = self._boundary_fade(xy, shapely.points(xy))
        pressure = np.clip((pressure - 0.18) / 0.63, 0, 1)
        return (self.wear(xy) * contact * pressure).astype("f4")

    def _boundary_fade(self, xy, points):
        margin = shapely.distance(points, self.footprint.boundary)
        fade = np.clip((margin - 2e-6) / 0.08, 0, 1)
        return fade * shapely.intersects_xy(self.footprint, *xy.T)


def native_tracks(features, carriageway, *, allow_generic_roads=True, tracks_only=False):
    if carriageway.is_empty:
        return None
    native, imported, axes = [], [], []
    for geometry, tags in features:
        # Only loose surfaces can contribute tyre marks or mask them with
        # imported aggregate. Reject paved networks before width and XY tests.
        surface = carriageway_surface(tags)
        if surface not in UNPAVED_SURFACES or tags.get("class") == "path":
            continue
        width = at_grade_width(tags)
        if width is None or not geometry.intersects(carriageway):
            continue
        excluded = tracks_only and (
            tags["class"] != "track"
            or width < 2 * (TYRE_OFFSET_M + TYRE_CORE_M)
            or not geometry.geom_type.endswith("LineString")
        )
        generic = surface == "unpaved" and tags["class"] != "track"
        if excluded or surface not in NATIVE_SURFACES or (generic and not allow_generic_roads):
            imported.append(route_area(geometry, width))
            continue
        native.append(route_area(geometry, width))
        if geometry.geom_type.endswith("LineString"):
            axes.append(geometry)
    if not native:
        return None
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


def _road_bounds(vertices, faces):
    xy = np.asarray(vertices)[faces, :2].reshape(-1, 2)
    return shapely.box(*xy.min(axis=0), *xy.max(axis=0))


def native_track_surfaces(vertices, faces, tracks, edges, *, cache=None):
    """Partition a solved road at material contacts, interpolating its existing planes."""
    faces = np.asarray(faces)
    vertices = np.asarray(vertices)
    bounds = _road_bounds(vertices, faces)
    footprint = tracks.footprint.intersection(bounds)
    if footprint.is_empty or not footprint.area:
        yield "unpaved road", vertices, faces
        return
    yield from partition_tile(
        vertices, faces, np.zeros(len(faces), dtype=int), {0: "unpaved road", 1: NATIVE_ROAD},
        {1: footprint}, breaks=(edges.intersection(bounds),), cache=cache,
    )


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
