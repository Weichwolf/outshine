"""Join two fitted rail decks through a mapped elevated station."""

from dataclasses import dataclass, replace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.bridge_junctions import patch_mesh
from outshine.architecture.transport.bridges import slab
from outshine.architecture.transport.elevated_rail import (
    STATION_CLEARANCE,
    ElevatedRailDeck,
    deck_footprint,
    deck_groups,
    lower_corridors,
)
from outshine.architecture.transport.rail_approaches import RailFormation
from outshine.architecture.transport.rail_deck_supports import support_footprints
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    bake_rail_sleepers,
    build_rail_hardware,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
)
from outshine.architecture.transport.surface import close_surface
from outshine.architecture.transport.viaducts import SLAB_DEPTH, Viaduct
from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.terrain.ground_surface import terrain_triangles

from .rail_station import (
    MINIMUM_LINTEL,
    PLATFORM_REACH_M,
    StationHall,
)
from .surface_platforms import plan_surface_platforms, seat_platform_fronts

CONTACT_M = 2e-6
PROFILE_STEP_M = 1.5
MAXIMUM_BOARDING_EDGE_OFFSET_M = 0.15


@dataclass(frozen=True, slots=True)
class StationRailLink:
    approach: Viaduct
    bridge: ElevatedRailDeck
    tracks: tuple
    building: object
    hall: StationHall
    deck: Mesh
    footprint: shapely.Polygon
    ballast: Mesh
    supports: tuple
    height: object
    hardware: tuple


def _courses_between(approach, bridge, courses):
    for track in approach.tracks:
        for on_bridge in bridge.tracks:
            if track.recipe != bridge.track_recipe(on_bridge):
                continue
            for course in courses:
                for before in (track.axis, track.axis.reverse()):
                    a = shapely.Point(before.coords[-1])
                    if not course.dwithin(a, CONTACT_M):
                        continue
                    for after in (on_bridge, on_bridge.reverse()):
                        b = shapely.Point(after.coords[0])
                        if not course.dwithin(b, CONTACT_M):
                            continue
                        gap = substring(course, course.project(a), course.project(b))
                        if gap.geom_type != "LineString" or gap.length < BALLAST_WIDTH:
                            continue
                        if not (
                            np.subtract(before.coords[-1], before.coords[-2])
                            @ np.subtract(gap.coords[1], gap.coords[0])
                            > 0
                            and np.subtract(gap.coords[-1], gap.coords[-2])
                            @ np.subtract(after.coords[1], after.coords[0])
                            > 0
                        ):
                            continue
                        yield track.axis, on_bridge, before, gap, after, track.recipe


def _fit_link(approach, bridge, tracks, forms, platforms, corridors, terrain, water):
    gaps = tuple(track[3] for track in tracks)
    spine = max(gaps, key=lambda axis: axis.length)
    footprint = deck_footprint(gaps).difference(
        approach.footprint.union(bridge.footprint)
    )
    if (
        footprint.geom_type != "Polygon"
        or footprint.intersection(water).area > CONTACT_M
    ):
        return None
    touched = [
        form for form in forms if footprint.intersection(form.polygon).area > CONTACT_M
    ]
    if len(touched) != 1:
        return None
    (form,) = touched
    platforms = [
        platform
        for platform in platforms
        if platform.intersects(form.polygon)
        and platform.dwithin(footprint, PLATFORM_REACH_M)
    ]
    if form.station is not None or form.passages or not platforms:
        return None

    def height(xy):
        points = shapely.points(xy)
        left = shapely.distance(points, approach.footprint)
        right = shapely.distance(points, bridge.footprint)
        total = left + right
        t = np.divide(left, total, out=np.zeros_like(left), where=total > 0)
        blend = t * t * (3 - 2 * t)
        return approach.height(xy) * (1 - blend) + bridge.height(xy) * blend

    for track in gaps:
        distance = np.linspace(
            0, track.length, int(np.ceil(track.length / PROFILE_STEP_M)) + 1
        )
        xy = shapely.get_coordinates(shapely.line_interpolate_point(track, distance))
        step = np.diff(distance)
        grades = np.diff(height(xy)) / step
        if np.max(abs(grades)) > MAXIMUM_RAIL_GRADE or np.any(
            abs(np.diff(grades)) > MAXIMUM_GRADE_CHANGE * (step[1:] + step[:-1]) / 2
        ):
            return None
    lattice = np.asarray(spine.coords[0])
    floor = patch_mesh(footprint, height, lattice, PROFILE_STEP_M)
    occupied = []
    for corridor in corridors:
        area = footprint.intersection(corridor.area)
        if area.area <= CONTACT_M:
            continue
        xy, above, below = surface_overlay(floor, terrain, area)
        if (
            len(xy)
            and np.min(face_height(floor, above, xy) - face_height(terrain, below, xy))
            < corridor.clearance + SLAB_DEPTH
        ):
            return None
        occupied.append(corridor.pier_exclusion)
    supports = support_footprints(
        footprint, spine, shapely.union_all(occupied), shapely.Polygon(), gaps
    )
    if supports is None:
        return None
    low, high = np.min(floor.vertices[:, 2]), np.max(floor.vertices[:, 2])
    soffit = float(low - SLAB_DEPTH)
    ceiling = float(high + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + STATION_CLEARANCE)
    if soffit <= form.bottom or ceiling + MINIMUM_LINTEL >= form.top:
        return None
    hall = StationHall(footprint.buffer(CONTACT_M), shapely.Polygon(), soffit, ceiling)
    products = []
    running_axes = []
    for _, _, before, gap, after, recipe in tracks:
        run = shapely.remove_repeated_points(
            shapely.LineString([*before.coords, *gap.coords[1:-1], *after.coords]),
            tolerance=CONTACT_M,
        )
        running_axes.append(run)
        xy = shapely.get_coordinates(shapely.segmentize(run, PROFILE_STEP_M))
        hardware, _ = build_rail_hardware(xy, 0.0, recipe)
        if hardware is None:
            return None
        for material, mesh in (
            ("rail head", hardware.rails),
            ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
        ):
            vertices = mesh.vertices.copy()
            vertices[:, 2] += height(vertices[:, :2]) + BALLAST_DEPTH
            products.append((material, vertices, mesh.triangles))
    ballast = shapely.union_all(
        [
            axis.buffer(BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre")
            for axis in gaps
        ]
    ).intersection(footprint)
    bed = patch_mesh(
        ballast, lambda xy: height(xy) + BALLAST_DEPTH, lattice, PROFILE_STEP_M
    )
    candidate = seat_platform_fronts(platforms, gaps).intersection(form.polygon)
    if not candidate.is_empty:
        rail_space = shapely.union_all(
            shapely.buffer(
                running_axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
            )
        )
        fenced = (approach.footprint, bridge.footprint, rail_space)
        rail = RailFormation(
            ballast,
            np.asarray(spine.coords),
            SurfaceSampler(bed, xy_tolerance_m=CONTACT_M),
            running_axes=gaps,
        )
        enclosing = replace(hall, openings=hall.openings.union(candidate))
        fitted = plan_surface_platforms(
            candidate,
            (enclosing,),
            fenced,
            (rail,),
            form.polygon,
            edge_tolerance=MAXIMUM_BOARDING_EDGE_OFFSET_M,
        )
        if fitted:
            platform = shapely.union_all(
                [part.footprint for part in fitted], grid_size=1e-6
            )
            hall = replace(
                hall,
                openings=hall.openings.union(platform, grid_size=1e-6),
                platform=platform,
                fitted_platforms=fitted,
            )
    return StationRailLink(
        approach,
        bridge,
        tuple(row[:2] for row in tracks),
        form.polygon,
        hall,
        close_surface(floor, SLAB_DEPTH),
        footprint,
        close_surface(bed, BALLAST_DEPTH),
        supports[0],
        height,
        tuple(products),
    )


def plan_station_rail_links(
    source, extent, viaducts, bridges, forms, vertices, quads, water, engaged_tracks
):
    approaches = [
        deck
        for deck in viaducts
        if isinstance(deck, Viaduct)
        and deck.tracks
        and not deck.walks
        and not deck.carriageways
    ]
    bridges = [deck for deck in bridges if deck.arch is not None]
    platforms = [
        g
        for name, g, tags in source.features
        if name == "transportation"
        and tags.get("subclass") == "platform"
        and g.geom_type.endswith("Polygon")
        and not tags.get("brunnel")
        and tags.get("layer", 1) > 0
    ]
    if not approaches or not bridges or not platforms or not forms:
        return ()
    domain = shapely.union_all([extent, *(deck.footprint for deck in bridges)]).envelope
    inventory = deck_groups(source.viaduct_context, domain, water, allow_wet=True)
    corridors = tuple(lower_corridors(source.features, extent))
    terrain = Mesh(vertices, terrain_triangles(quads))
    links = []
    engaged_tracks = set(engaged_tracks)
    for bridge in bridges:
        courses = tuple(
            axis
            for _, mode, tracks, _, _ in inventory
            if mode == bridge.mode
            for axis in tracks
        )
        for approach in approaches:
            tracks = tuple(_courses_between(approach, bridge, courses))
            if not tracks or len(tracks) != len(bridge.tracks):
                continue
            before, after = ({track[i] for track in tracks} for i in (0, 1))
            if len(before) != len(tracks) or len(after) != len(tracks):
                continue
            claimed = before | after
            if claimed & engaged_tracks:
                continue
            fitted = _fit_link(
                approach, bridge, tracks, forms, platforms, corridors, terrain, water
            )
            if fitted is not None:
                links.append(fitted)
                engaged_tracks.update(claimed)
    return tuple(links)


def draw_station_rail_link(meshes, link, ground):
    meshes.add("bridge deck", link.deck.vertices, link.deck.triangles)
    meshes.add("rail ballast", link.ballast.vertices, link.ballast.triangles)
    for support in link.supports:
        xy = shapely.get_coordinates(support)
        top = link.height(xy).max() - SLAB_DEPTH
        depth = top - ground(xy).min()
        if depth > 0:
            slab(
                meshes,
                "bridge deck",
                support,
                lambda xy: link.height(xy) - SLAB_DEPTH,
                depth + 0.3,
            )
    for material, points, faces in link.hardware:
        meshes.add(material, points, faces)
