"""Fit carriageway benches where the underlying terrain is too steep."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.contracts import Mesh
from outshine.geometry.geodesy import metres_at
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    at_grade_width,
    carriageway_material,
    ground_route_source,
    route_area,
)
from outshine.terrain.lattice import axes as lattice_axes
from outshine.terrain.lattice import lattice

from .bridge_junctions import BridgeJunction
from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .road_bridges import BridgeGround
from .road_grades import GRADE_LIMITS
from .road_landing_grades import (
    LANDING_MESH_SPACING_M,
    PAVEMENT_EDGE_MARGIN_M,
    fit_ground_profile,
    smooth_landing_shoulders,
)
from .street_landing_benches import landing_bench
from .tram_grades import fit_bench_tracks

BENCH_CORE_REACH_WIDTHS = 5


@dataclass(frozen=True, slots=True)
class RetainedRoadBench:
    grade: BridgeJunction
    pavement: shapely.Geometry


def available_road_benches(benches, pavement, occupied):
    if not benches:
        return ()
    paved = pavement.buffer(CONTACT_TOLERANCE_M)
    blocked = shapely.union_all(occupied)
    return tuple(
        bench.grade
        for bench in benches
        if paved.covers(bench.pavement)
        and (
            blocked.intersection(bench.grade.footprint).area
            <= CONTACT_TOLERANCE_M * bench.grade.footprint.length
        )
    )


@dataclass(frozen=True, slots=True)
class RoadFrame:
    origin: np.ndarray
    scale: np.ndarray

    @classmethod
    def at(cls, axis, source):
        origin = np.asarray(axis.coords[0])
        metres = getattr(source, "metres", None)
        if metres is None:
            return cls(origin, np.ones(2))
        latitude = source.lat + origin[1] / metres[1]
        return cls(origin, metres_at(latitude) / metres)

    def from_view(self, xy):
        return np.round((xy - self.origin) * self.scale, 6)

    def reservations(self, occupied):
        """Keep the local obstacle union valid after micrometre rounding."""
        local = shapely.transform(occupied, self.from_view)
        # Rounding can collapse tiny holes or turn a narrow obstacle into
        # a line. Keep collapsed obstacles for the clearance buffer.
        return local if local.is_valid else shapely.make_valid(local)

    def to_view(self, xy):
        return xy / self.scale + self.origin

    def terrain(self, ground, bounds):
        west, south, east, north = self.to_view(
            np.asarray(bounds).reshape(2, 2)
        ).ravel()
        x, y = lattice_axes(ground.vertices)
        ix = slice(max(0, x.searchsorted(west) - 1), x.searchsorted(east, "right") + 1)
        iy = slice(
            max(0, y.searchsorted(south) - 1), y.searchsorted(north, "right") + 1
        )
        heights = ground.vertices[:, 2].reshape(len(y), len(x))[iy, ix]
        east = np.round((x[ix] - self.origin[0]) * self.scale[0], 6)
        north = np.round((y[iy] - self.origin[1]) * self.scale[1], 6)
        return BridgeGround(ground.source, *lattice(east, north, heights))


def _crossfall(ground, frame, axis, stations, width):
    before = shapely.get_coordinates(
        shapely.line_interpolate_point(axis, np.maximum(0, stations - width / 8))
    )
    after = shapely.get_coordinates(
        shapely.line_interpolate_point(
            axis, np.minimum(axis.length, stations + width / 8)
        )
    )
    centre = shapely.get_coordinates(shapely.line_interpolate_point(axis, stations))
    side = (after - before)[:, ::-1] * [-1, 1]
    length = np.linalg.norm(side, axis=1)
    moving = length > 0
    side[moving] *= (width / 4 / length[moving])[:, None]
    left, right = frame.to_view(centre + side), frame.to_view(centre - side)
    supported = shapely.intersects_xy(ground.extent, left) & shapely.intersects_xy(
        ground.extent, right
    )
    slopes = np.full(len(stations), np.nan)
    slopes[supported] = abs(
        ground.height(left[supported]) - ground.height(right[supported])
    ) / (width / 2)
    return slopes


def _bench_ground(ground, axis, start, end, reach, width, frame):
    terrain = getattr(ground.source, "road_terrain", None)
    if not hasattr(terrain, "grid_for_bounds"):
        return ground
    # A core can run two reaches past the steepest station in either direction.
    span = substring(axis, max(0, start - 2 * reach), min(axis.length, end + 2 * reach))
    shoulder = shapely.transform(span.buffer(1.5 * width), frame.to_view)
    return ground.covering(shoulder, margin=0) or ground


def _bench_candidates(ground, axes, pavement):
    for view_axis, width, limit, owner in axes:
        frame = RoadFrame.at(view_axis, ground.source)
        axis = shapely.transform(view_axis, frame.from_view)
        reach = BENCH_CORE_REACH_WIDTHS * width
        spacing = min(LANDING_MESH_SPACING_M, width / 4)
        for start in np.arange(0, axis.length, 2 * reach):
            end = min(axis.length, start + 2 * reach)
            segment = substring(axis, start, end)
            if not shapely.transform(segment, frame.to_view).intersects(pavement):
                continue
            stations = np.linspace(
                start, end, int(np.ceil((end - start) / spacing)) + 1
            )
            support = _bench_ground(ground, axis, start, end, reach, width, frame)
            slopes = np.round(_crossfall(support, frame, axis, stations, width), 6)
            worst = int(np.argmax(np.where(np.isfinite(slopes), slopes, -np.inf)))
            if slopes[worst] > ROAD_CROSSFALL_LIMIT:
                yield (
                    slopes[worst],
                    axis,
                    width,
                    limit,
                    owner,
                    stations[worst],
                    support,
                    frame,
                )


def _bench_core(ground, frame, axis, station, width):
    reach = BENCH_CORE_REACH_WIDTHS * width
    offsets = np.linspace(
        reach, 2 * reach, int(np.ceil(reach / LANDING_MESH_SPACING_M)) + 1
    )
    ends = np.clip(station + np.array([[-1], [1]]) * offsets, 0, axis.length)
    slopes = np.round(_crossfall(ground, frame, axis, ends.ravel(), width), 6)
    within_target = slopes.reshape(ends.shape) <= ROAD_CROSSFALL_LIMIT
    stop = np.where(
        within_target.any(axis=1), within_target.argmax(axis=1), len(offsets) - 1
    )
    return substring(axis, *ends[[0, 1], stop])


def _fit_bench(ground, axis, width, limit, station, frame, pavement, occupied, window):
    core = _bench_core(ground, frame, axis, station, width)
    target = route_area(core, width)
    shoulder = target.buffer(width, quad_segs=2)
    view_shoulder = shapely.transform(shoulder, frame.to_view)
    if not ground.extent.covers(view_shoulder):
        return None
    reserved = frame.reservations(occupied(view_shoulder))
    if target.intersection(reserved).area > 1e-6:
        clearance = reserved.buffer(width / 2 + PAVEMENT_EDGE_MARGIN_M)
        apex = axis.interpolate(station)
        core = next(
            (
                part
                for part in shapely.get_parts(core.difference(clearance))
                if part.geom_type == "LineString" and part.dwithin(apex, 1e-6)
            ),
            None,
        )
        if core is None or core.length < width:
            return None
        target = route_area(core, width)
        shoulder = target.buffer(width, quad_segs=2)
    area = shoulder.difference(reserved)
    required = shapely.transform(target, frame.to_view)
    if window is not None:
        required = required.intersection(window)
    if not pavement.covers(required) or target.difference(area).area > 1e-6:
        return None
    local = frame.terrain(ground, area.bounds)
    fitted = fit_ground_profile(
        local,
        area,
        (
            (core, width, limit, target, True),
            (axis, width, limit, route_area(axis, width), False),
        ),
        np.asarray(axis.coords[0]),
        crossfall=ROAD_CROSSFALL_LIMIT,
    )
    if fitted is None:
        return None
    patch, grade = fitted
    mesh = smooth_landing_shoulders(
        patch.mesh, local.height, grade, [reserved], match_boundary=True
    )
    tracks = [
        shapely.transform(line, frame.from_view)
        for line in getattr(ground.source, "street_tram_lines", ())
        if view_shoulder.intersects(line)
    ]
    if tracks:
        mesh = fit_bench_tracks(mesh, grade, tracks, patch.footprint)
    vertices = np.c_[frame.to_view(mesh.vertices[:, :2]), mesh.vertices[:, 2]]
    return BridgeJunction(
        shapely.transform(patch.footprint, frame.to_view),
        Mesh(vertices, mesh.triangles),
    )


def fit_road_benches(
    ground,
    routes,
    pavement,
    protected,
    *,
    retained=(),
    window=None,
    street_landings=(),
    walk_surfaces=(),
):
    if pavement.is_empty:
        return ()
    pavement = pavement.buffer(PAVEMENT_EDGE_MARGIN_M)
    shapely.prepare(pavement)
    axes, footprints, owners, seen = [], [], [], set()
    walks = []
    paths = []
    for geometry, tags in routes:
        width = at_grade_width(tags)
        if width is None or geometry.is_empty:
            continue
        limit = GRADE_LIMITS.get(tags.get("class"))
        for part in shapely.get_parts(geometry):
            if (
                street_landings
                and tags.get("class") == "path"
                and tags.get("subclass") in {"footway", "pedestrian"}
                and part.geom_type == "LineString"
            ):
                paths.append((part, width))
            axis = shapely.normalize(part)
            if axis.geom_type != "LineString" or axis.length < LANDING_MESH_SPACING_M:
                continue
            owner = ground_route_source(axis, tags)
            key = owner, axis, width
            if key in seen:
                continue
            seen.add(key)
            footprints.append(route_area(axis, width))
            owners.append(owner)
            if street_landings and tags.get("class") == "path":
                walks.append(footprints[-1])
            if limit is not None and carriageway_material(tags) == "road":
                axes.append((axis, width, limit, owner))
    hard = shapely.get_parts(tuple(protected))
    fixed = shapely.STRtree([*hard, *shapely.get_parts(walk_surfaces)])
    roads = shapely.STRtree(footprints)
    candidates = sorted(
        _bench_candidates(ground, axes, pavement),
        key=lambda item: (-item[0], tuple(item[-1].origin), item[5]),
    )
    patches = list(retained)
    if street_landings:
        context = (
            (shapely.STRtree(hard), paths, walk_surfaces) if walk_surfaces else None
        )
        landing_fixed = shapely.STRtree([*fixed.geometries, *walks])
    for landing in street_landings:
        try:
            bench = landing_bench(
                ground,
                landing,
                axes,
                pavement,
                landing_fixed,
                patches,
                window,
                context=context,
            )
        except (ValueError, shapely.GEOSException):
            continue
        if bench is not None:
            patches.append(bench)
    for _, axis, width, limit, owner, station, support, frame in candidates:

        def occupied(area, owner=owner):
            nearby = fixed.geometries[fixed.query(area, "intersects")]
            other = [
                roads.geometries[i]
                for i in roads.query(area, "intersects")
                if owners[i] != owner
            ]
            installed = [
                patch.footprint for patch in patches if area.intersects(patch.footprint)
            ]
            return shapely.union_all([*nearby, *other, *installed])

        try:
            patch = _fit_bench(
                support, axis, width, limit, station, frame, pavement, occupied, window
            )
        except (ValueError, shapely.GEOSException):
            continue
        if patch is None:
            continue
        if not ground.extent.covers(patch.footprint):
            footprint = ground.extent.intersection(patch.footprint)
            if not footprint.area:
                continue
            mesh = Mesh(
                *crop_triangles(
                    patch.mesh.vertices, patch.mesh.triangles, ground.extent.bounds
                )
            )
            patch = BridgeJunction(footprint, mesh)
        patches.append(patch)
    return tuple(patches)
