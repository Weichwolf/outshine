"""Install verified pavement grades under fitted rail structures."""

from collections import defaultdict
from dataclasses import replace

import shapely

from outshine.architecture.transport.covered_footways import (
    CoveredFootway,
    _fit_course,
    covered_spans,
    crossing_courses,
    fit_covered_footway,
)
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    ground_route_source,
    path_material,
)

from .crossing_contacts import _approach_passage, _measure_crossing
from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def install_covered_footways(
    routes, decks, meshes, ground_faces, extent, reserved, plinths, crossings, pavement
):
    planar = [deck for deck in decks if deck.arch is None and not deck.headers]
    if not planar or not any(ground_faces.get(name) for name in PAVED_WALK_MATERIALS):
        return (), crossings
    by_source = defaultdict(list)
    crossings = list(crossings)
    for index, crossing in enumerate(crossings):
        by_source[crossing.source].append(index)
    reservations = [
        (item.connected_course or item.course).buffer(item.width / 2)
        for item in crossings
    ]
    all_crossings = shapely.union_all(reservations)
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

    public = [
        (axis, tags, width)
        for geom, tags in routes
        if tags.get("subclass") == "footway"
        and tags.get("foot") not in NON_PUBLIC
        and tags.get("access") not in NON_PUBLIC
        and (width := at_grade_width(tags)) is not None
        and path_material(tags) in PAVED_WALK_MATERIALS
        for axis in shapely.get_parts(geom)
        if axis.geom_type == "LineString"
    ]

    walks = shapely.STRtree([axis for axis, _, _ in public])

    def receivers(node, width):
        for index in walks.query(node, "dwithin", distance=CONTACT_TOLERANCE_M):
            line, _, breadth = public[index]
            if breadth >= width:
                yield line

    for axis, tags, width in public:
        nearby = tuple(
            planar[index]
            for index in sorted(footprints.query(axis, "dwithin", distance=width))
        )
        if not nearby:
            continue
        source = ground_route_source(axis, tags)
        for span in covered_spans(axis, nearby, width):
            indices = by_source.get(source, ())
            candidates = [crossings[i] for i in indices]
            trial = None
            connections = ()
            for crossing, path, approach, fork in crossing_courses(
                axis, span, width, candidates, receivers=receivers
            ):
                if blocked.intersects(path):
                    continue
                index = next(i for i in indices if crossings[i] is crossing)
                fixed = shapely.union_all(
                    [blocked, *reservations[:index], *reservations[index + 1 :]]
                )
                result = _fit_course(
                    path,
                    approach,
                    width,
                    planar if fork else nearby,
                    surfaces,
                    extent,
                    fixed,
                    preserves_contacts,
                    plinths.drainage_paths,
                    crossing=crossing,
                    routes=routes,
                    fork=fork,
                )
                if result is None:
                    continue
                revised = surfaces | result[0]
                product = _measure_crossing(crossing, pavement, revised)
                if product is None or _approach_passage(product, (), revised) is None:
                    continue
                crossings[index] = replace(
                    product,
                    connected_course=path,
                    profile_change_m=result[2].maximum_change_m,
                )
                connections = fork.connections if fork else ()
                trial = result
                break
            if trial is None:
                trial = fit_covered_footway(
                    axis,
                    span,
                    width,
                    nearby,
                    surfaces,
                    extent,
                    blocked.union(all_crossings),
                    preserves_contacts,
                    plinths.drainage_paths,
                    crossings=candidates,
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
                    connections,
                )
            )
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(accepted), tuple(crossings)
