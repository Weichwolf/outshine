"""Fit building envelopes and their connections to local transport."""

from dataclasses import dataclass, replace

import shapely

from outshine.contracts import HeightInterval
from outshine.geometry.polygons import polygons

from .building_clearances import BuildingClearances, bridge_clearances
from .buildings.attached_buildings import combine_attached_buildings
from .buildings.bridge_towers import bridge_towers
from .buildings.building_colours import facade_finishes, facade_material
from .buildings.building_envelope import building_groups
from .buildings.building_footprints import (
    BuildingFootprintAlias,
    BuildingFootprintOmission,
    building_footprint_omission,
    canonical_building_footprints,
)
from .buildings.building_form import building_form
from .buildings.building_foundations import (
    building_foundations,
    seat_foundation_soles,
    uses_foundation,
)
from .buildings.building_passages import (
    GROUND_CEILING_M,
    MIN_PASSAGE_BUILDING_M,
    VAULT_SLAB_M,
    building_passages,
    ground_passages,
    passage_wings,
    stair_continuations,
)
from .buildings.building_support import supported_parts
from .buildings.building_use import building_uses, frontage_tags
from .buildings.covered_bridge_walks import ROOF_DEPTH_M, covered_bridge_walks
from .buildings.covered_station_rails import (
    covered_station_rails,
    join_covered_rail_axes,
)
from .buildings.facade_layout import window_proportions
from .buildings.platform_canopies import fit_platform_annexes, platform_canopies
from .buildings.rail_cross_track_covers import (
    clear_station_overhangs,
    plan_cross_track_covers,
)
from .buildings.rail_station import MINIMUM_LINTEL, plan_surface_station_halls
from .buildings.rail_yard_clearance import fit_yard_corners, rail_walk_conflicts
from .buildings.structures import suppressed
from .buildings.vehicle_passages import open_vehicle_passages
from .buildings.walk_shelters import WalkShelter, walk_shelters
from .transport.rail_path_clearance import fit_railside_paths
from .transport.stairs import select_ground_flights, station_rail_space


@dataclass(frozen=True, slots=True, eq=False)
class BuildingSurvey:
    footprints: tuple
    canopies: tuple
    aliases: tuple[BuildingFootprintAlias, ...] = ()
    omissions: tuple[BuildingFootprintOmission, ...] = ()
    walk_shelters: tuple[WalkShelter, ...] = ()

    @property
    def geometries(self):
        return tuple(polygon for polygon, _ in self.footprints)


@dataclass(frozen=True, slots=True, eq=False)
class BuildingSites:
    forms: tuple
    form_tags: tuple
    foundations: tuple
    towers: dict
    bridge_walks: tuple
    replaced_walks: dict
    covered_walks: tuple
    surface_stations: dict
    surface_rail_routes: object | None
    has_buildings: bool
    structures: tuple
    adjustments: tuple
    footprint_aliases: tuple[BuildingFootprintAlias, ...]
    vehicle_aprons: tuple = ()


def survey_buildings(features, rail_lines, *, transport, extent, observations=None):
    if observations is None:
        observations = tuple(
            (polygon, properties)
            for name, geometry, properties in features
            if name == "building"
            for polygon in polygons(
                geometry if geometry.is_valid else shapely.make_valid(geometry)
            )
        )
    footprints, aliases = canonical_building_footprints(observations)
    footprints = tuple(row for row in footprints if extent.intersects(row[0]))
    canopies = platform_canopies(features, footprints, rail_lines)
    canopy_plans = tuple(dict.fromkeys(canopies.values()))
    footprints = fit_yard_corners(features, footprints, rail_lines, aliases)
    conflicts = rail_walk_conflicts(transport, footprints, rail_lines, aliases)
    shelters = walk_shelters(features, footprints, canopies)
    retained, omissions = [], []
    for outline, tags in footprints:
        if outline in canopies or outline in shelters:
            continue
        omission = building_footprint_omission(
            outline, tags, remaining_area_m2=conflicts.get(outline)
        )
        if omission is None:
            retained.append((outline, tags))
        else:
            omissions.append(omission)
    if retained:
        plans, tags = zip(*retained, strict=True)
        retained = list(zip(plans, supported_parts(plans, tags), strict=True))
    retained.extend(tuple(passage_wings(retained, transport, extent)))
    outlines = {outline for outline, _ in footprints}
    aliases = tuple(alias for alias in aliases if alias.covering in outlines)
    return BuildingSurvey(
        fit_platform_annexes(
            features,
            tuple(retained),
            canopy_plans,
            rail_lines,
        ),
        canopy_plans,
        aliases,
        tuple(omissions),
        tuple(shelters.values()),
    )


def fit_building_sites(
    survey,
    source,
    extent,
    planar_decks,
    transport,
    bridge_height,
    grade,
    sections,
    ground_maximum,
    *,
    water=(),
    foundation_height=None,
    ground_bounds=None,
    road_decks=(),
    bridgeheads=(),
    wet_footprint=None,
    flights=(),
):
    if foundation_height is None:
        foundation_height = bridge_height
    foundations = building_foundations(
        [
            polygon
            for polygon, properties in survey.footprints
            if uses_foundation(properties)
        ],
        foundation_height,
    )
    footprints, foundations, joined = combine_attached_buildings(
        survey.footprints,
        foundations,
        foundation_height,
        transport,
        wet_footprint,
        extent,
    )
    foundations = seat_foundation_soles(foundations, ground_bounds)
    covering = {alias.observation.geometry: alias.covering for alias in joined}
    aliases = (
        tuple(
            replace(alias, covering=covering[alias.covering])
            if alias.covering in covering
            else alias
            for alias in survey.aliases
        )
        + joined
    )
    geometries = tuple(polygon for polygon, _ in footprints)
    tags = [p for _, p in footprints]
    parents = building_groups(geometries, tags)
    uses = building_uses(footprints, parents, source.features)
    colours = facade_finishes(geometries, tags, source, parents)
    groups = {geometries[i]: parent for i, parent in parents.items()}
    buildings = [
        (polygon, properties, facade_material(colour))
        for (polygon, properties), colour in zip(footprints, colours, strict=True)
        if not suppressed(properties)
    ]
    by_footprint = {foundation.footprint: foundation for foundation in foundations}
    roofs = {
        polygon: by_footprint[polygon].seat_m + properties["render_height"]
        for polygon, properties, _ in buildings
        if polygon in by_footprint
        and properties.get("render_height", 0) > MIN_PASSAGE_BUILDING_M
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
                item
                for item in passages[polygon]
                if item.crown_m + VAULT_SLAB_M < ridge
            ]
    bridge_walks = tuple(
        covered_bridge_walks(
            transport,
            roofs,
            extent,
            sections,
            stairs=tuple(f.stair for f in flights),
            water=wet_footprint,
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
    for polygon, passage in ground_passages(
        transport, roofs, extent, grade, passages, wet_footprint
    ):
        if passage.ground_branches:
            ceiling = by_footprint[polygon].seat_m + GROUND_CEILING_M
            passage = replace(passage, crown_m=max(passage.crown_m, ceiling))
        passages[polygon] = [passage]
        roofs[polygon] = max(roofs[polygon], passage.crown_m + VAULT_SLAB_M)
    for polygon, passage in stair_continuations(
        passages, roofs, flights, extent, wet_footprint
    ):
        passages.setdefault(polygon, []).append(passage)
        roofs[polygon] = max(roofs[polygon], passage.crown_m + VAULT_SLAB_M)
    covered_walks = tuple(item for group in passages.values() for item in group)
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
            group = groups.get(polygon)
            outline, attributes = (
                footprints[group] if group is not None else (polygon, properties)
            )
            attributes = frontage_tags(attributes, uses.get(outline))
            if attributes.get("building") in ("school", "office", "train_station"):
                properties = frontage_tags(properties, attributes["building"])
            forms.append(
                building_form(
                    polygon,
                    floor,
                    roof,
                    source,
                    by_footprint.get(polygon) if floor == 0 else None,
                    passages.get(polygon, ()),
                    wall,
                    group,
                    windows=window_proportions(attributes, outline, source),
                )
            )
            form_tags.append(properties)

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
        ground_maximum,
        station_axes,
        covers=covered_axes,
    )
    surface_stations.update(
        plan_cross_track_covers(
            source.features,
            [
                form
                for form, tags in zip(forms, form_tags, strict=True)
                if form.polygon not in surface_stations
                and tags.keys() <= {"id", "render_height", "render_min_height"}
            ],
            extent,
            base_rail_axes,
            ground_maximum,
        )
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
        forms = clear_station_overhangs(forms, surface_stations)
    structures = (*towers, *(form.polygon for form in forms))
    adjustments = ()
    vehicle_aprons = ()
    if forms and ground_bounds is not None:
        water_area = wet_footprint if wet_footprint is not None else shapely.Polygon()
        decks, supports, attachments = bridge_clearances(
            source,
            transport,
            road_decks,
            bridgeheads,
            extent,
            grade,
            bridge_height,
            water_area,
        )
        clearances = BuildingClearances(
            source,
            transport,
            water,
            ground_bounds,
            decks,
            supports,
            attachments,
            road_decks,
        )
        clearances.plan_walk_frontages(forms, form_tags, structures, transport, extent)
        if flights:
            omitted = set()
            if tracks := getattr(source, "surface_rail_courses", ()):
                _, omitted = fit_railside_paths(transport, tracks)
            rail_space = station_rail_space(survey.canopies, surface_stations.values())
            selected, _ = select_ground_flights(
                flights,
                water_area,
                rail_space,
                omitted,
            )
            clearances.plan_stair_frontages(selected, planar_decks)
        forms, form_tags, foundations, structures, adjustments = _fit_clearances(
            forms,
            form_tags,
            foundations,
            structures,
            clearances,
            foundation_height,
        )
        vehicle_aprons = open_vehicle_passages(
            forms, transport, extent, wet_footprint, ground_bounds
        )
    return BuildingSites(
        tuple(forms),
        tuple(form_tags),
        tuple(foundations),
        towers,
        bridge_walks,
        replaced_walks,
        covered_walks,
        surface_stations,
        surface_rail_routes,
        bool(forms or towers),
        structures,
        adjustments,
        aliases,
        vehicle_aprons,
    )


def _fit_clearances(
    forms, tags, foundations, structures, clearances, foundation_height
):
    fitted, attributes, changes = [], [], []
    pads, replacements, unchanged = [], {}, set()
    for form, properties in zip(forms, tags, strict=True):
        change = clearances.adjustment(form, properties)
        if change is None:
            fitted.append(form)
            attributes.append(properties)
            unchanged.add(form.polygon)
            continue
        pad = form.foundation
        parts = [part.geometry for part in change.adjusted]
        new_pads = {
            foundation.footprint: foundation
            for foundation in (
                seat_foundation_soles(
                    building_foundations(parts, foundation_height),
                    clearances.ground_bounds,
                )
                if pad
                else ()
            )
        }
        products, bridge_rejected = [], []
        for part in change.adjusted:
            outline = part.geometry
            if pad and outline not in new_pads:
                continue
            if pad:
                foundation = new_pads[outline]
                shift = foundation.seat_m - pad.seat_m
                product = replace(
                    form,
                    polygon=outline,
                    foundation=foundation,
                    bottom=form.bottom + shift,
                    top=form.top + shift,
                    soffit=form.soffit + shift,
                )
                bottom = foundation.sole_m
            else:
                product, bottom = replace(form, polygon=outline), form.bottom
            heights = HeightInterval(bottom, product.top)
            if next(clearances.bridge_conflicts(outline, heights), None) is not None:
                bridge_rejected.append(outline)
                continue
            fitted.append(product)
            attributes.append(properties)
            products.append(replace(part, heights=heights))
            if pad:
                pads.append(new_pads[outline])
        replacements[form.polygon] = tuple(part.geometry for part in products)
        reason = change.reason
        if bridge_rejected:
            reason += "; refitted part conflicts with bridge"
        if len(products) + len(bridge_rejected) != len(parts):
            reason += "; uncovered foundation"
        changes.append(replace(change, adjusted=tuple(products), reason=reason))
    retained = tuple(
        part
        for outline in structures
        for part in (
            (outline,)
            if outline in unchanged
            else replacements.get(outline, (outline,))
        )
    )
    pads.extend(
        pad
        for pad in foundations
        if pad.footprint in unchanged or pad.footprint not in replacements
    )
    return (
        fitted,
        attributes,
        pads,
        retained,
        tuple(sorted(changes, key=lambda change: change.original.key)),
    )
