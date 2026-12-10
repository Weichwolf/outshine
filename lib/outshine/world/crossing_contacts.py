"""Commit a crossing edit only after its pavement contacts have been rebuilt."""

from dataclasses import replace
from functools import partial

import numpy as np
import shapely

from outshine.architecture.transport.crossing_grades import AREA_TOLERANCE_M2
from outshine.architecture.transport.ground_crosswalks import remeasure_crosswalk
from outshine.architecture.transport.pavement_crossing_fit import fit_pavement_crossing
from outshine.architecture.transport.pavement_junction_fit import fit_junction_crossing
from outshine.architecture.transport.ramp_grade_contacts import refit_ramp
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, has_matching_surface
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    replace_terrain_patch,
)


def _rebuild_ramps(ramps, fit, pavement):
    if fit.correction is None:
        return ramps
    revised = []
    for floor, walls in ramps:
        shared = fit.affected.intersection(floor.footprint)
        if shared.area <= AREA_TOLERANCE_M2:
            revised.append((floor, walls))
            continue
        ramp = refit_ramp(floor, walls, fit.correction, fit.affected)
        if ramp is None:
            return None
        surface = Mesh(*crop_triangles(*pavement[floor.route.material], shared.bounds))
        if not has_matching_surface(
            ramp[0].surface.mesh, surface, shared, CONTACT_TOLERANCE_M
        ):
            return None
        revised.append(ramp)
    return tuple(revised)


def install_crossing_fits(
    crossings,
    routes,
    pavement,
    meshes,
    ground_faces,
    extent,
    reserved,
    *,
    ramps=(),
    plinths=None,
):
    if not any(crossing.marked for crossing in crossings):
        return crossings, ramps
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
    ramp_areas = shapely.union_all([floor.footprint for floor, _ in ramps])
    for crossing in crossings:
        protected = shapely.union_all(
            [
                reserved,
                *(other.footprint for other in crossings if other is not crossing),
            ]
        )
        fixed_plinths = (
            protected.union(plinths.reserved) if plinths is not None else protected
        )
        fixed = fixed_plinths.union(ramp_areas)
        candidates = [
            (fit_pavement_crossing, fixed, False),
            (fit_junction_crossing, fixed, False),
        ]
        floors = tuple(floor for floor, _ in ramps)
        if ramps:
            joint = partial(fit_junction_crossing, ramps=floors)
            candidates.append((joint, fixed_plinths, False))
        if plinths is not None and plinths.eligible:
            joint = partial(
                fit_junction_crossing, ramps=floors, plinths=tuple(plinths.eligible)
            )
            candidates.append((joint, protected.union(plinths.fixed), True))
        for planner, edge_reservations, bearing_check in candidates:
            fit = planner(crossing, routes, surfaces, extent, edge_reservations)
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
            if product is None:
                continue
            revised_ramps = _rebuild_ramps(ramps, fit, revised)
            if revised_ramps is None:
                continue
            if bearing_check and not plinths.accepts(
                surfaces, revised, fit.affected, meshes, ground_faces
            ):
                continue
            surfaces = revised
            ramps = revised_ramps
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
    return tuple(built), ramps
