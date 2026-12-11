"""Find observed ramp sections absent from the emitted road surfaces."""

import shapely

from outshine.architecture.transport.road_deck_connection import PAVEMENT_SEAM_M
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import CARRIAGEWAY_MATERIALS

from .road_surface_contacts import owned_road_surface


def _pavement_coverage(world, records, area):
    footprints = []
    for record in records:
        for material in CARRIAGEWAY_MATERIALS:
            if material in record.faces:
                _, footprint = owned_road_surface(world, record, material, area)
                if not footprint.is_empty:
                    footprints.append(footprint)
    return shapely.union_all(footprints).buffer(PAVEMENT_SEAM_M)


def covers_departure_gap(sections, gaps):
    return any(
        way == missing_way
        and layer == missing_layer
        and axis.intersection(missing).length > CONTACT_TOLERANCE_M
        for way, layer, axis in sections
        for missing_way, missing_layer, missing in gaps
    )


def _exit_gaps(world, exit, records, interior, width, claimed):
    missing = []
    for way, layer, axis in exit.course.sections[: -exit.ground_section_count]:
        if (way, layer) in claimed:
            continue
        observed = axis.intersection(interior)
        if observed.length <= CONTACT_TOLERANCE_M:
            continue
        area = observed.buffer(PAVEMENT_SEAM_M)
        coverage = _pavement_coverage(
            world,
            (
                record
                for owner, record in records
                if owner.outline_layer == layer and owner.footprint.intersects(area)
            ),
            area,
        )
        missing.extend(
            (way, layer, part)
            for part in shapely.get_parts(observed.difference(coverage))
            if part.geom_type == "LineString" and part.length > CONTACT_TOLERANCE_M
        )
    if not missing:
        return
    merged = shapely.line_merge(shapely.union_all([part for _, _, part in missing]))
    gaps = shapely.union_all(
        [part for part in shapely.get_parts(merged) if part.length >= width]
    )
    yield from (
        (way, layer, part)
        for way, layer, part in missing
        if part.intersection(gaps).length > CONTACT_TOLERANCE_M
    )


def unbuilt_departure_sections(world, split, exits, width, extent, claimed):
    ground_exits = [exit for exit in exits if exit.deck is None]
    if not ground_exits or len(ground_exits) == len(exits):
        return ()
    seat = shapely.Point(split)
    through = tuple(
        record
        for record in world.viaduct_surfaces
        for exit in exits
        if exit.deck is not None
        and record.deck.outline_id == exit.deck.outline_id
        and record.deck.outline_layer == exit.deck.outline_layer
        and record.deck.footprint.covers(seat)
    )
    if not through or not _pavement_coverage(world, through, seat.buffer(width)).covers(
        seat
    ):
        return ()

    records = (
        *((record.deck, record) for record in world.viaduct_surfaces),
        *((record.network, record) for record in world.road_bridge_surfaces),
    )
    interior = extent.buffer(-width / 2)
    return tuple(
        part
        for exit in ground_exits
        for part in _exit_gaps(world, exit, records, interior, width, claimed)
    )
