"""Assemble source geometry in local east/north/up metres for Blender."""

import itertools
from dataclasses import dataclass, replace
from functools import cache, partial
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.geometry import Point, box

from outshine.architecture.buildings.bridge_towers import (
    bridge_towers,
    draw_bridge_tower,
)
from outshine.architecture.buildings.building_colours import (
    FACADE_SURFACE,
    facade_colours,
    wall_material,
)
from outshine.architecture.buildings.building_envelope import (
    BuildingVolume,
    building_groups,
    building_neighbours,
    exposed_cap,
    exposed_wall,
)
from outshine.architecture.buildings.building_foundations import (
    SINK_M,
    BuildingFoundation,
    BuildingStamps,
    building_foundations,
)
from outshine.architecture.buildings.building_passages import (
    building_passages,
    vault_panels,
)
from outshine.architecture.buildings.building_roofs import plan_roofs
from outshine.architecture.buildings.covered_bridge_walks import (
    ROOF_DEPTH_M,
    covered_bridge_walks,
)
from outshine.architecture.buildings.covered_station_rails import (
    covered_station_rails,
    join_covered_rail_axes,
)
from outshine.architecture.buildings.entrances import (
    STREET_STOREY_M,
    frontages,
    has_street_storey,
    pave_entrances,
)
from outshine.architecture.buildings.facade import FacadeView, draw_facade
from outshine.architecture.buildings.platform_canopies import (
    draw_platform_canopies,
    platform_canopies,
)
from outshine.architecture.buildings.rail_station import (
    MINIMUM_LINTEL,
    StationHall,
    plan_station_halls,
    plan_surface_station_halls,
)
from outshine.architecture.buildings.station_concourses import plan_station_concourses
from outshine.architecture.buildings.station_walks import plan_station_walks
from outshine.architecture.buildings.street_facade import (
    draw_low_front,
    draw_street_storey,
)
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.buildings.surface_platforms import plan_surface_platforms
from outshine.architecture.mounted_indoor_routes import (
    draw_mounted_indoor_routes,
    plan_mounted_indoor_routes,
)
from outshine.architecture.transport.bridge_approach import earthwork_meshes
from outshine.architecture.transport.bridge_banks import (
    BANK_REACH_M,
    RAIL_BANK_REACH_M,
    TRANSPORT_MARGIN_M,
    BankSlope,
    approach_banks,
    bank_rim,
    bank_slopes,
)
from outshine.architecture.transport.bridge_contacts import bank_cuts
from outshine.architecture.transport.bridge_junctions import (
    clip_bank_junctions,
    crossing_features,
    junction_pavement,
)
from outshine.architecture.transport.bridge_passages import CLEARANCE_M, bridge_terrain
from outshine.architecture.transport.bridgehead_fit import (
    bridgehead_deck_limit,
    draw_bridgehead,
    plan_water_bridgeheads,
)
from outshine.architecture.transport.bridges import (
    draw_water_crossings,
    plan_water_crossings,
    slab,
)
from outshine.architecture.transport.buried_rail import plan_buried_rails
from outshine.architecture.transport.cable_stayed_bridges import draw_cable_stayed
from outshine.architecture.transport.construction_closures import (
    draw_construction_closures,
)
from outshine.architecture.transport.covered_waterways import (
    draw_covered_waterway,
    plan_covered_waterways,
)
from outshine.architecture.transport.cycleway_approaches import cycleway_approaches
from outshine.architecture.transport.deck_rail_tunnels import (
    DeckPortalSite,
    plan_deck_tunnels,
)
from outshine.architecture.transport.deck_road_forks import (
    draw_deck_road_fork,
    plan_deck_road_forks,
)
from outshine.architecture.transport.deck_road_tunnels import (
    draw_deck_road_tunnel,
    plan_deck_road_tunnels,
)
from outshine.architecture.transport.deck_walk_links import (
    DeckWalkLink,
    deck_walk_links,
)
from outshine.architecture.transport.elevated_rail import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    draw_elevated_rail,
    plan_elevated_rail,
)
from outshine.architecture.transport.fords import fit_fords, submerged_ford_surfaces
from outshine.architecture.transport.funicular import (
    draw_funicular,
    funicular_bridge_outline,
    funicular_clearance,
    funicular_owned_way,
    plan_funiculars,
)
from outshine.architecture.transport.level_crossings import plan_level_crossings
from outshine.architecture.transport.passage_guards import draw_passage_guards
from outshine.architecture.transport.passage_pavement import GroundSections
from outshine.architecture.transport.passage_trim import draw_passage_trim
from outshine.architecture.transport.pavement_paint import draw_projected_paint
from outshine.architecture.transport.pedestrian_overpasses import (
    draw_pedestrian_overpass,
    plan_pedestrian_overpasses,
)
from outshine.architecture.transport.pedestrian_tunnels import (
    draw_pedestrian_tunnel,
    plan_pedestrian_tunnels,
)
from outshine.architecture.transport.rail_approaches import plan_rail_approaches
from outshine.architecture.transport.rail_design import default_rail_design
from outshine.architecture.transport.rail_tunnels import (
    draw_rail_tunnel,
    plan_rail_tunnels,
    rail_tunnel_clearance,
)
from outshine.architecture.transport.road_bridge_networks import (
    draw_road_bridge_network,
    fit_road_deck_landings,
    plan_road_bridge_networks,
)
from outshine.architecture.transport.road_bridges import (
    BridgeGround,
    RoadBridge,
    draw_road_bridge,
    plan_road_bridges,
    unresolved_road_crossings,
)
from outshine.architecture.transport.road_tunnels import (
    draw_terrain_tunnel,
    plan_road_tunnels,
)
from outshine.architecture.transport.route_class import route_class
from outshine.architecture.transport.stacked_bridge_approaches import (
    stacked_approach_clearances,
)
from outshine.architecture.transport.stacked_bridge_feeders import (
    draw_water_bridge_feeder,
    fit_feeders_over_rails,
    fit_stacked_bridges,
    fit_water_bridge_feeders,
)
from outshine.architecture.transport.stair_branches import local_stair_branches
from outshine.architecture.transport.stair_guards import draw_stair_guards
from outshine.architecture.transport.stair_landings import local_landings
from outshine.architecture.transport.stairs import local_stairways
from outshine.architecture.transport.stepped_bridge_landings import (
    stepped_bridge_landings,
)
from outshine.architecture.transport.surface_rail import plan_surface_rail
from outshine.architecture.transport.suspension_bridges import draw_suspension
from outshine.architecture.transport.tram_rails import (
    TRAM_SURFACE_OFFSETS,
    draw_tram_rails,
    street_tram_surfaces,
)
from outshine.architecture.transport.tram_routes import tram_routes
from outshine.architecture.transport.viaduct_excavation import (
    excavation_wall_edges,
    pavement_excavation,
    viaduct_excavation,
)
from outshine.architecture.transport.viaduct_rail_landings import (
    plan_viaduct_rail_landings,
)
from outshine.architecture.transport.viaduct_road_landings import (
    fit_viaduct_road_landings,
)
from outshine.architecture.transport.viaduct_stairs import (
    draw_viaduct_stair,
    plan_viaduct_stairs,
)
from outshine.architecture.transport.viaducts import (
    Viaduct,
    carried_clearance,
    draw_viaduct,
)
from outshine.geometry.mesh_crop import crop_triangles
from outshine.materials.aeolian_sand import SAND_TRAIL_SHOULDER_M
from outshine.terrain.bank_cover import GrassBank, bank_soil, cover_bank
from outshine.terrain.forest_roadside import forest_road_contacts, shoulder_breaks
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    DIRT_ROAD_CENTRE_M,
    DIRT_ROAD_SHOULDER_M,
    MEADOW_MARGIN_M,
    MINERAL_TRAIL_SHOULDER_M,
    ROAD_WIDTH,
    ROUTE_MATERIALS,
    SIDEWALK_DUST_MARGIN_M,
    SOIL_MATERIALS,
    TRAIL_LITTER_REACH_M,
    TRAIL_SHOULDER_M,
    at_grade_routes,
    at_grade_width,
    carriageway_footprint,
    cut_terrain,
    forest_trail_edges,
    grassland_material,
    partition_ground,
    partition_triangles,
    polygons,
    replace_terrain_patch,
    shared_edges,
    sidewalk_terrain_edges,
    terrain_triangles,
)
from outshine.terrain.lattice import axes, lattice, terrain_height
from outshine.terrain.native_tracks import (
    SAND_RUT_WIDTHS,
    native_footpaths,
    native_tracks,
    sandy_tracks,
)
from outshine.terrain.open_trails import paired_trails, trail_shoulders
from outshine.terrain.wall_ground import WallGround
from outshine.water.shore_grade import SHORE_REACH_M, bridge_revetments, shore_grade
from outshine.water.water_bed import bed_contact_height
from outshine.water.water_surface import (
    clipped_water,
    maximum_water_height,
    water_bodies,
)


class Meshes(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.surface_blends = {}

    shore = None
    terrain_lattice = None
    bank_boundary = ()
    covered_walks = ()
    indoor_routes = ()
    pedestrian_tunnels = ()
    pedestrian_overpasses = ()
    surface_platforms = ()
    road_bridges = ()
    bridge_networks = ()
    deck_landings = (), {}
    landing_ground = None
    water_bridgeheads = ()
    water_bridge_feeders = ()
    road_crossing_gaps = ()
    viaduct_stairs = ()
    viaduct_rail_landings = ()
    ramp_rail_conflicts = ()
    covered_waterways = ()
    rail_tunnels = ()
    deck_road_tunnels = ()
    deck_road_forks = ()
    buried_rails = ()
    funiculars = ()
    fords = ()
    rail_deck_hardware = frozenset()
    trail_litter_edges = None
    trail_shoulders = None
    paired_trails = ()
    forest_road_contacts = None
    sidewalk_terrain_edges = None
    mineral_trail_edges = None
    dirt_road_edges = None
    road_footprint = None
    native_tracks = None
    sandy_tracks = None
    native_footpaths = None
    meadow_woodland_edges = None
    skylight_foliage = None
    grass_bank = None

    def add(self, name, vertices, faces):
        points, triangles = self.setdefault(name, ([], []))
        triangles.extend((np.asarray(faces) + len(points)).tolist())
        points.extend(np.asarray(vertices).tolist())


def cap(meshes, name, polygon, elevation, *, underside=False):
    triangles = shapely.orient_polygons(
        shapely.get_parts(shapely.constrained_delaunay_triangles(polygon))
    )
    if not len(triangles):
        return
    xy = np.array([t.exterior.coords[:3] for t in triangles]).reshape(-1, 2)
    z = np.broadcast_to(elevation(xy), len(xy))
    faces = np.arange(len(xy)).reshape(-1, 3)
    meshes.add(name, np.column_stack((xy, z)), faces[:, ::-1] if underside else faces)


@dataclass(frozen=True)
class BuildingForm:
    polygon: shapely.Polygon
    bottom: float
    top: float
    foundation: BuildingFoundation | None
    passages: tuple
    wall: str
    minimum_height: float
    corridor: shapely.Polygon
    piers: tuple
    soffit: float
    group: int | None
    station: StationHall | None = None

    def volumes(self, top):
        foot = self.foundation.sole_m if self.foundation else self.bottom
        if self.station is not None:
            hall = self.station
            return [
                *(
                    []
                    if hall.at_grade
                    else [BuildingVolume(self.polygon, foot, hall.floor)]
                ),
                *(
                    BuildingVolume(
                        pier, foot if hall.at_grade else hall.floor, hall.ceiling
                    )
                    for pier in polygons(hall.solid_below(self.polygon))
                ),
                BuildingVolume(self.polygon, hall.upper_ceiling or hall.ceiling, top),
            ]
        if self.passages:
            return [
                *(BuildingVolume(pier, foot, self.soffit) for pier in self.piers),
                BuildingVolume(self.polygon, self.soffit, top),
            ]
        return [BuildingVolume(self.polygon, foot, top)]


def building_form(polygon, floor, roof, source, foundation, passages, wall, group):
    base = (
        foundation.seat_m
        if foundation
        else float(source.height(np.asarray(polygon.representative_point().coords))[0])
    )
    corridor = shapely.union_all([item.corridor for item in passages])
    piers = tuple(polygons(polygon.difference(corridor))) if passages else ()
    soffit = max((item.crown_m for item in passages), default=base + floor)
    return BuildingForm(
        polygon,
        base + floor,
        base + roof,
        foundation,
        tuple(passages),
        wall,
        floor,
        corridor,
        piers,
        soffit,
        group,
    )


def building(
    meshes,
    form,
    wall_top,
    grade,
    facade_view,
    neighbours,
    front=None,
    wall_ground=None,
    *,
    rail_enclosure=False,
):
    if wall_top == form.top:
        for roof in polygons(exposed_cap(form.polygon, form.top, neighbours)):
            cap(meshes, "roof", roof, lambda xy: form.top)
    if form.minimum_height > 0:
        for underside in polygons(
            exposed_cap(form.polygon, form.bottom, neighbours, underside=True)
        ):
            cap(meshes, form.wall, underside, lambda xy: form.bottom, underside=True)
    passages = form.passages
    if form.station is not None:
        station_envelope(meshes, form, facade_view, neighbours, front, wall_ground)
    elif passages:
        passage_ceilings(
            meshes, form.polygon, passages, form.corridor, form.soffit, grade, form.wall
        )
        for pier in form.piers:
            building_walls(
                meshes,
                pier,
                form.bottom,
                form.soffit,
                facade_view,
                neighbours,
                form.foundation,
                bays=False,
                wall=form.wall,
            )
        building_walls(
            meshes,
            form.polygon,
            form.soffit,
            form.top,
            facade_view,
            neighbours,
            wall_ground=wall_ground,
            wall=form.wall,
        )
    else:
        building_walls(
            meshes,
            form.polygon,
            form.bottom,
            wall_top,
            facade_view,
            neighbours,
            form.foundation,
            grounded=form.minimum_height == 0,
            bays=not rail_enclosure,
            wall=form.wall,
            front=front,
            street=has_street_storey(form) and wall_top - form.bottom > STREET_STOREY_M,
            wall_ground=wall_ground,
        )


def station_envelope(meshes, form, view, neighbours, front, wall_ground):
    hall = form.station
    if not hall.at_grade:
        building_walls(
            meshes,
            form.polygon,
            form.bottom,
            hall.floor,
            view,
            neighbours,
            form.foundation,
            grounded=form.minimum_height == 0,
            wall=form.wall,
            front=front,
            street=has_street_storey(form)
            and hall.floor - form.bottom > STREET_STOREY_M,
            wall_ground=wall_ground,
        )
    for pier in polygons(hall.solid_below(form.polygon)):
        building_walls(
            meshes,
            pier,
            hall.floor,
            hall.ceiling,
            view,
            neighbours,
            form.foundation if hall.at_grade else None,
            bays=False,
            wall=form.wall,
        )
    building_walls(
        meshes,
        form.polygon,
        hall.ceiling,
        form.top,
        view,
        neighbours,
        bays=False,
        wall=form.wall,
    )
    lower_openings = form.polygon.intersection(hall.openings, grid_size=1e-6)
    if hall.concourse is not None:
        cuts = shapely.union_all([hall.concourse, hall.stairwells], grid_size=1e-6)
        lower_openings = lower_openings.difference(cuts, grid_size=1e-6)
        cap(
            meshes,
            "bridge deck",
            form.polygon,
            lambda xy: hall.upper_ceiling,
            underside=True,
        )
    for opening in polygons(lower_openings):
        if not hall.at_grade:
            cap(meshes, "bridge deck", opening, lambda xy: hall.floor)
        cap(meshes, "bridge deck", opening, lambda xy: hall.ceiling, underside=True)
    if hall.at_grade:
        return
    for bed in polygons(hall.ballast):
        slab(
            meshes,
            "rail ballast",
            bed,
            lambda xy: np.full(len(xy), hall.floor + BALLAST_DEPTH),
            BALLAST_DEPTH,
        )
    if hall.platform is not None:
        for platform in polygons(hall.platform):
            slab(
                meshes,
                "paving",
                platform,
                lambda xy: np.full(len(xy), hall.platform_top),
                hall.platform_top - hall.floor,
            )


def passage_ceilings(meshes, polygon, passages, corridor, storey_top, grade, wall):
    if sum(item.corridor.area for item in passages) - corridor.area > 1e-6:
        for cut in polygons(polygon.intersection(corridor)):
            cap(meshes, "wall", cut, lambda xy: storey_top, underside=True)
        return
    for item in passages:
        cut = polygon.intersection(item.corridor)
        panels = list(vault_panels(item, cut, item.crown_m))
        if panels:
            draw_passage_trim(meshes, polygon, item, grade)
        if not panels:
            for patch in polygons(cut):
                passage_ceiling(
                    meshes,
                    patch,
                    polygon.boundary,
                    storey_top,
                    lambda xy, z=item.crown_m: np.full(xy.shape[:-1], z),
                    wall,
                )
        for piece, normal, low, offset, slope in panels:

            def elevation(xy, low=low, normal=normal, offset=offset, slope=slope):
                return low + (xy @ normal - offset) * slope

            for panel in polygons(piece):
                passage_ceiling(
                    meshes, panel, polygon.boundary, storey_top, elevation, wall
                )


def passage_ceiling(meshes, panel, boundary, storey_top, elevation, wall):
    cap(meshes, "wall", panel, elevation, underside=True)
    for ring in [panel.exterior, *panel.interiors]:
        xy = np.asarray(ring.coords)
        top = np.column_stack((xy, np.full(len(xy), storey_top)))
        edges = boundary_edges(np.stack((top[:-1], top[1:]), axis=1), boundary)
        vertical_faces(meshes, wall, edges, elevation(edges[:, :, :2]))


def building_walls(
    meshes,
    polygon,
    bottom,
    top,
    view,
    neighbours,
    foundation=None,
    *,
    grounded=False,
    bays=True,
    wall,
    front=None,
    street=False,
    wall_ground=None,
):
    for ring_index, ring in enumerate([polygon.exterior, *polygon.interiors]):
        corners = np.asarray(ring.coords)
        if foundation and not neighbours:
            support = np.column_stack((corners, np.full(len(corners), bottom)))
            edges = np.stack((support[:-1], support[1:]), axis=1)
            vertical_faces(meshes, "foundation", edges, foundation.sole_m)
        for side, (a, b) in enumerate(itertools.pairwise(corners)):
            if foundation and neighbours:
                sole = foundation.sole_m
                draw_facade(
                    meshes,
                    a,
                    b,
                    sole,
                    bottom,
                    view,
                    grounded=False,
                    bays=False,
                    wall="foundation",
                    exposed=exposed_wall(a, b, sole, bottom, neighbours),
                )
            entry = (
                front
                if front is not None and ring_index == 0 and side == front.side
                else None
            )
            buried = (
                wall_ground.buried(a, b, bottom, top)
                if bays and wall_ground is not None
                else None
            )
            if entry is not None and entry.low:
                draw_low_front(meshes, a, b, bottom, top, wall, view, entry, buried)
                continue
            floor_top = bottom + STREET_STOREY_M if street else bottom
            if street:
                draw_street_storey(
                    meshes,
                    a,
                    b,
                    bottom,
                    floor_top,
                    wall,
                    view,
                    exposed_wall(a, b, bottom, floor_top, neighbours),
                    entry,
                    buried,
                )
            draw_facade(
                meshes,
                a,
                b,
                floor_top,
                top,
                view,
                grounded=grounded and not street,
                bays=bays and (front is None or not front.low),
                wall=wall,
                exposed=exposed_wall(a, b, floor_top, top, neighbours),
                buried=buried,
            )


def terrain_grid(source, radius):
    axis = np.linspace(-radius, radius, 65)
    return lattice(axis, axis, source.height)


def _terrain_overlap(wider, local):
    east, north = axes(wider)
    x, y = axes(local)
    column = np.searchsorted(east, x)
    row = np.searchsorted(north, y)
    if (
        column[-1] >= len(east)
        or row[-1] >= len(north)
        or not np.array_equal(east[column], x)
        or not np.array_equal(north[row], y)
    ):
        return None
    return (row[:, None] * len(east) + column).ravel()


def boundary_edges(edges, boundary):
    xy = edges[:, :, :2]
    shapely.prepare(boundary)
    midpoint = shapely.dwithin(boundary, shapely.points(xy.mean(axis=1)), 1e-6)
    endpoints = shapely.dwithin(
        boundary, shapely.points(xy[midpoint].reshape(-1, 2)), 1e-6
    ).reshape(-1, 2)
    return edges[midpoint][endpoints.all(axis=1)]


def vertical_faces(meshes, name, edges, heights):
    if len(edges):
        other = edges.copy()
        other[:, :, 2] = heights
        open_ends = other[:, :, 2] != edges[:, :, 2]
        if not open_ends.any():
            return
        walls = np.concatenate((edges, other), axis=1).reshape(-1, 3)
        faces = np.arange(len(edges))[:, None] * 4 + [0, 2, 1, 1, 2, 3]
        meshes.add(name, walls, faces.reshape(-1, 3)[open_ends.ravel()])


def staircase_risers(meshes, stairs):
    for stair in stairs:
        changes = np.flatnonzero(np.diff(stair.heights))
        edges = shapely.intersection(stair.treads[changes], stair.treads[changes + 1])
        for i, edge in zip(changes, edges, strict=True):
            xy = shapely.get_coordinates(edge)
            if len(xy) == 2:
                face = np.column_stack((xy, np.full(2, stair.heights[i])))
                vertical_faces(meshes, "sidewalk", face[None], stair.heights[i + 1])


def retained_wall_edges(body, source, edges):
    if body.control is None or body.control.retaining_limits_m is None:
        return np.zeros(len(edges), dtype=bool)
    strength, _ = body.control.retaining_profile(source, edges[:, :, :2].mean(axis=1))
    return strength > 0.02


def dry_shore_edges(shore, vertices, faces):
    triangles = vertices[faces]
    a, b, c = triangles[:, :, :2].transpose(1, 0, 2)
    u, v = b - a, c - a
    up = u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0] > 1e-12
    sides = triangles[up][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
    return shore.shoreline_edges(sides)


def shore_walls(meshes, material, source, shore, banks=None, *, dry_banks=None):
    banks = shore.shoreline_edges(banks) if dry_banks is None else dry_banks
    if not len(banks):
        return
    for body, contact in zip(shore.bodies, shore.contacts, strict=True):
        top = boundary_edges(banks, contact)
        if not len(top):
            continue
        if dry_banks is None:
            top = shore.deform(source, top[:, ::-1].reshape(-1, 3)).reshape(-1, 2, 3)
        level = body.heights(source, top[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        exposed = (top[:, :, 2] > level + 0.005).any(axis=1)
        top, level = top[exposed], level[exposed] - 0.005
        retained = retained_wall_edges(body, source, top) | shore.revetment_edges(top)
        top, level = clip_wall_to_water(top, level)
        vertical_faces(meshes, material, top[~retained], level[~retained])
        vertical_faces(meshes, "retaining wall", top[retained], level[retained])


def clip_wall_to_water(top, level):
    rise = top[:, :, 2] - level
    rows, bank = np.nonzero(rise < 0)
    other = 1 - bank
    fraction = -rise[rows, bank] / (rise[rows, other] - rise[rows, bank])
    top[rows, bank] += fraction[:, None] * (top[rows, other] - top[rows, bank])
    level[rows, bank] = top[rows, bank, 2]
    return top, level


def compound_ground(vertices, quads, junctions, footprint):
    if not junctions:
        return vertices, terrain_triangles(quads)
    points, faces = [], []
    offset = 0
    parts = partition_ground(
        vertices,
        quads,
        np.zeros(len(quads), dtype=int),
        {0: "land", 1: "junction"},
        {1: footprint},
    )
    for name, xyz, indices in parts:
        if name == "land":
            used, inverse = np.unique(indices, return_inverse=True)
            points.append(xyz[used])
            faces.append(offset + inverse.reshape(-1, 3))
            offset += len(used)
    for junction in junctions:
        points.append(junction.mesh.vertices)
        faces.append(offset + junction.mesh.triangles)
        offset += len(junction.mesh.vertices)
    return np.concatenate(points), np.concatenate(faces)


def bank_protection(source, extent, bodies, openings, roads, crossings, fixtures):
    interest = openings.buffer(BANK_REACH_M + TRANSPORT_MARGIN_M).intersection(extent)
    shapely.prepare(interest)
    buildings = [
        shapely.make_valid(geom).intersection(interest)
        for layer, geom, _ in source.features
        if layer == "building" and interest.intersects(geom)
    ]
    decks = shapely.union_all([crossing.footprint for crossing in crossings])
    tracks = [
        geom.intersection(interest).buffer(1.2, cap_style="flat").difference(decks)
        for layer, geom, tags in source.features
        if layer == "transportation"
        and tags.get("class") in {"rail", "transit"}
        and not tags.get("brunnel")
        and tags.get("layer", 0) == 0
        and interest.intersects(geom)
    ]
    land_routes = carriageway_footprint(roads).difference(decks)
    paths = shapely.union_all(
        [shape for name, shape in roads.items() if name not in CARRIAGEWAY_MATERIALS]
    ).difference(openings.buffer(0.4))
    occupied = shapely.union_all(
        [
            land_routes.intersection(interest),
            paths.intersection(interest),
            *buildings,
            *tracks,
            *(fixture.footprint.intersection(interest) for fixture in fixtures),
        ]
    )
    return occupied.buffer(TRANSPORT_MARGIN_M).union(bodies)


def ground_cover(
    meshes, features, extent, footprints, names, path, breaks, *, woodland_prior=None
):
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
    meadow, grass, woodland = cover.values()
    if not woodland.is_empty and not (path.is_empty and meadow.is_empty):
        forest = woodland.difference(meadow.union(grass))
        if forest.is_empty:
            return cover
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
                meshes.trail_litter_edges = edges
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
                meshes.meadow_woodland_edges = edges
                breaks.append(
                    edges.buffer(MEADOW_MARGIN_M, quad_segs=4).boundary.intersection(
                        meadow
                    )
                )
    return cover


def draw_bank_cover(meshes, banks, cover):
    grass, triangles = meshes.get("grass", ((), ()))
    first = len(grass)
    start = len(triangles)
    exposure = []
    for bank in banks:
        if bank.surface is None:
            continue
        for material, vertices, faces in cover_bank(bank, cover):
            if material == "grass":
                exposure.append(bank_soil(bank, vertices, faces))
            meshes.add(material, vertices, faces)
    if exposure:
        meshes.grass_bank = GrassBank(
            slice(start, len(meshes["grass"][1])), first, np.concatenate(exposure)
        )


def _fit_deck_landings(
    meshes,
    source,
    decks,
    extent,
    vertices,
    quads,
    water,
    structures,
    cuts,
    junction_area,
    reservations,
):
    if not any(deck.stack_spacing and deck.prescribed_profile for deck in decks):
        return (), {}
    local = BridgeGround(source, vertices, quads)
    terrain = getattr(source, "road_terrain", None)

    def ground_for(area):
        if local.extent.covers(area):
            return local
        reach = max(abs(value) for value in area.bounds) + 3.0
        wider = None if terrain is None else terrain.grid(reach)
        if wider is None:
            return None
        xy, faces = wider
        overlap = _terrain_overlap(xy, vertices)
        if overlap is None:
            return None
        xy[overlap, 2] = vertices[:, 2]
        return BridgeGround(source, xy, faces)

    tunnels = (
        *meshes.rail_tunnels,
        *meshes.deck_road_tunnels,
        *(arm for fork in meshes.deck_road_forks for arm in fork.arms),
    )
    occupied = (
        water,
        *structures,
        *(deck.footprint for deck in decks),
        *(deck.footprint for deck in (*meshes.road_bridges, *meshes.bridge_networks)),
    )
    protected = (
        *occupied,
        cuts,
        junction_area,
        *reservations,
        *(tunnel.bore.footprint for tunnel in tunnels),
        *(fork.footprint for fork in meshes.deck_road_forks),
    )
    result, revisions, fitted = fit_road_deck_landings(
        source,
        decks,
        ground_for,
        extent,
        occupied,
        protected,
        tunnels,
        approach_floors=tuple(
            (fork.floor, fork.footprint, 4.65) for fork in meshes.deck_road_forks
        ),
    )
    if fitted is not None and fitted.patch is not None:
        meshes.landing_ground = fitted
    elif fitted is not None:
        overlap = _terrain_overlap(fitted.vertices, vertices)
        if overlap is None:
            raise ValueError("Graded landings must share the terrain lattice")
        vertices[:, 2] = fitted.vertices[overlap, 2]
    return result, revisions


def ground_surfaces(
    meshes,
    source,
    extent,
    bodies,
    vertices,
    quads,
    approaches=(),
    crossings=(),
    *,
    water=(),
    water_plan=(),
    deck_limits=None,
    foundations=(),
    covered_walks=(),
    bridge_walks=(),
    track_wall_ground=False,
    structures=(),
    building_volumes=(),
    surface_stations=None,
    surface_rail_routes=None,
    canopy_rails=(),
    rail_enclosures=None,
    viaducts=(),
    blend_mineral_trails=False,
    blend_open_trails=False,
    blend_dune_trails=False,
    native_dirt=False,
    native_trails=False,
    dryland_tracks=False,
    trail_track_observations=(),
    sand_area=None,
    substrate_breaks=(),
    woodland_prior=None,
):
    surface_stations = surface_stations or {}
    transport = [(g, p) for layer, g, p in source.features if layer == "transportation"]
    paved = [
        *transport,
        *getattr(source, "ground_tile_joins", ()),
        *((p.corridor, p.properties) for p in covered_walks),
    ]
    height = lambda points: terrain_height(vertices, points)
    elevated_stairs = tuple(
        stair for bridge in meshes.pedestrian_overpasses for stair in bridge.stairs
    )
    carried_stairs = {
        path for bridge in meshes.pedestrian_overpasses for path in bridge.flights
    }
    roads = at_grade_routes(paved, extent, replaced_paths=carried_stairs)
    meshes.viaduct_stairs = plan_viaduct_stairs(
        source.features,
        [deck for deck in viaducts if isinstance(deck, Viaduct)],
        extent,
        shapely.union_all([*structures, *(a.footprint for a in approaches)]),
        bodies,
        carriageway_footprint(roads),
        height,
    )
    carried_stairs.update(access.source for access in meshes.viaduct_stairs)
    if meshes.viaduct_stairs:
        roads = at_grade_routes(paved, extent, replaced_paths=carried_stairs)
    elevated_stairs += tuple(access.flight for access in meshes.viaduct_stairs)
    stairs = [
        *elevated_stairs,
        *local_stairways(
            source.features, extent, bodies, height, carried=carried_stairs
        ),
    ]
    branches, aprons, replaced_paths = local_stair_branches(
        source.features,
        stairs,
        extent,
        bodies.union(carriageway_footprint(roads)),
        height,
    )
    stairs.extend(branches)
    replaced_paths.update(carried_stairs)
    original = crossings
    floors = [(footprint, body) for body, footprint in water]
    while True:
        crossings, junctions, joined_spans, passages = bridge_terrain(
            source,
            original,
            extent,
            bodies,
            roads,
            vertices,
            quads,
            height,
            stairs,
            floors,
        )
        joined = {id(span) for span in joined_spans}
        supported = [
            old
            for old, fitted in zip(original, crossings, strict=True)
            if not old.requires_bank_fit or id(fitted.span) in joined
        ]
        if len(supported) == len(original):
            break
        original = supported
    if crossings and (
        getattr(source, "road_bridge_feeders", None) is not None
        or getattr(source, "shared_bridge_feeders", None) is not None
    ):
        crossings, meshes.water_bridge_feeders = fit_water_bridge_feeders(
            source,
            crossings,
            vertices,
            quads,
            shapely.union_all(
                [
                    *(body.footprint for body in water_plan),
                    *(deck.footprint for deck in (*crossings, *viaducts)),
                ]
            ),
            building_volumes=building_volumes,
            ground_reservations=shapely.union_all(
                [
                    *(patch.footprint for patch in junctions),
                    *(
                        apron.footprint
                        for deck in meshes.bridge_networks
                        for apron in deck.aprons
                    ),
                    *(head.terrain.footprint for head in meshes.water_bridgeheads),
                    *(stair.footprint for stair in stairs),
                ]
            ),
        )
        junctions.extend(
            clip_bank_junctions(
                (
                    feeder.walk_landing
                    for feeder in meshes.water_bridge_feeders
                    if feeder.walk_landing is not None
                ),
                extent,
            )
        )
    junctions.extend(
        clip_bank_junctions(
            (apron for deck in meshes.bridge_networks for apron in deck.aprons), extent
        )
    )
    head_terrain = tuple(
        clip_bank_junctions((head.terrain for head in meshes.water_bridgeheads), extent)
    )
    if head_terrain:
        replaced = shapely.union_all([patch.footprint for patch in head_terrain])
        junctions = [
            *clip_bank_junctions(junctions, extent.difference(replaced)),
            *head_terrain,
        ]
    meshes.fords = (
        tuple(
            fit_fords(
                source,
                extent,
                tuple({id(body): body for body, _ in water}.values()),
                GroundSections(vertices, quads, height, junctions),
                shapely.union_all(
                    [
                        *structures,
                        *(
                            item.footprint
                            for item in (*junctions, *crossings, *passages)
                        ),
                    ]
                ),
            )
        )
        if water and any(tags.get("brunnel") == "ford" for _, tags in transport)
        else ()
    )
    junctions.extend(ford.ground for ford in meshes.fords)
    meshes.bank_boundary = tuple(
        patch.mesh for patch in junctions if patch.footprint.intersects(extent.boundary)
    )
    openings = shapely.union_all([passage.footprint for passage in passages])
    junction_area = shapely.union_all([j.footprint for j in junctions])
    approaches = [
        a
        for a in approaches
        if not any(
            a.span is old.span and any(new.span is span for span in joined_spans)
            for old, new in zip(original, crossings, strict=True)
        )
    ]
    if replaced_paths:
        roads = at_grade_routes(paved, extent, replaced_paths=replaced_paths)
    routes = tram_routes(
        crossing_features(source.features, crossings),
        [c for c in crossings if any(c.span is span for span in joined_spans)],
    )
    track_paving = shapely.union_all(
        [line.buffer(1.05, cap_style="flat") for _, line in routes]
    )
    protected = (
        shapely.union_all(
            [
                bodies,
                carriageway_footprint(roads),
                track_paving,
                openings,
                *(c.footprint for c in crossings),
                *(item.footprint for item in [*aprons, *approaches]),
            ]
        )
        if stairs and joined_spans
        else shapely.Polygon()
    )
    links = deck_walk_links(
        transport,
        stairs,
        [c for c in crossings if any(c.span is span for span in joined_spans)],
        protected,
        vertices,
        quads,
        height,
        junctions,
    )
    if links:
        replaced_paths.update(link.source for link in links)
        roads = at_grade_routes(paved, extent, replaced_paths=replaced_paths)
    landings, joined_edges = local_landings(
        source.features,
        stairs,
        extent,
        bodies,
        height,
        reserved=shapely.union_all([link.footprint for link in links])
        if links
        else None,
        shared_walk=shapely.union_all(
            [
                f.walk_landing.walkway
                for f in meshes.water_bridge_feeders
                if f.walk_landing is not None
            ]
        ),
    )

    @cache
    def bridge_ground():
        patches = junctions
        if meshes.landing_ground is not None:
            patches = (*patches, meshes.landing_ground.patch)
        return GroundSections(vertices, quads, height, patches)

    cycleways = list(
        cycleway_approaches(
            source.features,
            crossings,
            bridge_ground,
            extent,
            shapely.union_all(
                [
                    bodies,
                    openings,
                    carriageway_footprint(roads),
                    *structures,
                    *(
                        item.footprint
                        for item in [*approaches, *links, *landings, *aprons]
                    ),
                ]
            ),
            stairs,
            water=bodies,
        )
    )
    stair_recesses = {}
    for landing in cycleways:
        if landing.recess is not None:
            stair_recesses.setdefault(id(landing.span), []).append(landing.recess)
        for index, stair, link in landing.stairs:
            stairs[index] = stair
            links.append(link)
        for footway in landing.footways:
            links.extend(footway.links)
            if footway.stair is not None:
                stairs.append(footway.stair)
    if stair_recesses:
        crossings = [
            replace(c, stair_recess=shapely.union_all(stair_recesses[id(c.span)]))
            if id(c.span) in stair_recesses
            else c
            for c in crossings
        ]
    lower_cycleways = [path for landing in cycleways for path in landing.lower_paths]
    carried = junction_pavement(transport, crossings, junctions, joined_spans, roads)
    if routes:
        pavement = track_paving.intersection(junction_area, grid_size=1e-6)
        roads["road"] = roads["road"].union(pavement, grid_size=1e-6)
        roads["unpaved road"] = roads["unpaved road"].difference(pavement)
    bank_grades = []
    if passages:
        bank_grades = bank_slopes(
            passages,
            bodies,
            bank_protection(
                source,
                extent,
                bodies,
                openings,
                roads,
                crossings,
                [*stairs, *landings, *aprons, *approaches, *links],
            ),
            extent,
        )
    names = dict(enumerate(("ground", "water", *ROUTE_MATERIALS)))
    first_stair = len(names)
    access_aprons = tuple(
        piece for access in meshes.viaduct_stairs for piece in access.apron
    )
    ramp_landings = stepped_bridge_landings(
        crossings,
        roads,
        extent,
        height,
        itertools.chain(
            (bodies, track_paving, openings),
            (roads[name] for name in CARRIAGEWAY_MATERIALS),
            structures,
            (
                work.footprint
                for work in (
                    *stairs,
                    *links,
                    *landings,
                    *aprons,
                    *approaches,
                    *access_aprons,
                    *junctions,
                )
            ),
        ),
    )
    earthworks = (
        [(passage, passage.route.material) for passage in passages]
        + [(walk.floor, walk.floor.route.material) for walk in bridge_walks]
        + [(landing.path, landing.path.route.material) for landing in cycleways]
        + [(path, path.route.material) for path in lower_cycleways]
        + [(link, link.material) for link in links]
        + [
            (landing, landing.material)
            for landing in [*landings, *aprons, *access_aprons, *ramp_landings]
        ]
        + [(a, "road") for a in approaches if a.footprint.intersects(extent)]
        + [(slope, "ground") for slope in bank_grades]
        + [
            (cut, "ground")
            for cut in bank_cuts(
                vertices,
                quads,
                crossings,
                extent,
                joined_ground=junction_area.buffer(2e-6) if junctions else None,
                approaches=approaches,
                deck_limits=deck_limits,
            )
        ]
    )
    reserved_decks = shapely.union_all(
        [
            *(
                deck.lower_reservation
                if isinstance(deck, (Viaduct, RoadBridge))
                else deck.footprint
                for deck in viaducts
            ),
            *(deck.footprint for deck in crossings),
            *(
                pier
                for deck in meshes.pedestrian_overpasses
                for _, pier in deck.supports
            ),
        ]
    )
    tunnels = plan_road_tunnels(
        source.features,
        extent,
        structures,
        bodies,
        [
            reserved_decks,
            junction_area,
            track_paving,
            *(item.footprint for item, _ in earthworks),
            *(stair.footprint for stair in stairs),
        ],
        vertices,
        quads,
        height,
        portal_approaches=getattr(source, "road_tunnel_approaches", None),
    )
    if tunnels:
        road_widths = {
            line: width for tunnel in tunnels for line, width in tunnel.road_widths
        }
        if road_widths:
            roads = at_grade_routes(
                paved, extent, replaced_paths=replaced_paths, road_widths=road_widths
            )
            if routes:
                roads["road"] = roads["road"].union(pavement, grid_size=1e-6)
                roads["unpaved road"] = roads["unpaved road"].difference(pavement)
        for tunnel in tunnels:
            if tunnel.lift is not None:
                vertices[tunnel.lift.vertices, 2] += tunnel.lift.displacement
    graph = getattr(source, "transport_graph", None)
    if graph is not None:
        occupied = shapely.union_all(
            [
                bodies,
                reserved_decks,
                junction_area,
                track_paving,
                openings,
                *(item.footprint for item, _ in earthworks),
                *(stair.footprint for stair in stairs),
                *(tunnel.footprint for tunnel in tunnels),
            ]
        )
        meshes.pedestrian_tunnels = plan_pedestrian_tunnels(
            graph,
            source.metric,
            source.features,
            extent,
            structures,
            occupied,
            vertices,
            quads,
            height,
            vaults=getattr(source, "masonry_vaults", None),
        )
    for passage in meshes.pedestrian_tunnels:
        if (bridge := passage.bridge) is not None:
            roads[bridge.material] = roads[bridge.material].union(
                bridge.footprint, grid_size=1e-6
            )
    upper_landings = [
        landing
        for passage in meshes.pedestrian_tunnels
        if passage.vault is not None
        for landing in passage.vault.landings
    ]
    if upper_landings:
        junctions.extend(upper_landings)
        junction_area = shapely.union_all(
            [junction_area, *(landing.footprint for landing in upper_landings)]
        )
        bridge_ground.cache_clear()
    cuts = shapely.union_all(
        [
            *(tunnel.openings for tunnel in (*tunnels, *meshes.pedestrian_tunnels)),
            *(route.cuts for route in meshes.funiculars),
        ]
    )
    if not cuts.is_empty:
        openings = openings.union(cuts)
        reserved_decks = reserved_decks.union(cuts)
    rail_features = source.features
    if meshes.funiculars:
        rail_features = tuple(
            (name, geometry, tags)
            for name, geometry, tags in source.features
            if not (
                name == "transportation"
                and tags.get("class") == "rail"
                and tags.get("subclass") == "funicular"
                and funicular_owned_way(geometry, meshes.funiculars)
            )
        )
    rail_decks = plan_elevated_rail(
        rail_features,
        extent,
        bodies,
        building_volumes,
        shapely.union_all([cuts, *(deck.footprint for deck in viaducts)]),
        vertices,
        quads,
        height,
        ground_routes=roads,
        water_crossings=crossings,
        water_height=partial(maximum_water_height, source, water) if water else None,
    )
    rail_approaches = {}
    if rail_decks:
        occupied = shapely.union_all(
            [
                bodies,
                reserved_decks,
                *structures,
                *roads.values(),
                *(item.footprint for item, _ in earthworks),
                *(stair.footprint for stair in stairs),
            ]
        )
        rail_approaches = plan_rail_approaches(
            rail_decks,
            source.features,
            extent,
            occupied,
            vertices,
            quads,
            height,
            BALLAST_WIDTH,
            BALLAST_DEPTH,
        )
        earthworks.extend(
            (approach, "rail ballast") for approach in rail_approaches.values()
        )
    station_rails = shapely.union_all(
        [*canopy_rails, *(hall.rail_space for hall in surface_stations.values())]
    )
    rail_obstacles = [
        bodies,
        junction_area,
        *(
            surface_stations[structure].solid_below(structure)
            if structure in surface_stations
            else structure
            for structure in structures
        ),
        *(item.footprint for item, _ in earthworks),
        *(stair.footprint for stair in stairs),
        *(pier for deck in rail_decks for pier in deck.supports),
    ]
    rail_reservations = [reserved_decks, *rail_obstacles]
    rail_courses = getattr(source, "surface_rail_courses", ())
    if meshes.funiculars:
        rail_courses = tuple(
            (chain, line)
            for chain, line in rail_courses
            if chain[0].domain[0] != "funicular"
            or not funicular_owned_way(line, meshes.funiculars)
        )
    level_crossings = (
        plan_level_crossings(
            graph,
            source.metric,
            rail_courses,
            extent,
            roads,
            [
                *rail_reservations,
                track_paving,
                *(tunnel.footprint for tunnel in tunnels),
                *(passage.bore.footprint for passage in meshes.pedestrian_tunnels),
            ],
            vertices,
            quads,
        )
        if graph is not None and graph.contacts
        else ()
    )
    crossing_cuts = shapely.union_all(
        [crossing.footprint for crossing in level_crossings]
    )
    mapped_platforms = shapely.union_all(
        [
            polygon
            for geometry, tags in transport
            if tags.get("class") == "path"
            and tags.get("subclass") == "platform"
            and at_grade_width(tags) is not None
            and geometry.geom_type.endswith("Polygon")
            for polygon in polygons(shapely.make_valid(geometry))
        ]
    )
    platforms = mapped_platforms
    rail_road_reservations = tuple(roads.values())
    if not platforms.is_empty or not station_rails.is_empty:
        walks = shapely.union_all(
            [area for name, area in roads.items() if name not in CARRIAGEWAY_MATERIALS]
        )
        # Touching platform boundaries may survive as lines in the intersection.
        platform_areas = shapely.union_all(
            list(polygons(platforms.intersection(walks)))
        )
        platforms = platform_areas.difference(station_rails, grid_size=1e-6)
        rail_road_reservations = (
            *(roads[name] for name in CARRIAGEWAY_MATERIALS),
            walks.difference(platforms.union(station_rails), grid_size=1e-6),
        )
    covered_tunnels = (*tunnels, *(p.bore for p in meshes.pedestrian_tunnels))
    rail_overpasses = (
        *(deck for deck in viaducts if isinstance(deck, Viaduct)),
        *meshes.pedestrian_overpasses,
        *surface_stations.values(),
    )
    rail_design_for = getattr(source, "rail_design_for", default_rail_design)
    landing_decks = [
        d for d in viaducts if isinstance(d, Viaduct) and d.steel_truss and d.tracks
    ]
    if landing_decks:
        meshes.viaduct_rail_landings = plan_viaduct_rail_landings(
            source,
            landing_decks,
            extent,
            shapely.union_all(
                [*rail_obstacles, cuts, *rail_road_reservations, crossing_cuts]
            ),
        )
    landing_formations = {id(entry.formation) for entry in meshes.viaduct_rail_landings}
    surface_rails = plan_surface_rail(
        rail_features,
        extent,
        height,
        blocked=[
            *rail_obstacles,
            cuts,
            *(deck.footprint for deck in crossings),
            *(
                deck.lower_reservation
                if isinstance(deck, RoadBridge)
                else deck.footprint
                for deck in viaducts
                if not isinstance(deck, Viaduct)
            ),
            *rail_road_reservations,
            *(entry.formation.footprint for entry in meshes.viaduct_rail_landings),
            crossing_cuts,
        ],
        platforms=platforms,
        tunnels=covered_tunnels,
        decks=rail_decks,
        routes=surface_rail_routes
        if surface_rail_routes is not None
        else getattr(source, "surface_rail_lines", None),
        courses=rail_courses,
        graph=graph,
        overpasses=rail_overpasses,
        project=source.metric if graph is not None else None,
        bridge_graph=lambda: getattr(source, "rail_context_graph", graph),
        reserved_deck_tracks=rail_approaches.keys(),
        design_for=rail_design_for,
    )
    if meshes.viaduct_rail_landings:
        surface_rails = [
            *surface_rails,
            *(
                (entry.formation, entry.products)
                for entry in meshes.viaduct_rail_landings
            ),
        ]
    tunnel_context = (
        (
            getattr(source, "rail_tunnel_graph", None)
            or getattr(source, "rail_context_graph", None)
        )
        if graph is not None
        and any(
            path.attributes.domain[0] == "rail"
            and path.attributes.domain[2] == "tunnel"
            for path in graph.paths
        )
        else None
    )
    rail_cover = (*rail_reservations, *rail_road_reservations, crossing_cuts)
    rail_occupied = (
        bodies,
        crossing_cuts,
        *(tunnel.footprint for tunnel in tunnels),
        *(tunnel.bore.footprint for tunnel in meshes.pedestrian_tunnels),
    )
    outside_rail_height = getattr(source, "rail_tunnel_height", None) or getattr(
        source, "covered_height", source.height
    )
    if (
        rail_courses and graph is not None and graph.portals
    ) or tunnel_context is not None:
        meshes.rail_tunnels, revised_beds = plan_rail_tunnels(
            graph,
            source.metric,
            rail_courses,
            [formation for formation, _ in surface_rails],
            extent,
            rail_cover,
            rail_occupied,
            vertices,
            quads,
            height,
            features=source.features,
            frozen=(*rail_reservations, track_paving, crossing_cuts),
            decks=rail_decks,
            deck_approaches=rail_approaches,
            tunnels=covered_tunnels,
            overpasses=rail_overpasses,
            context_graph=tunnel_context,
            outside_height=outside_rail_height,
            design_for=rail_design_for,
            portal_enclosures=rail_enclosures,
        )
        for index, bed in revised_beds.items():
            surface_rails[index] = bed
    for tunnel in meshes.rail_tunnels:
        if tunnel.bore.lift is not None:
            lift = tunnel.bore.lift
            vertices[lift.vertices, 2] += lift.displacement
    deck_excavations = ()
    if graph is not None and graph.rail_tunnel_joints:
        locked = {
            owner
            for formation, _ in surface_rails
            for owner, _ in formation.deck_hardware
        }
        locked.update(
            id(deck)
            for deck in rail_decks
            if any(
                (line, terminal) in rail_approaches
                for line in deck.tracks
                for terminal in (0, -1)
            )
            or any(
                tunnel.bore.footprint.dwithin(deck.footprint, BALLAST_WIDTH / 8)
                for tunnel in meshes.rail_tunnels
            )
        )
        deck_site = DeckPortalSite(
            terrain_triangles(quads),
            bodies,
            shapely.union_all([bodies, junction_area, *structures, *roads.values()]),
            frozenset(locked),
        )
        deck_tunnels = plan_deck_tunnels(
            graph,
            source.metric,
            tuple(deck for deck in viaducts if isinstance(deck, Viaduct)),
            extent,
            (*rail_cover, *(formation.footprint for formation, _ in surface_rails)),
            (
                *rail_occupied,
                *(tunnel.bore.footprint for tunnel in meshes.rail_tunnels),
            ),
            vertices,
            outside_rail_height,
            elevated_decks=rail_decks,
            site=deck_site,
        )
        meshes.rail_tunnels += deck_tunnels.tunnels
        if deck_tunnels.revisions:
            deck_excavations = tuple(deck_tunnels.revisions.values())
            rail_decks = [
                deck_tunnels.revisions.get(id(deck), (deck, None))[0]
                for deck in rail_decks
            ]
    if meshes.rail_tunnels:
        claimed = set().union(
            *(tunnel.replaced_formations for tunnel in meshes.rail_tunnels)
        )
        retained_ends = {}
        for tunnel in meshes.rail_tunnels:
            for index, section in tunnel.retained_ends:
                retained_ends.setdefault(index, []).append(section)
        for index, sections in retained_ends.items():
            formation, products = surface_rails[index]
            surface_rails[index] = (
                replace(formation, open_ends=(*formation.open_ends, *sections)),
                products,
            )
        surface_rails = [
            track for i, track in enumerate(surface_rails) if i not in claimed
        ]
        rail_cuts = shapely.union_all(
            [tunnel.bore.openings for tunnel in meshes.rail_tunnels]
        )
        cuts = cuts.union(rail_cuts)
        openings = openings.union(rail_cuts)
        reserved_decks = reserved_decks.union(rail_cuts)
    road_tunnel_decks = tuple(deck for deck in viaducts if isinstance(deck, Viaduct))
    meshes.deck_road_tunnels = plan_deck_road_tunnels(
        source.features,
        road_tunnel_decks,
        extent,
        structures,
        (
            bodies,
            *(tunnel.footprint for tunnel in tunnels),
            *(item.bore.footprint for item in meshes.pedestrian_tunnels),
        ),
        vertices,
        outside_rail_height,
        roads=(*roads.values(), junction_area),
        rail_tunnels=meshes.rail_tunnels,
    )
    meshes.deck_road_forks = plan_deck_road_forks(
        source.features,
        road_tunnel_decks,
        extent,
        structures,
        (*roads.values(), junction_area),
        bodies,
        vertices,
        quads,
        outside_rail_height,
        meshes.rail_tunnels,
        meshes.deck_road_tunnels,
        obstacles=(
            *(tunnel.footprint for tunnel in tunnels),
            *(item.bore.footprint for item in meshes.pedestrian_tunnels),
        ),
    )
    if meshes.deck_road_tunnels or meshes.deck_road_forks:
        road_cuts = shapely.union_all(
            [
                *(item.bore.openings for item in meshes.deck_road_tunnels),
                *(fork.openings for fork in meshes.deck_road_forks),
            ]
        )
        cuts = cuts.union(road_cuts)
        openings = openings.union(road_cuts)
        reserved_decks = reserved_decks.union(road_cuts)
    meshes.deck_landings = _fit_deck_landings(
        meshes,
        source,
        road_tunnel_decks,
        extent,
        vertices,
        quads,
        bodies,
        (*structures, *(deck.footprint for deck in original)),
        cuts,
        junction_area,
        (
            crossing_cuts,
            *(piece.footprint for piece in stairs),
            *(piece.footprint for piece in aprons),
            *(piece.footprint for piece, _ in earthworks),
            *(piece.footprint for piece in tunnels),
            *(piece.bore.footprint for piece in meshes.pedestrian_tunnels),
            *(formation.footprint for formation, _ in surface_rails),
        ),
    )
    if meshes.landing_ground is not None:
        height = meshes.landing_ground.height
        bridge_ground.cache_clear()
    revised_viaducts, meshes.ramp_rail_conflicts = fit_feeders_over_rails(
        source, viaducts, surface_rails, vertices, quads
    )
    if meshes.viaduct_rail_landings:
        revised_viaducts.update(
            fit_viaduct_road_landings(
                source,
                meshes.viaduct_rail_landings,
                viaducts,
                extent,
                shapely.union_all([bodies, cuts, *structures, *rail_obstacles]),
                vertices,
                quads,
            )
        )
    if revised_viaducts:
        viaducts = tuple(revised_viaducts.get(id(deck), deck) for deck in viaducts)
    earthworks.extend((formation, "rail ballast") for formation, _ in surface_rails)
    meshes.surface_platforms = plan_surface_platforms(
        mapped_platforms,
        tuple(surface_stations.values()),
        (
            *rail_obstacles,
            cuts,
            crossing_cuts,
            *(roads[name] for name in CARRIAGEWAY_MATERIALS),
        ),
        tuple(formation for formation, _ in surface_rails),
        extent,
    )
    station_reservations = (
        bodies,
        reserved_decks,
        crossing_cuts,
        *(roads[name] for name in CARRIAGEWAY_MATERIALS),
    )
    station_formations = tuple(formation for formation, _ in surface_rails)
    station_decks, meshes.surface_platforms = plan_station_walks(
        source.features,
        extent,
        meshes.surface_platforms,
        surface_stations,
        station_formations,
        structures,
        station_reservations,
    )
    concourses, meshes.surface_platforms, concourse_aprons = plan_station_concourses(
        source.features,
        extent,
        meshes.surface_platforms,
        surface_stations,
        station_formations,
        structures,
        (*station_reservations, *(deck.footprint for deck in station_decks)),
        height,
    )
    station_decks += concourses
    aprons.extend(concourse_aprons)
    earthworks.extend((apron, apron.material) for apron in concourse_aprons)
    station_stairs = tuple(stair for deck in station_decks for stair in deck.stairs)
    if station_stairs:
        replaced_ends = {
            frozenset((flight.coords[0], flight.coords[-1]))
            for deck in station_decks
            for flight in deck.flights
        }
        ground_stairs = [
            stair
            for stair in stairs[len(elevated_stairs) :]
            if frozenset(tuple(np.round(port.point, 6)) for port in stair.ports)
            not in replaced_ends
        ]
        elevated_stairs += station_stairs
        stairs = [*elevated_stairs, *ground_stairs]
        meshes.pedestrian_overpasses += station_decks
    pieces = [
        (foot, z, stair.material)
        for stair in stairs[len(elevated_stairs) :]
        for foot, z in zip(stair.treads, stair.heights, strict=True)
    ]
    stair_tops = {
        i: (z, name) for i, (_, z, name) in enumerate(pieces, start=first_stair)
    }
    earthworks.extend((platform, "paving") for platform in meshes.surface_platforms)
    bridge_approaches = tuple(
        approach
        for deck in viaducts
        if isinstance(deck, Viaduct)
        for approach in deck.shore_approaches
    )
    bridge_cuts = shapely.union_all(
        [
            *(bridge.earthworks for bridge in meshes.bridge_networks),
            *(approach.earthworks for approach in bridge_approaches),
            *(feeder.earthworks for feeder in meshes.water_bridge_feeders),
        ]
    )
    if any(
        layer == "waterway" and tags.get("brunnel") == "tunnel"
        for layer, _, tags in source.features
    ):
        route_surface = shapely.union_all(list(roads.values()))
        occupied = shapely.union_all(
            [
                bodies,
                reserved_decks,
                bridge_cuts,
                junction_area,
                track_paving,
                crossing_cuts,
                *structures,
                *(work.footprint for work, _ in earthworks),
                *(stair.footprint for stair in stairs),
            ],
            grid_size=1e-6,
        )
        meshes.covered_waterways = plan_covered_waterways(
            source.features,
            extent,
            route_surface,
            occupied,
            vertices,
            quads,
            bridge_ground(),
        )
        if meshes.covered_waterways:
            channels = shapely.union_all(
                [item.openings for item in meshes.covered_waterways]
            )
            cuts = cuts.union(channels)
            openings = openings.union(channels)
            reserved_decks = reserved_decks.union(channels)
    rail_paths = [
        *rail_approaches.values(),
        *(formation for formation, _ in surface_rails),
    ]
    vaults = tuple(
        tunnel.vault for tunnel in meshes.pedestrian_tunnels if tunnel.vault is not None
    )
    vault_paths = [approach for vault in vaults for approach in vault.approaches]
    if cycleways or rail_paths or vault_paths:
        paths = (
            [*(landing.path for landing in cycleways), *lower_cycleways]
            if cycleways
            else []
        )
        nearby = shapely.union_all(
            [path.footprint for path in (*paths, *rail_paths, *vault_paths)]
        ).buffer(RAIL_BANK_REACH_M if rail_paths else BANK_REACH_M, quad_segs=2)
        shapely.prepare(nearby)
        protected = shapely.union_all(
            [
                shape
                for shape in (
                    bodies,
                    reserved_decks,
                    track_paving,
                    crossing_cuts,
                    bridge_cuts,
                    *structures,
                    *roads.values(),
                    *(item.footprint for item, _ in earthworks),
                    *(stair.footprint for stair in stairs),
                    *(deck.footprint for deck in rail_decks),
                    *(
                        column
                        for approach in bridge_approaches
                        for _, column in approach.supports
                    ),
                    *(tunnel.footprint for tunnel in tunnels),
                    *(item.bore.footprint for item in meshes.pedestrian_tunnels),
                    *(item.bore.footprint for item in meshes.rail_tunnels),
                )
                if nearby.intersects(shape)
            ],
            grid_size=1e-6,
        )
        dry_banks = list(approach_banks(paths, bridge_ground(), protected, extent))
        if vault_paths:
            available = shapely.union_all(
                [protected, *(bank.footprint for bank in dry_banks)], grid_size=1e-6
            )
            dry_banks.extend(
                approach_banks(
                    vault_paths,
                    bridge_ground(),
                    available,
                    extent,
                    allow_fill=True,
                    abutments=shapely.union_all(
                        [edge for vault in vaults for edge in vault.abutments]
                    ),
                )
            )
        if rail_paths:
            occupied = shapely.union_all(
                [protected, *(bank.footprint for bank in dry_banks)], grid_size=1e-6
            )
            dry_banks.extend(
                approach_banks(rail_paths, bridge_ground(), occupied, extent, rail=True)
            )
        bank_grades.extend(dry_banks)
        earthworks.extend((bank, "ground") for bank in dry_banks)
    graded = {
        i: item for i, item in enumerate(earthworks, start=first_stair + len(pieces))
    }
    bridge_floors = {id(walk.floor) for walk in bridge_walks}
    passage_ports = [path.joined_edge for path in lower_cycleways] + [
        contact.opening
        for passage in passages
        for contact in passage.route.stair_contacts
    ]
    deck_stair_edges = [
        *(link.stair_edge for link in links),
        *(edge for bridge in meshes.pedestrian_overpasses for edge in bridge.contacts),
        *(
            shapely.LineString(access.flight.ports[-1].edge)
            for access in meshes.viaduct_stairs
        ),
    ]
    stair_limit = shapely.LineString()
    if stairs:
        perimeter = shapely.union_all([stair.footprint for stair in stairs]).boundary
        contacts = shapely.union_all(
            [joined_edges, *(apron.edge for apron in aprons), *deck_stair_edges]
        )
        stair_limit = perimeter.difference(contacts, grid_size=1e-6)
        if passage_ports:
            stair_limit = stair_limit.difference(
                shapely.union_all(passage_ports), grid_size=1e-6
            )
    names.update({i: i for i in stair_tops.keys() | graded.keys()})
    surface, indices = compound_ground(vertices, quads, junctions, junction_area)
    if meshes.landing_ground is not None:
        patch = meshes.landing_ground.patch.mesh
        vertices_in_crop, faces_in_crop = crop_triangles(
            patch.vertices, patch.triangles, (*vertices[0, :2], *vertices[-1, :2])
        )
        surface, indices = replace_terrain_patch(
            surface, indices, vertices_in_crop, faces_in_crop
        )
    cut_banks = []
    for deck, cut in (
        *deck_excavations,
        *(
            (deck, viaduct_excavation(deck, surface, indices, extent, bodies))
            for deck in viaducts
            if isinstance(deck, Viaduct)
            and deck.stack_spacing == 0
            and deck.prescribed_profile
        ),
    ):
        if cut.is_empty:
            continue
        cut_banks.append(cut)
        edges = np.asarray(tuple(excavation_wall_edges(deck, cut, extent)))
        if len(edges):
            floor = deck.height(edges)
            natural = height(edges.reshape(-1, 2)).reshape(floor.shape)
            vertical_faces(
                meshes,
                "retaining wall",
                np.dstack((edges, floor)),
                np.maximum(floor, natural),
            )
    road_cut = shapely.Polygon()
    if road_links := meshes.deck_landings[0]:
        road_cut = shapely.union_all(
            [
                pavement_excavation(
                    link.top,
                    surface,
                    indices,
                    link.footprint.intersection(extent).difference(bodies),
                )
                for link in road_links
            ]
        )
        cut_banks.append(road_cut)
    if cut_banks:
        bridge_cuts = shapely.union_all([bridge_cuts, *cut_banks], grid_size=1e-7)
    footprints = {}
    if meshes.water_bridgeheads:
        names[-5] = "fitted lower pavement"
        footprints[-5] = shapely.union_all(
            [head.lower_pavement for head in meshes.water_bridgeheads]
        ).intersection(extent)
        names[-6] = "fitted bridge landing"
        footprints[-6] = shapely.union_all(
            [
                walk.ground_apron
                for head in meshes.water_bridgeheads
                for walk in head.walks
            ]
        ).intersection(extent)
    if meshes.terrain_lattice is not None:
        outside = box(*vertices[0, :2], *vertices[-1, :2]).difference(extent)
        if not outside.is_empty:
            names[-2] = "outside local terrain"
            footprints[-2] = outside
    if not bridge_cuts.is_empty:
        names[-3] = "bridge approach cut"
        footprints[-3] = bridge_cuts.intersection(extent)
    if not crossing_cuts.is_empty:
        names[-4] = "rail crossing cut"
        footprints[-4] = crossing_cuts
    footprints[1] = bodies
    if not cuts.is_empty:
        names[-1] = "tunnel opening"
        footprints[-1] = cuts
    footprints.update(
        {i: foot for i, (foot, _, _) in enumerate(pieces, start=first_stair)}
    )
    footprints.update(
        {i: work.footprint.intersection(extent) for i, (work, _) in graded.items()}
    )
    footprints.update({i: roads[name] for i, name in enumerate(ROUTE_MATERIALS, 2)})
    tram = street_tram_surfaces(
        getattr(source, "street_tram_formation", None)
        or getattr(source, "street_tram_lines", ()),
        extent,
        roads["road"],
        [
            bodies,
            openings,
            track_paving,
            cuts,
            crossing_cuts,
            *structures,
            *(crossing.footprint for crossing in crossings),
            *(pier for deck in rail_decks for pier in deck.supports),
            *(
                pier
                for deck in meshes.pedestrian_overpasses
                for _, pier in deck.supports
            ),
            *(stair.footprint for stair in stairs),
            *(work.footprint for work, _ in earthworks),
        ],
        viaducts,
        surface,
        indices,
    )
    first_tram = first_stair + len(pieces) + len(earthworks)
    tram_footprints = {}
    for label, (name, area) in enumerate(tram.items(), first_tram):
        names[label] = name
        tram_footprints[label] = area
    footprints = tram_footprints | footprints
    protected = shapely.Polygon()
    if water_plan:
        margin = bodies.buffer(SHORE_REACH_M, quad_segs=2)
        shapely.prepare(margin)
        protected = shapely.union_all(
            [
                track_paving,
                *(c.footprint for c in crossings),
                *(patch.footprint for patch in head_terrain),
                *(
                    geom
                    for key, geom in footprints.items()
                    if key != 1 and margin.intersects(geom)
                ),
                *(
                    shapely.make_valid(geom)
                    for name, geom, _ in source.features
                    if name == "building" and margin.intersects(geom)
                ),
            ],
            grid_size=1e-6,
        )
    shore = shore_grade(water_plan, extent, protected)
    if crossings and shore.contacts:
        paving = shapely.union_all(
            [roads[name] for name in ("road", "paving", "sidewalk")]
        )
        revetments = bridge_revetments(
            shore, source, crossings, paving, bridge_ground().heights
        )
        shore = replace(shore, revetments=revetments)
    meshes.shore = shore
    dry_banks = []
    building_stamps = None
    breaks = [
        *shore.breaks(bodies, extent),
        *(
            edge
            for shape in [
                *passages,
                *(landing.path for landing in cycleways),
                *lower_cycleways,
                *bank_grades,
                *rail_approaches.values(),
                *(formation for formation, _ in surface_rails),
                *meshes.surface_platforms,
            ]
            for edge in shape.breaks
        ),
    ]
    if foundations:
        reserved = shapely.union_all(
            [
                *footprints.values(),
                junction_area,
                extent.boundary,
                *(hall.openings for hall in surface_stations.values()),
            ]
        )
        building_stamps = BuildingStamps(foundations, reserved)
        breaks.extend(building_stamps.breaks())
    meshes.road_footprint = roads["road"]
    dirt = roads["unpaved road"]
    if not dirt.is_empty:
        meshes.sandy_tracks = sandy_tracks(
            paved, dirt, source.features, sand_area=sand_area
        )
        if meshes.sandy_tracks is not None:
            breaks.extend(meshes.sandy_tracks.breaks(SAND_RUT_WIDTHS))
        if native_dirt or dryland_tracks:
            mineral = dirt
            if meshes.sandy_tracks is not None:
                mineral = dirt.difference(meshes.sandy_tracks.footprint)
            meshes.native_tracks = native_tracks(
                paved, mineral, allow_generic_roads=native_dirt
            )
            if meshes.native_tracks is not None:
                breaks.extend(meshes.native_tracks.breaks())
        occupied = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved road"
                ),
            ]
        )
        edges = dirt.boundary.difference(occupied.buffer(1e-4))
        if not edges.is_empty:
            meshes.dirt_road_edges = edges
            for width in (DIRT_ROAD_SHOULDER_M, *DIRT_ROAD_CENTRE_M):
                breaks.append(
                    edges.buffer(width, quad_segs=4).boundary.intersection(dirt)
                )
    sidewalk = roads["sidewalk"]
    if not sidewalk.is_empty:
        occupied = (
            area for label, area in footprints.items() if names[label] != "sidewalk"
        )
        edges = sidewalk_terrain_edges(
            sidewalk, extent, (*occupied, track_paving, bodies)
        )
        if not edges.is_empty:
            meshes.sidewalk_terrain_edges = edges
            breaks.append(
                edges.buffer(SIDEWALK_DUST_MARGIN_M, quad_segs=4).boundary.intersection(
                    sidewalk
                )
            )
    cover_start = first_tram + len(tram)
    vegetation = ground_cover(
        meshes,
        source.features,
        extent,
        footprints,
        names,
        roads["unpaved path"],
        breaks,
        woodland_prior=woodland_prior,
    )
    forest = vegetation["forest floor"]
    road = roads["road"]
    if not road.is_empty and not forest.is_empty:
        reserved = shapely.union_all(
            [
                extent.boundary,
                track_paving,
                bodies,
                vegetation["grass"],
                vegetation["meadow"],
                *(area for label, area in footprints.items() if names[label] != "road"),
            ]
        )
        contacts = forest_road_contacts(road, forest, reserved)
        if not contacts.is_empty:
            meshes.forest_road_contacts = contacts
            breaks.extend(shoulder_breaks(contacts, forest.difference(reserved), road))
    if sand_area is not None:
        boundary = sand_area.boundary.intersection(extent)
        if not boundary.is_empty:
            breaks.append(boundary)
    for edge in substrate_breaks:
        clipped = edge.intersection(extent)
        if not clipped.is_empty:
            breaks.append(clipped)
    trail = roads["unpaved path"]
    if (blend_open_trails or trail_track_observations) and not trail.is_empty:
        reserved = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved path"
                ),
                bodies,
                *(() if sand_area is None or blend_dune_trails else (sand_area,)),
            ]
        )
        if blend_open_trails:
            meshes.trail_shoulders = trail_shoulders(
                trail,
                paved,
                reserved,
                vegetation,
                sand=sand_area if blend_dune_trails else None,
            )
            for shoulder in meshes.trail_shoulders.values():
                breaks.extend(shoulder.breaks(trail))
        if trail_track_observations:
            meshes.paired_trails = paired_trails(
                source, transport, trail, trail_track_observations, reserved
            )
            for tracked in meshes.paired_trails:
                breaks.extend(tracked.breaks())
    if blend_mineral_trails or sand_area is not None:
        occupied = shapely.union_all(
            [
                extent.boundary,
                *(
                    area
                    for label, area in footprints.items()
                    if names[label] != "unpaved path"
                ),
                vegetation["forest floor"],
                vegetation["meadow"],
                bodies,
            ]
        )
        edges = trail.boundary.difference(occupied.buffer(1e-4))
        width = MINERAL_TRAIL_SHOULDER_M
        if sand_area is not None:
            edges = edges.intersection(sand_area)
            width = SAND_TRAIL_SHOULDER_M
        if not edges.is_empty:
            meshes.mineral_trail_edges = edges
            breaks.append(edges.buffer(width, quad_segs=4).boundary.intersection(trail))
        if native_dirt or native_trails:
            meshes.native_footpaths = native_footpaths(paved, trail)
            if not meshes.native_footpaths.is_empty:
                breaks.append(meshes.native_footpaths.boundary)
    for label, (material, cover) in enumerate(vegetation.items(), cover_start):
        if not cover.is_empty:
            names[label] = material
            footprints[label] = cover
    approach_paint = shapely.union_all(
        [
            crossing.road_paint.difference(crossing.footprint)
            for crossing in crossings
            if id(crossing.span) in joined and crossing.road_paint is not None
        ]
    ).intersection(junction_area)
    ground_paint = shapely.get_parts(
        shapely.union_all(
            [
                approach_paint,
                *(f.ground_paint for f in meshes.water_bridge_feeders),
                *(link.ground_paint for link in meshes.deck_landings[0]),
            ]
        ).intersection(extent)
    )
    for name, points, faces in partition_triangles(
        surface,
        indices,
        np.zeros(len(indices), dtype=int),
        names,
        footprints,
        breaks=breaks,
    ):
        if name in {
            "bridge approach cut",
            "fitted bridge landing",
            "fitted lower pavement",
            "rail crossing cut",
            "tunnel opening",
            "outside local terrain",
        }:
            continue
        # Boundary noding can leave a terrain face across a pavement cut.
        points, faces = cut_terrain(points, faces, road_cut)
        if name in TRAM_SURFACE_OFFSETS:
            rise = TRAM_SURFACE_OFFSETS[name]
            rail_material = "rail head" if name == "tram rail" else name
            edges = points[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
            rims = boundary_edges(edges, tram[name].boundary)
            if rise < 0:
                rims = rims[:, ::-1]
            vertical_faces(meshes, rail_material, rims, rims[:, :, 2] + rise)
            used, inverse = np.unique(faces, return_inverse=True)
            xyz = points[used]
            xyz[:, 2] += rise
            meshes.add(rail_material, xyz, inverse.reshape(-1, 3))
            continue
        if name in graded:
            earthwork, ground_material = graded[name]
            if isinstance(earthwork, DeckWalkLink) or (
                isinstance(earthwork, BankSlope) and earthwork.surface is not None
            ):
                continue
            slopes = [slope for slope in bank_grades if slope.approach is earthwork]
            rim = partial(bank_rim, slopes=slopes) if slopes else None
            for material, graded_vertices, indices in earthwork_meshes(
                points,
                faces,
                earthwork,
                ground_material,
                rim,
                wall_material="retaining wall"
                if ground_material == "rail ballast"
                and (earthwork.deck_hardware or id(earthwork) in landing_formations)
                else "bridge deck",
            ):
                if id(earthwork) in bridge_floors and material == ground_material:
                    continue
                meshes.add(material, graded_vertices, indices)
                if shore.contacts:
                    dry_banks.append(dry_shore_edges(shore, graded_vertices, indices))
            continue
        if name == "water":
            continue
        if name in stair_tops:
            edges = points[faces][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2, 3)
            step_height, name = stair_tops[name]
            vertical_faces(
                meshes, "sidewalk", boundary_edges(edges, stair_limit), step_height
            )
            points = points.copy()
            points[:, 2] = step_height
        if len(faces):
            used, inverse = np.unique(faces, return_inverse=True)
            terrain = points[used]
            if name in SOIL_MATERIALS:
                if building_stamps is not None:
                    terrain[:, 2] = building_stamps.heights(terrain)
                terrain = shore.deform(source, terrain)
            if name == "unpaved path" and meshes.paired_trails:
                terrain[:, 2] += np.minimum.reduce(
                    [
                        track.fields(source, terrain[:, :2])[0]
                        for track in meshes.paired_trails
                    ]
                )
            triangles = inverse.reshape(-1, 3)
            meshes.add(name, terrain, triangles)
            if name == "road" and len(ground_paint):
                draw_projected_paint(meshes, ground_paint, terrain, triangles)
            if shore.contacts:
                dry_banks.append(dry_shore_edges(shore, terrain, triangles))
    for tunnel in tunnels:
        draw_terrain_tunnel(meshes, tunnel, height)
    for tunnel in meshes.deck_road_tunnels:
        draw_deck_road_tunnel(meshes, tunnel, height, extent)
    for fork in meshes.deck_road_forks:
        draw_deck_road_fork(meshes, fork, height, extent)

    def vault_bank(xy):
        return bank_rim(np.c_[xy, height(xy)], bank_grades)

    for tunnel in meshes.pedestrian_tunnels:
        draw_pedestrian_tunnel(meshes, tunnel, height, bank_height=vault_bank)
    for waterway in meshes.covered_waterways:
        draw_covered_waterway(meshes, waterway, bridge_ground())
    for ford in meshes.fords:
        for name, points, faces in submerged_ford_surfaces(ford):
            meshes.add(name, points, faces)
    for tunnel in meshes.rail_tunnels:
        draw_rail_tunnel(meshes, tunnel, height)
    for route in meshes.funiculars:
        draw_funicular(meshes, route, height)
    for access in meshes.viaduct_stairs:
        draw_viaduct_stair(meshes, access, height)
    meshes.rail_deck_hardware = frozenset(
        track for formation, _ in surface_rails for track in formation.deck_hardware
    )
    for _, products in surface_rails:
        for name, points, triangles in products:
            meshes.add(name, points, triangles)
    for crossing in level_crossings:
        for name, points, triangles in crossing.products:
            meshes.add(name, points, triangles)
    draw_bank_cover(meshes, bank_grades, vegetation)
    wall_ground = WallGround(meshes) if track_wall_ground else None
    for link in links:
        meshes.add(link.material, link.mesh.vertices, link.mesh.triangles)
        edges, ground_z = link.retaining_sections()
        vertical_faces(meshes, "bridge deck", edges, ground_z)
    for walk in bridge_walks:
        pavement = walk.floor.surface.mesh
        meshes.add(walk.floor.route.material, pavement.vertices, pavement.triangles)
    staircase_risers(meshes, stairs)
    station_stair_ids = {id(stair) for stair in station_stairs}
    draw_stair_guards(
        meshes,
        [stair for stair in stairs if id(stair) not in station_stair_ids],
        [*landings, *aprons, *access_aprons, *meshes.surface_platforms],
        [*passage_ports, *deck_stair_edges],
        keep_clear=tuple(walk.floor for walk in bridge_walks),
        headroom=CLEARANCE_M,
    )
    draw_stair_guards(
        meshes,
        station_stairs,
        (),
        [
            *deck_stair_edges,
            *(shapely.LineString(stair.ports[0].edge) for stair in station_stairs),
        ],
    )
    for body, footprint in water:
        meshes.add("water", *body.mesh(source, footprint))
    if dry_banks:
        shore_walls(
            meshes, "ground", source, shore, dry_banks=np.concatenate(dry_banks)
        )
    draw_tram_rails(meshes, routes, junctions)
    if graph is not None:
        draw_construction_closures(meshes, graph, source.metric, extent, transport)
    walk_edges = {}
    for link in links:
        if link.span_id is not None:
            walk_edges.setdefault(link.span_id, []).append(link.deck_edge)
    for landing in cycleways:
        walk_edges.setdefault(id(landing.span), []).append(landing.path.joined_edge)
    return (
        approaches,
        carried,
        track_paving,
        crossings,
        openings,
        walk_edges,
        wall_ground,
        rail_decks,
        rail_approaches,
        junctions,
        revised_viaducts,
    )


def assemble(
    source,
    radius,
    viaducts=(),
    approaches=(),
    *,
    crossings=None,
    water_plan=None,
    facade_view=None,
    blend_mineral_trails=False,
    blend_open_trails=False,
    blend_dune_trails=False,
    native_dirt=False,
    native_trails=False,
    dryland_tracks=False,
    trail_track_observations=(),
    sand_area=None,
    substrate_breaks=(),
    woodland_prior=None,
):
    facade_view = facade_view or FacadeView()
    meshes = Meshes()
    extent = box(-radius, -radius, radius, radius)
    surface = getattr(source, "road_terrain", None)
    ground = surface.grid(radius) if surface is not None else None
    vertices, quads = ground if ground is not None else terrain_grid(source, radius)
    if ground is not None:
        meshes.terrain_lattice = vertices
    meshes.funiculars = plan_funiculars(source, extent, vertices, quads)
    funicular_outlines = set()
    if meshes.funiculars:
        funicular_outlines = {
            deck.footprint
            for deck in viaducts
            if isinstance(deck, Viaduct)
            and not (deck.carriageways or deck.walks)
            and funicular_bridge_outline(deck, meshes.funiculars)
        }
        viaducts = tuple(
            deck for deck in viaducts if deck.footprint not in funicular_outlines
        )
    if water_plan is None:
        water_plan = water_bodies(
            source.features,
            extent,
            vertices[:, :2],
            source.height,
            getattr(source, "covered_height", None),
            source=source,
        )
    water_plan = tuple(water_plan)
    water = tuple(clipped_water(water_plan, extent))
    bodies = shapely.union_all([footprint for _, footprint in water])
    bridge_height = getattr(source, "covered_height", source.height)
    if crossings is None:
        span_water = shapely.union_all([body.footprint for body, _ in water])
        crossings = list(
            plan_water_crossings(
                source.features,
                extent,
                span_water,
                bridge_height,
                profiles=getattr(source, "water_bridge_profiles", None),
                tram_context=lambda: getattr(source, "tram_bridge_context", ()),
            )
        )
    stacked = [
        deck
        for deck in viaducts
        if isinstance(deck, Viaduct) and deck.stack_spacing is not None
    ]
    if stacked:
        viaducts = fit_stacked_bridges(source, viaducts, vertices, quads)
        crossings = [
            crossing
            for crossing in crossings
            if not any(
                crossing.layer == deck.outline_layer
                and crossing.footprint.intersection(deck.footprint).area
                >= 0.8 * crossing.footprint.area
                for deck in stacked
            )
        ]
    crossing_space = shapely.union_all(
        [deck.footprint for deck in (*crossings, *stacked)]
    )
    deck_limits = {}
    deck_contacts = {}
    cantilever_banks = {}
    bridgehead_claims = {}
    bridgeheads = []
    occupied_heads = shapely.Polygon()
    for crossing in crossings:
        heads = plan_water_bridgeheads(source, vertices, quads, crossing)
        if not heads:
            continue
        area = shapely.union_all([head.cut.footprint for head in heads])
        if (
            sum(head.cut.footprint.area for head in heads) - area.area > 1e-6
            or occupied_heads.intersection(area).area > 1e-6
        ):
            continue
        occupied_heads = occupied_heads.union(area)
        deck_limits[crossing.outline_id] = bridgehead_deck_limit(crossing)
        deck_contacts[crossing.outline_id] = (
            *(head.roads[0].anchors[-1] for head in heads),
            *(walk.deck_edge for head in heads for walk in head.walks),
        )
        cantilever_banks[crossing.outline_id] = tuple(
            head.cantilever_bank for head in heads if head.cantilever_bank is not None
        )
        bridgehead_claims.setdefault(crossing.layer, []).extend(
            (crossing.footprint, *(head.upper_pavement for head in heads))
        )
        bridgeheads.extend(heads)
    meshes.water_bridgeheads = tuple(bridgeheads)
    meshes.bridge_networks = plan_road_bridge_networks(
        source, vertices, quads, viaducts, water_plan, crossing_space, extent=extent
    )
    replaced = {
        deck.outline for deck in meshes.bridge_networks if deck.outline is not None
    }
    elevated = (*viaducts, *meshes.bridge_networks)
    viaducts = tuple(deck for deck in viaducts if deck.footprint not in replaced)
    planar_decks = tuple(deck for deck in viaducts if isinstance(deck, Viaduct))
    meshes.road_bridges = plan_road_bridges(
        source,
        vertices,
        quads,
        shapely.union_all(
            [
                bodies,
                crossing_space,
                *(
                    deck.footprint
                    for deck in elevated
                    if not isinstance(deck, Viaduct) or deck.footprint in replaced
                ),
            ]
        ),
        {way for deck in elevated for way in deck.carriageways},
        decks=planar_decks,
    )
    centre = Point(0, 0)
    footprints = [
        (polygon, properties)
        for name, geometry, properties in source.features
        if name == "building"
        for polygon in polygons(
            geometry if geometry.is_valid else shapely.make_valid(geometry)
        )
        if polygon.distance(centre) <= radius
    ]
    canopies = platform_canopies(
        source.features, footprints, getattr(source, "surface_rail_lines", None)
    )
    canopy_plans = tuple(dict.fromkeys(canopies.values()))
    footprints = [(g, tags) for g, tags in footprints if g not in canopies]
    geometries = [g for g, _ in footprints]
    meshes.pedestrian_overpasses = plan_pedestrian_overpasses(
        source,
        extent,
        vertices,
        quads,
        [
            bodies,
            crossing_space,
            *geometries,
            *(
                deck.footprint
                for deck in (*viaducts, *meshes.road_bridges, *meshes.bridge_networks)
            ),
        ],
    )
    tags = [p for _, p in footprints]
    colours = facade_colours(geometries, tags)
    parents = building_groups(geometries, tags)
    groups = {geometries[i]: parent for i, parent in parents.items()}
    buildings = [
        (polygon, properties, wall_material(FACADE_SURFACE, colour))
        for (polygon, properties), colour in zip(footprints, colours, strict=True)
        if not suppressed(properties)
    ]
    foundations = building_foundations(
        [
            polygon
            for polygon, properties, _ in buildings
            if properties.get("render_min_height", 0) == 0
            and properties.get("render_height", 0) > 0
        ],
        bridge_height,
    )
    by_footprint = {foundation.footprint: foundation for foundation in foundations}
    grade = partial(terrain_height, vertices)
    transport = [(g, p) for name, g, p in source.features if name == "transportation"]
    roofs = {
        polygon: by_footprint[polygon].seat_m + properties["render_height"]
        for polygon, properties, _ in buildings
        if polygon in by_footprint and properties.get("render_height", 0) > 3.4
    }
    towers = bridge_towers(source.features, planar_decks, bridge_height)
    if towers:
        foundations = [f for f in foundations if f.footprint not in towers]
        for footprint in towers:
            roofs.pop(footprint, None)
    passages = building_passages(
        transport,
        [polygon for polygon, properties, _ in buildings if polygon in roofs],
        extent,
        grade,
    )
    for polygon, properties, _ in buildings:
        if polygon in passages:
            ridge = by_footprint[polygon].seat_m + properties["render_height"]
            passages[polygon] = [
                item for item in passages[polygon] if item.crown_m + 0.4 < ridge
            ]
    bridge_walks = tuple(
        covered_bridge_walks(
            transport, roofs, extent, lambda: GroundSections(vertices, quads, grade, ())
        )
    )
    replaced_walks = {}
    for walk in bridge_walks:
        for footprint, passage in walk.openings:
            passages.setdefault(footprint, []).append(passage)
            roofs[footprint] = max(roofs[footprint], passage.crown_m + ROOF_DEPTH_M)
        for key in walk.replaced:
            replaced_walks[key] = walk.floor.footprint.union(
                replaced_walks.get(key, shapely.Polygon())
            )
    meshes.covered_walks = tuple(item for group in passages.values() for item in group)
    forms = []
    form_tags = []
    for polygon, properties, wall in buildings:
        if polygon in towers:
            continue
        floor = properties.get("render_min_height", 0)
        roof = properties.get("render_height", 0)
        if polygon in roofs:
            roof = roofs[polygon] - by_footprint[polygon].seat_m
        if roof > floor:
            forms.append(
                building_form(
                    polygon,
                    floor,
                    roof,
                    source,
                    by_footprint.get(polygon) if floor == 0 else None,
                    passages.get(polygon, ()),
                    wall,
                    groups.get(polygon),
                )
            )
            form_tags.append(properties)

    @cache
    def station_ground():
        return BridgeGround(source, vertices, quads)

    base_rail_axes, covered_axes = covered_station_rails(
        source.features, forms, extent, getattr(source, "surface_rail_lines", None)
    )
    station_axes = (
        join_covered_rail_axes(
            base_rail_axes, (axis for axes in covered_axes.values() for axis in axes)
        )
        if covered_axes
        else base_rail_axes
    )
    surface_stations = plan_surface_station_halls(
        source.features,
        forms,
        extent,
        lambda area: station_ground().maximum(area),
        station_axes,
        covers=covered_axes,
    )
    surface_rail_routes = None
    if covered_axes:
        accepted = [
            axis
            for outline, axes in covered_axes.items()
            if outline in surface_stations
            for axis in axes
        ]
        if accepted:
            surface_rail_routes = join_covered_rail_axes(base_rail_axes, accepted)
    if surface_stations:
        forms = [
            replace(
                form, station=hall, top=max(form.top, hall.ceiling + MINIMUM_LINTEL)
            )
            if (hall := surface_stations.get(form.polygon)) is not None
            else form
            for form in forms
        ]
    (
        approaches,
        carried,
        track_paving,
        crossings,
        openings,
        walk_edges,
        wall_ground,
        rail_decks,
        rail_approaches,
        junctions,
        revised_viaducts,
    ) = ground_surfaces(
        meshes,
        source,
        extent,
        bodies,
        vertices,
        quads,
        approaches,
        crossings,
        water=water,
        water_plan=water_plan,
        deck_limits=deck_limits,
        foundations=foundations,
        covered_walks=meshes.covered_walks,
        bridge_walks=bridge_walks,
        track_wall_ground=bool(buildings),
        structures=geometries,
        building_volumes=[
            *(volume for form in forms for volume in form.volumes(form.top)),
            *(volume for tower in towers.values() for volume in tower.volumes()),
        ],
        surface_stations=surface_stations,
        surface_rail_routes=surface_rail_routes,
        canopy_rails=tuple(canopy.rail_space for canopy in canopy_plans),
        rail_enclosures={
            form.polygon: form.top
            for form, tags in zip(forms, form_tags, strict=True)
            if form.foundation is not None
            and form.station is None
            and not form.passages
            and tags.get("roof:shape", tags.get("roof_shape")) in (None, "flat")
        },
        viaducts=(*viaducts, *meshes.road_bridges, *meshes.bridge_networks),
        blend_mineral_trails=blend_mineral_trails,
        blend_open_trails=blend_open_trails,
        blend_dune_trails=blend_dune_trails,
        native_dirt=native_dirt,
        native_trails=native_trails,
        dryland_tracks=dryland_tracks,
        trail_track_observations=trail_track_observations,
        sand_area=sand_area,
        substrate_breaks=substrate_breaks,
        woodland_prior=woodland_prior,
    )
    original_viaducts = viaducts
    viaducts = tuple(revised_viaducts.get(id(deck), deck) for deck in original_viaducts)

    road_links, link_pavement = meshes.deck_landings
    meshes.bridge_networks += road_links
    if surface_stations:
        forms = [
            replace(
                form,
                station=hall,
                top=max(
                    form.top, (hall.upper_ceiling or hall.ceiling) + MINIMUM_LINTEL
                ),
            )
            if (hall := surface_stations.get(form.polygon)) is not None
            else form
            for form in forms
        ]
    if not track_paving.is_empty:
        crossings = [
            replace(
                c, pavement=c.pavement.union(track_paving.intersection(c.footprint))
            )
            for c in crossings
        ]
    shapely.prepare(crossing_space)
    crossing_water = shapely.union_all(
        [
            body.footprint
            for body in water_plan
            if crossing_space.intersects(body.footprint)
        ]
    )
    bridges = draw_water_crossings(
        meshes,
        crossings,
        crossing_water,
        bridge_height,
        approaches,
        walk_edges=walk_edges,
        deck_limits=deck_limits,
        deck_contacts=deck_contacts,
        cantilever_banks=cantilever_banks,
        footing_height=bed_contact_height(
            source, water_plan, crossing_space, bridge_height
        ),
    )
    for head in meshes.water_bridgeheads:
        draw_bridgehead(meshes, head, extent)
    for feeder in meshes.water_bridge_feeders:
        draw_water_bridge_feeder(meshes, feeder, grade, extent)
        previous = bridges.get(feeder.source_layer, shapely.Polygon())
        bridges[feeder.source_layer] = previous.union(feeder.footprint)
    lower_decks = {
        deck.footprint: deck
        for deck in viaducts
        if isinstance(deck, Viaduct) and deck.stack_spacing == 0
    }
    bearing_space = shapely.union_all(
        [
            *(deck.footprint for deck in viaducts if deck.steel_truss),
            *(span for deck in viaducts for _, span in deck.stayed_spans),
        ]
    )
    truss_water = shapely.union_all(
        [
            body.footprint
            for body in water_plan
            if bearing_space.intersects(body.footprint)
        ]
    )
    bridge_footing = bed_contact_height(
        source, water_plan, bearing_space, bridge_height
    )
    for original, viaduct in zip(original_viaducts, viaducts, strict=True):
        lower = lower_decks.get(viaduct.footprint) if viaduct.stack_spacing else None
        road_tunnels = tuple(
            item
            for item in (*meshes.deck_road_tunnels, *meshes.deck_road_forks)
            if item.parent == id(original)
        )
        draw_viaduct(
            meshes,
            viaduct,
            source.height,
            approaches,
            extent=extent,
            lower=lower,
            water=truss_water,
            footing=bridge_footing,
            joined_pavement=link_pavement.get(id(original)),
            road_tunnels=road_tunnels,
            ground_minimum=lambda area: (
                meshes.landing_ground or station_ground()
            ).minimum(area),
            rail_landings=(
                entry
                for entry in meshes.viaduct_rail_landings
                if entry.deck is original
            ),
            stairs=(a for a in meshes.viaduct_stairs if a.deck is original),
            towers=(
                tuple(
                    tower
                    for footprint, tower in towers.items()
                    if viaduct.footprint.covers(footprint)
                )
                if viaduct.stack_spacing
                else ()
            ),
        )
        draw_suspension(
            meshes, viaduct, source, extent, carried_clearance(viaduct.tracks)
        )
        if lower is not None and viaduct.stayed_spans:
            draw_cable_stayed(meshes, viaduct, lower, extent, source, bridge_footing)
    for deck in meshes.road_bridges:
        draw_road_bridge(meshes, deck, grade, extent)
    if meshes.bridge_networks:
        network_space = shapely.union_all(
            [deck.footprint for deck in meshes.bridge_networks]
        )
        network_bodies = [
            body for body in water_plan if network_space.intersects(body.footprint)
        ]
        network_water = shapely.union_all([body.footprint for body in network_bodies])
        network_bed = bed_contact_height(
            source, water_plan, network_space, bridge_height
        )
        for deck in meshes.bridge_networks:
            draw_road_bridge_network(
                meshes,
                deck,
                grade,
                source.height,
                extent,
                water=network_water,
                footing_height=network_bed,
            )
    for deck in meshes.pedestrian_overpasses:
        draw_pedestrian_overpass(meshes, deck, grade)
    bank_ground = (
        WallGround.from_triangles(
            np.concatenate([j.mesh.vertices[j.mesh.triangles] for j in junctions])
        )
        if junctions and foundations
        else None
    )
    if bank_ground is not None:
        for i, form in enumerate(forms):
            foundation = form.foundation
            if foundation is not None:
                bed = bank_ground.minimum(form.polygon.boundary)
                if bed < foundation.sole_m:
                    forms[i] = replace(
                        form, foundation=replace(foundation, sole_m=bed - SINK_M)
                    )
    station_halls, station_tracks = plan_station_halls(
        source.features, rail_decks, forms, rail_approaches
    )
    if station_halls:
        forms = [
            replace(form, station=station_halls[form.polygon])
            if form.station is None and form.polygon in station_halls
            else form
            for form in forms
        ]
    for deck in rail_decks:
        draw_elevated_rail(
            meshes,
            deck,
            grade,
            rail_approaches,
            station_tracks,
            meshes.rail_deck_hardware,
        )
        for layer, footprint in deck.layer_footprints:
            bridges[layer] = footprint.union(bridges.get(layer, shapely.Polygon()))
    rail_mesh = meshes.get("rail head")
    draw_platform_canopies(meshes, canopy_plans, extent, grade, rail_mesh)
    footprints = [form.polygon for form in forms]
    portal_enclosures = {
        footprint for tunnel in meshes.rail_tunnels for footprint in tunnel.enclosures
    }
    eaves, roofs = plan_roofs(
        footprints,
        [form.bottom for form in forms],
        [form.top for form in forms],
        form_tags,
        np.array(
            [
                form.foundation is not None
                and not form.passages
                and form.station is None
                and form.polygon not in portal_enclosures
                for form in forms
            ]
        ),
    )
    building_meshes = meshes
    clearances = list(stacked_approach_clearances(viaducts)) if forms else []
    meshes.indoor_routes = plan_mounted_indoor_routes(meshes, source, extent, forms)
    indoor_clearances = tuple(
        cut for route in meshes.indoor_routes for cut in route.clearances()
    )
    clearances.extend(indoor_clearances)
    if forms and (meshes.rail_tunnels or meshes.funiculars or clearances):
        if meshes.rail_tunnels:
            clearances.append(rail_tunnel_clearance(meshes.rail_tunnels))
        if meshes.funiculars:
            clearances.append(funicular_clearance(meshes.funiculars))

        def add(material, vertices, faces):
            for clearance in clearances:
                vertices, faces = clearance.subtract(vertices, faces)
            if len(faces):
                meshes.add(material, vertices, faces)

        building_meshes = SimpleNamespace(add=add)
    for index, roof in roofs:
        building_meshes.add(
            "roof tile", roof.surface, np.arange(len(roof.surface)).reshape(-1, 3)
        )
        if len(roof.ends):
            building_meshes.add(
                forms[index].wall, roof.ends, np.arange(len(roof.ends)).reshape(-1, 3)
            )
    neighbours = building_neighbours(
        footprints,
        [form.volumes(eave) for form, eave in zip(forms, eaves, strict=True)],
    )
    fronts = frontages(forms, neighbours, source.features, bodies, meshes, wall_ground)
    for index, footprint in enumerate(footprints):
        if footprint in portal_enclosures:
            fronts.pop(index, None)
    pave_entrances(meshes, fronts)
    for index, (form, adjacent) in enumerate(zip(forms, neighbours, strict=True)):
        rail_enclosure = form.polygon in portal_enclosures
        building(
            building_meshes,
            form,
            eaves[index],
            grade,
            facade_view,
            adjacent,
            fronts.get(index),
            wall_ground,
            rail_enclosure=rail_enclosure,
        )
    for tower in towers.values():
        if extent.intersects(tower.outline):
            draw_bridge_tower(building_meshes, tower)
    deck_levels = (
        *bridges.items(),
        *((deck.layer, deck.footprint) for deck in meshes.pedestrian_overpasses),
        *(
            (deck.outline_layer, deck.footprint)
            for deck in (*viaducts, *meshes.road_bridges, *meshes.bridge_networks)
        ),
    )
    station_platforms = shapely.union_all(
        [hall.platform for hall in station_halls.values() if hall.platform is not None]
    )
    profiled_roads = {
        way
        for deck in (*meshes.road_bridges, *meshes.bridge_networks)
        for way in deck.carriageways
    }
    road_levels = (
        *((deck.layer, deck.pavement) for deck in crossings),
        *((deck.outline_layer, deck.pavement) for deck in viaducts),
        *(
            (feeder.source_layer, feeder.pavement)
            for feeder in meshes.water_bridge_feeders
        ),
        *(
            (deck.outline_layer, deck.footprint)
            for deck in (*meshes.road_bridges, *meshes.bridge_networks)
        ),
    )
    road_gaps = unresolved_road_crossings(transport, road_levels, extent)
    meshes.road_crossing_gaps = tuple(
        gap for group in road_gaps.values() for gap in group
    )
    ramp_links = {}
    ramp_axes = {}
    accepted_axes = (
        contact
        for deck in viaducts
        if isinstance(deck, Viaduct)
        for approach in deck.shore_approaches
        for contact in approach.owned_axes
    )
    packed_axes = (
        contact
        for feeder in meshes.water_bridge_feeders
        if feeder.road_paint is not None
        for contact in feeder.owned_axes
    )
    for level, axis in itertools.chain(
        accepted_axes, packed_axes, meshes.ramp_rail_conflicts
    ):
        ramp_axes.setdefault(level, []).append(axis)
        ramp_links[level] = ramp_links.get(level, shapely.Polygon()).union(
            axis.buffer(0.01, cap_style="flat")
        )
    shared_links = {}
    for feeder in meshes.water_bridge_feeders:
        if feeder.walks.is_empty:
            continue
        for level, axis in feeder.owned_axes:
            if level != feeder.source_layer:
                shared_links.setdefault(level, []).append(
                    axis.buffer(0.01, cap_style="flat")
                )
    shared_links = {
        level: shapely.union_all(axes) for level, axes in shared_links.items()
    }
    profiled_walks = {
        shapely.normalize(deck.source) for deck in meshes.pedestrian_overpasses
    }
    stepped_walks = {
        (deck.layer, axis)
        for deck in crossings
        if deck.steps is not None and deck.stair_route is not None
        for axis in deck.stair_route.axes
    }
    layered_walks = {
        axis
        for passage in meshes.pedestrian_tunnels
        if (bridge := passage.bridge) is not None
        for axis in (bridge.upper, bridge.lower)
    }
    bridgehead_claims = {
        layer: shapely.union_all(areas) for layer, areas in bridgehead_claims.items()
    }
    replaced.update(funicular_outlines)
    for name, geom, prop in source.features:
        if (
            name == "transportation"
            and prop.get("brunnel") != "tunnel"
            and prop.get("class") != "ferry"
            and prop.get("subclass") != "corridor"
        ):
            if at_grade_width(prop) is not None or id(geom) in profiled_roads:
                continue
            kind = route_class(prop)
            if kind == "bridge" and any(geom.equals(outline) for outline in replaced):
                continue
            geometry = shapely.make_valid(geom) if not geom.is_valid else geom
            if gaps := road_gaps.get(id(geom)):
                geometry = geometry.difference(
                    shapely.union_all([gap.axis for gap in gaps])
                )
            if kind == "bridge" and any(
                gap.layer == prop.get("layer", 1) and geometry.intersects(gap.crossings)
                for gap in meshes.road_crossing_gaps
            ):
                continue
            if (
                layered_walks
                and kind == "path"
                and (prop.get("brunnel") == "bridge" or prop.get("layer") == -1)
            ):
                geometry = shapely.union_all(
                    [
                        part
                        for part in shapely.get_parts(geometry)
                        if shapely.normalize(part) not in layered_walks
                    ]
                )
            if (
                (profiled_walks or stepped_walks)
                and kind == "path"
                and prop.get("brunnel") == "bridge"
                and geometry.geom_type.endswith("LineString")
            ):
                geometry = shapely.union_all(
                    [
                        path
                        for path in shapely.get_parts(geometry)
                        if (prop.get("layer", 1), shapely.normalize(path))
                        not in stepped_walks
                        if shapely.normalize(shapely.set_precision(path, 1e-6))
                        not in profiled_walks
                    ]
                )
            if owned := carried.get(id(geom)):
                geometry = geometry.difference(owned)
            material = "sidewalk" if kind == "path" else "road"
            bridge = prop.get("brunnel") == "bridge"
            level = prop.get("layer", 1 if bridge else 0)
            if (
                kind == "path"
                and level in shared_links
                and "LineString" in geometry.geom_type
            ):
                claimed = geometry.intersection(shared_links[level])
                if claimed.length >= min(3.0, 0.8 * geometry.length):
                    geometry = geometry.difference(shared_links[level])
            if kind == "bridge" and any(
                geometry.intersection(axis).length >= 0.8 * axis.length
                for axis in ramp_axes.get(level, ())
            ):
                continue
            if (
                bridge
                and level in ramp_links
                and geometry.geom_type.endswith("LineString")
            ):
                owned = geometry.intersection(ramp_links[level])
                if owned.length > 3.0:
                    geometry = geometry.difference(ramp_links[level])
            clipped = geometry.intersection(extent)
            if (
                kind == "pier"
                and not level
                and not bridge
                and geometry.geom_type.endswith("Polygon")
            ):
                clipped = shapely.union_all(
                    list(polygons(clipped.intersection(bodies)))
                )
            if "LineString" in clipped.geom_type:
                width = {"sidewalk": 1.6, "road": 5.5}[material]
                if kind in ("transit", "rail"):
                    continue
                clipped = clipped.buffer(width / 2, cap_style="flat")
            if bridge and level in bridges:
                clipped = clipped.difference(bridges[level])
            if bridge and level in bridgehead_claims:
                clipped = clipped.difference(bridgehead_claims[level])
            if level > 0 and prop.get("subclass") == "platform":
                clipped = clipped.difference(station_platforms)
            if bridge and (
                kind == "bridge" or (kind in ROAD_WIDTH and material == "road")
            ):
                clipped = clipped.difference(bodies)
            if bridge:
                for viaduct in viaducts:
                    is_outline = kind == "bridge" and level == viaduct.outline_layer
                    if is_outline or id(geom) in viaduct.carriageways:
                        clipped = clipped.difference(viaduct.footprint)
                    if material == "sidewalk":
                        assigned = shapely.union_all(
                            [area for key, area in viaduct.walks if key == id(geom)]
                        )
                        clipped = clipped.difference(assigned)
            if bridge or level:
                # An unfitted DEM cap has no vertical clearance through a deck.
                for upper, footprint in deck_levels:
                    if upper > level and clipped.intersects(footprint):
                        clipped = clipped.difference(footprint)
                for deck in viaducts:
                    if deck.supports is not None and level >= deck.outline_layer:
                        clipped = clipped.difference(deck.footprint)
            if not openings.is_empty:
                clipped = clipped.difference(openings)
            if id(geom) in replaced_walks:
                clipped = clipped.difference(replaced_walks[id(geom)])
            for poly in polygons(clipped):
                cap(
                    meshes,
                    material,
                    poly,
                    lambda xy, rise=0.13 if material == "sidewalk" else 0.035: (
                        source.height(xy) + rise
                    ),
                )
    if meshes.indoor_routes:
        draw_mounted_indoor_routes(meshes, meshes.indoor_routes, indoor_clearances)
    if records := getattr(source, "buried_rails", ()):
        occupied = [
            (
                t.bore.footprint,
                t.bore.points[..., 2].min(),
                t.bore.points[..., 2].max() + t.bore.clearance,
            )
            for t in (*meshes.rail_tunnels, *meshes.pedestrian_tunnels)
        ]
        occupied.extend(
            (shape, low, high)
            for cut in indoor_clearances
            for shape, low, high in zip(
                cut.index.geometries, cut.z_min, cut.z_max, strict=True
            )
        )
        meshes.buried_rails = plan_buried_rails(
            records,
            source.metric,
            source.datum,
            extent,
            WallGround.from_triangles(vertices[terrain_triangles(quads)]),
            occupied=occupied,
        )
        for bore in meshes.buried_rails:
            for material, points, faces in bore.products:
                if len(faces):
                    meshes.add(material, points, faces)
    draw_passage_guards(meshes, (walk.floor for walk in bridge_walks), extent)
    return meshes
