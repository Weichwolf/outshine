"""Connect stair turns to the adjoining sidewalk and paved apron."""

from dataclasses import replace

import shapely

from outshine.architecture.buildings.stair_approaches import (
    fit_paved_apron,
    fit_stair_turn,
)
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.terrain.ground_surface import replace_terrain_patch
from outshine.world.pavement_grade_surfaces import (
    grade_surfaces,
    publish_grade_surfaces,
)


def grade_stair_turns(meshes, support, fronts, ground, architecture):
    ground_faces = support.ground_pavement_faces
    candidates = [
        i for i, f in fronts.items() if f.walk is not None and f.stairs is not None
    ]
    if not candidates or not ground_faces.get("sidewalk"):
        return
    surfaces, raised = grade_surfaces(meshes, ground_faces, ("sidewalk",))
    protected = [
        *(cross.footprint for cross in architecture.ground_crosswalks),
        *(walk.footprint for walk in architecture.covered_footways),
        *(plan.approach for plan in architecture.service_access),
        *(plan.lower.footprint for plan in architecture.parking_stair_access),
        *(part.footprint for f in fronts.values() for part in (*f.floor, *f.ramp)),
    ]
    edited = False
    for i in candidates:
        reserved = shapely.STRtree(
            [*protected, *(f.approach for j, f in fronts.items() if j != i)]
        )
        result = fit_stair_turn(fronts[i], surfaces["sidewalk"], ground, reserved)
        if result is None:
            continue
        walk, surfaces["sidewalk"], patch = result
        fronts[i] = replace(fronts[i], walk=walk)
        protected.append(patch)
        edited = True
    if edited:
        support.move_raised_faces_first("sidewalk")
        publish_grade_surfaces(meshes, ground_faces, surfaces, raised, {"sidewalk"})


def grade_paved_aprons(meshes, support, architecture):
    fronts = architecture.building_entrances
    if not architecture.station_sidewalks or not fronts:
        return False
    sites = list(fronts.values())
    index = shapely.STRtree([f.approach for f in sites])
    surfaces, raised = grade_surfaces(
        meshes, support.ground_pavement_faces, ("sidewalk", "paving", "road")
    )
    edited = set()
    occupied = [
        *(cross.footprint for cross in architecture.ground_crosswalks),
        *(plan.approach for plan in architecture.service_access),
        *(plan.lower.footprint for plan in architecture.parking_stair_access),
    ]
    for course in architecture.station_sidewalks:
        ends = shapely.get_point(course, [0, -1])
        for end, i in zip(
            *index.query(ends, "dwithin", distance=PASSAGE_WIDTH_M / 2), strict=True
        ):
            front = sites[i]
            if front.walk is not None or front.stairs is None or not front.needs_paving:
                continue
            reserved = shapely.STRtree(
                [*occupied, *(f.approach for j, f in enumerate(sites) if i != j)]
            )
            fit = fit_paved_apron(
                front, course.reverse() if end else course, surfaces, reserved
            )
            if fit is None:
                continue
            for name, patch in fit.surface.items():
                surfaces[name] = replace_terrain_patch(
                    *surfaces[name],
                    patch.vertices,
                    patch.triangles,
                    footprint=fit.affected,
                )
                edited.add(name)
            occupied.append(fit.affected)
    for name in edited:
        support.move_raised_faces_first(name)
    publish_grade_surfaces(
        meshes, support.ground_pavement_faces, surfaces, raised, edited
    )
    return bool(edited)
