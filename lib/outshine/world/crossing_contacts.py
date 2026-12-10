"""Commit a crossing edit only after its pavement contacts have been rebuilt."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.ground_crosswalks import remeasure_crosswalk
from outshine.architecture.transport.pavement_crossing_fit import fit_pavement_crossing
from outshine.architecture.transport.pavement_junction_fit import fit_junction_crossing
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    replace_terrain_patch,
)


def install_crossing_fits(
    crossings, routes, pavement, meshes, ground_faces, extent, reserved
):
    if not any(crossing.marked for crossing in crossings):
        return crossings
    names = ("road", *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, other_faces = {}, {}
    for name in names:
        v, f = meshes.get(name, (np.empty((0, 3)), np.empty((0, 3), dtype=int)))
        v, f = np.asarray(v).reshape(-1, 3), np.asarray(f, dtype=int).reshape(-1, 3)
        if name in SOIL_MATERIALS:
            surfaces[name] = v, f
        else:
            ground = np.zeros(len(f), dtype=bool)
            for part in ground_faces.get(name, ()):
                ground[part] = True
            surfaces[name] = v, f[ground]
            other_faces[name] = f[~ground]
    built = []
    edited = set()
    for crossing in crossings:
        protected = shapely.union_all(
            [
                reserved,
                *(other.footprint for other in crossings if other is not crossing),
            ]
        )
        for planner in (fit_pavement_crossing, fit_junction_crossing):
            fit = planner(crossing, routes, surfaces, extent, protected)
            if fit is None:
                continue
            staged = {
                name: replace_terrain_patch(
                    *surfaces[name],
                    mesh.vertices,
                    mesh.triangles,
                    footprint=fit.affected,
                )
                for name, mesh in fit.surface.items()
            }
            revised = surfaces | staged
            product = remeasure_crosswalk(
                crossing,
                pavement,
                revised["road"],
                tuple(revised[name] for name in PAVED_WALK_MATERIALS),
            )
            if product is not None:
                surfaces = revised
                reserved = reserved.union(fit.affected)
                edited.update(staged)
                crossing = replace(product, profile_change_m=fit.maximum_change_m)
                break
        built.append(crossing)
    for name in sorted(edited):
        vertices, faces = surfaces[name]
        if name in other_faces:
            remaining = other_faces[name]
            if len(remaining):
                faces = np.vstack((remaining, faces))
            ground_faces[name] = [slice(len(remaining), len(faces))]
        used, indices = np.unique(faces, return_inverse=True)
        points, topology = vertices[used], indices.reshape(-1, 3)
        meshes[name] = (
            (points, topology)
            if isinstance(meshes[name][0], np.ndarray)
            else (points.tolist(), topology.tolist())
        )
    return tuple(built)
