"""Commit a crossing edit only after its pavement contacts have been rebuilt."""

from dataclasses import dataclass, replace
from functools import partial
from types import SimpleNamespace

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.crossing_approaches import (
    _WALK_OPTIONS,
    _walk_surface,
    fit_crossing_approaches,
    fit_crossing_ramp_approaches,
    fit_outer_walk_approach,
)
from outshine.architecture.transport.crossing_chain_grades import fit_crossing_chain
from outshine.architecture.transport.crossing_corridor import (
    has_short_observed_approach,
    observed_crossing_approaches,
    plan_crossing_corridor,
    plan_divided_crossing,
    plan_joint_crossing,
    refuge_courses,
    refuge_links,
    supports_crossing,
)
from outshine.architecture.transport.crossing_forks import fork_crossing_fits
from outshine.architecture.transport.crossing_grades import (
    AREA_TOLERANCE_M2,
    STATION_SPACING_M,
)
from outshine.architecture.transport.ground_crosswalks import remeasure_crosswalk
from outshine.architecture.transport.ground_passage_grades import passage_grades
from outshine.architecture.transport.heights import fit_timeout
from outshine.architecture.transport.passage_approaches import passage_approaches
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_crossing_fit import (
    CROSSING_CROSSFALL,
    CrossingGroundFit,
    fit_pavement_crossing,
)
from outshine.architecture.transport.pavement_junction_fit import fit_junction_crossing
from outshine.architecture.transport.pavement_link_layouts import (
    LINK_REACH_M,
    LINK_WIDTH_M,
    pavement_link_layouts,
    receiving_walk_turns,
    restricted_walk_pavement,
)
from outshine.architecture.transport.pavement_links import fit_pavement_link
from outshine.architecture.transport.pavement_paint import draw_pavement_finish
from outshine.architecture.transport.pavement_shoulders import fit_walk_shoulders
from outshine.architecture.transport.ramp_grade_contacts import (
    ramp_grade_bands,
    refit_ramp,
    reseat_ramp_pavement,
    seat_runoff_walls,
)
from outshine.architecture.transport.receiving_walks import (
    join_receiving_ramp,
    receiving_fork,
    receiving_walk_layouts,
    stage_receiving_walk,
)
from outshine.architecture.transport.relative_walk_approaches import _clearance_radius
from outshine.architecture.transport.retaining_contacts import (
    pavement_retaining_contacts,
)
from outshine.architecture.transport.road_grades import SHOULDER_GRADE
from outshine.architecture.transport.service_walks import (
    service_walk_fits,
    service_walk_returns,
)
from outshine.architecture.transport.stair_guards import draw_guard_run
from outshine.architecture.transport.walk_approach_grades import (
    APRON_REACH_M,
    PASSAGE_WIDTH_M,
    approach_regrade,
)
from outshine.architecture.transport.walk_runoff import fit_apron_runoff
from outshine.architecture.transport.walk_wall_guards import service_cut_guards
from outshine.contracts import Mesh
from outshine.geometry.face_windows import MeshFaceWindows
from outshine.geometry.mesh_buffers import MeshBuffers, vertical_faces
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, has_matching_surface
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    ROUTE_MATERIALS,
    SOIL_MATERIALS,
    cut_terrain,
    replace_terrain_patch,
    surface_elevations,
)
from outshine.terrain.wall_ground import WallGround

from .crossing_cache import crossing_key, read_crossings, store_crossings
from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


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


def _approach_passage(crossing, guides, surfaces):
    ends = (
        [guide.coords[-1] for guide in guides]
        if guides
        else (crossing.course.coords[0], crossing.course.coords[-1])
    )
    courses = (crossing.course, *guides)
    surface, domain = _walk_surface(crossing, courses, surfaces, margin=2 * PASSAGE_WIDTH_M)
    return find_paved_walk(
        surface,
        domain,
        *ends,
        width=PASSAGE_WIDTH_M,
        maximum_grade=MAXIMUM_GRADE,
        maximum_crossfall=CROSSING_CROSSFALL,
        maximum_sites=1024,
        maximum_traces=128,
        guides=courses,
        # A zigzag grid route can mask excess crossfall along a marked span.
        allow_detours=bool(guides) or not crossing.additional_roads,
    )


def _crossing_serves_approach(crossing, approach):
    return (
        crossing.marked
        and approach.source == crossing.source
        and crossing.footprint.dwithin(
            approach.terminal, _clearance_radius(approach.width) + CONTACT_TOLERANCE_M
        )
    )


def _grade_crossing_approaches(crossing, approaches, surfaces, ramps, protected):
    linked = [a for a in approaches if _crossing_serves_approach(crossing, a)]
    if len(linked) != 2:
        return None
    staged = {}
    guides = []
    aprons = []
    work = shapely.Polygon()
    for approach in linked:
        line = approach.course
        if shapely.get_point(line, -1).distance(approach.terminal) < shapely.get_point(
            line, 0
        ).distance(approach.terminal):
            line = line.reverse()
        material = approach.material
        pavement = staged.get(material, surfaces[material])
        window = substring(line, 0, min(APRON_REACH_M, line.length)).buffer(
            approach.width
        )
        native = Mesh(*crop_triangles(*pavement, window.bounds))
        graded = approach_regrade(approach, line, native)
        if graded is None:
            return None
        domain = graded.footprint
        if (
            domain.intersection(protected.union(work).union(crossing.footprint)).area
            > 1e-5
        ):
            return None
        for floor, _ in ramps:
            if not floor.route.level_intervals or not floor.footprint.intersects(
                domain
            ):
                continue
            rests, _ = ramp_grade_bands(floor, lambda geometry: geometry, domain)
            if domain.intersection(rests).area > AREA_TOLERANCE_M2:
                return None
        staged[material] = replace_terrain_patch(
            *pavement, *graded.pavement, footprint=domain
        )
        rebuilt = _rebuild_ramps(
            ramps,
            CrossingGroundFit({}, domain, 0.0, graded.correction),
            surfaces | staged,
        )
        if rebuilt is None:
            return None
        ramps = rebuilt
        guides.append(substring(line, 0, graded.stop - PASSAGE_WIDTH_M * 2))
        aprons.append((graded, material))
        work = work.union(domain)
    if _approach_passage(crossing, guides, surfaces) is not None:
        return None
    if _approach_passage(crossing, guides, surfaces | staged) is None:
        return None
    return staged, ramps, work, aprons


def _fit_inner_ramp_contacts(
    crossing, pavement, surfaces, ramps, ramp_approaches, extent, fixed, accepts
):
    pair, retained = [], []
    for (floor, _), approach in zip(ramps, ramp_approaches, strict=True):
        if _crossing_serves_approach(crossing, approach):
            pair.append((floor, approach.width))
        else:
            retained.append(floor.footprint)
    if len(pair) != 2:
        return None
    fit = fit_crossing_ramp_approaches(
        crossing,
        pair,
        surfaces,
        extent,
        fixed.union(shapely.union_all(retained)),
        SOIL_MATERIALS,
    )
    if fit is None:
        return None
    staged, area, path = fit
    revised = surfaces | staged
    product = _measure_crossing(crossing, pavement, revised)
    if (
        product is None
        or _approach_passage(product, (), revised) is None
        or not accepts(surfaces, revised, area)
    ):
        return None
    revised_ramps = reseat_ramp_pavement(ramps, revised, area)
    if revised_ramps is None:
        return None
    product = replace(
        product, connected_course=path, profile_change_m=crossing.profile_change_m
    )
    return product, staged, area, revised_ramps


def _fit_receiving_layout(
    layout,
    ramp,
    walls,
    ground,
    walks,
    local,
    surfaces,
    extent,
    reverse,
    accepts,
    *,
    previous=None,
):
    if not extent.covers(layout.footprint):
        return None
    candidate = stage_receiving_walk(
        layout, ramp, ground, walks, local, reverse=reverse, previous=previous
    )
    if candidate is None:
        return None
    revised = join_receiving_ramp(ramp, walls, candidate, extent, reverse)
    material = ramp.route.material
    staged = {
        name: cut_terrain(*surfaces[name], layout.footprint)
        for name in (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
        if name != material and len(local[name][1])
    }
    staged[material] = replace_terrain_patch(
        *surfaces[material],
        candidate.floor.vertices,
        candidate.floor.triangles,
        footprint=layout.footprint,
    )
    combined = surfaces | staged
    if not accepts(surfaces, combined, layout.footprint):
        return None
    return revised, combined, staged


def _receiver_fit(
    ramp, approach, routes, walks, occupied, restricted, reverse, fit_layout
):
    clear = occupied.union(restricted)
    for layout in receiving_walk_layouts(
        ramp, routes, walks, clear, reverse, mapped_axis=approach.axis
    ):
        if (fit := fit_layout(layout)) is not None:
            return layout, fit
    for layout in receiving_walk_layouts(ramp, routes, walks, occupied, reverse):
        fitted = fit_layout(layout)
        if fitted is None:
            continue
        first_port = layout
        for deeper in receiving_walk_layouts(
            ramp, routes, walks, occupied, reverse, previous=layout
        ):
            if (extension := fit_layout(deeper, previous=layout)) is not None:
                layout, fitted = deeper, extension
                break
        fork = receiving_fork(layout, walks, clear)
        if fork is not None:
            extended = fit_layout(fork, previous=first_port)
            if extended is not None:
                layout, fitted = fork, extended
        return layout, fitted
    return None


def _install_receivers(
    crossings, routes, surfaces, ramps, ramp_approaches, extent, reserved, accepts
):
    crossing_area = shapely.union_all([c.footprint for c in crossings])
    restricted = restricted_walk_pavement(routes)
    ramps = list(ramps)
    edited = set()
    for index, ((ramp, walls), approach) in enumerate(
        zip(ramps, ramp_approaches, strict=True)
    ):
        if not any(_crossing_serves_approach(c, approach) for c in crossings):
            continue
        line = ramp.route.line
        width = np.linalg.norm(ramp.route.sections[0, 1] - ramp.route.sections[0, 0])
        ends = shapely.get_point(line, [0, -1])
        terminal_station = approach.course.project(approach.terminal)
        distances = abs(
            shapely.line_locate_point(approach.course, ends) - terminal_station
        )
        if abs(distances[0] - distances[1]) <= CONTACT_TOLERANCE_M:
            continue
        reverse = bool(distances[0] < distances[1])
        remote = ends[1 if reverse else 0]
        vicinity = remote.buffer(9 * width)
        local = {
            name: crop_triangles(*mesh, vicinity.bounds)
            for name, mesh in surfaces.items()
        }
        walked = np.concatenate(
            [local[name][0][local[name][1]] for name in PAVED_WALK_MATERIALS]
        )
        panels = shapely.polygons(walked[:, :, :2])
        walks = shapely.union_all(panels[shapely.area(panels) > AREA_TOLERANCE_M2])
        points, faces = local["road"]
        occupied = shapely.union_all(
            [
                reserved.intersection(vicinity),
                crossing_area.intersection(vicinity),
                *shapely.polygons(points[faces, :2]),
                *(floor.footprint for i, (floor, _) in enumerate(ramps) if i != index),
            ]
        ).buffer(0)
        fit_layout = partial(
            _fit_receiving_layout,
            ramp=ramp,
            walls=walls,
            ground=WallGround(local),
            walks=walks,
            local=local,
            surfaces=surfaces,
            extent=extent,
            reverse=reverse,
            accepts=accepts,
        )
        selected = _receiver_fit(
            ramp, approach, routes, walks, occupied, restricted, reverse, fit_layout
        )
        if selected is not None:
            layout, (revised, combined, staged) = selected
            ramps[index] = revised
            surfaces = combined
            edited.update(staged)
            reserved = reserved.union(layout.footprint)
    return surfaces, tuple(ramps), edited


def _measure_crossing(crossing, pavement, surfaces):
    return remeasure_crosswalk(
        crossing,
        pavement,
        surfaces["road"],
        tuple(surfaces[name] for name in PAVED_WALK_MATERIALS),
    )


def _fit_independent_span(crossing, routes, surfaces, extent, protected, pavement):
    if protected.intersects(crossing.footprint):
        return None
    corridor = plan_joint_crossing(crossing, routes, surfaces, extent, protected)
    if corridor is None or (fit := corridor.fit()) is None:
        return None
    return _stage_corridor(crossing, pavement, surfaces, corridor, fit)


def install_joint_crossings(
    candidates,
    accepted,
    pavement,
    routes,
    meshes,
    ground_faces,
    extent,
    reserved,
    plinths,
):
    """Prefer existing pavement. Regrade only unresolved independent spans."""
    names = ("road", *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    products = list(accepted)
    pending = []
    for crossing in candidates:
        if any(crossing.footprint.intersects(item.footprint) for item in products):
            continue
        measured = _measure_crossing(crossing, pavement, surfaces)
        if measured is None:
            continue
        route = _approach_passage(measured, (), surfaces)
        if route is not None and measured.centreline_grade <= MAXIMUM_GRADE:
            products.append(
                replace(measured, connected_course=shapely.force_2d(route).simplify(0))
            )
        else:
            pending.append(measured)
    if not pending:
        return tuple(products)

    protected = shapely.union_all(
        [
            reserved,
            plinths.reserved,
            plinths.water,
            *(
                (item.connected_course or item.course).buffer(item.width / 2)
                for item in products
            ),
        ]
    )
    edited = set()
    for crossing in pending:
        trial = _fit_independent_span(
            crossing, routes, surfaces, extent, protected, pavement
        )
        if trial is None:
            continue
        product, patch, area = trial
        revised = surfaces | patch
        if not plinths.accepts(surfaces, revised, area, meshes, ground_faces):
            continue
        products.append(product)
        surfaces = revised
        edited.update(patch)
        protected = protected.union(area)
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(products)


def _stage_crossing(crossing, pavement, surfaces, fit):
    staged = {
        name: replace_terrain_patch(
            *surfaces[name], mesh.vertices, mesh.triangles, footprint=fit.affected
        )
        for name, mesh in fit.surface.items()
    }
    product = _measure_crossing(crossing, pavement, surfaces | staged)
    if product is not None:
        product = replace(product, profile_change_m=fit.maximum_change_m)
    return staged, product


def _stage_crossing_and_ramps(crossing, pavement, surfaces, ramps, fit):
    if fit is None:
        return None
    staged, product = _stage_crossing(crossing, pavement, surfaces, fit)
    if product is None:
        return None
    revised_ramps = _rebuild_ramps(ramps, fit, surfaces | staged)
    if revised_ramps is None:
        return None
    return staged, product, revised_ramps


def _crossing_landings(crossing, surfaces):
    domain = shapely.union_all(crossing.landings)
    if domain.is_empty:
        return {}
    staged = {}
    pavement = [surfaces["sidewalk"]]

    def add(_, points, faces):
        pavement.append((points, faces))

    sink = SimpleNamespace(add=add)
    regions = shapely.get_parts(domain)
    for name in SOIL_MATERIALS:
        source = surfaces[name]
        if len(source[1]):
            draw_pavement_finish(
                sink, regions, *source, material="sidewalk", offset_m=0
            )
            staged[name] = cut_terrain(*source, domain)
    points, faces = zip(*pavement, strict=True)
    offsets = np.cumsum((0, *(len(part) for part in points[:-1])))
    staged["sidewalk"] = (
        np.concatenate(points),
        np.concatenate(
            [part + offset for part, offset in zip(faces, offsets, strict=True)]
        ),
    )
    return staged


def _fit_swept_crossing(
    crossing, routes, surfaces, extent, fixed, pavement, plinths, accepts, windows
):
    landing = _crossing_landings(crossing, surfaces)
    base = surfaces | landing

    def stage(**drainage_constraints):
        fit = fit_junction_crossing(
            crossing,
            routes,
            base,
            extent,
            fixed,
            rebuild_width=PASSAGE_WIDTH_M,
            windows=windows,
            **drainage_constraints,
        )
        if fit is None:
            return None
        staged, product = _stage_crossing(crossing, pavement, base, fit)
        if product is None or product.centreline_grade > MAXIMUM_GRADE + 1e-7:
            return None
        combined = base | staged
        if _approach_passage(product, (), combined) is None:
            return None
        area = fit.affected.union(shapely.union_all(crossing.landings))
        return replace(product, requires_grade_fit=False), landing | staged, area

    trial = stage()
    if trial is None:
        return None
    _, staged, area = trial
    combined = surfaces | staged
    if accepts(surfaces, combined, area):
        return trial
    outlet = plinths.drainage_outlet(base, combined, area)
    if outlet is not None:
        repaired = stage(outlet=outlet)
        if repaired is not None:
            _, repaired_surfaces, repaired_area = repaired
            if accepts(surfaces, surfaces | repaired_surfaces, repaired_area):
                return repaired

    drainage = {}
    for repairs_left in range(2, -1, -1):
        trial = stage(drainage=tuple(drainage.values()))
        if trial is None:
            return None
        _, staged, area = trial
        combined = surfaces | staged
        if accepts(surfaces, combined, area):
            return trial
        if not repairs_left or not _add_drainage_paths(
            drainage, plinths, base, combined, area
        ):
            break
    return None


def _add_drainage_paths(drainage, plinths, before, after, area):
    previous = len(drainage)
    for path in plinths.drainage_paths(before, after, area):
        drainage.setdefault(tuple(path.points[0]), path)
    return len(drainage) > previous


def _fit_connected_crossing(
    crossing,
    pair,
    routes,
    surfaces,
    extent,
    fixed,
    pavement,
    accepts,
    *,
    simplify=False,
    soil=(),
):
    staged = {}
    work = shapely.Polygon()
    if simplify:
        junction = fit_junction_crossing(
            crossing, routes, surfaces, extent, fixed, simplify_road_edge=True
        )
        if junction is None:
            return None
        staged, crossing = _stage_crossing(crossing, pavement, surfaces, junction)
        if crossing is None:
            return None
        work = junction.affected
    fit = fit_crossing_approaches(
        crossing, pair, routes, surfaces | staged, extent, fixed, soil=soil
    )
    if fit is None:
        return None
    staged.update(fit.surfaces)
    work = work.union(fit.footprint)
    revised = surfaces | staged
    product = _measure_crossing(crossing, pavement, revised)
    if product is None or not accepts(surfaces, revised, work):
        return None
    return product, staged, work, fit.approaches


def _stage_corridor(crossing, pavement, surfaces, corridor, fit):
    staged, product = _stage_crossing(crossing, pavement, surfaces, fit)
    revised = surfaces | staged
    if (
        product is None
        or product.centreline_grade > MAXIMUM_GRADE + 1e-7
        or not corridor.joins(product, revised)
        or _approach_passage(product, (), revised) is None
    ):
        return None
    return replace(product, connected_course=corridor.path), staged, fit.affected


def _fit_joint_crossing(
    crossing,
    pair,
    routes,
    surfaces,
    extent,
    fixed,
    pavement,
    plinths,
    accepts,
    *,
    keep_landing_ports=False,
    receiver_reservations=None,
):
    if keep_landing_ports:
        guides = tuple(
            substring(item.course, 0, item.course.length - item.width / 2)
            for item in pair
        )
        if (existing := _approach_passage(crossing, guides, surfaces)) is not None:
            path = shapely.force_2d(existing).simplify(0)
            return replace(crossing, connected_course=path), {}, shapely.Polygon(), pair
    corridor = plan_crossing_corridor(
        crossing,
        pair,
        routes,
        surfaces,
        extent,
        fixed,
        keep_landing_ports=keep_landing_ports,
        receiver_reservations=receiver_reservations,
    )
    if corridor is None:
        return None
    drainage = {}
    for repairs_left in range(2, -1, -1):
        fit = corridor.fit(tuple(drainage.values()))
        if fit is None:
            return None
        trial = _stage_corridor(crossing, pavement, surfaces, corridor, fit)
        if trial is None:
            return None
        revised = surfaces | trial[1]
        if accepts(surfaces, revised, fit.affected):
            return (*trial, pair)
        if not repairs_left or not _add_drainage_paths(
            drainage, plinths, surfaces, revised, fit.affected
        ):
            break
    return None


def _fit_observed_crossing(
    crossing, routes, surfaces, extent, fixed, pavement, plinths, accepts, approaches,
    *, terminal_only=False,
):
    pair = observed_crossing_approaches(crossing, routes)
    terminals = (
        observed_crossing_approaches(crossing, routes, include_terminals=True)
        if pair else ()
    )
    if terminal_only and terminals == pair:
        return None
    receivers = shapely.union_all([item.footprint for item in approaches])
    fit = partial(
        _fit_joint_crossing,
        crossing,
        routes=routes,
        surfaces=surfaces,
        extent=extent,
        fixed=fixed,
        pavement=pavement,
        plinths=plinths,
        accepts=accepts,
        keep_landing_ports=True,
        receiver_reservations=receivers,
    )
    if terminals != pair and (trial := fit(terminals)) is not None:
        product, staged, _, _ = trial
        retained = tuple(
            substring(item.course, 0, item.course.length - item.width / 2)
            for item in pair
        )
        if _approach_passage(product, retained, surfaces | staged) is not None:
            return trial[:3]
    if terminal_only:
        return None
    if pair and (trial := fit(pair)) is not None:
        return trial[:3]
    for corridor, fork in fork_crossing_fits(
        crossing, routes, surfaces, extent, fixed.union(plinths.water), receivers
    ):
        if _approach_passage(crossing, (), surfaces) is not None:
            return None
        trial = _stage_corridor(crossing, pavement, surfaces, corridor, fork)
        if trial is not None and accepts(surfaces, surfaces | trial[1], fork.affected):
            return trial
    return None


@dataclass(frozen=True, slots=True)
class GradedWalkLink:
    mesh: Mesh
    walls: tuple
    route: shapely.LineString
    patches: dict
    affected: shapely.Geometry


def stage_crossing_link(crossing, layout, surfaces, accepts, *, plinths=None):
    """Check the fitted strip in context before assigning it to a walk or entrance."""
    course = layout.traversal
    window = course.buffer(5 * PASSAGE_WIDTH_M)
    local = {
        name: crop_triangles(*mesh, window.bounds) for name, mesh in surfaces.items()
    }
    walk_materials = (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    area = layout.footprint
    finish = "sidewalk"
    shoulder = None
    if layout.receiving_area is not None and layout.landing is not None:
        shoulder = SHOULDER_GRADE
        end = np.asarray(course.coords[-1:])
        if np.isfinite(surface_elevations(local["paving"], end)[0]):
            finish = "paving"

    def install_patch(base, fitted):
        patches = {
            name: cut_terrain(*base[name], area)
            for name in walk_materials
            if name != finish and len(local[name][1])
        }
        patches[finish] = replace_terrain_patch(
            *base[finish], fitted.vertices, fitted.triangles, footprint=area
        )
        return patches

    def traverse(ground, guide):
        additional = (layout.destination,) if layout.destination is not None else ()
        surface, domain = _walk_surface(crossing, (course,), ground, additional=additional)
        return find_paved_walk(
            surface,
            domain,
            guide.coords[0],
            guide.coords[-1],
            guides=(course,),
            verified_guides=(guide,),
            **_WALK_OPTIONS,
        )

    if traverse(local, course) is not None:
        return None
    # An extension must still reach the far end of the retained walk.
    landing = (
        crossing.span.distance(shapely.get_point(course, 0))
        if crossing.connected_course is None
        else 0.0
    )
    starts = np.arange(
        STATION_SPACING_M, min(landing, PASSAGE_WIDTH_M), STATION_SPACING_M
    )
    guides = (course, *(substring(course, start, course.length) for start in starts))
    drainage = {}
    for retries in range(2, -1, -1):
        fitted = fit_pavement_link(
            layout.course,
            area,
            LINK_WIDTH_M,
            local,
            maximum_change_m=0.5,
            drainage=tuple(drainage.values()),
            landing=layout.landing,
            departure=layout.departure,
            surface_grade=shoulder,
        )
        if fitted is None:
            return None
        draft = local | install_patch(local, fitted)
        for guide in guides:
            path = traverse(draft, guide)
            if path is not None and (guide is course or traverse(local, guide) is None):
                break
        else:
            return None
        staged = install_patch(surfaces, fitted)
        revised = surfaces | staged
        if accepts(surfaces, revised, area):
            samples = np.concatenate([v[f] for v, f in local.values()]).reshape(-1, 3)
            ground = Mesh(samples, np.arange(len(samples)).reshape(-1, 3))
            walls = pavement_retaining_contacts(
                fitted, ground, area.boundary.buffer(CONTACT_TOLERANCE_M)
            )
            if walls is None:
                return None
            route = shapely.force_2d(path).simplify(CONTACT_TOLERANCE_M / 4)
            link = GradedWalkLink(fitted, walls, route, staged, area)
            if layout.grading_area is None or np.array_equal(walls[0][:, :, 2], walls[1]):
                return link
            graded = fit_walk_shoulders(fitted, layout.grading_area, local, surfaces)
            if graded is None:
                return link
            patches, contacts, extended = graded
            combined = surfaces | patches
            if not accepts(surfaces, combined, extended):
                return link
            path = traverse(combined, route)
            if path is None:
                return link
            route = shapely.force_2d(path).simplify(CONTACT_TOLERANCE_M / 4)
            return GradedWalkLink(fitted, contacts, route, patches, extended)
        if (
            plinths is None
            or not retries
            or not _add_drainage_paths(drainage, plinths, surfaces, revised, area)
        ):
            break
    return None


def _stage_crossing_chain(
    crossing, layout, built, routes, surfaces, extent, occupied, pavement, accepts
):
    if layout.destination is not None:
        return None
    tail = shapely.get_point(layout.traversal, -1)
    near = (
        item
        for item in built
        if item is not crossing
        and item.marked
        and item.connected_course is None
        and shapely.dwithin(
            shapely.get_point(item.course, [0, -1]), tail, 3 * PASSAGE_WIDTH_M
        ).any()
    )
    second = min(near, key=lambda item: item.course.distance(tail), default=None)
    if second is None:
        return None
    paving = _crossing_landings(
        replace(crossing, landings=(layout.footprint,)), surfaces
    )
    base = surfaces | paving
    reserved = shapely.union_all(
        [
            occupied,
            *(item.footprint for item in built if item is not second),
            *(
                item.connected_course.buffer(_clearance_radius(PASSAGE_WIDTH_M))
                for item in built
                if item.connected_course is not None
            ),
        ]
    )
    planned = fit_crossing_chain(layout, second, routes, base, extent, reserved)
    if planned is None:
        return None
    fit, guide = planned
    staged, product = _stage_crossing(second, pavement, base, fit)
    if product is None:
        return None
    revised = base | staged
    pair = replace(crossing, footprint=crossing.footprint.union(second.footprint))
    surface, domain = _walk_surface(pair, (guide,), revised)
    path = find_paved_walk(
        surface,
        domain,
        guide.coords[0],
        guide.coords[-1],
        verified_guides=(guide,),
        **_WALK_OPTIONS,
    )
    if path is None or not accepts(
        surfaces, revised, fit.affected.union(layout.footprint)
    ):
        return None
    route = shapely.force_2d(path).simplify(CONTACT_TOLERANCE_M / 4)
    first_leg = substring(route, 0, route.project(tail))
    return (
        second,
        replace(product, connected_course=route),
        first_leg,
        paving | staged,
        fit.affected.union(layout.footprint),
    )


def _paired_span(crossing, other):
    # A tile may group unrelated footways under one source ID. Only pair
    # spans of the same street here. Turns use the chain planner.
    return (
        other is not crossing
        and other.source == crossing.source
        and other.road == crossing.road
        and other.marked
        and other.connected_course is None
        and len(other.course.coords) == len(crossing.course.coords) == 2
        and other.course.dwithin(crossing.span.centroid, LINK_REACH_M)
    )


def _install_crossing_links(
    built,
    candidates,
    surfaces,
    extent,
    occupied,
    meshes,
    plinths,
    accepts,
    *,
    routes,
    pavement,
):
    edited = set()
    for index in candidates:
        crossing = built[index]
        if crossing.connected_course is not None:
            continue
        neighbours = tuple(
            built[i] for i in candidates if _paired_span(crossing, built[i])
        )
        reserved = shapely.union_all(
            [occupied, *(item.footprint for item in built if item is not crossing)]
        )
        facades = (
            plinths.facade_clearance(crossing.span.centroid, LINK_REACH_M)
            if neighbours else None
        )
        for layout in pavement_link_layouts(
            crossing, surfaces, extent, reserved, routes=routes,
            neighbours=neighbours, facades=facades,
        ):
            proposal = stage_crossing_link(
                crossing, layout, surfaces, accepts, plinths=plinths
            )
            if proposal is None:
                continue
            chain = _stage_crossing_chain(
                crossing,
                layout,
                built,
                routes,
                surfaces,
                extent,
                occupied,
                pavement,
                accepts,
            )
            if chain is None:
                for turn in receiving_walk_turns(layout, surfaces):
                    extended = stage_crossing_link(
                        crossing, turn, surfaces, accepts, plinths=plinths
                    )
                    if extended is not None:
                        layout, proposal = turn, extended
                        break
                staged, route = proposal.patches, proposal.route
                if (destination := layout.destination) is not None:
                    built[built.index(destination)] = replace(destination, connected_course=route)
                    end = shapely.get_point(layout.course, -1)
                    route = substring(route, 0, route.project(end))
                vertical_faces(meshes, "retaining wall", *proposal.walls)
                area = proposal.affected
            else:
                previous, crossing_at_end, route, staged, area = chain
                built[built.index(previous)] = crossing_at_end
            built[index] = replace(crossing, connected_course=route)
            surfaces = surfaces | staged
            occupied = occupied.union(area)
            edited.update(staged)
            break
    return surfaces, edited


def _drained_ramp_crossing(planner, args, windows, pavement, ramps, plinths, accepts):
    """Refit a swept ramp crossing with the original spill paths reserved."""
    crossing, _, surfaces, _, _ = args
    drainage = {}
    for repairs_left in range(2, -1, -1):
        fit = planner(
            *args,
            swept_width=PASSAGE_WIDTH_M,
            windows=windows,
            drainage=tuple(drainage.values()),
        )
        trial = _stage_crossing_and_ramps(crossing, pavement, surfaces, ramps, fit)
        if trial is None:
            return None
        staged, product, _ = trial
        revised = surfaces | staged
        if accepts(surfaces, revised, fit.affected):
            if _approach_passage(product, (), revised) is None:
                return None
            return fit, trial
        if not repairs_left or not _add_drainage_paths(
            drainage, plinths, surfaces, revised, fit.affected
        ):
            return None


def _fit_refuges(
    pairs, built, routes, surfaces, pavement, extent, occupied, accepts, covered_sources
):
    edited = set()

    def candidates():
        for i, j, path in pairs:
            if built[i].connected_course is None and built[j].connected_course is None:
                yield (i, j), path
        yield from refuge_links(built, pairs, routes, covered_sources)

    reserved = occupied
    for indices, path in candidates():
        records = [built[i] for i in indices]
        first, second, *branch = records
        width = max(PASSAGE_WIDTH_M, min(item.width for item in records) / 2)
        fixed = shapely.union_all(
            [
                occupied if branch else reserved,
                *(
                    other.grade_reservation
                    if branch
                    else (other.connected_course or other.course).buffer(
                        other.width / 2
                    )
                    for k, other in enumerate(built)
                    if k not in indices
                ),
            ]
        )
        if fixed.intersects(path):
            continue
        if not supports_crossing(first, path, surfaces, width, additional=records[1:]):
            corridor = plan_divided_crossing(
                first,
                second,
                path,
                routes,
                surfaces,
                extent,
                fixed,
                passage_width=width,
                include_approaches=True,
                branch=branch[0] if branch else None,
            )
            if corridor is None or (fit := corridor.fit(turning=bool(branch))) is None:
                continue
            patch, measured = _stage_crossing(first, pavement, surfaces, fit)
            revised = surfaces | patch
            records = [
                measured,
                *(_measure_crossing(item, pavement, revised) for item in records[1:]),
            ]
            if (
                any(
                    item is None or item.centreline_grade > MAXIMUM_GRADE
                    for item in records
                )
                or not supports_crossing(
                    measured, path, revised, width, additional=records[1:]
                )
                or not accepts(surfaces, revised, fit.affected)
            ):
                continue
            if branch and any(
                not supports_crossing(item, item.course, revised, width)
                for item in records
            ):
                continue
            surfaces = revised
            edited.update(patch)
            reserved = reserved.union(fit.affected)
            records = [
                replace(item, profile_change_m=fit.maximum_change_m) for item in records
            ]
        for index, item in zip(indices, records, strict=True):
            built[index] = replace(item, connected_course=path)
    return surfaces, edited


def _publish_crossing_edits(meshes, ground_faces, edits, raised):
    walls = edits.pop("retaining wall", None)
    if walls is not None:
        meshes.add("retaining wall", *walls)
    publish_grade_surfaces(meshes, ground_faces, edits, raised, edits)


def install_crossing_fits(
    crossings,
    routes,
    pavement,
    meshes,
    ground_faces,
    extent,
    reserved,
    *,
    approaches=(),
    ramps=(),
    ramp_approaches=(),
    service_walks=(),
    covered_sources=frozenset(),
    plinths=None,
    cache=None,
):
    if not crossings:
        return crossings, ramps, approaches
    names = (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    original = crossings, ramps, approaches
    key = None
    if cache is not None:
        key = crossing_key(
            crossings, routes, pavement, surfaces, meshes, ground_faces,
            extent, reserved, covered_sources, plinths,
            approaches=approaches, ramps=ramps, ramp_approaches=ramp_approaches,
            service_walks=service_walks,
        )
    if key is not None:
        path = cache / f"{key}.npz"
        saved = read_crossings(path, key, original, (*names, "retaining wall"))
        if saved is not None:
            result, edits = saved
            _publish_crossing_edits(meshes, ground_faces, edits, raised)
            return result
        token = fit_timeout.set(False)
    try:
        result, edits = _fit_crossings(
            crossings, routes, pavement, meshes, ground_faces, extent, reserved, surfaces,
            list(approaches), ramps, ramp_approaches, service_walks, covered_sources, plinths,
        )
        if key is not None and not fit_timeout.get():
            store_crossings(path, key, original, result, edits)
    finally:
        if key is not None:
            fit_timeout.reset(token)
    _publish_crossing_edits(meshes, ground_faces, edits, raised)
    return result


def _fit_crossings(
    crossings, routes, pavement, meshes, ground_faces, extent, reserved, surfaces,
    approaches, ramps, ramp_approaches, service_walks, covered_sources, plinths,
):
    built = []
    edited = set()
    windows = MeshFaceWindows()
    link_candidates = []
    structural_reservations = reserved
    ramp_areas = shapely.union_all([floor.footprint for floor, _ in ramps])

    def accepts(before, after, area):
        return plinths is None or plinths.accepts(
            before, after, area, meshes, ground_faces
        )

    for crossing in crossings:
        protected = shapely.union_all(
            [
                reserved,
                *(
                    other.footprint
                    for other in crossings
                    if other is not crossing and not other.requires_grade_fit
                ),
            ]
        )
        fixed_plinths = (
            protected.union(plinths.reserved) if plinths is not None else protected
        )
        fixed = fixed_plinths.union(ramp_areas)
        original_crossing, original_surfaces = crossing, surfaces
        original_reserved, original_ramps = reserved, ramps
        was_pending = crossing.requires_grade_fit
        swept_recovered = False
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
        if (
            plinths is not None
            and crossing.marked
            and not crossing.landings
            and any(_paired_span(crossing, other) for other in crossings)
            and has_short_observed_approach(crossing, routes)
        ):
            refined = partial(fit_junction_crossing, tie_width=PASSAGE_WIDTH_M)
            candidates.append((refined, fixed, True))
        accepted_planner = None
        for planner, edge_reservations, bearing_check in (
            () if was_pending else candidates
        ):
            args = crossing, routes, surfaces, extent, edge_reservations
            fit = planner(*args, windows=windows)
            trial = _stage_crossing_and_ramps(crossing, pavement, surfaces, ramps, fit)
            if trial is None or (
                bearing_check
                and not accepts(surfaces, surfaces | trial[0], fit.affected)
            ):
                if not bearing_check or not any(
                    _crossing_serves_approach(crossing, walk)
                    for walk in ramp_approaches
                ):
                    continue
                repair = _drained_ramp_crossing(
                    planner, args, windows, pavement, ramps, plinths, accepts
                )
                if repair is None:
                    continue
                fit, trial = repair
            staged, product, revised_ramps = trial
            revised = surfaces | staged
            check_ramp_crossing = ramps and (
                bearing_check
                or (
                    planner is not fit_pavement_crossing
                    and any(
                        _crossing_serves_approach(product, approach)
                        for approach in ramp_approaches
                    )
                )
            )
            if check_ramp_crossing and _approach_passage(product, (), revised) is None:
                sweep = planner(*args, swept_width=PASSAGE_WIDTH_M, windows=windows)
                trial = _stage_crossing_and_ramps(
                    crossing, pavement, surfaces, ramps, sweep
                )
                if trial is not None:
                    panels, swept_crossing, swept_ramps = trial
                    swept = surfaces | panels
                    if _approach_passage(
                        swept_crossing, (), swept
                    ) is not None and accepts(surfaces, swept, sweep.affected):
                        staged, product, revised_ramps = (
                            panels,
                            swept_crossing,
                            swept_ramps,
                        )
                        fit, revised = sweep, swept
            # A valid road span can still leave a nearby path terminal stranded.
            # Compare on the original surface before publishing either fit.
            affected = fit.affected
            if (
                crossing.marked
                and not crossing.landings
                and crossing.connected_course is None
                and plinths is not None
                and not any(
                    _crossing_serves_approach(crossing, item)
                    for item in (*approaches, *ramp_approaches)
                )
            ):
                terminal = _fit_observed_crossing(
                    crossing, routes, surfaces, extent, fixed, pavement, plinths, accepts,
                    approaches, terminal_only=True,
                )
                if terminal is not None:
                    product, staged, area = terminal
                    revised, revised_ramps = surfaces | staged, ramps
                    affected = area.union(product.footprint)
            surfaces = revised
            ramps = revised_ramps
            reserved = reserved.union(affected)
            edited.update(staged)
            crossing = product
            accepted_planner = planner
            break
        if was_pending or (
            accepted_planner is None
            and crossing.marked
            and not crossing.landings
            and plinths is not None
        ):
            if plinths is None:
                continue
            trial = None
            if not was_pending:
                trial = _fit_observed_crossing(
                    crossing,
                    routes,
                    surfaces,
                    extent,
                    fixed,
                    pavement,
                    plinths,
                    accepts,
                    approaches,
                )
            if trial is None:
                trial = _fit_swept_crossing(
                    crossing,
                    routes,
                    surfaces,
                    extent,
                    fixed,
                    pavement,
                    plinths,
                    accepts,
                    windows,
                )
                swept_recovered = trial is not None
            if trial is None:
                if was_pending:
                    continue
            else:
                crossing, staged, area = trial
                surfaces = surfaces | staged
                reserved = reserved.union(area).union(crossing.footprint)
                edited.update(staged)
        if (
            not crossing.marked
            and crossing.source not in covered_sources
            and accepted_planner is None
            and plinths is not None
            and not was_pending
            and not crossing.landings
            and crossing.connected_course is None
            and not any(
                _crossing_serves_approach(crossing, item) for item in approaches
            )
            and _approach_passage(crossing, (), surfaces) is None
        ):
            trial = _fit_independent_span(
                crossing, routes, surfaces, extent, fixed.union(plinths.water), pavement
            )
            if trial is not None:
                product, staged, area = trial
                revised = surfaces | staged
                if accepts(surfaces, revised, area):
                    crossing, surfaces = product, revised
                    reserved = reserved.union(area)
                    edited.update(staged)
        approach_fit = _grade_crossing_approaches(
            crossing, approaches, surfaces, ramps, fixed_plinths
        )
        if approach_fit is None and accepted_planner is not None and ramps:
            connected = _fit_inner_ramp_contacts(
                crossing,
                pavement,
                surfaces,
                ramps,
                ramp_approaches,
                extent,
                fixed_plinths,
                accepts,
            )
            if connected is not None:
                crossing, staged, area, ramps = connected
                surfaces = surfaces | staged
                reserved = reserved.union(area)
                edited.update(staged)
        if approach_fit is None and plinths is not None:
            linked = [
                index
                for index, item in enumerate(approaches)
                if _crossing_serves_approach(crossing, item)
            ]
            pair = tuple(approaches[index] for index in linked)
            if len(pair) == 2 and not any(
                item.footprint.intersects(ramp_areas) for item in pair
            ):
                connected = _fit_connected_crossing(
                    crossing,
                    pair,
                    routes,
                    surfaces,
                    extent,
                    fixed,
                    pavement,
                    accepts,
                )
                if connected is None and accepted_planner is fit_junction_crossing:
                    connected = _fit_connected_crossing(
                        original_crossing,
                        pair,
                        routes,
                        original_surfaces,
                        extent,
                        fixed,
                        pavement,
                        accepts,
                        simplify=True,
                    )
                    if connected is not None:
                        surfaces, reserved = original_surfaces, original_reserved
                        ramps = original_ramps
                    else:
                        connected = _fit_connected_crossing(
                            crossing,
                            pair,
                            routes,
                            surfaces,
                            extent,
                            fixed,
                            pavement,
                            accepts,
                            soil=SOIL_MATERIALS,
                        )
                if connected is None and was_pending:
                    connected = _fit_joint_crossing(
                        crossing,
                        pair,
                        routes,
                        surfaces,
                        extent,
                        fixed,
                        pavement,
                        plinths,
                        accepts,
                    )
                if connected is not None:
                    crossing, staged, area, revised_approaches = connected
                    for index, item in zip(linked, revised_approaches, strict=True):
                        approaches[index] = item
                    surfaces = surfaces | staged
                    reserved = reserved.union(area)
                    edited.update(staged)
        if approach_fit is not None:
            staged, revised_ramps, area, aprons = approach_fit
            revised = surfaces | staged
            accepted = plinths is None or plinths.accepts(
                surfaces, revised, area, meshes, ground_faces
            )
            if not accepted:
                other_routes = {
                    name: tuple(map(np.asarray, meshes[name]))
                    for name in ROUTE_MATERIALS
                    if name not in revised and name in meshes
                }
                banks, verge = fit_apron_runoff(
                    aprons,
                    revised | other_routes,
                    fixed_plinths.union(plinths.water).union(ramp_areas),
                    extent,
                )
                if banks:
                    combined, edited_area = revised | banks, area.union(verge)
                    if plinths.accepts(
                        surfaces, combined, edited_area, meshes, ground_faces
                    ):
                        supported = seat_runoff_walls(revised_ramps, combined, verge)
                        if supported is not None:
                            revised, area, revised_ramps = (
                                combined,
                                edited_area,
                                supported,
                            )
                            staged.update(banks)
                            accepted = True
            if accepted:
                surfaces, ramps = revised, revised_ramps
                ramp_areas = shapely.union_all([floor.footprint for floor, _ in ramps])
                reserved = reserved.union(area)
                edited.update(staged)
                for approach in approaches:
                    if not _crossing_serves_approach(crossing, approach) or (
                        approach.footprint.intersects(ramp_areas)
                    ):
                        continue
                    extension = fit_outer_walk_approach(
                        crossing,
                        approach,
                        surfaces,
                        extent,
                        reserved.union(fixed_plinths).union(ramp_areas),
                    )
                    if extension is None:
                        continue
                    patch, footprint = extension
                    connected = surfaces | patch
                    if plinths is None or plinths.accepts(
                        surfaces, connected, footprint, meshes, ground_faces
                    ):
                        surfaces = connected
                        reserved = reserved.union(footprint)
                        edited.update(patch)
        if (
            plinths is not None
            and crossing.marked
            and crossing.connected_course is None
            and not any(
                _crossing_serves_approach(crossing, item) for item in approaches
            )
            and (swept_recovered or has_short_observed_approach(crossing, routes))
        ):
            link_candidates.append(len(built))
        built.append(crossing)
    if ramps and plinths is not None:
        surfaces, ramps, revised = _install_receivers(
            built,
            routes,
            surfaces,
            ramps,
            ramp_approaches,
            extent,
            reserved.union(plinths.reserved),
            lambda before, after, area: plinths.accepts(
                before, after, area, meshes, ground_faces
            ),
        )
        edited.update(revised)
    pairs = (
        tuple(
            pair
            for pair in refuge_courses(built, routes, service_walks)
            if built[pair[0]].source not in covered_sources
        )
        if plinths is not None
        else ()
    )
    if link_candidates or pairs:
        occupied = shapely.union_all(
            [
                structural_reservations,
                plinths.reserved,
                plinths.water,
                restricted_walk_pavement(routes),
                *(floor.footprint for floor, _ in ramps),
                *(item.footprint for item in approaches),
                *(
                    crossing.course.buffer(_clearance_radius(PASSAGE_WIDTH_M))
                    for crossing in built
                    if any(
                        _crossing_serves_approach(crossing, item) for item in approaches
                    )
                ),
            ]
        )
    # Keep new wall indices local until the entire crossing plan is published.
    additions = MeshBuffers()
    if link_candidates:
        surfaces, revised = _install_crossing_links(
            built,
            link_candidates,
            surfaces,
            extent,
            occupied,
            additions,
            plinths,
            accepts,
            routes=routes,
            pavement=pavement,
        )
        edited.update(revised)
    if pairs:
        surfaces, revised = _fit_refuges(
            pairs,
            built,
            routes,
            surfaces,
            pavement,
            extent,
            occupied,
            accepts,
            covered_sources,
        )
        edited.update(revised)
    edits = {name: surfaces[name] for name in sorted(edited)}
    additions.pack()
    edits.update(additions)
    return (tuple(built), ramps, tuple(approaches)), edits


def install_service_walks(
    courses, meshes, ground_faces, reserved, plinths, *, routes=(), extent=None
):
    names = (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    occupied = shapely.union_all([reserved, plinths.reserved, plinths.water])
    edited = set()
    options = []
    for course, width in courses:
        for staged, area, walls in service_walk_fits(
            course,
            width,
            surfaces,
            occupied,
            routes=routes,
            drainage_paths=plinths.drainage_paths if routes else None,
        ):
            revised = surfaces | staged
            if not plinths.accepts(surfaces, revised, area, meshes, ground_faces):
                continue
            guards = service_cut_guards(walls, area, surfaces, occupied)
            if guards is None:
                continue
            for band, guard in guards:
                occupied = occupied.union(band)
                draw_guard_run(meshes, *guard, compact=True)
            if walls is not None:
                vertical_faces(meshes, "retaining wall", *walls)
            if extent is not None:
                options = [
                    plan
                    for plan in options
                    if not plan.footprint.intersects(area)
                    and not any(plan.footprint.intersects(band) for band, _ in guards)
                ]
                if walls is not None:
                    options.extend(
                        service_walk_returns(
                            area, width, routes, revised, extent, occupied
                        )
                    )
            surfaces = revised
            occupied = occupied.union(area)
            edited.update(staged)
            break
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(options)


def install_ground_passages(
    passages, meshes, ground_faces, reserved, plinths, routes, returns
):
    options = []
    names = (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    surfaces, raised = grade_surfaces(meshes, ground_faces, names)
    occupied = reserved.union(plinths.water)
    edited = set()
    for passage, building in passages:
        # Union can split a shared facade and leave a line at the doorway.
        other = plinths.reserved.difference(building.buffer(CONTACT_TOLERANCE_M))
        fixed = occupied.union(other)
        for staged, area, walls in passage_grades(passage, building, surfaces, fixed):
            revised = surfaces | staged
            if not plinths.accepts(surfaces, revised, area, meshes, ground_faces):
                continue
            vertical_faces(meshes, "retaining wall", *walls)
            surfaces = revised
            occupied = occupied.union(area)
            edited.update(staged)
            break
        if returns:
            options.extend(
                passage_approaches(passage, returns, routes, surfaces, fixed)
            )
    publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited)
    return tuple(options)
