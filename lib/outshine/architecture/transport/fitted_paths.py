"""Realize an access route with a suspended approach and a terrain seat."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.mesh_members import rectangular_member
from outshine.terrain.ground_surface import GroundRouteReplacement

from .bridge_passages import Passage
from .passage_guards import draw_passage_guards
from .surface import _orient_surface


@dataclass(frozen=True, slots=True)
class FittedPath:
    """Mount a checked path in its local frame with explicit source reservations."""

    ground: Passage
    suspended: Passage
    deck: Mesh
    columns: tuple[tuple[np.ndarray, np.ndarray], ...]
    replaced_routes: tuple[GroundRouteReplacement, ...]
    blocked_caps: tuple[tuple[int, shapely.Geometry], ...] = ()


def draw_fitted_paths(meshes, paths, extent):
    for path in paths:
        ground = path.ground.surface.mesh
        for surface, material, triangles in (
            (
                ground,
                path.ground.route.material,
                _orient_surface(ground.vertices, ground.triangles),
            ),
            (path.deck, path.suspended.route.material, path.deck.triangles),
        ):
            vertices, faces = crop_triangles(surface.vertices, triangles, extent.bounds)
            if len(faces):
                meshes.add(material, vertices, faces)
        for base, seat in path.columns:
            if not shapely.intersects_xy(extent, *base[:2]):
                continue
            rectangular_member(
                meshes, base, seat, np.array([1.0, 0.0, 0.0]), 0.44, 0.44, "foundation"
            )
    draw_passage_guards(
        meshes,
        (part for path in paths for part in (path.ground, path.suspended)),
        extent,
    )
