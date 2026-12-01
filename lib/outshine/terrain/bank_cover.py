"""Retain mapped cover on fitted banks and expose soil on steep faces."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.polygons import polygons

from .ground_surface import indexed_surface_elevations, partition_triangles

GRASS_BANK = "grass bank"


@dataclass(frozen=True, slots=True)
class GrassBank:
    faces: slice
    first_vertex: int
    soil: np.ndarray

    def surfaces(self, vertices, faces):
        faces = np.asarray(faces)
        bank = self.faces
        yield GRASS_BANK, vertices, faces[bank]
        if bank.stop - bank.start < len(faces):
            yield (
                "grass",
                vertices,
                np.concatenate((faces[: bank.start], faces[bank.stop :])),
            )

    def weights(self, vertex_count):
        field = np.zeros(vertex_count, dtype=np.float32)
        field[self.first_vertex : self.first_vertex + len(self.soil)] = self.soil
        return field

    def density(self, mesh):
        vertices, triangles = mesh
        first = self.first_vertex
        points = np.asarray(vertices[first : first + len(self.soil)])
        faces = np.asarray(triangles[self.faces]) - first
        sample = indexed_surface_elevations((np.c_[points[:, :2], self.soil], faces))
        return lambda xy: 1 - np.maximum(sample(xy), 0)


def cover_bank(bank, cover):
    surface = bank.surface.mesh
    vertices, faces = surface.vertices, surface.triangles
    areas = {
        name: shapely.union_all(list(polygons(layer.intersection(bank.footprint))))
        for name, layer in cover.items()
        if layer.intersects(bank.footprint)
    }
    areas = {name: area for name, area in areas.items() if area.area > 0}
    if not areas:
        yield "ground", vertices, faces
        return
    if len(areas) == 1:
        ((material, region),) = areas.items()
        if region.covers(bank.footprint):
            yield material, vertices, faces
            return
    names = ("ground", *areas)
    footprints = dict(enumerate(areas.values(), 1))
    for material, points, triangles in partition_triangles(
        vertices, faces, np.zeros(len(faces), dtype=int), names, footprints
    ):
        used, inverse = np.unique(triangles, return_inverse=True)
        yield material, points[used], inverse.reshape(-1, 3)


def _smooth_fraction(fraction):
    t = np.clip(fraction, 0, 1)
    return t * t * (3 - 2 * t)


def bank_soil(bank, vertices, faces):
    triangles = vertices[faces]
    edges = triangles[:, 1:] - triangles[:, :1]
    normals = np.cross(edges[:, 0], edges[:, 1])
    normals *= np.sign(normals[:, 2:3])
    field = np.zeros_like(vertices)
    np.add.at(field, faces.ravel(), np.repeat(normals, 3, axis=0))
    grade = np.hypot(field[:, 0], field[:, 1]) / np.maximum(field[:, 2], 1e-15)
    away = shapely.distance(shapely.points(vertices[:, :2]), bank.exterior)
    return (
        0.72 * _smooth_fraction((grade - 0.30) / 0.45) * _smooth_fraction(away / 0.85)
    )


def draw_bank_cover(meshes, banks, cover):
    grass, triangles = meshes.get("grass", ((), ()))
    first = len(grass)
    start = len(triangles)
    exposure = []
    for bank in banks:
        if bank.surface is None:
            continue
        for material, vertices, faces in cover_bank(bank, cover):
            if material == "grass":
                exposure.append(bank_soil(bank, vertices, faces))
            meshes.add(material, vertices, faces)
    if exposure:
        return GrassBank(
            slice(start, len(meshes["grass"][1])), first, np.concatenate(exposure)
        )
