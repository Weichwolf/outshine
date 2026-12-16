"""Resolve shared water crossing landings, terrain contacts and crossings."""

from dataclasses import dataclass

import shapely

from .bridge_junctions import clip_bank_junctions
from .bridge_passages import bridge_terrain
from .fords import fit_fords
from .passage_pavement import GroundSections
from .stacked_bridge_feeders import fit_water_bridge_feeders
from .water_bridge_forks import fit_water_bridge_forks


@dataclass(frozen=True, slots=True, eq=False)
class WaterCrossingSite:
    original: tuple
    crossings: tuple
    joined_spans: tuple
    passages: tuple
    approaches: tuple
    junctions: tuple
    feeders: tuple
    fords: tuple
    bridgehead_patches: tuple
    bank_boundary: tuple
    openings: shapely.Geometry
    junction_area: shapely.Geometry


def fit_water_crossing_site(
    source,
    extent,
    vertices,
    quads,
    height,
    *,
    water,
    water_plan,
    bodies,
    roads,
    crossings,
    viaducts,
    approaches,
    stairs,
    transport,
    structures,
    building_volumes,
    bridgeheads,
    bridge_networks,
    walk_edges=(),
):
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
            walk_edges=walk_edges,
        )
        joined = {id(span) for span in joined_spans}
        supported = [
            old
            for old, fitted in zip(original, crossings, strict=True)
            if not old.requires_bank_fit or id(fitted.span) in joined
        ]
        if len(supported) == len(original):
            break
        # A speculative walkway must not displace a mapped crossing.
        primary = [
            deck for deck in original if not (deck.follows_path and deck.route_context)
        ]
        original = primary if len(primary) < len(original) else supported
    feeders = ()
    if crossings and (
        getattr(source, "road_bridge_feeders", None) is not None
        or getattr(source, "shared_bridge_feeders", None) is not None
    ):
        crossings, feeders = fit_water_bridge_feeders(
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
                        for deck in bridge_networks
                        for apron in deck.aprons
                    ),
                    *(head.terrain.footprint for head in bridgeheads),
                    *(stair.footprint for stair in stairs),
                ]
            ),
        )
        junctions.extend(
            clip_bank_junctions(
                (
                    feeder.walk_landing
                    for feeder in feeders
                    if feeder.walk_landing is not None
                ),
                extent,
            )
        )
    crossings, fork_feeders, fork_banks = fit_water_bridge_forks(
        source,
        crossings,
        vertices,
        quads,
        shapely.union_all([body.footprint for body in water_plan]),
        shapely.union_all([bodies, *(p.footprint for p in (*junctions, *feeders))]),
    )
    feeders = (*feeders, *fork_feeders)
    junctions.extend(clip_bank_junctions(fork_banks, extent))
    junctions.extend(
        clip_bank_junctions(
            (apron for deck in bridge_networks for apron in deck.aprons),
            extent,
        )
    )
    head_terrain = tuple(
        clip_bank_junctions((head.terrain for head in bridgeheads), extent)
    )
    if head_terrain:
        replaced = shapely.union_all([patch.footprint for patch in head_terrain])
        junctions = [
            *clip_bank_junctions(junctions, extent.difference(replaced)),
            *head_terrain,
        ]
    fords = (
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
    junctions.extend(ford.ground for ford in fords)
    bank_boundary = tuple(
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
    return WaterCrossingSite(
        original=tuple(original),
        crossings=tuple(crossings),
        joined_spans=tuple(joined_spans),
        passages=tuple(passages),
        approaches=tuple(approaches),
        junctions=tuple(junctions),
        feeders=tuple(feeders),
        fords=fords,
        bridgehead_patches=head_terrain,
        bank_boundary=bank_boundary,
        openings=openings,
        junction_area=junction_area,
    )
