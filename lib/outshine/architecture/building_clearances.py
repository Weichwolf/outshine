"""Local occupancy conflicts between ordinary buildings, traffic and open water."""

from dataclasses import replace
from hashlib import blake2b

import numpy as np
import shapely

from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.rail_parameters import TRACK_HALF_WIDTH
from outshine.contracts import (
    BuildingFootprint,
    FootprintAdjustment,
    HeightInterval,
    Mesh,
    Reservation,
)
from outshine.geometry.polygons import polygonal_area, polygons
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    ROAD_WIDTH,
    at_grade_routes,
    at_grade_width,
    ground_route_parts,
    route_area,
)
from outshine.water.connected_water import OPEN_CHANNEL, STILL_WATER

from .buildings.building_foundations import (
    SINK_M,
    building_foundations,
    uses_foundation,
)
from .buildings.building_passages import PORTAL_WIDTH_M
from .buildings.structures import classify_structure_marker
from .transport.bridges import cap_mesh
from .transport.deck_clearance import DeckClearance, support_reservation
from .transport.rail_hardware import RAIL_TOP_ABOVE_BED
from .transport.rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH
from .transport.rail_vehicle import passenger_reservation
from .transport.relative_walk_approaches import (
    relative_walk_approaches,
    relative_walk_layer,
)
from .transport.road_bridge_networks import RoadBridgeNetwork, network_dry_supports
from .transport.road_bridges import RoadBridge, road_bridge_supports
from .transport.route_class import NON_PUBLIC, route_class, route_storey
from .transport.viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct, carried_clearance

OVERLAY_GRID_M = 1e-6
OPEN_WATER_COVER = (
    OPEN_CHANNEL | STILL_WATER | {"ocean", "sea", "tidal_channel", "ditch", "drain"}
)


def _outline_key(outline, source):
    if hasattr(source, "metres"):
        origin = [source.lon, source.lat]
        outline = shapely.transform(
            outline,
            lambda xy: np.round(xy / source.metres + origin, 8),
        )
    payload = shapely.to_wkb(shapely.normalize(outline), byte_order=1)
    return int.from_bytes(blake2b(payload, digest_size=8).digest(), "big")


def _source_key(kind, observed, shape, source):
    return (
        f"{kind}:{observed}"
        if observed
        else f"{kind}-outline:{_outline_key(shape, source):016x}"
    )


def _bent_reservations(owner, bent):
    yield from (support_reservation(owner, pier) for pier in bent.columns)
    for shape, mesh in (
        (bent.footprint, bent.crosshead),
        (bent.bearing_area, bent.bearing.body),
    ):
        z = mesh.vertices[:, 2]
        yield Reservation(
            owner,
            shape,
            HeightInterval(float(z.min()), float(z.max())),
            "bridge support",
        )


def _ground_rail(tags):
    return (
        tags.get("class") == "rail"
        and tags.get("subclass", "rail") in {"rail", "narrow_gauge", "light_rail"}
        and tags.get("layer", 0) in (0, "0")
        and not tags.get("brunnel")
        and not any(route_storey(tags))
    )


def bridge_clearances(
    source, transport, decks, bridgeheads, extent, grade, regional_height, water
):
    source_ids = {id(axis): tags["id"] for axis, tags in transport if tags.get("id")}
    surfaces, supports, attachments = [], [], []
    for deck in decks:
        if not extent.intersects(deck.footprint):
            continue
        ways = sorted(
            {str(source_ids[way]) for way in deck.carriageways if way in source_ids}
        )
        observed = getattr(deck, "outline_id", None) or "+".join(ways)
        owner = _source_key("bridge", observed, deck.footprint, source)
        if isinstance(deck, RoadBridgeNetwork):
            surfaces.append(
                DeckClearance(
                    owner,
                    deck.footprint,
                    deck.top,
                    SLAB_DEPTH,
                    DEFAULT_ROAD_CLEARANCE_M,
                )
            )
            for bent in deck.bents:
                supports.extend(_bent_reservations(owner, bent))
            supports.extend(
                support_reservation(owner, pier) for pier in deck.relocated_piers
            )
            if deck.piers is not None:
                supports.extend(support_reservation(owner, pier) for pier in deck.piers)
            else:
                supports.extend(
                    Reservation(
                        owner, pier, HeightInterval(lower, upper), "bridge support"
                    )
                    for pier, lower, upper in network_dry_supports(
                        deck,
                        grade,
                        regional_height,
                        extent,
                        water,
                    )
                )
        elif isinstance(deck, RoadBridge):
            surfaces.append(
                DeckClearance(
                    owner,
                    deck.footprint,
                    deck.top,
                    SLAB_DEPTH,
                    DEFAULT_ROAD_CLEARANCE_M,
                )
            )
            supports.extend(
                Reservation(owner, pier, HeightInterval(lower, upper), "bridge support")
                for pier, lower, upper in road_bridge_supports(deck, grade, extent)
            )
        elif isinstance(deck, Viaduct) and not (
            deck.deck_grade or deck.shore_approaches
        ):
            if deck.stack_spacing is not None:
                attachments.append(deck)
            carried = shapely.union_all(
                [
                    deck.pavement,
                    *(area for _, area in deck.walks),
                    *(route_area(track.axis, BALLAST_WIDTH) for track in deck.tracks),
                ]
            )
            local = polygonal_area(
                carried.intersection(extent).intersection(deck.footprint)
            )
            if local.is_empty:
                continue
            vertices, faces = cap_mesh(local, deck.height)
            surfaces.append(
                DeckClearance(
                    owner,
                    local,
                    Mesh(vertices, faces),
                    SLAB_DEPTH,
                    carried_clearance(deck.tracks),
                )
            )
    for head in bridgeheads:
        owner = _source_key("bridgehead", None, head.upper_pavement, source)
        surfaces.append(
            DeckClearance(
                owner,
                head.upper_pavement,
                head.surfaces[0],
                SLAB_DEPTH,
                DEFAULT_ROAD_CLEARANCE_M,
            )
        )
        supports.extend(support_reservation(owner, pier) for pier in head.piers)
    return tuple(surfaces), tuple(supports), tuple(attachments)


def _heights(form):
    return HeightInterval(
        form.foundation.sole_m if form.foundation else form.bottom, form.top
    )


def _shared_support_building(tags):
    return classify_structure_marker(tags) or tags.get("building") in {
        "boathouse",
        "floating",
        "stilt_house",
        "transportation",
        "train_station",
    }


def _footprint_adjustment(source, outline, tags, heights, exclusions, reason):
    free = shapely.difference(outline, exclusions, grid_size=OVERLAY_GRID_M)
    remaining = sorted(
        (
            part
            for part in polygons(free)
            if not part.buffer(-PORTAL_WIDTH_M / 2).is_empty
        ),
        key=lambda part: (*part.bounds, shapely.normalize(part).wkb),
    )
    original = BuildingFootprint(
        _source_key("building", tags.get("id"), outline, source),
        outline,
        heights,
        (_outline_key(outline, source),),
        tags,
    )
    return FootprintAdjustment(
        original,
        tuple(
            replace(original, geometry=part, part=(*original.part, i))
            for i, part in enumerate(remaining)
        ),
        reason,
    )


def select_dry_building_lots(source, footprints, water, ground_height, supported_sites):
    bodies = tuple(body for body in water if body.water_class in OPEN_WATER_COVER)
    wet = shapely.STRtree([body.footprint for body in bodies])
    if not len(wet):
        return footprints, ()
    supported = shapely.STRtree(supported_sites)
    lots, adjustments = [], []
    for outline, tags in footprints:
        indices = wet.query(outline, "intersects")
        if (
            not len(indices)
            or not uses_foundation(tags)
            or _shared_support_building(tags)
            or len(supported.query(outline, "intersects"))
        ):
            lots.append((outline, tags))
            continue
        overlapping = [
            body
            for index in indices
            if (body := bodies[index]).footprint.relate_pattern(outline, "2********")
        ]
        original_pad = (
            building_foundations((outline,), ground_height) if overlapping else ()
        )
        if not original_pad:
            lots.append((outline, tags))
            continue
        pad = original_pad[0]
        change = _footprint_adjustment(
            source,
            outline,
            tags,
            HeightInterval(pad.sole_m, pad.seat_m + tags["render_height"]),
            shapely.union_all(
                [body.footprint for body in overlapping], grid_size=OVERLAY_GRID_M
            ),
            "; ".join(
                sorted(
                    {
                        f"open water {_source_key('water', body.source_id, body.footprint, source)}"
                        for body in overlapping
                    }
                )
            ),
        )
        pads = {
            pad.footprint: pad
            for pad in building_foundations(
                [part.geometry for part in change.adjusted], ground_height
            )
        }
        dry = tuple(
            replace(
                part,
                heights=HeightInterval(pad.sole_m, pad.seat_m + tags["render_height"]),
            )
            for part in change.adjusted
            if (pad := pads.get(part.geometry)) is not None
        )
        lots.extend((part.geometry, tags) for part in dry)
        adjustments.append(replace(change, adjusted=dry))
    return tuple(lots), tuple(adjustments)


class BuildingClearances:
    def __init__(
        self,
        source,
        transport,
        water,
        ground_bounds,
        decks=(),
        supports=(),
        attachments=(),
        road_decks=(),
    ):
        self.source = source
        self.ground_bounds = ground_bounds
        self.roads = []
        self.rails = []
        retained = ground_route_parts(
            carried_routes=(
                part
                for deck in road_decks
                for part in getattr(deck, "ground_replacements", ())
            ),
        )
        for geometry, tags in transport:
            if _ground_rail(tags):
                self.rails.extend(
                    (
                        axis,
                        tags.get("id"),
                        passenger_reservation(axis, TRACK_HALF_WIDTH),
                    )
                    for axis in shapely.get_parts(geometry)
                    if axis.geom_type == "LineString"
                    and axis.is_simple
                    and not axis.is_ring
                    and axis.length >= 2 * TRACK_HALF_WIDTH
                )
                continue
            kind = route_class(tags)
            if (
                kind not in ROAD_WIDTH
                or kind == "path"
                or tags.get("indoor") in (1, "1", "yes", "true")
            ):
                continue
            width = at_grade_width(tags)
            if width is None:
                continue
            for axis in shapely.get_parts(geometry):
                if axis.geom_type == "LineString" and not axis.is_empty:
                    self.roads.extend(
                        (piece, tags.get("id"), kind, route_area(piece, width))
                        for piece in retained(axis, tags, carriageway=True)
                    )
        self.road_index = shapely.STRtree([row[3] for row in self.roads])
        self.rail_index = shapely.STRtree([row[2] for row in self.rails])
        self.water = tuple(
            body for body in water if body.water_class in OPEN_WATER_COVER
        )
        self.water_index = shapely.STRtree([body.footprint for body in self.water])
        self.decks = decks
        self.deck_index = shapely.STRtree([deck.footprint for deck in decks])
        self.supports = supports
        self.support_index = shapely.STRtree([support.geometry for support in supports])
        self.attachments = attachments
        self.attachment_index = shapely.STRtree(
            [deck.footprint for deck in attachments]
        )
        self.walk_reservations = {}
        self.flights = ()
        self.stair_index = shapely.STRtree([])

    def plan_stair_frontages(self, flights, decks):
        # Leave deck accesses to the viaduct stair planner.
        self.flights = [
            f
            for f in flights
            if f.tags.get("class") == "path"
            and f.tags.get("access") not in NON_PUBLIC
            and f.tags.get("foot") not in NON_PUBLIC
            and f.tags.get("covered") in (None, "no", False)
            and not any(f.axis.intersects(deck.footprint) for deck in decks)
        ]
        self.stair_index = shapely.STRtree([f.stair.footprint for f in self.flights])

    def _stair_frontages(self, outline, heights):
        if not self.flights:
            return
        for index in self.stair_index.query(outline, "intersects"):
            flight = self.flights[index]
            stair = flight.stair
            # A sloping flight may pass under the same building it meets
            # uphill. Test each tread at its fitted level before uniting cuts.
            z = stair.heights
            mask = (z - SINK_M < heights.upper_m) & (
                z + LOWER_CLEARANCE["path"] > heights.lower_m
            )
            if not mask.any():
                continue
            space = (
                stair.footprint if mask.all() else shapely.union_all(stair.treads[mask])
            )
            cut = polygonal_area(outline.intersection(space, grid_size=OVERLAY_GRID_M))
            if cut.is_empty:
                continue
            width = np.linalg.norm(stair.ports[0].edge[1] - stair.ports[0].edge[0])
            # Only reshape the frontage. A route through the building
            # interior requires its own passage or entrance plan.
            if not outline.boundary.buffer(width).covers(cut):
                continue
            revised = outline.difference(cut, grid_size=OVERLAY_GRID_M)
            if (
                revised.geom_type != "Polygon"
                or len(revised.interiors) > len(outline.interiors)
                or revised.buffer(-PORTAL_WIDTH_M / 2).is_empty
            ):
                continue
            yield Reservation(
                _source_key("route", flight.tags.get("id"), flight.axis, self.source),
                cut,
                HeightInterval(
                    float(z[mask].min()) - SINK_M,
                    float(z[mask].max()) + LOWER_CLEARANCE["path"],
                ),
                "stair frontage",
            )

    def plan_walk_frontages(self, forms, tags, outlines, transport, extent):
        if not any(
            relative_walk_layer(props) is not None and geometry.intersects(extent)
            for geometry, props in transport
        ):
            return
        roads = at_grade_routes(transport, extent)
        fixed = shapely.union_all(
            [
                *(roads[name] for name in CARRIAGEWAY_MATERIALS),
                *self.rail_index.geometries,
                *self.water_index.geometries,
                *self.deck_index.geometries,
                *self.support_index.geometries,
            ]
        )
        ordinary = {
            form.polygon
            for form, props in zip(forms, tags, strict=True)
            if form.foundation is not None
            and not form.passages
            and form.station is None
            and not _shared_support_building(props)
        }
        if not ordinary:
            return
        original = shapely.union_all(outlines)
        existing = relative_walk_approaches(
            transport, roads, extent, fixed.union(original)
        )
        finished = shapely.STRtree([a.course.boundary for a in existing])
        buildings = shapely.STRtree(list(outlines))
        for walk in relative_walk_approaches(transport, roads, extent, fixed):
            ends = shapely.get_point(walk.course, [0, -1])
            ports, approaches = finished.query(ends, "dwithin", distance=OVERLAY_GRID_M)
            if np.intersect1d(approaches[ports == 0], approaches[ports == 1]).size:
                continue
            space = walk.frontage_space()
            hit = buildings.geometries[buildings.query(space, "intersects")]
            cuts = {lot: lot.intersection(space) for lot in hit}
            cuts = {
                lot: cut for lot, cut in cuts.items() if cut.area > OVERLAY_GRID_M**2
            }
            if not cuts or not cuts.keys() <= ordinary:
                continue
            trial = {}
            for lot, cut in cuts.items():
                prior = self.walk_reservations.get(lot, ())
                combined = shapely.union_all([cut, *(r.geometry for r in prior)])
                revised = lot.difference(combined, grid_size=OVERLAY_GRID_M)
                if (
                    revised.geom_type != "Polygon"
                    or revised.buffer(-PORTAL_WIDTH_M / 2).is_empty
                    or len(revised.interiors) > len(lot.interiors)
                    or not lot.boundary.buffer(walk.width).covers(combined)
                ):
                    break
                low, high = self.ground_bounds(cut)
                if not np.isfinite([low, high]).all():
                    break
                witness = Reservation(
                    _source_key(
                        "route",
                        walk.source if isinstance(walk.source, (int, str)) else None,
                        walk.course,
                        self.source,
                    ),
                    cut,
                    HeightInterval(low - SINK_M, high + LOWER_CLEARANCE["path"]),
                    "walk frontage",
                )
                trial[lot] = (*prior, witness)
            if len(trial) == len(cuts):
                self.walk_reservations.update(trial)

    def bridge_conflicts(self, outline, heights):
        for index in self.deck_index.query(outline, predicate="intersects"):
            if reservation := self.decks[index].reservation(outline, heights):
                yield reservation
        for index in self.support_index.query(outline, predicate="intersects"):
            support = self.supports[index]
            if support.heights.overlaps(heights):
                occupied = polygonal_area(
                    outline.intersection(support.geometry, grid_size=OVERLAY_GRID_M)
                )
                if not occupied.is_empty:
                    yield replace(support, geometry=occupied)

    def _reservations(self, outline, heights):
        yield from self._stair_frontages(outline, heights)
        for index in self.rail_index.query(outline, "intersects"):
            axis, identifier, sweep = self.rails[index]
            if not axis.relate_pattern(outline, "F********") or any(
                outline.covers(shapely.get_point(axis, i)) for i in (0, -1)
            ):
                continue
            occupied = polygonal_area(
                outline.intersection(sweep, grid_size=OVERLAY_GRID_M)
            )
            if occupied.is_empty:
                continue
            low, high = self.ground_bounds(occupied)
            if np.isfinite([low, high]).all():
                yield Reservation(
                    _source_key("route", identifier, axis, self.source),
                    occupied,
                    HeightInterval(
                        low - SINK_M,
                        high
                        + BALLAST_DEPTH
                        + RAIL_TOP_ABOVE_BED
                        + LOWER_CLEARANCE["rail"],
                    ),
                    "surface rail clearance",
                )
        for index in self.road_index.query(outline, predicate="intersects"):
            axis, identifier, kind, pavement = self.roads[index]
            # Preserve access terminating in a building. Through traffic needs
            # the full pavement even when its centreline misses the facade.
            if any(outline.covers(shapely.get_point(axis, i)) for i in (0, -1)):
                continue
            occupied = polygonal_area(
                outline.intersection(pavement, grid_size=OVERLAY_GRID_M)
            )
            if occupied.is_empty:
                continue
            low, high = self.ground_bounds(occupied)
            if np.isfinite([low, high]).all():
                yield Reservation(
                    _source_key("route", identifier, axis, self.source),
                    occupied,
                    HeightInterval(
                        low - SINK_M,
                        high + LOWER_CLEARANCE.get(kind, DEFAULT_ROAD_CLEARANCE_M),
                    ),
                    "through carriageway",
                )
        wet = self.water_index.query(outline, predicate="intersects")
        if len(wet) and self._attached_to_deck(outline, heights):
            return
        for index in wet:
            body = self.water[index]
            occupied = polygonal_area(
                outline.intersection(body.footprint, grid_size=OVERLAY_GRID_M)
            )
            if occupied.is_empty:
                continue
            low, _ = self.ground_bounds(occupied)
            points = shapely.get_coordinates(occupied)
            high = float(np.max(body.heights(self.source, points)))
            if np.isfinite([low, high]).all():
                yield Reservation(
                    _source_key("water", body.source_id, body.footprint, self.source),
                    occupied,
                    HeightInterval(min(low, high) - SINK_M, high + OVERLAY_GRID_M),
                    "open water",
                )

    def _attached_to_deck(self, outline, heights):
        for index in self.attachment_index.query(outline, predicate="covered_by"):
            deck = self.attachments[index]
            points = shapely.get_coordinates(outline)
            shell = HeightInterval(
                float(deck.soffit(points).min()), float(deck.height(points).max())
            )
            if shell.overlaps(heights):
                return True
        return False

    def adjustment(self, form, tags):
        if form.passages or form.station is not None or _shared_support_building(tags):
            return None
        outline = form.polygon
        heights = _heights(form)
        conflicts = sorted(
            (
                *(
                    r
                    for r in self._reservations(outline, heights)
                    if r.heights.overlaps(heights)
                ),
                *self.bridge_conflicts(outline, heights),
                *(
                    r
                    for r in self.walk_reservations.get(outline, ())
                    if r.heights.overlaps(heights)
                ),
            ),
            key=lambda r: (r.purpose, r.owner_id, shapely.normalize(r.geometry).wkb),
        )
        if not conflicts:
            return None
        exclusions = shapely.union_all(
            [r.geometry for r in conflicts], grid_size=OVERLAY_GRID_M
        )
        reason = "; ".join(
            dict.fromkeys(f"{r.purpose} {r.owner_id}" for r in conflicts)
        )
        change = _footprint_adjustment(
            self.source, outline, tags, heights, exclusions, reason
        )
        # Reprojecting a clipped deck onto a newly snapped lot can leave
        # a narrow sliver. Trim just that residual before refitting the
        # foundation. The final bridge test still checks the seated part.
        residuals = [
            r.geometry.buffer(2 * OVERLAY_GRID_M, join_style="mitre")
            for part in change.adjusted
            for r in self.bridge_conflicts(part.geometry, heights)
        ]
        if not residuals:
            return change
        return _footprint_adjustment(
            self.source,
            outline,
            tags,
            heights,
            shapely.union_all([exclusions, *residuals], grid_size=OVERLAY_GRID_M),
            reason,
        )
