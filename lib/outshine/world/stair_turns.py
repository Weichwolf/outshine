"""Publish connected stair turns before excavating their aprons."""

from dataclasses import replace

import shapely

from outshine.architecture.buildings.stair_approaches import fit_stair_turn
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
