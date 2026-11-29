"""Place an aligned rail formation on the fitted plane of a shared deck."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.terrain.ground_surface import route_area

from .bridges import slab
from .rail_hardware import RailRecipe, bake_rail_sleepers, build_planar_rail_hardware
from .rail_parameters import BALLAST_DEPTH, BALLAST_WIDTH, MAXIMUM_RAIL_GRADE

TRACK_ALIAS_TOLERANCE_M = 0.12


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


def viaduct_tracks(footprint, layer, direction, upper):
    candidates = []
    for geometry, tags in upper:
        if (tags.get("class"), tags.get("subclass", "rail")) not in {
            ("rail", "rail"),
            ("transit", "subway"),
        } or tags.get("layer", 1) != layer:
            continue
        recipe = _rail_recipe(tags)
        if recipe is None:
            continue
        for line in shapely.get_parts(geometry.intersection(footprint)):
            if line.geom_type != "LineString" or line.length < 2 * BALLAST_WIDTH:
                continue
            delta = np.subtract(line.coords[-1], line.coords[0])
            if abs(delta @ direction) >= 0.9 * line.length:
                candidates.append(ViaductTrack(shapely.normalize(line), recipe))
    accepted, strip = [], shapely.Polygon()
    for track in sorted(
        candidates, key=lambda item: (-item.axis.length, item.axis.wkb)
    ):
        if strip.intersection(track.axis).length > TRACK_ALIAS_TOLERANCE_M:
            continue
        accepted.append(track)
        strip = strip.union(track.axis.buffer(TRACK_ALIAS_TOLERANCE_M))
    return tuple(accepted)


def _track_parts(track, deck, clip, occupied):
    shape = deck.footprint
    for axis in shapely.get_parts(track.axis.intersection(clip.buffer(BALLAST_WIDTH))):
        if axis.geom_type != "LineString" or axis.length < 2 * BALLAST_WIDTH:
            continue
        bed = route_area(axis, BALLAST_WIDTH).intersection(shape).difference(occupied)
        if bed.is_empty:
            continue
        stations = np.asarray(axis.coords)
        xy = stations[0] + np.array([[0, 0], [1, 0], [0, 1]])
        plane = np.c_[xy, deck.height(xy) + BALLAST_DEPTH]
        hardware, _ = build_planar_rail_hardware(stations, plane, track.recipe)
        if hardware is None:
            continue
        shapes = np.asarray(hardware.footprints, dtype=object)
        local = shapely.intersection(shapes, clip)
        if np.any(shapely.area(shapely.difference(local, bed.buffer(4e-6))) > 1e-7):
            continue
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
