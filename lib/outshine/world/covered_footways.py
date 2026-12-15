"""Install verified pavement grades under fitted rail structures."""

from collections import defaultdict

import shapely

from outshine.architecture.transport.covered_footways import (
    CoveredFootway,
    covered_spans,
    fit_covered_footway,
)
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    ground_route_source,
    path_material,
)

from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def install_covered_footways(
    routes, decks, meshes, ground_faces, extent, reserved, plinths, crossings
):
    planar = [deck for deck in decks if deck.arch is None and not deck.headers]
    if not planar or not any(ground_faces.get(name) for name in PAVED_WALK_MATERIALS):
        return ()
    by_source = defaultdict(list)
    for crossing in crossings:
        by_source[crossing.source].append(crossing)
    footprints = shapely.STRtree([deck.footprint for deck in planar])
    blocked = shapely.union_all(
        [
            reserved,
            plinths.reserved,
            plinths.water,
            *(pier for deck in decks for pier in deck.supports),
        ]
    )
    names = ("road", *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    edited, accepted = set(), []

    def preserves_contacts(before, after, area):
        return plinths.accepts(before, after, area, meshes, ground_faces)

    for geom, tags in routes:
        if (
            tags.get("subclass") != "footway"
            or tags.get("foot") in NON_PUBLIC
            or tags.get("access") in NON_PUBLIC
            or (width := at_grade_width(tags)) is None
            or path_material(tags) not in PAVED_WALK_MATERIALS
        ):
            continue
        for axis in shapely.get_parts(geom):
            if axis.geom_type != "LineString":
                continue
            nearby = tuple(
                planar[index]
                for index in sorted(footprints.query(axis, "dwithin", distance=width))
            )
            if not nearby:
                continue
            source = ground_route_source(axis, tags)
            for span in covered_spans(axis, nearby, width):
                trial = fit_covered_footway(
                    axis,
                    span,
                    width,
                    nearby,
                    surfaces,
                    extent,
                    blocked,
                    preserves_contacts,
                    plinths.drainage_paths,
                    crossings=by_source.get(source, ()),
                )
                if trial is None:
                    continue
                patch, course, fit, clearance = trial
                surfaces.update(patch)
                edited.update(patch)
                blocked = blocked.union(fit.affected)
                accepted.append(
                    CoveredFootway(
                        source,
                        course,
                        fit.affected,
                        clearance,
                        fit.maximum_change_m,
                    )
                )
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(accepted)
