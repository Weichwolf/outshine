"""Install verified pavement grades under fitted rail structures."""

from collections import defaultdict
from dataclasses import replace

import shapely
from shapely.ops import substring

from outshine.architecture.transport.covered_footways import (
    CoveredFootway,
    _fit_course,
    _verified_crossing,
    _verified_walk,
    covered_spans,
    crossing_courses,
    fit_covered_footway,
)
from outshine.architecture.transport.crossing_corridor import (
    crossing_chains,
    crossing_link_courses,
    observed_crossing_approaches,
    plan_divided_crossing,
)
from outshine.architecture.transport.passage_pavement import (
    MAXIMUM_GRADE,
    MINIMUM_END_CROSSFALL_REACH_M,
)
from outshine.architecture.transport.pavement_link_layouts import (
    restricted_walk_pavement,
)
from outshine.architecture.transport.road_grades import SHOULDER_GRADE
from outshine.architecture.transport.route_graph import NON_PUBLIC
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    at_grade_width,
    ground_route_source,
    path_material,
)

from .crossing_contacts import (
    _approach_passage,
    _fit_joint_crossing,
    _measure_crossing,
    _stage_crossing,
)
from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def _public_walks(routes):
    return [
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


def covered_walk_sources(routes, decks):
    """Leave the full walk to the solver that also checks overhead clearance."""
    footprints = [
        deck.footprint for deck in decks if deck.arch is None and not deck.headers
    ]
    if not footprints:
        return frozenset()
    index = shapely.STRtree(footprints)
    return frozenset(
        ground_route_source(axis, tags)
        for axis, tags, _ in _public_walks(routes)
        if len(index.query(axis, "intersects"))
    )


def install_covered_footways(
    routes,
    decks,
    meshes,
    ground_faces,
    extent,
    reserved,
    plinths,
    crossings,
    pavement,
    *,
    joint_crossings=(),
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
    structural = blocked
    forks = {}
    names = ("road", *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    edited, accepted = set(), []

    def preserves_contacts(before, after, area):
        return plinths.accepts(before, after, area, meshes, ground_faces)

    public = _public_walks(routes)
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
            alignment = None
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
                if fork:
                    forks[len(accepted)] = index
                    connections = fork.connections
                trial = result
                break
            if trial is None:
                fitted = fit_covered_footway(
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
                if fitted is not None:
                    trial, alignment = fitted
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
                    alignment,
                )
            )
    if forks and len(accepted) > 1:
        fixed = shapely.union_all(
            [
                structural,
                restricted_walk_pavement(routes),
                *(deck.footprint for deck in decks),
            ]
        )
        for walk_index, source_index in forks.items():
            walk = accepted[walk_index]
            owner = crossings[source_index]
            result = _link_fork(
                walk,
                owner,
                [item for item in accepted if item is not walk],
                crossings,
                reservations,
                fixed,
                routes,
                surfaces,
                extent,
                pavement,
                plinths,
                preserves_contacts,
            )
            if result is None:
                continue
            linked, updates, patch, area, receiver = result
            accepted[walk_index] = linked
            surfaces.update(patch)
            edited.update(patch)
            for index, record in updates.items():
                crossings[index] = record
                reservations[index] = record.connected_course.buffer(record.width / 2)
            locked = fixed
            fixed = fixed.union(area)
            link = updates[min(updates)]
            start = shapely.get_point(linked.connections[-1], -1)
            for legs, path, candidate in crossing_chains(
                start, crossings, joint_crossings, routes, walks, plinths.index
            ):
                indices = [index for i, j, _ in legs for index in (i, j)]
                # Only the two adjoining pavement shoulders can move beyond
                # the turn. Keep the landing, decks and unrelated claims fixed.
                shared = shapely.Polygon()
                if receiver is not None:
                    lead = substring(
                        path, PASSAGE_WIDTH_M, MINIMUM_END_CROSSFALL_REACH_M
                    )
                    shared = lead.buffer(2 * PASSAGE_WIDTH_M, cap_style="flat")
                protected = shapely.union_all(
                    [
                        locked,
                        walk.footprint,
                        area.difference(shared),
                        *(
                            other.footprint.difference(shared)
                            if other is receiver
                            else other.footprint
                            for other in accepted
                            if other is not linked
                        ),
                        *(
                            mask.difference(shared) if k in updates else mask
                            for k, mask in enumerate(reservations)
                            if k not in indices
                        ),
                    ]
                )
                corridor = plan_divided_crossing(
                    crossings[indices[0]],
                    crossings[indices[-1]],
                    path,
                    routes,
                    surfaces,
                    extent,
                    protected,
                )
                if corridor is None:
                    continue
                records = [
                    crossings[k] if k < len(crossings) else candidate for k in indices
                ]
                trial = _extend_over_refuge(
                    linked,
                    owner,
                    link,
                    records,
                    [line for _, _, line in legs],
                    corridor,
                    surfaces,
                    pavement,
                    preserves_contacts,
                )
                if trial is None:
                    continue
                if not _receiver_open(receiver, surfaces | trial[2]):
                    continue
                accepted[walk_index], products, patch = trial
                surfaces.update(patch)
                edited.update(patch)
                if candidate is not None:
                    crossings.append(candidate)
                    reservations.append(candidate.footprint)
                for index, product in zip(indices, products, strict=True):
                    crossings[index] = product
                    reservations[index] = product.connected_course.buffer(
                        product.width / 2
                    )
                fixed = fixed.union(corridor.area)
                break
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(accepted), tuple(crossings)


def _same_crossing(crossings, item):
    """A joined tile seam can describe the same road contact as an original axis."""
    return [
        j
        for j, other in enumerate(crossings)
        if other.road == item.road
        and other.course.hausdorff_distance(item.course) <= CONTACT_TOLERANCE_M
        and other.footprint.hausdorff_distance(item.footprint) <= CONTACT_TOLERANCE_M
    ]


def _receiver_open(receiver, surfaces):
    if receiver is None:
        return True
    line = receiver.alignment
    window = line.buffer(2 * PASSAGE_WIDTH_M)
    return _verified_walk(line, window, surfaces) is not None


def _link_fork(
    walk,
    owner,
    others,
    crossings,
    reservations,
    fixed,
    routes,
    surfaces,
    extent,
    pavement,
    plinths,
    preserves_contacts,
):
    """Allow a shared landing to move only if all existing turns remain usable."""
    alternate, transverse = walk.connections
    for item in crossings:
        if (
            item.connected_course is not None
            or item.requires_grade_fit
            or not item.course.dwithin(transverse, MINIMUM_END_CROSSFALL_REACH_M)
        ):
            continue
        links = crossing_link_courses(
            (owner.connected_course, alternate),
            transverse,
            item,
            routes,
            [other.alignment or other.course for other in others],
        )
        if not links:
            continue
        group = _same_crossing(crossings, item)
        if any(
            crossings[j].connected_course is not None or crossings[j].requires_grade_fit
            for j in group
        ):
            continue
        node = shapely.get_point(links[0], -1)
        receiver = next(
            (
                other
                for other in others
                if other.alignment is not None
                and other.alignment.dwithin(node, CONTACT_TOLERANCE_M)
            ),
            None,
        )
        protected = shapely.union_all(
            [
                fixed,
                *(other.footprint for other in others if other is not receiver),
                *(area for j, area in enumerate(reservations) if j not in group),
            ]
        )
        pair = observed_crossing_approaches(item, routes, receiver=receiver)
        if not pair:
            continue
        trial = _fit_joint_crossing(
            item,
            pair,
            routes,
            surfaces,
            extent,
            protected,
            pavement,
            plinths,
            preserves_contacts,
            keep_landing_ports=True,
        )
        if trial is None:
            continue
        product, patch, area, _ = trial
        revised = surfaces | patch
        if not _receiver_open(receiver, revised):
            continue
        updates = {}
        for j in group:
            record = _measure_crossing(crossings[j], pavement, revised)
            if record is None:
                break
            updates[j] = replace(
                record,
                connected_course=product.connected_course,
                profile_change_m=product.profile_change_m,
            )
        if len(updates) != len(group):
            continue
        original = (owner.connected_course, *walk.connections)
        if (
            _verified_crossing(owner, original, revised) is None
            or _verified_crossing(owner, links, revised, additional=(product,)) is None
        ):
            continue
        linked = replace(
            walk,
            connections=(*walk.connections, *links),
            footprint=walk.footprint.union(area),
            maximum_change_m=max(walk.maximum_change_m, product.profile_change_m),
        )
        return linked, updates, patch, area, receiver
    return None


def _extend_over_refuge(
    walk, owner, link, records, legs, corridor, surfaces, pavement, accepts
):
    """Commit complete crossing pairs only with continuous turns from both approaches."""
    # A thin seam can inherit a near-vertical terrain gradient. If a contact
    # fails, refit once with the shoulder limit across the whole patch.
    for limit in (None, SHOULDER_GRADE):
        fit = corridor.fit(surface_grade=limit)
        if fit is None:
            return None
        patch, first = _stage_crossing(records[0], pavement, surfaces, fit)
        revised = surfaces | patch
        measured = [
            first,
            *(_measure_crossing(item, pavement, revised) for item in records[1:]),
        ]
        if all(item is not None for item in measured):
            break
    else:
        return None
    if any(item.centreline_grade > MAXIMUM_GRADE for item in measured) or not accepts(
        surfaces, revised, fit.affected
    ):
        return None
    products = [
        replace(
            item, connected_course=legs[i // 2], profile_change_m=fit.maximum_change_m
        )
        for i, item in enumerate(measured)
    ]
    connections = list(walk.connections)
    for leg in legs:
        joined = tuple(
            shapely.LineString([*line.coords, *list(leg.coords)[1:]])
            for line in connections[-2:]
        )
        if (
            not all(line.is_simple for line in joined)
            or _verified_crossing(
                owner, (*joined, leg), revised, additional=(link, *products)
            )
            is None
        ):
            return None
        connections.extend(joined)
    return (
        replace(
            walk,
            connections=tuple(connections),
            footprint=walk.footprint.union(fit.affected),
            maximum_change_m=max(walk.maximum_change_m, fit.maximum_change_m),
        ),
        products,
        patch,
    )
