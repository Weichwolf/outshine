"""Place an aligned rail formation on the fitted plane of a shared deck."""

from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import route_area

from .bridges import slab
from .rail_hardware import (
    RAIL_SECTION_HEIGHT,
    RailRecipe,
    bake_rail_sleepers,
    build_planar_rail_hardware,
    rail_foot_reach,
)
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE
from .rail_routes import project_rail_courses, trace_rail_chains

TRACK_ALIAS_TOLERANCE_M = 0.12
DECK_RAIL_MODES = frozenset(("rail", "subway"))


@dataclass(frozen=True, slots=True)
class ViaductTrack:
    axis: shapely.LineString
    recipe: RailRecipe


def _rail_recipe(tags):
    standard = RailRecipe()
    try:
        gauge = float(tags.get("gauge", standard.gauge_m * 1000)) / 1000
        return replace(standard, gauge_m=gauge)
    except (TypeError, ValueError):
        return None


def canonical_viaduct_tracks(graph, project):
    groups = defaultdict(list)
    for path in graph.paths:
        mode, layer, role, storey, indoors = path.attributes.domain
        if mode not in DECK_RAIL_MODES or role != "bridge" or storey or indoors:
            continue
        if (recipe := _rail_recipe(dict(path.attributes.tags))) is not None:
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
        recipe = _rail_recipe(tags)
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


def _seated_ends(stations, shape, recipe, gradient):
    adjusted = stations.copy()
    reach = rail_foot_reach(recipe.gauge_m)
    normal = np.r_[-gradient, 1.0]
    normal /= np.linalg.norm(normal)
    rail_top = normal[:2] * (recipe.sleeper_height_m + RAIL_SECTION_HEIGHT)
    for end, other in ((0, 1), (-1, -2)):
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


def _hardware_on_bed(stations, deck, recipe, clip, bed):
    xy = stations[0] + np.array([[0, 0], [1, 0], [0, 1]])
    plane = np.c_[xy, deck.height(xy) + BALLAST_DEPTH]
    hardware, _ = build_planar_rail_hardware(stations, plane, recipe)
    if hardware is None:
        return None
    local = shapely.intersection(np.asarray(hardware.footprints, dtype=object), clip)
    return (
        hardware
        if np.all(shapely.area(shapely.difference(local, bed)) <= 1e-7)
        else None
    )


def _track_parts(track, deck, clip, occupied):
    shape = deck.footprint
    for axis in shapely.get_parts(track.axis.intersection(clip.buffer(BALLAST_WIDTH))):
        if axis.geom_type != "LineString" or axis.length < 2 * BALLAST_WIDTH:
            continue
        bed = route_area(axis, BALLAST_WIDTH).intersection(shape).difference(occupied)
        if bed.is_empty:
            continue
        stations = np.asarray(axis.coords)
        allowed = bed.buffer(4e-6)
        hardware = _hardware_on_bed(stations, deck, track.recipe, clip, allowed)
        if hardware is None:
            seated = _seated_ends(stations, allowed, track.recipe, deck.gradient)
            if seated is not None and not np.array_equal(seated, stations):
                hardware = _hardware_on_bed(seated, deck, track.recipe, clip, allowed)
        if hardware is not None:
            yield bed, hardware


def draw_viaduct_tracks(meshes, deck, occupied, extent):
    if not deck.tracks or np.linalg.norm(deck.gradient) > MAXIMUM_RAIL_GRADE:
        return shapely.Polygon()
    clip = deck.footprint.envelope if extent is None else extent
    products = [
        product
        for track in deck.tracks
        for product in _track_parts(track, deck, clip, occupied)
    ]
    beds = shapely.union_all([area for area, _ in products])
    for polygon in shapely.get_parts(beds.intersection(clip)):
        if polygon.geom_type == "Polygon" and not polygon.is_empty:
            slab(
                meshes,
                "rail ballast",
                polygon,
                lambda xy: deck.height(xy) + BALLAST_DEPTH,
                BALLAST_DEPTH,
            )
    for _, hardware in products:
        for material, mesh in (
            ("rail head", hardware.rails),
            ("rail sleeper", bake_rail_sleepers(hardware.sleeper_transforms)),
        ):
            vertices, faces = crop_triangles(mesh.vertices, mesh.triangles, clip.bounds)
            if len(faces):
                meshes.add(material, vertices, faces)
    return beds
