"""Fit the tread of a ground-floor passage to both outdoor approaches."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    path_material,
    replace_terrain_patch,
    route_area,
)

from .crossing_approaches import _local_surfaces
from .pavement_links import fit_pavement_link
from .retaining_contacts import pavement_retaining_contacts
from .road_grades import SHOULDER_GRADE
from .service_walks import _direct_walk, _walk_obstruction
from .tunnel_guards import RETAINING_GUARD_DROP_M
from .walk_approach_grades import PASSAGE_WIDTH_M


def passage_grades(passage, building, surfaces, reserved):
    """Keep a usable walk, then try progressively longer symmetric approaches."""
    axis = passage.ground_axis
    width = at_grade_width(passage.properties)
    material = path_material(passage.properties)
    if width <= PASSAGE_WIDTH_M or material not in PAVED_WALK_MATERIALS:
        return
    span = passage.route
    start, end = np.asarray(span.coords)
    along = (end - start) / span.length

    def extended(extra):
        return shapely.LineString([start - extra * along, end + extra * along])

    through = extended(PASSAGE_WIDTH_M / 2)
    if _direct_walk(through, surfaces):
        return
    reach = min(shapely.distance(shapely.get_point(axis, [0, -1]), span)) - width
    tol = CONTACT_TOLERANCE_M
    for extra in np.arange(4, 11) * (width / 2):
        if extra > reach:
            return
        course = extended(extra)
        area = route_area(course, width)
        if reserved.intersects(area):
            return
        local = _local_surfaces(surfaces, area.buffer(width), tuple(surfaces))
        if _walk_obstruction(local, area):
            return
        cover = shapely.union_all(local[material][2], grid_size=1e-6)
        if not cover.buffer(tol).covers(area) or not area.buffer(tol).covers(
            cover.intersection(route_area(course, 2 * width))
        ):
            return
        fit = fit_pavement_link(
            course,
            area,
            width,
            surfaces,
            maximum_change_m=width / 2,
            through=through,
            strict_ties=True,
            surface_grade=SHOULDER_GRADE,
        )
        if fit is None:
            continue
        inside = shapely.intersects(
            shapely.points(fit.vertices[:, :2]), passage.corridor
        )
        if np.any(fit.vertices[inside, 2] + 2.1 > passage.crown_m):
            continue
        xyz = np.concatenate([v[f] for v, f, _ in local.values()]).reshape(-1, 3)
        ground = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
        walls = pavement_retaining_contacts(fit, ground, area.boundary.buffer(tol))
        if walls is None:
            continue
        # Inside the building the side walls enclose the tread. Outside
        # reject high edges until protection can be seated on both sides.
        edge, z = walls
        high = (abs(edge[:, :, 2] - z) >= RETAINING_GUARD_DROP_M).any(axis=1)
        if (
            high.any()
            and not shapely.covers(
                building, shapely.linestrings(edge[high, :, :2])
            ).all()
        ):
            continue
        staged = {
            material: replace_terrain_patch(
                *surfaces[material],
                fit.vertices,
                fit.triangles,
                footprint=route_area(course, width + 2 * tol),
            )
        }
        if _direct_walk(through, surfaces | staged):
            yield staged, area, walls
