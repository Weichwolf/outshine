"""Dry rail decks inferred from mapped track centrelines."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from shapely.ops import substring

from outshine.architecture.transport.bridges import (
    GUARD_INSET_M,
    GUARD_POST_HALF_WIDTH_M,
    edge_guards,
    slab,
)
from outshine.architecture.transport.deck_clearance import LOWER_CLEARANCE, SLAB_DEPTH
from outshine.architecture.transport.deck_grades import section_deck_edge
from outshine.architecture.transport.rail_arch import (
    RailArch,
    draw_rail_arch,
)
from outshine.architecture.transport.rail_deck_curves import deck_curve
from outshine.architecture.transport.rail_deck_profiles import (
    RailDeckProfile,
    clears_rail_deck_profile,
)
from outshine.architecture.transport.rail_deck_supports import (
    FRAME_SPAN_M,
    support_footprints,
)
from outshine.architecture.transport.rail_deck_turnouts import (
    DeckRailTurnout,
    fit_deck_turnouts,
)
from outshine.architecture.transport.rail_hardware import (
    RAIL_TOP_ABOVE_BED,
    RailRecipe,
    bake_rail_sleepers,
    build_rail_hardware,
    rail_recipe_from_tags,
)
from outshine.architecture.transport.rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    RAIL_CONTACT_TOLERANCE_M,
    TRACK_HALF_WIDTH,
)
from outshine.architecture.transport.rail_routes import (
    connected_deck_courses,
    project_rail_courses,
    trace_rail_chains,
)
from outshine.architecture.transport.water_span import WATERWAY_HEADROOM_M
from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    at_grade_width,
    cut_terrain,
    route_area,
    terrain_triangles,
)

MAX_TRACK_SPACING = 10.0
VEHICLE_CLEARANCE = 4.8
DECK_SAMPLE_SPACING = 2.0
STATION_CLEARANCE = 4.5
DECK_CLEARANCE_MARGIN = 0.15
PLAZA_EDGE_CLEARANCE_M = 1.5


@dataclass(frozen=True)
class ElevatedRailDeck:
    footprint: shapely.Polygon
    tracks: tuple
    courses: tuple
    supports: tuple
    direction: np.ndarray
    elevation: float
    mode: str
    layer_footprints: tuple
    arch: RailArch | None = None
    track_recipes: tuple[RailRecipe, ...] = ()
    headers: tuple[shapely.Polygon, ...] = ()
    minimum_elevation: float | None = None
    turnouts: tuple[DeckRailTurnout, ...] = ()
    profile: RailDeckProfile | None = None
    support_sole_m: tuple[float, ...] = ()

    @cached_property
    def shared_tip_switch(self):
        from .rail_deck_splits import shared_tip_switch

        return shared_tip_switch(self)

    @cached_property
    def superstructure(self):
        return (
            shapely.union_all([self.footprint, *self.headers])
            if self.headers
            else self.footprint
        )

    @property
    def clearance_top(self):
        rail = BALLAST_DEPTH + RAIL_TOP_ABOVE_BED + LOWER_CLEARANCE["rail"]
        if self.profile is not None:
            return float(self.profile.elevations.max()) + rail
        return self.elevation + (max(rail, self.arch.height) if self.arch else rail)

    def height(self, xy):
        if self.profile is not None:
            return self.profile.height(xy)
        return np.full(np.asarray(xy).shape[:-1], self.elevation)

    def track_recipe(self, line):
        return (
            self.track_recipes[self.tracks.index(line)]
            if self.track_recipes
            else RailRecipe()
        )


@dataclass(frozen=True)
class LowerCorridor:
    area: shapely.Geometry
    clearance: float
    endpoints: frozenset
    pier_exclusion: shapely.Geometry


def parallel_groups(tracks):
    lines = np.asarray(tracks, dtype=object)
    ends = shapely.get_coordinates(shapely.get_point(lines[:, None], [0, -1]).ravel())
    ends = ends.reshape(-1, 2, 2)
    axes = ends[:, 1] - ends[:, 0]
    lengths = np.linalg.norm(axes, axis=1)
    axes /= lengths[:, None]
    a, b = shapely.STRtree(lines).query(lines, "dwithin", MAX_TRACK_SPACING)
    aligned = abs(np.einsum("ij,ij->i", axes[a], axes[b])) >= 0.95
    overlap = np.einsum("ijk,ik->ij", ends[b] - ends[a, :1], axes[a])
    overlap.sort(axis=1)
    stations = np.minimum(lengths[a], overlap[:, 1]) - np.maximum(0, overlap[:, 0])
    paired = aligned & (stations >= 0.75 * np.maximum(lengths[a], lengths[b]))
    graph = coo_matrix(
        (np.ones(paired.sum()), (a[paired], b[paired])), shape=(len(lines), len(lines))
    )
    count, labels = connected_components(graph, directed=False)
    for label in range(count):
        yield tuple(lines[labels == label])


def deck_rail_mode(tags):
    kind = tags.get("class")
    mode = tags.get("subclass") or "rail"
    if kind == "rail" or (
        kind == "transit" and mode in {"subway", "light_rail", "tram"}
    ):
        return mode
    return None


def canonical_rail_deck_features(features, graph, project):
    for item in features:
        name, _, tags = item
        if not (
            name == "transportation"
            and tags.get("brunnel") == "bridge"
            and deck_rail_mode(tags) == "rail"
        ):
            yield item
    chains = defaultdict(list)
    for path in graph.paths:
        tags = dict(path.attributes.tags)
        if tags.get("brunnel") == "bridge" and deck_rail_mode(tags) == "rail":
            chains[path.attributes.tags].append(path.nodes)
    for tags, paths in chains.items():
        properties = dict(tags)
        for _, axis in project_rail_courses(trace_rail_chains(paths), project):
            yield "transportation", axis, properties


def deck_footprint(tracks):
    beds = [
        line.buffer(TRACK_HALF_WIDTH, cap_style="flat", join_style="mitre")
        for line in tracks
    ]
    panels = []
    for index, line in enumerate(tracks):
        xy = shapely.get_coordinates(shapely.segmentize(line, DECK_SAMPLE_SPACING))
        for other in tracks[:index]:
            nearest = shapely.line_locate_point(other, shapely.points(xy))
            across = shapely.get_coordinates(
                shapely.line_interpolate_point(other, nearest)
            )
            close = np.linalg.norm(xy - across, axis=1) <= MAX_TRACK_SPACING
            segments = np.flatnonzero(close[:-1] & close[1:])
            if len(segments):
                start, stop = segments, segments + 1
                strips = shapely.polygons(
                    np.stack((xy[start], xy[stop], across[stop], across[start]), axis=1)
                )
                panels.extend(shapely.make_valid(strips))
    return shapely.union_all([*beds, *panels])


def plaza_support_space(features, extent):
    plazas = shapely.union_all(
        [
            shapely.make_valid(geom).intersection(extent)
            for name, geom, tags in features
            if name == "transportation"
            and tags.get("subclass") == "pedestrian"
            and at_grade_width(tags) is not None
            and geom.geom_type.endswith("Polygon")
        ]
    )
    interior = plazas.buffer(-PLAZA_EDGE_CLEARANCE_M)
    if interior.is_empty:
        return plazas, interior
    routes = shapely.union_all(
        [
            route_area(geom, width).intersection(interior)
            for name, geom, tags in features
            if name == "transportation"
            and (width := at_grade_width(tags)) is not None
            and geom.geom_type.endswith("LineString")
            and shapely.dwithin(interior, geom, width / 2)
        ]
    )
    return plazas, interior.difference(routes)


def lower_corridors(features, extent, ground_routes=None):
    plazas, plaza_supports = plaza_support_space(features, extent)
    if ground_routes is not None:
        for material, footprint in ground_routes.items():
            clearance = (
                VEHICLE_CLEARANCE
                if material in CARRIAGEWAY_MATERIALS
                else LOWER_CLEARANCE["path"]
            )
            if not footprint.is_empty:
                no_piers = (
                    footprint
                    if material in CARRIAGEWAY_MATERIALS
                    else footprint.difference(plaza_supports)
                )
                yield LowerCorridor(footprint, clearance, frozenset(), no_piers)
    for name, geometry, tags in features:
        if name != "transportation":
            continue
        kind = tags.get("class")
        width = at_grade_width(tags)
        if width is not None and ground_routes is None:
            area = route_area(geometry.intersection(extent), width)
            if not area.is_empty:
                no_piers = area.difference(plaza_supports) if kind == "path" else area
                yield LowerCorridor(
                    area,
                    LOWER_CLEARANCE.get(kind, VEHICLE_CLEARANCE),
                    frozenset(),
                    no_piers,
                )
        elif (
            width is not None
            and kind != "path"
            and shapely.dwithin(plazas, geometry, width / 2)
        ):
            area = route_area(geometry.intersection(extent), width).intersection(plazas)
            if not area.is_empty:
                yield LowerCorridor(area, VEHICLE_CLEARANCE, frozenset(), area)
        elif (
            kind in {"rail", "transit"}
            and not tags.get("brunnel")
            and not tags.get("layer")
        ):
            for line in shapely.get_parts(geometry):
                if line.geom_type != "LineString" or line.is_empty:
                    continue
                area = route_area(line.intersection(extent), TRACK_HALF_WIDTH * 2)
                if not area.is_empty:
                    mode = deck_rail_mode(tags)
                    yield LowerCorridor(
                        area,
                        LOWER_CLEARANCE[kind] + BALLAST_DEPTH + RAIL_TOP_ABOVE_BED,
                        frozenset(
                            (mode, end) for end in (line.coords[0], line.coords[-1])
                        ),
                        area,
                    )


def terrain_upper_bound(area, cells, height):
    overlaps = shapely.intersection(
        area, cells.geometries[cells.query(area, "intersects")]
    )
    samples = shapely.get_coordinates(overlaps)
    return float(np.max(height(samples)))


def water_deck_conflicts(footprint, crossings, soffit):
    for crossing in crossings:
        overlap = crossing.footprint.intersection(footprint)
        if overlap.area <= 1e-6:
            continue
        lanes = overlap.intersection(crossing.pavement)
        clear = all(
            soffit >= crossing.span.height(shapely.get_coordinates(area)).max() + gap
            for area, gap in (
                (overlap, LOWER_CLEARANCE["path"]),
                (lanes, VEHICLE_CLEARANCE),
            )
            if area.area > 1e-6
        )
        yield overlap, clear


def supported_sections(
    footprint,
    tracks,
    buildings,
    lower_routes,
    elevation,
    water,
    *,
    frame_domain=None,
    profile=None,
):
    obstacles = shapely.union_all(
        [
            item.footprint
            for item in buildings
            if profile is None
            and item.top > elevation - SLAB_DEPTH
            and item.bottom < elevation + BALLAST_DEPTH + STATION_CLEARANCE
        ]
    )
    pier_exclusions = shapely.union_all(
        [
            *lower_routes,
            water,
            *(
                item.footprint
                for item in buildings
                if profile is not None or item.bottom < elevation - SLAB_DEPTH
            ),
        ]
    )
    overpasses = shapely.union_all(
        [
            item.footprint
            for item in buildings
            if profile is not None or item.top <= elevation - SLAB_DEPTH
        ]
    )
    sections = [
        (part, True) for part in shapely.get_parts(footprint.difference(obstacles))
    ]
    for section, may_split in sections:
        if section.geom_type != "Polygon" or section.is_empty:
            continue
        carried = tuple(
            part
            for line in tracks
            for part in shapely.get_parts(line.intersection(section))
            if part.geom_type == "LineString" and part.length >= 8
        )
        if not carried:
            continue
        spine = max(carried, key=lambda line: line.length)
        wet = water.intersection(section)
        if wet.area <= 1e-6:
            wet = shapely.Polygon()
        support = support_footprints(
            section, spine, pier_exclusions, wet, carried, frame_domain=frame_domain
        )
        if support is None:
            blocked = wet if not wet.is_empty else overpasses
            if may_split and section.intersection(blocked).area > 1e-6:
                sections.extend(
                    (part, False)
                    for part in shapely.get_parts(section.difference(blocked))
                )
            continue
        endpoints = np.asarray(spine.coords)[[0, -1]]
        axis = endpoints[1] - endpoints[0]
        direction = axis / np.linalg.norm(axis)
        supports, arch, headers = support
        yield section, carried, supports, direction, arch, headers


def deck_groups(features, extent, water, *, allow_wet):
    tracks = defaultdict(set)
    measured = defaultdict(set)
    for name, geometry, tags in features:
        if name != "transportation" or tags.get("brunnel") != "bridge":
            continue
        mode = deck_rail_mode(tags)
        level = tags.get("layer", 1)
        if mode is not None and level > 0:
            recipe = rail_recipe_from_tags(tags)
            if recipe is None:
                continue
            parts = tuple(
                (shapely.normalize(part), level)
                for part in shapely.get_parts(geometry.intersection(extent))
                if part.geom_type == "LineString"
                and part.length >= 8
                and not part.is_ring
            )
            tracks[mode].update(parts)
            if "gauge" in tags:
                for part in parts:
                    measured[mode, part].add(recipe)
    result = []
    for mode, lines in sorted(tracks.items()):
        routes = sorted(
            (
                part
                for part in lines
                if part[0].is_simple and (allow_wet or not part[0].intersects(water))
            ),
            key=lambda part: (part[1], part[0].wkb),
        )
        if not routes:
            continue
        by_level = defaultdict(dict)
        for course, parts in connected_deck_courses(routes, mode):
            levels = tuple(sorted({level for _, level in parts}))
            by_level[levels][course] = parts
        for levels, courses in by_level.items():
            for group in parallel_groups(tuple(courses)):
                evidence = {
                    part: measured[mode, part]
                    for course in group
                    for part in courses[course]
                    if measured.get((mode, part))
                }
                result.append((levels[0], mode, group, courses, evidence))
    result.sort(key=lambda row: (row[0], row[1], -sum(line.length for line in row[2])))
    return result


def _track_recipes(tracks, evidence):
    evidence = [
        (part.buffer(4e-6, cap_style="flat"), recipes)
        for (part, _), recipes in evidence.items()
    ]
    for track in tracks:
        measured = set().union(
            *(
                known
                for region, known in evidence
                if track.intersection(region).length > 0.01
            )
        )
        yield (
            next(iter(measured))
            if len(measured) == 1
            else RailRecipe()
            if not measured
            else None
        )


def _curve_light_rail(group, courses, evidence):
    fitted = list(group)
    mapped = dict(courses)
    measured = dict(evidence)
    for i, (axis, recipe) in enumerate(
        zip(group, _track_recipes(group, evidence), strict=True)
    ):
        if recipe is None:
            continue
        curve = deck_curve(
            axis, recipe, (other for j, other in enumerate(fitted) if j != i)
        )
        if curve is axis:
            continue
        # Keep mapped levels and gauges attached to their interval along the bend.
        parts = []
        for line, level in courses[axis]:
            ends = [curve.project(shapely.Point(line.coords[end])) for end in (0, -1)]
            part = substring(curve, *ends)
            if part.geom_type != "LineString":
                break
            parts.append((part, level))
        else:
            fitted[i] = curve
            mapped[curve] = tuple(parts)
            for source, target in zip(courses[axis], parts, strict=True):
                if source in measured:
                    measured[target] = measured.pop(source)
    return tuple(fitted), mapped, measured


def _frame_workspace(scope, extent, reserved, water, buildings, decks, level, soffit):
    barriers = [
        *(
            item.footprint
            for item in buildings
            if item.top > soffit and item.bottom < soffit + SLAB_DEPTH
        ),
        *(
            deck.superstructure
            for deck in decks
            if max(layer for layer, _ in deck.layer_footprints) >= level
            or deck.clearance_top > soffit
        ),
    ]
    return scope.intersection(extent).difference(
        shapely.union_all([reserved, water, *barriers])
    )


def _clears_buildings(profile, footprint, buildings):
    for item in buildings:
        area = item.footprint.intersection(footprint)
        if area.area <= 1e-8:
            continue
        parts = shapely.intersection(area, profile.strips(area))
        underside = profile.height(shapely.get_coordinates(parts)).min() - SLAB_DEPTH
        if underside < item.top:
            return False
    return True


def plan_elevated_rail(
    features,
    extent,
    water,
    buildings,
    reserved,
    vertices,
    quads,
    height,
    *,
    ground_routes=None,
    water_crossings=(),
    water_height=None,
    profile_for=None,
):
    groups = deck_groups(features, extent, water, allow_wet=water_height is not None)
    if not groups:
        return []

    cells = shapely.STRtree(shapely.polygons(vertices[terrain_triangles(quads), :2]))
    structures = shapely.STRtree([building.footprint for building in buildings])
    corridors = tuple(lower_corridors(features, extent, ground_routes))
    lower = shapely.STRtree([corridor.area for corridor in corridors])
    decks = []
    for level, mode, group, courses, evidence in groups:
        if mode == "light_rail":
            group, courses, evidence = _curve_light_rail(group, courses, evidence)
        footprint = deck_footprint(group).intersection(extent)
        if footprint.geom_type != "Polygon" or footprint.is_empty:
            continue
        if footprint.intersection(reserved).area > 1e-6:
            continue
        crossed = [
            deck
            for deck in decks
            if deck.superstructure.intersection(footprint).area > 1e-6
        ]
        if any(
            max(layer for layer, _ in deck.layer_footprints) >= level
            for deck in crossed
        ):
            continue
        joined = [
            (corridors[i], footprint.intersection(corridors[i].area))
            for i in lower.query(footprint, "intersects")
        ]
        ports = {
            (mode, point)
            for line in group
            for point in (line.coords[0], line.coords[-1])
        }
        required = [
            terrain_upper_bound(area, cells, height) + corridor.clearance
            for corridor, area in joined
            if area.area > 0 and not ports.intersection(corridor.endpoints)
        ]
        required.extend(deck.clearance_top for deck in crossed)
        wet = footprint.intersection(water)
        if wet.area > 1e-6:
            if water_height is None:
                continue
            wet_level = water_height(wet)
            if not np.isfinite(wet_level):
                continue
            required.append(wet_level + WATERWAY_HEADROOM_M)
        else:
            wet = shapely.Polygon()
        if not required:
            continue
        elevation = (
            max(terrain_upper_bound(footprint, cells, height), max(required))
            + SLAB_DEPTH
            + DECK_CLEARANCE_MARGIN
        )
        neighbours = [buildings[i] for i in structures.query(footprint, "intersects")]
        soffit = elevation - SLAB_DEPTH
        low_roof = max(
            (
                item.top
                for item in neighbours
                if item.top <= soffit + DECK_CLEARANCE_MARGIN
            ),
            default=-np.inf,
        )
        elevation = max(elevation, low_roof + SLAB_DEPTH + DECK_CLEARANCE_MARGIN)
        profile = None
        if profile_for is not None and not crossed and wet.is_empty:
            candidate = profile_for(mode, group)
            depth = SLAB_DEPTH + DECK_CLEARANCE_MARGIN
            contacts = [(footprint, depth)] + [
                (area, corridor.clearance + depth)
                for corridor, area in joined
                if area.area > 0 and not ports.intersection(corridor.endpoints)
            ]
            if (
                candidate is not None
                and _clears_buildings(candidate, footprint, neighbours)
                and clears_rail_deck_profile(
                    candidate,
                    contacts,
                    lambda area: terrain_upper_bound(area, cells, height),
                )
            ):
                profile = candidate
        water_contacts = tuple(
            water_deck_conflicts(footprint, water_crossings, elevation - SLAB_DEPTH)
        )
        missing_clearance = shapely.union_all(
            [area for area, clear in water_contacts if not clear]
        )
        layers = defaultdict(list)
        for course in group:
            for line, level in courses[course]:
                layers[level].append(line)
        layer_footprints = tuple(
            (level, footprint if len(layers) == 1 else deck_footprint(lines))
            for level, lines in sorted(layers.items())
        )
        pier_routes = [
            corridor.pier_exclusion.intersection(footprint) for corridor, _ in joined
        ]
        frame_domain = None
        if crossed:
            scope = footprint.buffer(FRAME_SPAN_M + 2)
            neighbours = [buildings[i] for i in structures.query(scope, "intersects")]
            pier_routes = [
                *(
                    corridors[i].pier_exclusion
                    for i in lower.query(scope, "intersects")
                ),
                *(deck.superstructure for deck in decks),
                water,
            ]
            frame_domain = _frame_workspace(
                scope,
                extent,
                reserved,
                water,
                neighbours,
                decks,
                level,
                elevation - SLAB_DEPTH,
            )
        for section, carried, supports, direction, arch, headers in supported_sections(
            footprint.difference(missing_clearance),
            group,
            neighbours,
            [
                *pier_routes,
                *(area for area, _ in water_contacts),
            ],
            elevation,
            wet,
            frame_domain=frame_domain,
            profile=profile,
        ):
            recipes = tuple(_track_recipes(carried, evidence))
            if any(recipe is None for recipe in recipes):
                continue
            minimum = None
            if crossed and len(carried) == 1 and wet.is_empty and not water_contacts:
                area = shapely.union_all([section, *headers])
                obstacles = [
                    *(
                        deck.clearance_top
                        for deck in decks
                        if deck.superstructure.intersection(area).area > 1e-6
                    ),
                    *(
                        item.top
                        for item in neighbours
                        if item.bottom < elevation
                        and item.footprint.intersection(area).area > 1e-6
                    ),
                ]
                for i in lower.query(area, "intersects"):
                    contact = area.intersection(corridors[i].area)
                    if contact.area > 1e-6 and not ports.intersection(
                        corridors[i].endpoints
                    ):
                        obstacles.append(
                            terrain_upper_bound(contact, cells, height)
                            + corridors[i].clearance
                        )
                minimum = (
                    max([*required, *obstacles]) + SLAB_DEPTH + DECK_CLEARANCE_MARGIN
                )
            decks.append(
                ElevatedRailDeck(
                    section,
                    carried,
                    group,
                    supports,
                    direction,
                    elevation,
                    mode,
                    tuple(
                        (level, area.intersection(section))
                        for level, area in layer_footprints
                    ),
                    arch,
                    recipes,
                    headers,
                    minimum,
                    profile=profile if arch is None else None,
                )
            )
    return fit_deck_turnouts(decks, features)


def track_centreline(line, start, end, station=(None, None)):
    first = start.centreline if start is not None else station[0]
    last = end.centreline if end is not None else station[1]
    return np.concatenate(
        (
            first[:0:-1] if first is not None else np.empty((0, 2)),
            np.asarray(line.coords),
            last[1:] if last is not None else np.empty((0, 2)),
        )
    )


def draw_track_hardware(
    meshes,
    line,
    elevation,
    approaches,
    station,
    recipe,
    extent,
    *,
    head_replacement=None,
    profile=None,
):
    centre = track_centreline(line, *approaches, station)
    if profile is not None:
        centre = section_deck_edge(centre, profile)
    hardware, _ = build_rail_hardware(centre, elevation, recipe)
    if hardware is None:
        return
    sleepers = bake_rail_sleepers(hardware.sleeper_transforms)
    for material, product in (
        ("rail head", hardware.rails),
        ("rail sleeper", sleepers),
    ):
        vertices = product.vertices.copy()
        if profile is not None:
            vertices[:, 2] += (
                profile.height(vertices[:, :2]) + BALLAST_DEPTH - elevation
            )
        for approach in approaches:
            if approach is not None:
                on_bed = shapely.dwithin(
                    shapely.points(vertices[:, :2]), approach.footprint, 1e-6
                )
                seat = (
                    elevation
                    if profile is None
                    else profile.height(vertices[on_bed, :2]) + BALLAST_DEPTH
                )
                vertices[on_bed, 2] += approach.heights(vertices[on_bed]) - seat
        faces = product.triangles
        if extent is not None and any(a is not None for a in approaches):
            vertices, faces = crop_triangles(vertices, faces, extent.bounds)
        if material == "rail head" and head_replacement is not None:
            vertices, faces = cut_terrain(vertices, faces, head_replacement)
        meshes.add(material, vertices, faces)


def track_without_fork_stems(track, stems):
    first, last = 0.0, track.length
    for stem in stems:
        station = track.project(shapely.Point(stem.coords[0]))
        if stem.coords[-1] == track.coords[0]:
            first = station
        else:
            last = station
    return substring(track, first, last) if first < last else None


def rail_guard_openings(deck, corridors):
    """Keep inset posts clear where a staggered deck edge follows a joined bed."""
    reach = GUARD_INSET_M + np.sqrt(2) * GUARD_POST_HALF_WIDTH_M
    for track in deck.tracks:
        for end, previous in ((0, 1), (-1, -2)):
            point = shapely.Point(track.coords[end])
            nearby = corridors.query(point, "dwithin", RAIL_CONTACT_TOLERANCE_M)
            if not len(nearby):
                continue
            tangent = np.subtract(track.coords[end], track.coords[previous])
            normal = tangent[::-1] * [-1, 1] / np.linalg.norm(tangent)
            section = shapely.LineString(
                track.coords[end] + np.array([[-1], [1]]) * normal * BALLAST_WIDTH / 2
            )
            for index in nearby:
                bed = corridors.geometries[index]
                if not bed.boundary.buffer(RAIL_CONTACT_TOLERANCE_M).covers(section):
                    continue
                contact = deck.footprint.boundary.intersection(bed.buffer(reach))
                for edge in shapely.get_parts(shapely.line_merge(contact)):
                    if edge.dwithin(section, RAIL_CONTACT_TOLERANCE_M):
                        yield edge


def draw_elevated_rail(
    meshes,
    deck,
    height,
    approaches,
    station_tracks,
    shared_hardware=(),
    *,
    forks=(),
    guard_openings=(),
    deck_switch=None,
    extent=None,
    head_replacements=None,
    shared_station_tracks=(),
):
    fork_tracks = {line for fork in forks for line in (fork.track, *fork.aliases)}
    coupled = defaultdict(list)
    for fork in forks:
        if fork.crossover is not None:
            coupled[fork.crossover.track].append(fork)
    fork_tracks.update(coupled)
    turnouts = defaultdict(list)
    for turnout in deck.turnouts:
        track, end = turnout.track, turnout.end
        if (
            track not in fork_tracks
            and (id(deck), track) not in shared_hardware
            and (track, end) not in approaches
            and (track, end) not in station_tracks
        ):
            turnouts[track].append(turnout)
    openings = [
        deck.footprint.boundary.intersection(
            shapely.Point(turnout.turnout.branch.coords[-1]).buffer(BALLAST_WIDTH / 2)
        )
        for choices in turnouts.values()
        for turnout in choices
    ]
    slab(
        meshes,
        "bridge deck",
        deck.superstructure,
        deck.height,
        SLAB_DEPTH,
        span=deck.profile,
    )
    edge_guards(
        meshes,
        shapely.orient_polygons(deck.footprint),
        deck,
        (
            *openings,
            *(edge for fork in forks for edge in fork.formation.open_ends),
            *guard_openings,
        ),
        section_length=1.8 if deck.profile is not None else None,
    )
    if deck.arch is not None:
        draw_rail_arch(
            meshes, deck.arch, deck.elevation, BALLAST_DEPTH + STATION_CLEARANCE
        )
    for index, support in enumerate(deck.supports):
        samples = shapely.get_coordinates(support)
        top = deck.height(samples) - SLAB_DEPTH + 0.02
        sole = (
            deck.support_sole_m[index]
            if deck.support_sole_m
            else np.min(height(samples))
        )
        depth = float(np.max(top) - sole) + 0.3
        if depth > 0:
            slab(
                meshes,
                "bridge deck",
                support,
                lambda xy: deck.height(xy) - SLAB_DEPTH + 0.02,
                depth,
                span=deck.profile,
            )
    aliases = {line for fork in forks for line in fork.aliases}
    if deck_switch is not None:
        formation, products = deck_switch
        slab(
            meshes,
            "rail ballast",
            formation.footprint,
            lambda xy: deck.height(xy) + BALLAST_DEPTH,
            BALLAST_DEPTH,
            span=deck.profile,
        )
        for material, vertices, faces in products:
            meshes.add(material, vertices, faces)
        aliases.update(formation.replaced_tracks)
    for line in deck.tracks:
        if line in aliases or line in shared_station_tracks:
            continue
        owned = tuple(fork for fork in forks if fork.track == line)
        joined = coupled.get(line, ())
        branches = turnouts.get(line, ())
        bed = line.buffer(
            BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        ).intersection(deck.footprint)
        if joined:
            bed = bed.difference(
                shapely.union_all([fork.deck_bed for fork in joined]), grid_size=1e-6
            )
        if owned or branches:
            bed = shapely.union_all(
                [
                    bed,
                    *(fork.deck_bed for fork in owned),
                    *(turnout.footprint for turnout in branches),
                ],
                grid_size=1e-6,
            )
        top = deck.elevation + BALLAST_DEPTH
        for polygon in shapely.get_parts(bed):
            if polygon.geom_type == "Polygon" and not polygon.is_empty:
                slab(
                    meshes,
                    "rail ballast",
                    polygon,
                    lambda xy: deck.height(xy) + BALLAST_DEPTH,
                    BALLAST_DEPTH,
                    span=deck.profile,
                )
        if owned or joined or (id(deck), line) not in shared_hardware:
            stems = (
                *(fork.stem for fork in owned),
                *(fork.crossover.turnout.main for fork in joined),
                *(turnout.turnout.main for turnout in branches),
            )
            remainder = track_without_fork_stems(line, stems) if stems else line
            if remainder is None:
                continue
            ends = {stem.coords[-1] for stem in stems}
            draw_track_hardware(
                meshes,
                remainder,
                top,
                tuple(
                    approaches.get((line, end))
                    if line.coords[end] not in ends
                    else None
                    for end in (0, -1)
                ),
                tuple(
                    station_tracks.get((line, end))
                    if line.coords[end] not in ends
                    else None
                    for end in (0, -1)
                ),
                deck.track_recipe(line),
                extent,
                head_replacement=head_replacements.get(line)
                if head_replacements
                else None,
                profile=deck.profile,
            )
        for turnout in branches:
            for material, vertices, faces in turnout.products(deck):
                meshes.add(material, vertices, faces)
