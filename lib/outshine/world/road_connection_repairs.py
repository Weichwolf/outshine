"""Fit pavement joins and verify their contacts on the recomposed scene."""

from dataclasses import dataclass, replace
from itertools import chain

import numpy as np
import shapely

from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.road_bridge_networks import ROAD_DECK_GUARD_WIDTH_M
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    FittedRoadConnection,
    fit_prepared_road_span,
    prepare_road_span,
)
from outshine.architecture.transport.route_class import route_class, route_storey
from outshine.architecture.transport.surface import slab_for_rendering
from outshine.architecture.transport.viaducts import (
    DEFAULT_ROAD_CLEARANCE_M,
    viaduct_columns,
)
from outshine.contracts import Mesh
from outshine.geometry.polygons import polygons
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    has_matching_surface,
)
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)

from .road_deck_repairs import _lower_surfaces, keeps_deck_headroom
from .road_overpass_replacements import _surface, rail_clearance_sweep
from .road_path_relocations import keeps_path_relocations, retired_path_floors
from .road_walk_passages import keeps_passage


@dataclass(frozen=True, slots=True)
class RoadConnectionRepair:
    connection: FittedRoadConnection
    cuts: shapely.Geometry
    floors: tuple
    path_moves: tuple = ()

    def with_ground_replaced(self, cuts):
        if not cuts.intersects(self.connection.road.footprint):
            return self
        floors = []
        for name, floor, domain, clearance in self.floors:
            if name in CARRIAGEWAY_MATERIALS:
                domain = domain.difference(cuts)
            if domain.area > CONTACT_TOLERANCE_M**2:
                floors.append((name, floor, domain, clearance))
        return replace(self, cuts=self.cuts.union(cuts), floors=tuple(floors))


@dataclass(frozen=True, slots=True)
class RaisedRoadClearance:
    floors: tuple
    ceilings: tuple
    columns: shapely.Geometry
    coupled_lower: shapely.Geometry


def replaced_bridge_outlines(features, sections, extent):
    if not sections:
        return frozenset()
    levels = {level for _, level in sections}
    outlines, carriers = [], []
    for name, shape, tags in features:
        bridge = tags.get("brunnel") == "bridge"
        level = tags.get("layer", 1 if bridge else 0)
        if name != "transportation" or level not in levels:
            continue
        kind = route_class(tags)
        if bridge and kind == "bridge" and shape.geom_type.endswith("Polygon"):
            outlines.append((shape, level))
        elif (
            (bridge or level > 0)
            and tags.get("brunnel") != "tunnel"
            and kind != "ferry"
            and shape.geom_type.endswith("LineString")
            and not any(route_storey(tags))
        ):
            carriers.append((shape, level, tags.get("id")))
    index = shapely.STRtree([shape for shape, _, _ in carriers])
    retired = set()
    for shape, level in outlines:
        parts = tuple(polygons(shapely.make_valid(shape).intersection(extent)))
        if parts and all(
            _outline_carriers_covered(part, level, sections, carriers, index)
            for part in parts
        ):
            retired.add(id(shape))
    return frozenset(retired)


def _outline_carriers_covered(outline, level, sections, carriers, index):
    matched = False
    for j in index.query(outline, "intersects"):
        axis, other_level, owner = carriers[j]
        if level != other_level:
            continue
        inside = axis.intersection(outline)
        if inside.length <= CONTACT_TOLERANCE_M:
            continue
        covered = sections.get((owner, level))
        if covered is None or inside.difference(covered).length > CONTACT_TOLERANCE_M:
            return False
        matched = True
    return matched


def _retained_floors(world, area, cuts, *, fitted_only=True, path_cuts=None):
    for name, floor, domain, clearance in _lower_surfaces(
        world, area, fitted_only=fitted_only
    ):
        if name in CARRIAGEWAY_MATERIALS:
            domain = domain.difference(cuts)
        elif path_cuts and name in path_cuts:
            domain = domain.difference(path_cuts[name])
        if domain.area > CONTACT_TOLERANCE_M**2:
            if fitted_only:
                used, indices = np.unique(floor.triangles, return_inverse=True)
                floor = Mesh(floor.vertices[used], indices.reshape(-1, 3))
            yield name, floor, domain, clearance


def independent_ground_carriageways(features, reach, replaced):
    return shapely.union_all(
        [
            route_area(axis, metres)
            for name, axis, row in features
            if name == "transportation"
            and route_class(row) != "path"
            and row.get("id") not in replaced
            and axis.intersects(reach)
            and (metres := at_grade_width(row)) is not None
        ]
    )


def protected_road_cuts(source, layout):
    reach = layout.cuts.buffer(CONTACT_TOLERANCE_M, join_style="mitre")
    crossed = independent_ground_carriageways(
        source.features, reach, layout.ground_sources
    )
    return reach.difference(crossed)


def _clearance_floors(source, floors, footprint):
    for name, floor, domain, clearance in floors:
        if name == "rail ballast":
            axes = getattr(source, "surface_rail_lines", ())
            supported = [
                axis
                for axis in axes
                if axis.intersection(domain).length > CONTACT_TOLERANCE_M
            ]
            if supported:
                domain = domain.union(rail_clearance_sweep(supported, footprint))
        yield floor, domain, clearance


def crosses_above_road_span(deck, layout, layer):
    if not deck.footprint.intersects(layout.footprint):
        return False
    if deck.outline_layer > layout.clearance_layer(layer):
        return True
    if deck.outline_layer <= 0 or layout.cuts.is_empty:
        return False
    overlap = deck.footprint.intersection(layout.footprint)
    return overlap.area > CONTACT_TOLERANCE_M**2 and layout.cuts.covers(overlap)


def _crossing_regions(deck, layout, layer, observed_sections):
    overhead = crosses_above_road_span(deck, layout, layer)
    if observed_sections:
        ceilings, floors = [], []
        for crossing in polygons(deck.footprint.intersection(layout.footprint)):
            levels = {
                level
                for _, level, axis in observed_sections
                if axis.intersection(crossing).length > CONTACT_TOLERANCE_M
            }
            if len(levels) == 1 and deck.outline_layer not in levels:
                above = deck.outline_layer > next(iter(levels))
            else:
                above = overhead
            (ceilings if above else floors).append(crossing)
        if ceilings and (not overhead or floors):
            return shapely.union_all(ceilings), shapely.union_all(floors)
        if floors and not ceilings:
            return shapely.Polygon(), shapely.Polygon()
    return (layout.footprint if overhead else shapely.Polygon()), shapely.Polygon()


def _overhead_surfaces(
    world,
    layout,
    layer,
    revised_soffits,
    road_supports,
    observed_sections,
    removed_owners,
):
    if "bridge deck" not in world:
        return
    vertices, faces = world["bridge deck"]
    for surface in world.viaduct_surfaces:
        deck = surface.deck
        if (
            id(deck) in removed_owners
            or deck.outline_id is None
            or deck.stack_spacing is not None
            or deck.steel_truss
            or deck.shore_approaches
        ):
            continue
        ceiling, lower = _crossing_regions(deck, layout, layer, observed_sections)
        if ceiling.is_empty:
            continue
        buffer = (vertices, faces[surface.faces["bridge deck"]])
        if revised_soffits:
            buffer = revised_soffits.get((deck.outline_id, deck.outline_layer), buffer)
        soffit, domain = _surface({"deck": buffer}, "deck", ceiling, underside=True)
        if domain.area > CONTACT_TOLERANCE_M**2:
            yield (
                id(deck),
                surface.faces,
                soffit,
                domain,
                tuple(
                    column
                    for _, column in viaduct_columns(deck)
                    if ceiling.intersects(column)
                ),
                lower,
            )
    for surface in world.road_bridge_surfaces:
        road = surface.network
        ceiling, lower = _crossing_regions(road, layout, layer, observed_sections)
        if ceiling.is_empty:
            continue
        buffer = (vertices, faces[surface.faces["bridge deck"]])
        piers = surface.piers
        if road_supports and id(road) in road_supports:
            buffer, piers = road_supports[id(road)]
        soffit, domain = _surface({"deck": buffer}, "deck", ceiling, underside=True)
        if domain.area > CONTACT_TOLERANCE_M**2:
            yield (
                id(road),
                surface.faces,
                soffit,
                domain,
                tuple(pier for pier in piers if ceiling.intersects(pier)),
                lower,
            )


def _raised_clearance(
    world,
    layout,
    layer,
    *,
    revised_soffits=None,
    road_supports=None,
    observed_sections=(),
    coupled_owners=frozenset(),
    removed_owners=frozenset(),
):
    area = layout.footprint
    overhead = tuple(
        _overhead_surfaces(
            world,
            layout,
            layer,
            revised_soffits,
            road_supports,
            observed_sections,
            removed_owners,
        )
    )
    ceilings = [
        (soffit, domain, DEFAULT_ROAD_CLEARANCE_M)
        for owner, _, soffit, domain, _, _ in overhead
        if owner not in coupled_owners
    ]
    columns = [column for _, _, _, _, piers, _ in overhead for column in piers]
    excluded = {
        owner: (sections, lower) for owner, sections, _, _, _, lower in overhead
    }
    for record in world.viaduct_surfaces:
        if (owner := id(record.deck)) in removed_owners:
            excluded[owner] = record.faces, shapely.Polygon()
    if coupled_owners:
        for record in world.viaduct_surfaces:
            if (owner := id(record.deck)) in coupled_owners and owner not in excluded:
                excluded[owner] = record.faces, area
        for record in world.road_bridge_surfaces:
            if (
                owner := id(record.network)
            ) in coupled_owners and owner not in excluded:
                excluded[owner] = record.faces, area
    floors = []
    coupled_lower = []
    for name, part in {
        "bridge deck": slice(None),
        **world.support.raised_pavement_faces,
    }.items():
        if name not in world:
            continue
        vertices, faces = map(np.asarray, world[name])
        faces = faces[part]
        if excluded:
            keep = np.ones(len(faces), dtype=bool)
            begin = part.start or 0
            for owner, (sections, lower) in excluded.items():
                if (above := sections.get(name)) is None:
                    continue
                start = max(0, above.start - begin)
                stop = min(len(faces), above.stop - begin)
                if start < stop:
                    keep[start:stop] = False
                    if not lower.is_empty:
                        floor, domain = _surface(
                            {"deck": (vertices, faces[start:stop])}, "deck", lower
                        )
                        if domain.area > CONTACT_TOLERANCE_M**2:
                            if owner in coupled_owners:
                                coupled_lower.append(domain)
                            else:
                                floors.append((floor, domain, DEFAULT_ROAD_CLEARANCE_M))
            faces = faces[keep]
        floor, domain = _surface({"deck": (vertices, faces)}, "deck", area)
        if domain.area > CONTACT_TOLERANCE_M**2:
            floors.append((floor, domain, DEFAULT_ROAD_CLEARANCE_M))
    clearance_layer = layout.clearance_layer(layer)
    for record in world.road_bridge_surfaces:
        road = record.network
        if not road.through_trusses or (road_supports and id(road) in road_supports):
            continue
        upper = road.outline_layer > clearance_layer or crosses_above_road_span(
            road, layout, layer
        )
        for truss in road.through_trusses:
            overlap = area.intersection(truss.footprint)
            if overlap.area <= CONTACT_TOLERANCE_M**2:
                continue
            if not upper and road.outline_layer == clearance_layer:
                columns.append(overlap)
                continue
            metal = {"truss": (truss.mesh.vertices, truss.mesh.triangles)}
            surface, domain = _surface(metal, "truss", overlap, underside=upper)
            if domain.area > CONTACT_TOLERANCE_M**2:
                (ceilings if upper else floors).append(
                    (surface, domain, DEFAULT_ROAD_CLEARANCE_M)
                )
    return RaisedRoadClearance(
        tuple(floors),
        tuple(ceilings),
        shapely.union_all(columns),
        shapely.union_all(coupled_lower),
    )


def prepare_road_connection(
    source,
    world,
    layout,
    tags,
    ground,
    pavement,
    elevation,
    occupied,
    *,
    observed_sections=(),
    coupled_owners=frozenset(),
    removed_owners=frozenset(),
    path_cuts=None,
):
    cuts = protected_road_cuts(source, layout)
    floors = tuple(
        _retained_floors(
            world, layout.footprint, cuts, fitted_only=False, path_cuts=path_cuts
        )
    )
    raised = _raised_clearance(
        world,
        layout,
        tags.get("layer", 1),
        observed_sections=observed_sections,
        coupled_owners=coupled_owners,
        removed_owners=removed_owners,
    )
    span = prepare_road_span(
        replace(layout, cuts=cuts),
        tags,
        ground,
        elevation,
        cut_depth_m=SLAB_DEPTH,
        occupied=occupied.union(raised.columns),
        ground_pavement=pavement,
        lower=(*_clearance_floors(source, floors, layout.footprint), *raised.floors),
        upper=raised.ceilings,
        coupled_lower=raised.coupled_lower,
    )
    return span, cuts


def fit_road_connection(
    source,
    world,
    layout,
    tags,
    ground,
    pavement,
    elevation,
    occupied,
    *,
    observed_sections=(),
    removed_owners=frozenset(),
    deadline=None,
    path_moves=(),
    path_cuts=None,
    walk_opening=None,
):
    if layout.span_seams:
        return None
    if path_moves:
        path_cuts = retired_path_floors(
            world, source.features, layout.footprint, path_moves
        )
    if path_moves and not any(
        cut.area > CONTACT_TOLERANCE_M**2 for cut in path_cuts.values()
    ):
        return None
    span, cuts = prepare_road_connection(
        source,
        world,
        layout,
        tags,
        ground,
        pavement,
        elevation,
        occupied,
        observed_sections=observed_sections,
        removed_owners=removed_owners,
        path_cuts=path_cuts,
    )
    if span is None:
        return None
    connection = fit_prepared_road_span(
        span, tags.get("layer", 1), ground, deadline=deadline, walk_opening=walk_opening
    )
    if connection is None:
        return None
    if path_moves:
        road = replace(
            connection.road,
            relocated_walks=path_moves,
            ground_replacements=tuple(move.replacement for move in path_moves),
        )
        connection = replace(connection, road=road)
    return RoadConnectionRepair(
        connection,
        cuts,
        tuple(_retained_floors(world, layout.footprint, cuts, path_cuts=path_cuts)),
        path_moves,
    )


def _keeps_seams(world, connection):
    road = connection.road
    pavement = indexed_surface_elevations(world["road"])
    ground = indexed_surface_elevations(world.ground_pavement("road"))
    seams = chain(
        ((edge, ground) for edge in road.ground_anchors),
        ((contact.edge, pavement) for contact in connection.contacts),
        ((edge, pavement) for edge in connection.span_seams),
    )
    for shape, outside in seams:
        if not _keeps_contact(road, shape, outside):
            return False
    return True


def _keeps_contact(road, shape, outside):
    for edge in shapely.get_parts(shape):
        if edge.geom_type != "LineString" or edge.length <= CONTACT_TOLERANCE_M:
            return False
        ends = np.asarray(edge.coords)[[0, -1]]
        along = ends[1] - ends[0]
        step = 0.001 * along[::-1] * [-1, 1] / np.linalg.norm(along)
        points = shapely.get_coordinates(
            shapely.line_interpolate_point(
                edge, np.linspace(0.05, 0.95, 25), normalized=True
            )
        )
        if not shapely.contains_xy(road.footprint, *(points[len(points) // 2] + step)):
            step = -step
        expected = road.height(points + step)
        adjacent = outside(points - step, ceiling=expected + PAVEMENT_SEAM_M)
        if not np.isfinite(expected).all() or not np.allclose(
            adjacent, expected, rtol=0, atol=PAVEMENT_SEAM_M
        ):
            return False
    return True


def accepts_road_connection(world, repair):
    connection = repair.connection
    road = connection.road
    if not any(network is road for network in world.architecture.bridge_networks):
        return False
    footprint = road.footprint
    slab, count = slab_for_rendering(road.solid, len(road.top.triangles))
    surface = (
        road.top if slab is road.solid else Mesh(slab.vertices, slab.triangles[:count])
    )
    pavement_area = shapely.union_all(
        shapely.polygons(surface.vertices[surface.triangles, :2])
    )
    if slab is road.solid:
        uncovered = footprint.difference(pavement_area.buffer(CONTACT_TOLERANCE_M))
        if uncovered.area > CONTACT_TOLERANCE_M**2:
            return False
    pavement, _ = _surface(world, "road", pavement_area)
    if (
        pavement is None
        or not has_matching_surface(pavement, surface, pavement_area, PAVEMENT_SEAM_M)
        or not _keeps_seams(world, connection)
        or not keeps_path_relocations(world, repair.path_moves)
        or not keeps_passage(world, road)
        or not keeps_deck_headroom(
            world, road, footprint.buffer(-ROAD_DECK_GUARD_WIDTH_M)
        )
    ):
        return False
    retained = {
        name: (floor, area)
        for name, floor, area, _ in _retained_floors(world, footprint, repair.cuts)
    }
    return all(
        name in retained
        and has_matching_surface(retained[name][0], floor, domain, PAVEMENT_SEAM_M)
        for name, floor, domain, _ in repair.floors
    )
