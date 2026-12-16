"""Fit independent subway tracks on one construction level."""

from collections import Counter
from dataclasses import dataclass
from functools import cache

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.route_sections import route_sections

from ..buildings.building_foundations import building_foundations, uses_foundation
from .buried_rail import MINIMUM_COVER_M, bore_floor, bore_lining
from .horizontal import plan_horizontal_axis
from .rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    bake_rail_sleepers,
    build_rail_hardware,
    rail_recipe_from_tags,
)
from .rail_parameters import RAIL_BORE_CLEARANCE_M, RAIL_BORE_WIDTH_M
from .route_records import RoutePath
from .route_tiles import geography
from .subway_approaches import (
    MAXIMUM_REACH_M,
    SubwayApproach,
    paired_approach,
    subway_ports,
)

DIVIDER_M = 0.6
TRACK_SPACING_M = RAIL_BORE_WIDTH_M + DIVIDER_M
ALIGNMENT_BAND_M = 2 * RAIL_BORE_WIDTH_M
MINIMUM_SPAN_M = 24 * TRACK_SPACING_M
MAXIMUM_SPAN_M = 600
MAXIMUM_GUIDE_KNOTS = 256
MAXIMUM_NEIGHBOURS = 6
SIDE_M = RAIL_TOP_ABOVE_BED + RAIL_BORE_CLEARANCE_M
RISE_M = RAIL_BORE_WIDTH_M / 2
HORIZONTAL = {
    "model": "circle",
    "radius_m": 70.0,
    "error_m": 0.025,
    "end_guard_m": 1.0,
    "maximum_shift_m": 1.0,
}


@dataclass(frozen=True, slots=True)
class SubwayTrack:
    path: RoutePath
    source_fractions: tuple[float, float]
    axis: shapely.LineString
    footprint: shapely.Polygon
    approaches: tuple[SubwayApproach | None, SubwayApproach | None]


@dataclass(frozen=True, slots=True)
class SubwayCorridor:
    tracks: tuple[SubwayTrack, SubwayTrack]
    bed: float
    crown: float
    footprint: shapely.Geometry
    products: tuple


def subway_obstructions(plan, surface_exclusions, forms, indoor_clearances):
    @cache
    def indices():
        tunnels = (
            *plan.rail_tunnels,
            *plan.pedestrian_tunnels,
            *plan.tram_tunnels,
            *plan.deck_road_tunnels,
            *plan.deck_road_forks,
        )
        blocked = shapely.STRtree(
            [
                *surface_exclusions,
                *(item.footprint for item in plan.buried_rails),
                *(item.bore.footprint for item in tunnels),
                *(area for cut in indoor_clearances for area in cut.index.geometries),
            ]
        )
        volumes = [volume for form in forms for volume in form.volumes(form.top)]
        return blocked, volumes, shapely.STRtree([v.footprint for v in volumes])

    def conflicts(area, bed, crown):
        blocked, volumes, index = indices()
        return bool(len(blocked.query(area, "intersects"))) or any(
            crown > volumes[i].bottom and bed < volumes[i].top
            for i in index.query(area, "intersects")
        )

    return conflicts


def _paths(paths, project):
    candidates = []
    for path in paths:
        mode, layer, structure, _, indoor = path.attributes.domain
        tags = dict(path.attributes.tags)
        if mode != "subway" or structure != "tunnel" or indoor or tags.get("level"):
            continue
        if layer is None or layer >= 0 or tags.get("service"):
            continue
        if not 2 <= len(path.nodes) <= MAXIMUM_GUIDE_KNOTS:
            continue
        axis = shapely.LineString(
            project(*np.asarray([geography(n.point) for n in path.nodes]).T)
        )
        axis = shapely.remove_repeated_points(axis)
        if axis.length > 0 and axis.is_simple and not axis.is_ring:
            candidates.append((path, axis))
    return sorted(
        candidates,
        key=lambda item: (item[1].length, item[0].source, item[0].nodes[0].point),
    )


def _match(short, guide):
    samples = shapely.get_coordinates(shapely.segmentize(short, ALIGNMENT_BAND_M))
    stations = shapely.line_locate_point(guide, shapely.points(samples))
    span = stations[-1] - stations[0]
    start, end = stations[[0, -1]]
    if not 0.9 * short.length <= abs(span) <= 1.1 * short.length or np.any(
        np.diff(stations) * np.sign(span) < -0.01
    ):
        return None
    portion = substring(guide, start, end)
    if shapely.hausdorff_distance(short, portion, densify=0.25) > ALIGNMENT_BAND_M:
        return None
    paired = shapely.get_coordinates(shapely.line_interpolate_point(guide, stations))
    if np.linalg.norm(samples - paired, axis=1).min() >= RAIL_BORE_WIDTH_M:
        return None
    headings = np.diff(samples, axis=0, append=2 * samples[-1:] - samples[-2:-1])
    normals = headings[:, ::-1] * [-1, 1]
    side = np.einsum("ij,ij->i", samples - paired, normals) / np.linalg.norm(
        normals, axis=1
    )
    if side.min() < -DIVIDER_M and side.max() > DIVIDER_M:
        return None
    sign = -1 if side.min() + side.max() < -HORIZONTAL["error_m"] else 1
    knots = shapely.get_coordinates(short)
    matched = shapely.line_locate_point(guide, shapely.points(knots))
    middle = (
        knots + shapely.get_coordinates(shapely.line_interpolate_point(guide, matched))
    ) / 2
    return middle, sign, (float(start / guide.length), float(end / guide.length))


def _sections(spine, side):
    # A single bore on each side leaves separate operating and evacuation spaces.
    axis = spine.offset_curve(
        side * TRACK_SPACING_M / 2, quad_segs=4, join_style="round"
    ).simplify(0.001)
    if axis.geom_type != "LineString" or axis.is_empty:
        return None
    plan = route_sections(axis, RAIL_BORE_WIDTH_M, spread_miters=True)
    if plan is None:
        return None
    _, sections, _, footprint = plan
    return axis, sections, footprint


def _products(path, axis, sections, footprint, bed, extent):
    recipe = rail_recipe_from_tags(dict(path.attributes.tags))
    if recipe is None or not 0.5 <= recipe.gauge_m <= 2.0:
        return None
    track, _ = build_rail_hardware(shapely.get_coordinates(axis), bed, recipe)
    if (
        track is None
        or not shapely.covers(footprint.buffer(2e-6), track.footprints).all()
    ):
        return None
    sleepers = bake_rail_sleepers(track.sleeper_transforms)
    pieces = (
        bore_floor(sections, bed),
        *bore_lining(sections, bed, SIDE_M, RISE_M, "tunnel concrete"),
        ("rail head", track.rails.vertices, track.rails.triangles),
        ("rail sleeper", sleepers.vertices, sleepers.triangles),
    )
    return tuple(
        (material, *crop_triangles(vertices, faces, extent.bounds))
        for material, vertices, faces in pieces
    )


def _crown(source, footprint):
    samples = shapely.get_coordinates(shapely.segmentize(footprint, TRACK_SPACING_M))
    limit = np.min(source.coarse_height(samples)) - 2 * MINIMUM_COVER_M
    if buildings_in := getattr(source, "buildings_in", None):
        footprints = buildings_in(
            footprint, select=lambda _, tags: uses_foundation(tags)
        )
        foundations = building_foundations(tuple(footprints), source.coarse_height)
        sole = min((foundation.sole_m for foundation in foundations), default=np.inf)
        limit = min(limit, sole - MINIMUM_COVER_M)
    return float(np.floor(limit + source.datum)) - source.datum


def _fit(paths, intervals, middle, side, source, extent, ground, conflicts, approaches):
    try:
        xy, _ = plan_horizontal_axis(middle, HORIZONTAL)
    except ValueError:
        return None
    spine = shapely.LineString(xy)
    sections = [_sections(spine, sign) for sign in (side, -side)]
    if any(item is None for item in sections):
        return None
    footprints = [item[2] for item in sections]
    if footprints[0].distance(footprints[1]) < DIVIDER_M / 2:
        return None
    footprint = shapely.union_all(footprints)
    local = footprint.intersection(extent)
    if local.is_empty:
        return None
    crown = _crown(source, footprint)
    if not np.isfinite(crown):
        return None
    bed = crown - SIDE_M - RISE_M
    cover = ground().minimum(local) - crown
    if (
        not np.isfinite(cover)
        or cover < MINIMUM_COVER_M
        or conflicts(local, bed, crown)
    ):
        return None
    tracks, products = [], []
    for i, (path, interval, (axis, section, area)) in enumerate(
        zip(paths, intervals, sections, strict=True)
    ):
        if (meshes := _products(path, axis, section, area, bed, extent)) is None:
            return None
        track_approaches = tuple(
            pair.tracks[i] if pair else None for pair in approaches
        )
        tracks.append(SubwayTrack(path, interval, axis, area, track_approaches))
        products.extend(meshes)
    return SubwayCorridor(tuple(tracks), bed, crown, local, tuple(products))


def _variants(middle, start, end):
    if start and end:
        yield np.vstack((start.controls[::-1], middle, end.controls)), (start, end)
    if start:
        yield np.vstack((start.controls[::-1], middle)), (start, None)
    if end:
        yield np.vstack((middle, end.controls)), (None, end)
    yield middle, (None, None)


def plan_subway_corridors(source, extent, ground, conflicts):
    graph = getattr(source, "road_bridge_graph", None)
    paths = getattr(graph, "paths", ())
    if not paths:
        return ()
    routes = _paths(paths, source.metric)
    rows = [row for row in routes if row[1].length >= MINIMUM_SPAN_M]
    axes = [axis for _, axis in rows]
    index = shapely.STRtree(axes)
    matches = []
    for i, (path, axis) in enumerate(rows):
        if axis.length > MAXIMUM_SPAN_M or not axis.dwithin(
            extent, MAXIMUM_REACH_M + ALIGNMENT_BAND_M
        ):
            continue
        hits = index.query(axis, "dwithin", ALIGNMENT_BAND_M)
        if len(hits) > MAXIMUM_NEIGHBOURS:
            continue
        for j in sorted(hits):
            peer, guide = rows[j]
            if (
                j <= i
                or path.source[1] == peer.source[1]
                or path.attributes.domain[1] == peer.attributes.domain[1]
            ):
                continue
            if (match := _match(axis, guide)) is not None:
                matches.append((i, j, match))
    counts = Counter(row for i, j, _ in matches for row in (i, j))
    ports = subway_ports(routes) if matches else {}
    fitted = []
    for i, j, (middle, side, interval) in matches:
        if counts[i] != 1 or counts[j] != 1:
            continue
        paired = (rows[i], rows[j])
        paths = (rows[i][0], rows[j][0])
        intervals = ((0.0, 1.0), interval)
        tails = [
            paired_approach(
                paired, intervals, middle, side, end, ports, ALIGNMENT_BAND_M, DIVIDER_M
            )
            for end in (0, 1)
        ]
        for spine, approaches in _variants(middle, *tails):
            corridor = _fit(
                paths,
                intervals,
                spine,
                side,
                source,
                extent,
                ground,
                conflicts,
                approaches,
            )
            if corridor is not None and all(
                not corridor.footprint.intersects(x.footprint) for x in fitted
            ):
                fitted.append(corridor)
                break
    return tuple(fitted)
