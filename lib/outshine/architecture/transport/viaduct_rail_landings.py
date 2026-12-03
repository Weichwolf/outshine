"""Join a viaduct track to its mapped rail formation on land."""

from dataclasses import dataclass

import numpy as np
import shapely
from shapely.ops import substring

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.sampling import SurfaceSampler
from outshine.terrain.ground_surface import at_grade_width, route_area

from .bridge_passages import route_sections
from .rail_approaches import (
    MAXIMUM_BALLAST_CUT,
    RAIL_CONTACT_TOLERANCE_M,
    RailFormation,
)
from .rail_hardware import bake_rail_sleepers, build_rail_hardware
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .rail_profiles import fit_ballast
from .route_tiles import geography
from .viaduct_tracks import rail_hardware_is_supported, seat_rail_ends
from .viaducts import Viaduct

# Allow one ballast layer of additional formation cut at a viaduct approach.
MAXIMUM_LANDING_AXIS_CUT_M = MAXIMUM_BALLAST_CUT + BALLAST_DEPTH


@dataclass(frozen=True, slots=True)
class ViaductRailLanding:
    deck: Viaduct
    track: shapely.LineString
    deck_bed: shapely.Geometry
    land_bed: shapely.Geometry
    formation: RailFormation
    products: tuple


def _end_candidates(source, deck, track, extent, ports):
    observed = {
        xy
        for mapped in source.viaduct_rail_courses.get(deck.outline_layer, ())
        if mapped.recipe == track.recipe
        and track.axis.difference(mapped.axis.buffer(RAIL_CONTACT_TOLERANCE_M)).length
        <= RAIL_CONTACT_TOLERANCE_M
        for xy in (mapped.axis.coords[0], mapped.axis.coords[-1])
        if (deck.outline_layer, xy) in ports and extent.covers(shapely.Point(xy))
    }
    if not observed:
        return
    for _, course in source.surface_rail_courses:
        if course.coords[0] not in observed and course.coords[-1] not in observed:
            continue
        design = source.rail_design_for(course)
        if design is None or design.track != track.recipe:
            continue
        for axis in (course, shapely.reverse(course)):
            contact = shapely.Point(axis.coords[0])
            if axis.coords[0] not in observed:
                continue
            for carried in (track.axis, shapely.reverse(track.axis)):
                cap = np.asarray(carried.coords[-1])
                if contact.distance(shapely.Point(cap)) > BALLAST_WIDTH / 2:
                    continue
                incoming = cap - carried.coords[-2]
                outgoing = np.subtract(axis.coords[1], axis.coords[0])
                if incoming @ outgoing > 0:
                    yield carried, axis


def _land_profile(
    deck, carried, ground, height, *, maximum_axis_cut=MAXIMUM_BALLAST_CUT
):
    split = max(0, carried.length - BALLAST_WIDTH)
    overlap = substring(carried, split, carried.length)
    lead = shapely.remove_repeated_points(
        shapely.LineString([*overlap.coords, *ground.coords]), tolerance=1e-7
    )
    layout = route_sections(lead, BALLAST_WIDTH)
    if layout is None:
        return None
    stations, sections, _, footprint = layout
    xy = sections.mean(axis=1)
    prior = height(xy) + BALLAST_DEPTH
    if not np.isfinite(prior).all():
        return None
    contact = np.searchsorted(stations, overlap.length - 1e-6)
    pinned = xy[: contact + 2]
    bed = fit_ballast(
        stations,
        sections,
        prior,
        prior - maximum_axis_cut,
        fixed_stations=(
            *enumerate(deck.height(pinned) + BALLAST_DEPTH),
            (len(xy) - 1, prior[-1]),
        ),
    )
    if bed is None:
        return None
    prefix = np.asarray(substring(carried, 0, split).coords)[:-1]
    return np.vstack((prefix, xy)), xy, sections[-1], footprint, bed


def _fit_landing(
    source, deck, track, carried, ground, extent, blocked, *, maximum_axis_cut
):
    fit = _land_profile(
        deck, carried, ground, source.covered_height, maximum_axis_cut=maximum_axis_cut
    )
    if fit is None:
        return None
    axis, ground_axis, tail, ribbon, bed = fit
    corridor = ribbon.difference(deck.footprint)
    roads = shapely.union_all(
        [
            route_area(line, width)
            for name, line, tags in source.viaduct_context
            if name == "transportation"
            and (width := at_grade_width(tags)) is not None
            and line.dwithin(corridor, width)
        ]
    )
    land = corridor.difference(blocked.union(roads))
    local = land.intersection(extent)
    if local.geom_type != "Polygon" or local.is_empty:
        return None
    deck_bed = (
        route_area(shapely.LineString(axis), BALLAST_WIDTH)
        .intersection(deck.footprint)
        .difference(
            shapely.union_all([deck.lane_space, *(area for _, area in deck.walks)])
        )
    )
    support = deck_bed.union(land).buffer(RAIL_CONTACT_TOLERANCE_M)
    clip = extent.union(corridor.envelope)
    hardware, _ = build_rail_hardware(axis, 0.0, track.recipe)
    if not rail_hardware_is_supported(hardware, clip, support):
        seated = seat_rail_ends(axis, support, track.recipe)
        if seated is None:
            return None
        hardware, _ = build_rail_hardware(seated, 0.0, track.recipe)
        if not rail_hardware_is_supported(hardware, clip, support):
            return None
    openings = local.boundary.intersection(
        shapely.union_all(
            [deck.footprint.boundary, extent.boundary, shapely.LineString(tail)]
        )
    )
    profile = SurfaceSampler(bed, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M)
    formation = RailFormation(
        local,
        ground_axis,
        profile,
        open_ends=tuple(shapely.get_parts(openings)),
        gauge_m=track.recipe.gauge_m,
    )
    products = []
    deck_zone = deck.footprint.buffer(RAIL_CONTACT_TOLERANCE_M)
    shapely.prepare(deck_zone)
    for material, mesh in (
        ("rail head", hardware.rails),
        ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
    ):
        points, faces = crop_triangles(mesh.vertices, mesh.triangles, extent.bounds)
        points = np.asarray(points).copy()
        xy = points[:, :2]
        on_deck = shapely.intersects_xy(deck_zone, *xy.T)
        land_z = profile.partition_heights(xy[~on_deck])
        if not np.isfinite(land_z).all():
            return None
        points[~on_deck, 2] += land_z
        points[on_deck, 2] += deck.height(xy[on_deck]) + BALLAST_DEPTH
        products.append((material, points, faces))
    return ViaductRailLanding(
        deck, track.axis, deck_bed, land, formation, tuple(products)
    )


def plan_viaduct_rail_landings(source, decks, extent, blocked):
    graph = getattr(source, "transport_graph", None)
    if graph is None:
        return ()
    ports = {
        (p.structure.domain[1], tuple(source.metric(*geography(p.ground.point))[0]))
        for p in graph.portals
        if p.ground.domain[0] == "rail" and p.structure.domain[2] == "bridge"
    }
    if not ports:
        return ()
    candidates = []
    for deck in decks:
        for track in deck.tracks:
            ends = tuple(_end_candidates(source, deck, track, extent, ports))
            if len(ends) == 1:
                candidates.append((deck, track, *ends[0]))
    landings = []
    for maximum_axis_cut in (MAXIMUM_BALLAST_CUT, MAXIMUM_LANDING_AXIS_CUT_M):
        rejected = []
        for deck, track, carried, ground in candidates:
            fit = _fit_landing(
                source,
                deck,
                track,
                carried,
                ground,
                extent,
                blocked,
                maximum_axis_cut=maximum_axis_cut,
            )
            if fit is None:
                rejected.append((deck, track, carried, ground))
                continue
            landings.append(fit)
            blocked = blocked.union(fit.formation.footprint)
        candidates = rejected
    return tuple(landings)
