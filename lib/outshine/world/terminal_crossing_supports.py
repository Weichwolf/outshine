"""Plan the replacement of columns obstructing a coupled road terminal."""

import shapely

from outshine.architecture.transport.road_bridge_bents import draw_road_bridge_bents
from outshine.architecture.transport.road_bridge_piers import draw_road_bridge_piers
from outshine.architecture.transport.road_bridges import PIER_INTERVAL_M
from outshine.architecture.transport.road_support_layout import (
    MAX_COLUMN_REACH_M,
    fit_road_support_layout,
)
from outshine.architecture.transport.surface import slab_for_rendering
from outshine.architecture.transport.viaducts import DEFAULT_ROAD_CLEARANCE_M
from outshine.geometry.mesh_buffers import MeshBuffers

from .returning_road_repairs import _fit_group
from .road_connection_repairs import crosses_above_road_span
from .road_deck_repairs import _lower_surfaces
from .road_overpass_replacements import _surface


def _blocking_columns(scene, layouts, styles, revisable):
    for record in scene.road_bridge_surfaces:
        road = record.network
        if (
            id(road) not in revisable
            or road.piers is not None
            or road.relocated_columns
        ):
            continue
        sweep = shapely.union_all(
            [
                layout.footprint
                for layout, tags in zip(layouts, styles, strict=True)
                if crosses_above_road_span(road, layout, tags["layer"])
            ]
        )
        removed = tuple(pier for pier in record.piers if pier.intersects(sweep))
        if removed:
            yield record, removed


def _deck_structure(deck):
    buffer = MeshBuffers()
    solid, count = slab_for_rendering(deck.solid, len(deck.top.triangles))
    buffer.add("bridge deck", solid.vertices, solid.triangles[count:])
    draw_road_bridge_bents(buffer, deck.bents)
    draw_road_bridge_piers(buffer, deck.relocated_piers)
    for truss in deck.through_trusses:
        buffer.add("bridge deck", truss.mesh.vertices, truss.mesh.triangles)
    return buffer["bridge deck"]


def _fit_replacement(scene, road, record, removed, layouts, fitted, deadline):
    removed_area = shapely.union_all(removed)
    extent = removed_area.buffer(PIER_INTERVAL_M + MAX_COLUMN_REACH_M).envelope
    ground, _ = _surface(scene, "ground", extent)
    if ground is None:
        return None
    available = tuple(
        (floor, domain, gap)
        for _, floor, domain, gap in _lower_surfaces(scene, extent, fitted_only=True)
    )
    proposed = tuple(
        (floor, layout.footprint, DEFAULT_ROAD_CLEARANCE_M)
        for layout, floor in zip(layouts, fitted, strict=True)
    )
    reserved = shapely.union_all(
        [
            *(domain for _, domain, _ in (*available, *proposed)),
            *(layout.cuts for layout in layouts),
        ]
    )
    blocked = shapely.union_all(
        [
            *scene.architecture.building_footprints,
            *(
                other.network.footprint
                for other in scene.road_bridge_surfaces
                if other is not record
            ),
            *(deck.deck.footprint for deck in scene.viaduct_surfaces),
        ]
    ).intersection(extent)
    return fit_road_support_layout(
        road,
        removed,
        record.piers,
        ground,
        reserved,
        blocked,
        (*available, *proposed),
        deadline,
    )


def fit_terminal_under_revised_supports(
    source,
    scene,
    layouts,
    styles,
    ground,
    pavement,
    occupied,
    openings,
    deadline,
    revisable,
):
    obstructions = tuple(_blocking_columns(scene, layouts, styles, revisable))
    if len(obstructions) != 1:
        return None
    ((record, removed),) = obstructions
    road = record.network
    retained = tuple(
        pier for pier in record.piers if all(pier is not old for old in removed)
    )
    trial = {id(road): (_deck_structure(road), retained)}
    arguments = (
        source,
        scene,
        layouts,
        styles,
        ground,
        pavement,
        occupied,
        openings,
        None,
        deadline,
    )
    draft = _fit_group(*arguments, road_supports=trial)
    if draft is None:
        return None
    revised = _fit_replacement(
        scene, road, record, removed, layouts, draft[1], deadline
    )
    if revised is None:
        return None
    revised_columns = (
        *retained,
        *(pier.footprint for pier in revised.relocated_columns),
    )
    structure = {id(road): (_deck_structure(revised), revised_columns)}
    fit = _fit_group(*arguments, road_supports=structure)
    if fit is not None:
        return fit, {id(road): revised}
    return None
