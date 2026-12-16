"""Fit a shared lower passage when access footprints occupy running lines."""

from dataclasses import dataclass, replace
from itertools import product

import numpy as np
import shapely

from outshine.architecture.transport.bridges import cap_mesh, slab
from outshine.architecture.transport.buried_concourse import passage_surfaces
from outshine.architecture.transport.platform_surfaces import (
    PLATFORM_NOSING_WIDTH_M,
    PLATFORM_WARNING_WIDTH_M,
)
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.architecture.transport.road_tunnels import wall_panels
from outshine.architecture.transport.route_class import route_storey
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.stair_guards import draw_stair_guards
from outshine.architecture.transport.stairs import (
    draw_suspended_stair,
    fit_stairway_with_rest,
)
from outshine.architecture.transport.station_lighting import (
    PASSAGE_POST_SPACING_M,
    StationLuminaire,
    draw_station_luminaires,
    passage_stair_lights,
)
from outshine.architecture.transport.tunnel_guards import draw_retaining_edge_guards
from outshine.architecture.transport.tunnel_lighting import (
    PEDESTRIAN_LIGHT_SPACING_M,
    ceiling_luminaires,
    draw_tunnel_luminaires,
)
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.route_sections import route_sections
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.terrain.wall_ground import WallGround

from .surface_platforms import SurfacePlatform

WALK_WIDTH_M = 1.8
BYPASS_WIDTH_M = 1.2
FLIGHT_LENGTH_M = 9.5
LANDING_LENGTH_M = 2.0
SEARCH_REACH_M = 12.0
HEADROOM_M = 2.5
COVER_M = 0.45
MARGIN_M = 0.12
PLAN_TOLERANCE_M2 = 1e-5
CUT_MATERIALS = (
    *(name for name in SOIL_MATERIALS if name != CHANNEL_BANK),
    "paving",
    "sidewalk",
    "platform nosing",
    "platform tactile",
)


@dataclass(frozen=True, slots=True)
class AccessHead:
    footprint: shapely.Polygon
    track: shapely.LineString
    approaches: frozenset[int]


@dataclass(frozen=True, slots=True)
class PlatformUnderpass:
    heads: tuple[AccessHead, AccessHead]
    stairs: tuple
    platforms: tuple[SurfacePlatform, SurfacePlatform]
    axis: shapely.LineString
    footprint: shapely.Polygon
    portals: tuple
    floor: float
    stair_lights: tuple[StationLuminaire, ...] = ()

    @property
    def luminaires(self):
        return ceiling_luminaires(
            self.axis,
            lambda xy: np.full(len(xy), self.floor + HEADROOM_M),
            spacing=PEDESTRIAN_LIGHT_SPACING_M,
        )

    def cuts(self):
        points, faces = cap_mesh(
            self.footprint, lambda xy: np.full(len(xy), self.floor)
        )
        yield ClearanceCut(points[faces], HEADROOM_M)
        for stair in self.stairs:
            top = stair.ports[-1].elevation
            points, faces = cap_mesh(
                stair.footprint, lambda xy: np.full(len(xy), self.floor - MARGIN_M)
            )
            yield ClearanceCut(points[faces], top - self.floor + HEADROOM_M)


def _lower_ends(features):
    ends, sources = [], []
    for name, geometry, tags in features:
        storey, indoor = route_storey(tags)
        level = storey or str(tags.get("layer", 0))
        if (
            name != "transportation"
            or tags.get("subclass") not in {"corridor", "footway", "steps", "path"}
            or not (indoor or tags.get("brunnel") == "tunnel")
            or tags.get("access") in NON_PUBLIC
            or tags.get("foot") in NON_PUBLIC
            or not (level.startswith("-") and level[1:].isdecimal() and int(level) < 0)
            or not tags.get("id")
        ):
            continue
        for part in shapely.get_parts(geometry):
            if part.geom_type == "LineString" and not part.is_empty:
                ends.extend((part.coords[0], part.coords[-1]))
                sources.extend(((level, tags["id"]),) * 2)
    return shapely.STRtree(shapely.points(ends) if ends else ()), sources


def obstructed_access_heads(features, footprints, tracks, extent):
    if tracks is None or not len(tracks):
        return ()
    ends, sources = _lower_ends(features)
    if not len(ends.geometries):
        return ()
    axes = shapely.STRtree(tracks)
    step_free = shapely.STRtree(
        [
            geometry
            for name, geometry, tags in features
            if name == "transportation"
            and (
                tags.get("subclass") == "elevator"
                or tags.get("highway") == "elevator"
                or tags.get("wheelchair") in ("yes", 1, True)
            )
        ]
    )
    heads = []
    for footprint, tags in footprints:
        if (
            footprint.area > BALLAST_WIDTH**2
            or tags.get("render_min_height", 0) != 0
            or tags.get("building") not in (None, "yes", "train_station")
            or len(step_free.query(footprint, "intersects"))
        ):
            continue
        tracks_crossing = axes.query(footprint, "crosses")
        if len(tracks_crossing) != 1:
            continue
        touches = [
            sources[i] for i in ends.query(footprint.buffer(MARGIN_M), "intersects")
        ]
        if len({level for level, _ in touches}) < 2:
            continue
        heads.append(
            AccessHead(
                footprint,
                axes.geometries[tracks_crossing[0]],
                frozenset(way for _, way in touches),
            )
        )
    nearby = shapely.STRtree([head.footprint for head in heads])
    pairs = []
    for i, a in enumerate(heads):
        for j in nearby.query(a.footprint, "dwithin", SEARCH_REACH_M):
            b = heads[j]
            if (
                j > i
                and a.track != b.track
                and a.approaches & b.approaches
                and extent.covers(a.footprint.union(b.footprint).buffer(SEARCH_REACH_M))
            ):
                pairs.append((a, b))
                if len(pairs) > 1:
                    return ()
    if len(pairs) != 1:
        return ()
    return tuple(
        sorted(pairs[0], key=lambda head: tuple(head.footprint.centroid.coords[0]))
    )


def _surface_triangles(meshes, materials, bounds):
    xy = np.asarray(bounds)
    for material in materials:
        if material not in meshes:
            continue
        points, faces = (np.asarray(data) for data in meshes[material])
        if not len(faces):
            continue
        triangles = points[faces]
        projected = triangles[:, :, :2]
        in_window = (
            (projected.max(axis=1) >= xy[:2]) & (projected.min(axis=1) <= xy[2:])
        ).all(axis=1)
        yield triangles[in_window]


def _stair_slots(platforms, head, normal, blocked):
    centre = np.array(head.footprint.centroid.coords[0])
    # Orient the flight from the local track, independent of platform clipping.
    station = head.track.project(shapely.Point(centre))
    along = np.subtract(
        head.track.interpolate(station + FLIGHT_LENGTH_M / 2).coords[0],
        head.track.interpolate(max(0, station - FLIGHT_LENGTH_M / 2)).coords[0],
    )
    length = np.linalg.norm(along)
    if length == 0:
        return []
    along /= -length if along[1] < 0 else length
    across = along[::-1] * [-1, 1]
    candidates = []
    for platform in platforms:
        if not platform.footprint.dwithin(shapely.Point(centre), SEARCH_REACH_M):
            continue
        edge = shapely.union_all(platform.boarding_edges)
        walk = platform.footprint.difference(
            edge.buffer(PLATFORM_NOSING_WIDTH_M + PLATFORM_WARNING_WIDTH_M)
        )
        distances = np.arange(-SEARCH_REACH_M, SEARCH_REACH_M + 0.1, 0.75)
        places = (
            centre
            + distances[:, None, None] * along
            + distances[None, :, None] * across
        ).reshape(-1, 2)
        places = places[
            ((places - centre) @ normal > BALLAST_WIDTH)
            & shapely.intersects_xy(walk, *places.T)
        ]
        for position in sorted(places, key=lambda xy: np.linalg.norm(xy - centre)):
            ends = position + np.outer(
                [-FLIGHT_LENGTH_M / 2, FLIGHT_LENGTH_M / 2], along
            )
            axis = shapely.LineString(ends)
            area = axis.buffer(WALK_WIDTH_M / 2 + MARGIN_M, cap_style="flat")
            if not walk.covers(area) or blocked.intersects(area):
                continue
            if not any(
                walk.covers(
                    shapely.Polygon(
                        np.r_[
                            ends + side * across * (WALK_WIDTH_M / 2 + MARGIN_M),
                            ends[::-1]
                            + side
                            * across
                            * (WALK_WIDTH_M / 2 + MARGIN_M + BYPASS_WIDTH_M),
                        ]
                    )
                )
                for side in (-1, 1)
            ):
                continue
            candidates.append((position, platform, along))
            if len(candidates) == 4:
                return candidates
    return candidates


def _fit_trial(heads, slots, direction, ceiling, solid, extent):
    axes = [
        (p + along * side * FLIGHT_LENGTH_M / 2, p - along * side * FLIGHT_LENGTH_M / 2)
        for (p, _, along), side in zip(slots, direction, strict=True)
    ]
    low, high = np.asarray(axes).transpose(1, 0, 2)
    advance = (low - high) / FLIGHT_LENGTH_M
    landings = low + advance * LANDING_LENGTH_M
    axis = shapely.LineString((low[0], landings[0], landings[1], low[1]))
    route = route_sections(axis, WALK_WIDTH_M, spread_miters=True)
    if route is None:
        return None
    _, sections, _, footprint = route
    if (
        not extent.covers(footprint)
        or footprint.intersection(solid).area > PLAN_TOLERANCE_M2
        or not all(head.track.crosses(footprint) for head in heads)
    ):
        return None
    above = ceiling.index.query(footprint, "intersects")
    if (
        footprint.difference(shapely.union_all(ceiling.index.geometries[above])).area
        > PLAN_TOLERANCE_M2
    ):
        return None
    lowest = ceiling.minimum(footprint)
    if not np.isfinite(lowest):
        return None
    floor = lowest - HEADROOM_M - COVER_M
    stairs = []
    for i, (_, platform, _) in enumerate(slots):
        top = platform.heights(high[i][None])[0]
        stair = fit_stairway_with_rest(
            shapely.LineString((low[i], high[i])),
            WALK_WIDTH_M,
            floor,
            top,
            "station terrazzo",
            rest_depth=1.4,
            max_risers=18,
        )
        if stair is None or not platform.footprint.buffer(2e-6).covers(stair.footprint):
            return None
        stairs.append(stair)
    mouths = sections[[0, -1]]
    if not all(
        shapely.LineString(mouth).hausdorff_distance(
            shapely.LineString(stair.ports[0].edge)
        )
        <= 2e-6
        for mouth, stair in zip(mouths, stairs, strict=True)
    ):
        return None
    return PlatformUnderpass(
        heads,
        tuple(stairs),
        tuple(platform for _, platform, _ in slots),
        axis,
        footprint,
        (sections[:2], sections[-2:][::-1]),
        floor,
    )


def access_track_clearance(heads, meshes):
    """Keep the running lines only if the fitted beds cross both access sites."""
    bounds = (
        shapely.union_all([head.footprint for head in heads])
        .buffer(2 * SEARCH_REACH_M)
        .bounds
    )
    rail = tuple(_surface_triangles(meshes, ("rail ballast",), bounds))
    if not rail or not len(rail[0]):
        return None
    rail_area = shapely.union_all(shapely.polygons(rail[0][:, :, :2]), grid_size=1e-6)
    if not all(
        rail_area.buffer(2e-6).covers(head.track.intersection(head.footprint))
        for head in heads
    ):
        return None
    return rail_area, bounds


def fit_platform_underpass(
    heads, platforms, meshes, forms, extent, excluded, clearance
):
    rail_area, bounds = clearance
    ground = tuple(_surface_triangles(meshes, (*CUT_MATERIALS, "rail ballast"), bounds))
    ceiling = WallGround.from_triangles(np.concatenate(ground))
    solid = shapely.union_all([*excluded, *(form.polygon for form in forms)])
    blocked = solid.union(rail_area).buffer(MARGIN_M)
    centres = np.array([head.footprint.centroid.coords[0] for head in heads])
    edge = centres[1] - centres[0]
    if np.linalg.norm(edge) <= 1e-6:
        return None
    edge /= np.linalg.norm(edge)
    slots = [
        _stair_slots(platforms, head, normal, blocked)
        for head, normal in zip(heads, (-edge, edge), strict=True)
    ]
    if not all(slots):
        return None
    obstacles = tuple(
        _surface_triangles(
            meshes,
            ("bridge deck", "rail head", "rail sleeper", CHANNEL_BANK),
            bounds,
        )
    )
    for pair, direction in product(product(*slots), product((-1, 1), repeat=2)):
        plan = _fit_trial(heads, pair, direction, ceiling, solid, extent)
        if plan is None:
            continue
        if all(
            not cut.intersects_surface(
                triangles.reshape(-1, 3), np.arange(triangles.size // 3).reshape(-1, 3)
            )
            for cut, triangles in product(plan.cuts(), obstacles)
        ):
            return plan
    return None


def draw_platform_underpass(meshes, plan):
    cuts = tuple(plan.cuts())
    for material in CUT_MATERIALS:
        if material not in meshes:
            continue
        vertices, faces = meshes[material]
        for cut in cuts:
            vertices, faces = cut.subtract(vertices, faces)
        meshes[material] = vertices.tolist(), faces.tolist()
    mouths = tuple(edge for edge, _ in plan.portals)
    for material, vertices, faces in passage_surfaces(
        plan.footprint, plan.floor, HEADROOM_M, open_edges=mouths
    ):
        if material != "station passage ceiling":
            meshes.add(material, vertices, faces)
    slab(
        meshes,
        "bridge structural concrete",
        plan.footprint,
        lambda xy: np.full(len(xy), plan.floor + HEADROOM_M + COVER_M),
        COVER_M,
    )
    draw_tunnel_luminaires(meshes, plan.luminaires)
    lights = draw_platform_stairs(meshes, plan.stairs, plan.platforms, plan.floor)
    return replace(plan, stair_lights=lights)


def draw_platform_stairs(meshes, stairs, platforms, floor):
    for stair, platform in zip(stairs, platforms, strict=True):
        draw_suspended_stair(meshes, stair, MARGIN_M)
        guard_profile = np.r_[
            stair.heights[0],
            (stair.heights[:-1] + stair.heights[1:]) / 2,
            stair.heights[-1],
        ]
        for i in range(2):
            edge = stair.sections[:, i]
            pairs = np.arange(len(edge) - 1)[:, None] + [0, 1]
            high = np.c_[edge, platform.heights(edge)]
            # A continuous slope leaves daylight above the back of each tread.
            crests = high[pairs]
            treads = crests.copy()
            treads[:, :, 2] = stair.heights[:, None]
            wall_panels(meshes, treads, crests, reverse=i == 0)
            draw_retaining_edge_guards(
                meshes,
                edge,
                high[:, 2],
                guard_profile,
                stair.sections[:, 1 - i] - edge,
                shapely.Polygon(),
                compact=True,
            )
        back = stair.sections[0]
        draw_retaining_edge_guards(
            meshes,
            back,
            platform.heights(back),
            np.full(2, floor),
            stair.sections[1] - back,
            shapely.Polygon(),
            compact=True,
        )
    posts = []
    draw_stair_guards(
        meshes,
        stairs,
        (),
        tuple(
            shapely.LineString(port.edge) for stair in stairs for port in stair.ports
        ),
        compact=True,
        inset=0.12,
        post_seats=posts,
        post_spacing=PASSAGE_POST_SPACING_M,
    )
    lights = passage_stair_lights(posts)
    draw_station_luminaires(meshes, lights)
    return lights
