"""Place an aligned rail formation on the fitted plane of a shared deck."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import route_area

from .bridges import slab
from .deck_grades import section_deck_edge
from .rail_hardware import (
    RAIL_SECTION_HEIGHT,
    RailRecipe,
    bake_rail_sleepers,
    build_planar_rail_hardware,
    build_rail_hardware,
    rail_foot_reach,
    rail_recipe_from_tags,
)
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_routes import connected_deck_courses, project_rail_courses, trace_rail_chains
from .tram_routes import TRAM_GRADE_LIMIT

TRACK_ALIAS_TOLERANCE_M = 0.12
DECK_RAIL_MODES = frozenset(("rail", "subway"))


@dataclass(frozen=True, slots=True)
class ViaductTrack:
    axis: shapely.LineString
    recipe: RailRecipe
    source_parts: tuple[tuple[shapely.LineString, int], ...] = ()
    maximum_grade: float = MAXIMUM_RAIL_GRADE

    def terminal_layer(self, point, outline_layer):
        return next(
            (
                layer
                for line, layer in self.source_parts
                if tuple(point) in (line.coords[0], line.coords[-1])
            ),
            outline_layer,
        )


def light_rail_deck_tracks(footprint, layer, direction, upper):
    by_recipe = defaultdict(set)
    for geometry, tags in upper:
        level = tags.get("layer", 1)
        if (
            tags.get("class") != "transit"
            or tags.get("subclass") != "light_rail"
            or tags.get("brunnel") != "bridge"
            or level <= 0
        ):
            continue
        if (recipe := rail_recipe_from_tags(tags)) is not None:
            by_recipe[recipe].update(
                (shapely.normalize(line), level)
                for line in shapely.get_parts(geometry)
                if line.length >= 2 * BALLAST_WIDTH
                and line.is_simple
                and not line.is_ring
                and footprint.intersects(line)
            )
    supported = footprint.buffer(4e-6)
    for recipe, parts in by_recipe.items():
        ordered = sorted(parts, key=lambda part: (part[1], part[0].wkb))
        for axis, members in connected_deck_courses(ordered, "light_rail"):
            if not any(level == layer for _, level in members) or not supported.covers(
                axis
            ):
                continue
            ends = axis.coords[0], axis.coords[-1]
            if abs(np.subtract(*ends) @ direction) < 0.9 * axis.length:
                continue
            yield ViaductTrack(axis, recipe, members, TRAM_GRADE_LIMIT)


def canonical_viaduct_tracks(graph, project):
    groups = defaultdict(list)
    for path in graph.paths:
        mode, layer, role, storey, indoors = path.attributes.domain
        if mode not in DECK_RAIL_MODES or role != "bridge" or storey or indoors:
            continue
        if (recipe := rail_recipe_from_tags(dict(path.attributes.tags))) is not None:
            groups[mode, layer, recipe].append(path.nodes)
    courses = defaultdict(list)
    for (_, layer, recipe), paths in groups.items():
        for _, axis in project_rail_courses(trace_rail_chains(paths), project):
            courses[layer].append(ViaductTrack(axis, recipe))
    return dict(courses)


def _fitted_tracks(footprint, direction, courses):
    candidates = []
    for track in courses:
        for line in shapely.get_parts(track.axis.intersection(footprint)):
            if line.geom_type != "LineString" or line.length < 2 * BALLAST_WIDTH:
                continue
            delta = np.subtract(line.coords[-1], line.coords[0])
            if abs(delta @ direction) >= 0.9 * line.length:
                candidates.append(ViaductTrack(shapely.normalize(line), track.recipe))
    return candidates


def _feature_tracks(layer, upper):
    for geometry, tags in upper:
        if (tags.get("class"), tags.get("subclass", "rail")) not in {
            ("rail", "rail"),
            ("transit", "subway"),
        } or tags.get("layer", 1) != layer:
            continue
        recipe = rail_recipe_from_tags(tags)
        if recipe is None:
            continue
        yield ViaductTrack(geometry, recipe)


def viaduct_tracks(footprint, layer, direction, upper, courses=None):
    candidates = (
        _fitted_tracks(footprint, direction, courses.get(layer, ())) if courses else ()
    )
    if not candidates:
        candidates = _fitted_tracks(footprint, direction, _feature_tracks(layer, upper))
    accepted, strip = [], shapely.Polygon()
    for track in sorted(
        candidates, key=lambda item: (-item.axis.length, item.axis.wkb)
    ):
        if strip.intersection(track.axis).length > TRACK_ALIAS_TOLERANCE_M:
            continue
        accepted.append(track)
        strip = strip.union(track.axis.buffer(TRACK_ALIAS_TOLERANCE_M))
    return tuple(accepted)


def seat_rail_ends(stations, shape, recipe, surface_gradient=None):
    adjusted = stations.copy()
    reach = rail_foot_reach(recipe.gauge_m)
    for end, other in ((0, 1), (-1, -2)):
        gradient = (
            np.zeros(2) if surface_gradient is None else surface_gradient(stations[end])
        )
        normal = np.r_[-gradient, 1.0]
        normal /= np.linalg.norm(normal)
        rail_top = normal[:2] * (recipe.sleeper_height_m + RAIL_SECTION_HEIGHT)
        vector = stations[other] - stations[end]
        length = np.linalg.norm(vector)
        if length <= 1e-7:
            return None
        travel = vector / length
        tangent = np.r_[travel, travel @ gradient]
        lateral = np.cross(normal, tangent)[:2] * (reach / np.linalg.norm(tangent))
        for trim in np.linspace(0.0, min(recipe.sleeper_width_m / 2, length / 4), 7):
            point = stations[end] + trim * travel
            feet = np.array([point - lateral, point + lateral])
            ring = shapely.MultiPoint(np.vstack((feet, feet + rail_top))).convex_hull
            if shape.covers(ring):
                adjusted[end] = point
                break
        else:
            return None
    return adjusted


def _hardware_on_bed(stations, deck, recipe, clip, bed, *, inset_sleepers=False):
    if deck.deck_grade is None:
        xy = stations[0] + np.array([[0, 0], [1, 0], [0, 1]])
        plane = np.c_[xy, deck.height(xy) + BALLAST_DEPTH]
        hardware, _ = build_planar_rail_hardware(
            stations, plane, recipe, inset_sleepers=inset_sleepers
        )
    else:
        hardware, _ = build_rail_hardware(
            stations, 0.0, recipe, inset_sleepers=inset_sleepers
        )
    return hardware if rail_hardware_is_supported(hardware, clip, bed) else None


def rail_hardware_is_supported(hardware, clip, bed):
    if hardware is None:
        return False
    local = shapely.intersection(np.asarray(hardware.footprints, dtype=object), clip)
    return bool(np.all(shapely.area(shapely.difference(local, bed)) <= 1e-7))


def _track_parts(track, deck, clip, occupied):
    if np.linalg.norm(deck.gradient) > track.maximum_grade:
        return
    shape = deck.footprint
    if track.source_parts:
        # These joined courses were seated on the whole deck. A cropped axis
        # changes the end trim and can lose the portal on a short visible tip.
        if not track.axis.dwithin(clip, BALLAST_WIDTH / 2):
            return
        clip = shape.envelope
    for axis in shapely.get_parts(track.axis.intersection(clip.buffer(BALLAST_WIDTH))):
        if axis.geom_type != "LineString" or axis.length < 2 * BALLAST_WIDTH:
            continue
        bed = route_area(axis, BALLAST_WIDTH).intersection(shape).difference(occupied)
        if bed.is_empty:
            continue
        stations = section_deck_edge(np.asarray(axis.coords), deck.deck_grade)
        allowed = bed.buffer(4e-6)
        hardware = _hardware_on_bed(stations, deck, track.recipe, clip, allowed)
        if hardware is None:
            seated = seat_rail_ends(
                stations, allowed, track.recipe, deck.surface_gradient
            )
            if seated is not None and not np.array_equal(seated, stations):
                hardware = _hardware_on_bed(seated, deck, track.recipe, clip, allowed)
                stations = seated
        if hardware is None:
            hardware = _hardware_on_bed(
                stations, deck, track.recipe, clip, allowed, inset_sleepers=True
            )
        if hardware is not None:
            yield bed, hardware, stations


def draw_viaduct_tracks(meshes, deck, occupied, extent, landings=(), shared_tracks=()):
    if not deck.tracks:
        return shapely.Polygon()
    clip = deck.footprint.envelope if extent is None else extent
    landings = tuple(landings)
    joined = {entry.track for entry in landings}
    products = [
        (track.axis, *product)
        for track in deck.tracks
        if track.axis not in joined
        for product in _track_parts(track, deck, clip, occupied)
    ]
    beds = shapely.union_all(
        [
            *(area for _, area, _, _ in products),
            *(entry.deck_bed for entry in landings),
        ]
    )
    # Through-station tracks have a single continuous bed across the joints.
    local_beds = beds
    if shared_tracks:
        local_beds = shapely.union_all(
            [
                *(area for axis, area, _, _ in products if axis not in shared_tracks),
                *(entry.deck_bed for entry in landings),
            ]
        )
    for polygon in shapely.get_parts(local_beds.intersection(clip)):
        if polygon.geom_type == "Polygon" and not polygon.is_empty:
            slab(
                meshes,
                "rail ballast",
                polygon,
                lambda xy: deck.height(xy) + BALLAST_DEPTH,
                BALLAST_DEPTH,
                span=deck.deck_grade,
            )
    for axis, _, hardware, _ in products:
        if axis in shared_tracks:
            continue
        for material, mesh in (
            ("rail head", hardware.rails),
            ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
        ):
            points = mesh.vertices
            if deck.deck_grade is not None:
                points = points.copy()
                points[:, 2] += deck.height(points[:, :2]) + BALLAST_DEPTH
            vertices, faces = crop_triangles(points, mesh.triangles, clip.bounds)
            if len(faces):
                meshes.add(material, vertices, faces)
    return beds
