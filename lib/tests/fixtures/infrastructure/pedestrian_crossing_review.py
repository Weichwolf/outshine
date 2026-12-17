"""Check local pedestrian connections through ordinary pinned scene assembly."""

import argparse
import json
from contextlib import nullcontext
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.buildings.interiors.entrance_lighting import (
    ENTRANCE_LIGHT_REACH_M,
)
from outshine.architecture.buildings.plinth_grade_contacts import (
    DRAINAGE_DEPTH_RESOLUTION_M,
    DRAINAGE_MARGIN_M,
    DRAINAGE_SAMPLE_LIMIT,
    DRAINAGE_SAMPLE_M,
)
from outshine.architecture.buildings.station_stops import MAXIMUM_BOARDING_ERROR_M
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_approaches import (
    passage_retaining_contacts,
)
from outshine.architecture.transport.passage_decks import (
    passage_deck,
    passage_deck_piers,
)
from outshine.architecture.transport.passage_edges import passage_edges
from outshine.architecture.transport.paved_walk_routes import (
    _continuous_panels,
    find_paved_walk,
)
from outshine.architecture.transport.pavement_links import (
    LINK_SPACING_M,
    minimum_tie_length,
)
from outshine.architecture.transport.return_walks import return_walk_sides
from outshine.architecture.transport.road_grade_contacts import (
    intersection_points,
    pavement_edge_profile,
    pavement_route_profile,
    pavement_seam_step,
    surface_index,
)
from outshine.architecture.transport.stair_guards import HANDRAIL_HEIGHT_M
from outshine.architecture.transport.stairs import (
    GROUND_FLIGHT_LIMIT,
    GROUND_LANDING_M,
    draw_suspended_stair,
    fit_stairway_with_rest,
)
from outshine.architecture.transport.tram_rails import (
    FLANGEWAY_DEPTH_M,
    FLANGEWAY_WIDTH_M,
    RAIL_HEAD_WIDTH_M,
)
from outshine.architecture.transport.tunnel_guards import (
    RAMP_GUARD_OFFSET_M,
    RETAINING_GUARD_DROP_M,
)
from outshine.architecture.transport.walk_clearance import WALK_FINISH_ALLOWANCE_M
from outshine.architecture.transport.walk_elbows import fit_walk_elbow
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.geodesy import metres_at
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    face_height,
    surface_overlay,
)
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.drainage import added_ponding_depth
from outshine.terrain.ground_surface import (
    PAVED_WALK_MATERIALS,
    at_grade_width,
    cut_terrain,
)
from outshine.terrain.mesh_drainage import floor_drainage
from outshine.terrain.wall_ground import WallGround
from outshine.world.crossing_contacts import _crossing_serves_approach
from shapely.ops import substring

from .grade_certificates import (
    audit_ties,
    elbow_contact_levels,
    elbow_peak_lower_um,
    endpoint_change_mm,
    perpendicular_floor_bound,
    pinned_cut_bound,
    strip_expansion_mm2,
    transverse_run_bound,
    walk_run_bound,
)
from .hall_approach_review import hall_approaches
from .route_review import HERE, _assemble
from .stair_review import _closed_riser, platform_stair_profile, stair_profile


def _offset_window(case, offset):
    latitude, longitude = case["at"]
    metres = metres_at(latitude)
    centre = np.array([longitude, latitude]) + offset / metres
    shifted = case | {"at": centre[::-1].tolist()}
    for key in (
        "ports_enu_m",
        "retained_port_enu_m",
        "through_walk_enu_m",
        "paired_stair_enu_m",
        "lower_landing_enu_m",
        "hall_end_enu_m",
        "hall_link_enu_m",
        "bend_enu_m",
        "crest_guard_enu_m",
        "branch_ends_enu_m",
        "fork_ends_enu_m",
        "sidewalk_enu_m",
        "control_enu_m",
        "approach_enu_m",
        "far_landing_enu_m",
        "junction_enu_m",
        "link_port_enu_m",
        "plaza_enu_m",
        "entrance_enu_m",
        "door_enu_m",
        "exit_enu_m",
        "platform_enu_m",
        "slot_enu_m",
    ):
        if key in case:
            xy = (np.asarray(case[key]) - offset) * metres_at(centre[1]) / metres
            shifted[key] = xy.tolist()
    for window in case.get("window_overrides", []):
        if np.array_equal(offset, window["offset_m"]):
            shifted.update({k: v for k, v in window.items() if k != "offset_m"})
    return shifted


def _route_traces(world, ports, window, case, *, retained=None, to_entrance=False):
    traces = {}
    for name, crossfall in (
        ("longitudinal_trace_m", None),
        ("swept_trace_m", case["maximum_crossfall"]),
    ):
        route = world.paved_walk_route(
            *ports,
            window,
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=crossfall,
        )
        if to_entrance and crossfall is not None:
            _check_entrance_walk(world, route, case)
        if retained is not None and crossfall is not None:
            assert route is not None and route.is_simple, traces
            assert route.dwithin(shapely.Point(retained), 0.02), traces
            _check_paved_strip(world, route, case, (*PAVED_WALK_MATERIALS, "road"))
        traces[name] = None if route is None else round(route.length, 3)
    return traces


def _junction_sweeps(world, case, exit_port):
    left, node, right = case["junction_enu_m"]
    paths = (
        (left, node, *case["approach_enu_m"], exit_port),
        (right, node, *case["approach_enu_m"], exit_port),
        (left, node, right),
    )
    if "link_port_enu_m" in case:
        port = case["link_port_enu_m"]
        paths += ((port, node, *case["approach_enu_m"], exit_port), (port, node, right))
        if "plaza_enu_m" in case:
            plaza = case["plaza_enu_m"]
            paths += (
                (plaza, port),
                (plaza, port, node, *case["approach_enu_m"], exit_port),
                (plaza, port, node, right),
            )
    journey = None
    if "entrance_enu_m" in case:
        entrance = case["entrance_enu_m"]
        journey = (
            *reversed(entrance),
            plaza,
            port,
            node,
            *case["approach_enu_m"],
            exit_port,
        )
        paths += (
            (plaza, *entrance[:-1]),
            journey,
            (*reversed(entrance), plaza, port, node, right),
        )
    lengths = []
    for coords in paths:
        line = shapely.LineString(coords)
        trace = world.paved_walk_route(
            coords[0],
            coords[-1],
            line.buffer(2 * case["width_m"]),
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
        )
        if coords is journey:
            _check_entrance_walk(world, trace, case)
        lengths.append(None if trace is None else round(trace.length, 3))
    return lengths


def _check_entrance_walk(world, trace, case):
    """The paved sweep and the stair apron must share the same landing."""
    assert trace is not None and trace.is_simple
    ends = shapely.get_coordinates(trace, include_z=True)[[0, -1]]
    landing = np.asarray(case["entrance_enu_m"][-1])
    distance = np.linalg.norm(ends[:, :2] - landing, axis=1)
    assert distance.min() <= CONTACT_TOLERANCE_M
    apron = WallGround(
        {name: world.ground_pavement(name) for name in ("sidewalk", "paving")}
    )
    height = apron.heights(landing[None], tolerance=CONTACT_TOLERANCE_M)[0]
    assert abs(ends[distance.argmin(), 2] - height) <= CONTACT_TOLERANCE_M
    _check_paved_strip(world, trace, case, (*PAVED_WALK_MATERIALS, "road"))


def _entrance_steps(world, case):
    """Trace the central walking strip up the emitted flight to its door."""
    target = shapely.Point(case["door_enu_m"])
    landing = np.array(case["entrance_enu_m"][-1])
    (front,) = (
        item
        for item in world.architecture.building_entrances.values()
        if item.stairs is not None and item.stairs.dwithin(target, 0.15)
    )
    assert front.approach.covers(shapely.Point(landing))
    vertices, faces = map(np.asarray, world["entrance door"])
    points = vertices[np.unique(faces)]
    door = points[shapely.contains_xy(target.buffer(1), points[:, 0], points[:, 1])]
    sill = door[np.isclose(door[:, 2], door[:, 2].min())]
    start, stop = sill[:, :2]
    centre = (start + stop) / 2
    assert target.distance(shapely.Point(centre)) < 0.02
    width = case["width_m"]
    assert np.linalg.norm(stop - start) >= width and np.ptp(door[:, 2]) >= 2
    normal = (landing - centre) / np.linalg.norm(landing - centre)
    across = normal[::-1] * [1, -1]
    v, t = map(np.asarray, world["foundation"])
    xyz = v[t]
    tops = xyz[np.ptp(xyz[:, :, 2], axis=1) < 1e-6]
    tops = tops[
        shapely.contains_xy(
            front.stairs, tops[:, :, 0].mean(axis=1), tops[:, :, 1].mean(axis=1)
        )
    ]
    levels = np.unique(tops[:, 0, 2])
    # The closed leaf and its hardware occupy the recess. Check headroom
    # up to the facade and support all the way to the sill.
    recess = ((tops[:, :, :2] - centre) @ normal).min()
    walls = [xyz[scan_window_faces(v, t, front.stairs.bounds)]]
    if "portal stone" in world:
        v, t = world["portal stone"]
        walls.append(v[t[scan_window_faces(v, t, front.stairs.bounds)]])
    walls = np.concatenate(walls)
    axis = shapely.LineString([centre, landing])
    if "window sill" in world:
        v, t = map(np.asarray, world["window sill"])
        threshold = v[t]
        threshold = threshold[
            np.all(abs(threshold[:, :, 2] - sill[0, 2]) < 1e-6, axis=1)
        ]
        nearby = np.linalg.norm(threshold[:, :, :2] - centre, axis=2).max(axis=1) < 1
        tops = np.concatenate((tops, threshold[nearby]))
    assert len(levels) == case.get("risers", 4) and np.isclose(levels[-1], sill[0, 2])
    run = 0.0
    flight = []
    previous = None
    for height in levels[::-1]:
        panels = tops[tops[:, 0, 2] == height, :, :2]
        tread = shapely.union_all(shapely.polygons(panels))
        edge = ((panels - centre) @ normal).max()
        strip = shapely.LineString(
            [centre + run * normal, centre + edge * normal]
        ).buffer(width / 2, cap_style="flat")
        assert edge - run >= 0.29 and tread.buffer(1e-4).covers(strip)
        if previous is not None:
            assert _closed_riser(walls, axis, run, height, previous, width=width)
        # Exclude only contact with the vertical face at the uphill edge.
        inner = max(run, recess) + CONTACT_TOLERANCE_M
        assert inner < edge
        ends = centre + np.outer([inner, edge], normal)
        corners = ends[:, None, :] + np.outer([-width / 2, width / 2], across)
        floor = np.c_[corners.reshape(4, 2), np.full(4, height)]
        flight.extend(floor[[[0, 1, 2], [2, 1, 3]]])
        previous = height
        run = edge
    toe = centre + run * normal
    assert axis.length > run
    _check_headroom(world, np.asarray(flight), front.stairs.bounds, case)
    foot = toe + CONTACT_TOLERANCE_M * normal
    apron = shapely.LineString([foot, landing]).buffer(width / 2, cap_style="flat")
    floor, gradients = _paved_floor(world, apron, ("sidewalk", "paving"))
    _check_headroom(world, floor, apron.bounds, case)
    assert abs(gradients @ across).max() <= case["maximum_crossfall"]
    assert abs(gradients @ normal).max() <= case["maximum_grade"]
    vertices = floor.reshape(-1, 3)
    at_toe = abs((vertices[:, :2] - foot) @ normal) < CONTACT_TOLERANCE_M
    heights = vertices[at_toe, 2]
    assert _closed_riser(walls, axis, run, heights.min(), levels[0], width=width)
    rises = np.r_[levels[0] - heights, np.diff(levels)]
    assert rises.min() > 0 and rises.max() <= 0.18
    return {
        "risers": len(levels),
        "max_rise_m": round(float(rises.max()), 4),
        "landing_to_sill_m": round(axis.length, 3),
        "checked_headroom_m": case["headroom_m"],
        "door_recess_m": round(max(0.0, float(recess)), 3),
    }


def _approach_traces(world, crossing, guides, ports, case):
    ends = np.asarray(crossing.course.coords)[[0, -1], :2]
    outer = np.asarray(ports)
    if (
        np.linalg.norm(outer - ends[::-1], axis=1).sum()
        < np.linalg.norm(outer - ends, axis=1).sum()
    ):
        ends = ends[::-1]
    width = case["width_m"]
    reports = []
    for start, end in zip(outer, ends, strict=True):
        # Include both landings so that the independent check does not cut the
        # shared pavement exactly at a crossing port.
        line = shapely.LineString([start, end])
        window = shapely.union_all([*guides, line]).buffer(5 * width)
        reports.append(_route_traces(world, (start, end), window, case))
    return reports


def _check_end_ties(world, axis, case):
    """Measure grade beyond both walking ports, including both shoulders."""
    start, end = np.asarray(axis.coords)
    along = (end - start) / axis.length
    before, after = case["end_ties_m"]
    tie = shapely.LineString([start - before * along, end + after * along])
    report = _pavement_slopes(world, tie, case)
    assert report["maximum_crossfall"] <= case["maximum_crossfall"]
    return report


def _pavement_slopes(world, tie, case, *, transition=False, branch=False):
    start, end = np.asarray(tie.coords)
    along = (end - start) / tie.length
    # Allow 0.1 mm at fixed boundaries for translated geodetic windows.
    area = tie.buffer(case["pavement_width_m"] / 2, cap_style="flat").buffer(-1e-4)
    mesh = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    v, f = mesh.vertices, mesh.triangles
    faces = f[scan_window_faces(v, f, area.bounds)]
    panels = shapely.polygons(v[faces, :2])
    overlap = shapely.intersection(panels, area)
    keep = shapely.area(overlap) > (2e-6) ** 2
    assert shapely.union_all(panels[keep]).buffer(2e-6).covers(area)
    slopes = _face_gradients(v[:, :2], faces[keep], v[:, 2])
    grade = float(abs(slopes @ along).max())
    across = along[::-1] * [-1, 1]
    transverse = abs(slopes @ across)
    crossfall = float(transverse.max())
    cap = case["maximum_branch_tie_grade"] if branch else case["maximum_grade"]
    assert grade <= cap, grade
    if not transition:
        floor, _ = _strip_floor(mesh, area)
        _check_headroom(world, floor, area.bounds, case)
    report = {
        "length_m": round(tie.length, 3),
        "maximum_grade": grade,
        "maximum_crossfall": crossfall,
    }
    if transition:
        seam = shapely.LineString(
            start + case["pavement_width_m"] * np.array([[-0.5], [0.5]]) * across
        )
        profile = pavement_edge_profile(mesh, surface_index(mesh), seam)
        assert profile is not None
        edges = np.diff(profile.coords, axis=0)
        fixed = float(np.max(abs(edges[:, 2]) / np.linalg.norm(edges[:, :2], axis=1)))
        assert crossfall <= max(fixed, case["maximum_crossfall"]) + 1e-6, report
        bad = overlap[keep][transverse > case["maximum_crossfall"]]
        run = float(((shapely.get_coordinates(bad) - start) @ along).max(initial=0.0))
        lower = minimum_tie_length(profile) * case["maximum_grade"] / cap
        if not branch:
            assert run <= lower + LINK_SPACING_M + 1e-4, (run, lower)
        report.update(
            seam_crossfall=fixed, minimum_transition_m=lower, transition_m=run
        )
    return report


def _exposed_rim(world, rim):
    """Interpolate the high part of the cut from the emitted wall columns."""
    start, end = np.asarray(rim.coords)
    along = (end - start) / rim.length
    edge = start - RAMP_GUARD_OFFSET_M * along[::-1] * [1, -1]
    vertices, faces = world["retaining wall"]
    xyz = vertices[
        faces[scan_window_faces(vertices, faces, rim.buffer(1).bounds)]
    ].reshape(-1, 3)
    offsets = xyz[:, :2] - edge
    on_wall = abs(offsets @ (along[::-1] * [-1, 1])) < 1e-4
    run, ids = np.unique((offsets[on_wall] @ along).round(7), return_inverse=True)
    high = np.full(len(run), -np.inf)
    low = np.full(len(run), np.inf)
    np.maximum.at(high, ids, xyz[on_wall, 2])
    np.minimum.at(low, ids, xyz[on_wall, 2])
    drop = high - low - RETAINING_GUARD_DROP_M
    exposed = np.flatnonzero(drop >= 0)
    assert len(run) >= 2 and np.any(high > low), "missing retaining wall"
    if not len(exposed):
        return None
    assert exposed[0] > 0 and exposed[-1] < len(run) - 1
    bounds = []
    for i, j in [(exposed[0], exposed[0] - 1), (exposed[-1], exposed[-1] + 1)]:
        station = run[i] + (run[j] - run[i]) * drop[i] / (drop[i] - drop[j])
        bounds.append(start + station * along)
    return shapely.LineString(bounds)


def _check_side_arms(world, first, case, ends, ports):
    node = np.asarray(first.coords[0])
    result = []
    disk = shapely.Point(node).buffer(case["width_m"] / 2 + 0.001, quad_segs=32)
    _, slopes = _strip_floor(world.ground_pavement_mesh(PAVED_WALK_MATERIALS), disk)
    peak = float(np.linalg.norm(slopes, axis=1).max())
    assert peak <= case["maximum_crossfall"], peak
    for end, radius in zip(ends, ports, strict=True):
        leg = shapely.LineString([end, node])
        port = end if radius is None else node + (end - node) * radius / leg.length
        walk = shapely.LineString([port, node])
        walking = _pavement_slopes(world, walk, case)
        assert walking["maximum_crossfall"] <= case["maximum_crossfall"]
        _check_paved_strip(world, shapely.LineString([port, *first.coords]), case)
        for guide in (walk, walk.reverse()):
            route = world.paved_walk_route(
                *guide.coords,
                guide.buffer(2),
                width=case["width_m"],
                maximum_grade=case["maximum_grade"],
                maximum_crossfall=case["maximum_crossfall"],
                headroom=case["headroom_m"],
                maximum_traces=1,
            )
            assert route is not None and abs(route.length - guide.length) < 1e-5
        result.append(
            (
                {}
                if radius is None
                else _pavement_slopes(world, leg, case, transition=True, branch=True)
            )
            | {"walk": walking}
        )
    return {"turn_slope": peak, "arms": result}


def _branch_sweep(world, case, through, path, surfaces):
    along = np.subtract(path.coords[-1], path.coords[0]) / path.length
    # Use one sweep through the fork so a step or open seam between
    # individually walkable sections fails the full route.
    radius = case["width_m"] / 2
    swept = through.buffer(radius, quad_segs=32)
    strip = path.buffer(radius, quad_segs=32)
    swept = swept.union(strip)
    panels = []
    for mesh in surfaces:
        vertices, faces = crop_triangles(mesh.vertices, mesh.triangles, swept.bounds)
        panels.append(vertices[faces])
    xyz = np.concatenate(panels).reshape(-1, 3)
    surface = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    index = surface_index(surface)
    faces = index.query(swept, "intersects")
    overlap = shapely.intersection(index.geometries[faces], swept)
    inside = faces[shapely.area(overlap) > CONTACT_TOLERANCE_M**2]
    assert _continuous_panels(surface, index, inside, swept)
    floor, _ = _strip_floor(surface, swept)
    _check_headroom(world, floor, swept.bounds, case)
    _, gradients = _strip_floor(surface, strip)
    grade = float(abs(gradients @ along).max())
    crossfall = float(abs(gradients @ (along[::-1] * [-1, 1])).max())
    assert grade <= case["maximum_grade"] and crossfall <= case["maximum_crossfall"], (
        grade,
        crossfall,
    )
    for guide in (path, path.reverse()):
        route = world.paved_walk_route(
            *guide.coords,
            guide.buffer(2),
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            headroom=case["headroom_m"],
            maximum_traces=1,
        )
        assert route is not None and abs(route.length - path.length) < 1e-5
    return floor, strip, grade, crossfall


def _road_ride(features, world, crossing):
    """Check all changes of slope under a two-metre wheelbase."""
    line, tags = next(
        (line, tags)
        for layer, line, tags in features
        if layer == "transportation" and tags.get("id") == crossing.road
    )
    centre = np.array(crossing.span.centroid.coords[0])
    direction = np.diff(np.asarray(line.coords)[:2], axis=0)[0]
    direction /= np.linalg.norm(direction)
    transverse = direction[::-1] * [-1, 1]
    width = at_grade_width(tags)
    road = world.ground_pavement_mesh(("road",))
    index = surface_index(road)
    heights = WallGround.from_triangles(road.vertices[road.triangles]).heights
    peak = 0.0
    for offset in (-width / 3, 0, width / 3):
        start = centre + offset * transverse
        path = shapely.LineString(start + np.array([[-4], [10]]) * direction)
        knots = intersection_points(path, index)
        at = shapely.line_locate_point(path, shapely.points(knots))
        # Between these stations the second difference is affine.
        stations = np.unique(np.clip(at[:, None] + [-1, 0, 1], 1, path.length - 1))
        samples = (stations[:, None] + [-1, 0, 1]).ravel()
        xyz = shapely.get_coordinates(shapely.line_interpolate_point(path, samples))
        z = heights(xyz).reshape(-1, 3)
        assert np.isfinite(z).all()
        peak = max(peak, float(abs(np.diff(z, n=2, axis=1)).max()) * (20 / 3.6) ** 2)
    assert peak <= 1.8 + 1e-5, peak
    return peak


def _road_branch_walk(features, world, case, bent):
    (crossing,) = (
        item
        for item in world.architecture.ground_crosswalks
        if item.source == case["walk"] and item.road == case["branch_road"]
    )
    assert crossing.marked and len(crossing.warning_pavers) == 2
    assert crossing.connected_course is not None
    start = np.array(bent.coords[0])
    near, far = sorted(crossing.course.coords, key=lambda p: np.linalg.norm(p - start))
    path = shapely.LineString([start, far])
    assert crossing.span.length >= 6.5 and path.length >= 14
    through = shapely.LineString([far, *bent.coords])
    ground = world.ground_pavement_mesh((*PAVED_WALK_MATERIALS, "road"))
    _, _, grade, crossfall = _branch_sweep(world, case, through, path, (ground,))
    # Check the entire tread as well as the swept walking strip.
    along = (far - start) / path.length
    area = path.buffer(case["pavement_width_m"] / 2, cap_style="flat").buffer(-1e-4)
    _, slopes = _strip_floor(ground, area)
    assert abs(slopes @ along).max() <= case["maximum_grade"]
    assert abs(slopes @ (along[::-1] * [-1, 1])).max() <= case["maximum_crossfall"]
    return near, {
        "length_m": round(path.length, 3),
        "through_walk_m": round(through.length, 3),
        "road_m": round(crossing.span.length, 3),
        "peak_vertical_acceleration_m_s2": _road_ride(features, world, crossing),
        "maximum_grade": grade,
        "maximum_crossfall": crossfall,
    }


def _tram_walk(world, case, linked):
    """Sweep the stepping surface and measure the physical slots separately."""
    start = np.array(case["branch_ends_enu_m"][0])
    vector = case["fork_ends_enu_m"][0] - start
    along = vector / np.linalg.norm(vector)
    interval = np.asarray(case["tram_walk_m"])
    assert interval[0] == 0 and case["fork_ports_m"][0] is None
    path = shapely.LineString(start + interval[:, None] * along)
    assert path.coords[0] == linked.coords[0]
    through = shapely.LineString([path.coords[-1], *linked.coords])
    ground = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    floor, strip, grade, crossfall = _branch_sweep(
        world, case, through, path, (ground, *world.support.rail_walk_contacts)
    )
    height = WallGround.from_triangles(floor).heights
    for material, width, depth in (
        ("rail head", RAIL_HEAD_WIDTH_M, 0),
        ("tram flangeway", FLANGEWAY_WIDTH_M, FLANGEWAY_DEPTH_M),
    ):
        vertices, faces = crop_triangles(*world[material], strip.bounds)
        triangles = vertices[faces]
        polygons = shapely.polygons(triangles[:, :, :2])
        area = shapely.union_all(
            polygons[shapely.area(polygons) > CONTACT_TOLERANCE_M**2], grid_size=1e-6
        )
        parts = shapely.get_parts(area.intersection(path))
        assert len(parts) == 2 * case["tram_tracks"], (material, parts)
        np.testing.assert_allclose(shapely.length(parts), width, atol=0.001)
        centres = shapely.get_coordinates(shapely.centroid(parts))
        actual = WallGround.from_triangles(triangles).heights(centres)
        assert np.isfinite(actual).all()
        np.testing.assert_allclose(actual + depth, height(centres), atol=1e-5)
    return {
        "length_m": round(path.length, 3),
        "through_walk_m": round(through.length, 3),
        "tracks": case["tram_tracks"],
        "maximum_grade": grade,
        "maximum_crossfall": crossfall,
    }


def _walk_ground(pavement, ground, footprint):
    triangles = []
    for surface in (pavement, ground):
        vertices, faces = surface.vertices, surface.triangles
        nearby = scan_window_faces(vertices, faces, footprint.buffer(0.1).bounds)
        triangles.append(vertices[faces[nearby]])
    points = np.concatenate(triangles).reshape(-1, 3)
    return Mesh(points, np.arange(len(points)).reshape(-1, 3))


def _review_return_walk(world, plan, case):
    floor = plan.floor
    v, f = floor.vertices, floor.triangles
    index = surface_index(floor)
    assert _continuous_panels(floor, index, np.arange(len(f)), plan.footprint)
    # Keep both end caps inside the proposed surface. The existing
    # pavement beyond them has not been fitted to the new landings.
    inset = case["pavement_width_m"] / 4
    line = substring(plan.course, inset, plan.course.length - inset)
    for guide in (line, line.reverse()):
        route = find_paved_walk(
            floor,
            plan.footprint,
            guide.coords[0],
            guide.coords[-1],
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_sites=64,
            maximum_traces=len(guide.coords),
            verified_guides=(guide,),
        )
        assert route is not None and abs(route.length - line.length) < 1e-5
    # Check the full width, including the portions outside the trace.
    direction = np.subtract(plan.course.coords[-1], plan.course.coords[0])
    direction /= np.linalg.norm(direction)
    slopes = _face_gradients(v[:, :2], f, v[:, 2])
    grade = float(abs(slopes @ direction).max())
    assert grade <= case["maximum_grade"]
    assert abs(slopes @ (direction[::-1] * [-1, 1])).max() < 1e-7
    finish = WALK_FINISH_ALLOWANCE_M
    body = ClearanceCut(v[f] + [0, 0, finish], case["headroom_m"] - finish)
    conflicts = []
    for name, (vertices, faces) in world.items():
        if len(faces):
            near = scan_window_faces(vertices, faces, plan.footprint.bounds)
            if body.intersects_surface(vertices, faces[near]):
                conflicts.append(name)
    ground = Mesh(*world["ground"])
    xy, ramp, existing = surface_overlay(floor, ground, plan.footprint)
    change = face_height(floor, ramp, xy) - face_height(ground, existing, xy)
    pavement = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    walls = return_walk_sides(plan, _walk_ground(pavement, ground, plan.footprint))
    assert walls is not None
    rim, seat = walls
    lengths = np.linalg.norm(np.diff(rim[:, :, :2], axis=1), axis=2).sum()
    np.testing.assert_allclose(
        lengths + 2 * case["pavement_width_m"], plan.footprint.length, atol=1e-4
    )
    offsets = (
        case["pavement_width_m"] * np.array([[-0.5], [0.5]]) * direction[::-1] * [-1, 1]
    )
    steps = [
        pavement_seam_step(floor, pavement, shapely.LineString(point + offsets))
        for point in (plan.course.coords[0], plan.course.coords[-1])
    ]
    assert None not in steps
    assert set(conflicts) <= {"ground", "retaining wall", *PAVED_WALK_MATERIALS}
    return {
        "end_steps_m": steps,
        "side_length_m": round(float(lengths), 3),
        "maximum_wall_m": round(float(abs(rim[:, :, 2] - seat).max()), 3),
        "course_m": round(plan.course.length, 3),
        "traced_m": round(line.length, 3),
        "sloped_run_m": round(plan.run_m, 3),
        "setback_m": round(plan.setback_m, 3),
        "maximum_grade": grade,
        "ground_cut_m": round(float(-change.min(initial=0)), 3),
        "ground_fill_m": round(float(change.max(initial=0)), 3),
        "existing_conflicts": sorted(conflicts),
    }


def _passage_path(world, case):
    (passage,) = (
        item
        for item in world.architecture.covered_walks
        if item.ground_axis is not None
        and item.properties.get("id") == case["passage_walk"]
    )
    return passage


def _paired_stairs(features, world, case):
    """Verify the emitted runs and their clearance separately from approach grades."""
    axes = [
        shapely.normalize(shapely.set_precision(part, 1e-6))
        for layer, geom, tags in features
        if layer == "transportation" and tags.get("subclass") == "steps"
        for part in shapely.get_parts(geom)
        if part.geom_type == "LineString"
    ]
    reports = []
    for point in case["paired_stair_enu_m"]:
        (axis,) = (
            line for line in axes if line.boundary.dwithin(shapely.Point(point), 0.001)
        )
        report = stair_profile(world, axis, {"sidewalk", "paving"})
        assert report["status"] == "treads and risers verified", report
        assert not report["obstructions"], report
        reports.append(report)
    assert [report["risers"] for report in reports] == case["paired_stair_risers"]
    return reports


def _level_walk(world, case, across):
    strip = across.buffer(case["width_m"] / 2, quad_segs=32)
    floor, _ = _paved_floor(world, strip, PAVED_WALK_MATERIALS)
    assert np.ptp(floor[:, :, 2]) <= CONTACT_TOLERANCE_M
    _check_headroom(world, floor, strip.bounds, case)
    for line in (across, across.reverse()):
        landing_trace = world.paved_walk_route(
            *line.coords,
            strip.buffer(0.01),
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            headroom=case["headroom_m"],
            maximum_traces=1,
        )
        assert (
            landing_trace is not None and abs(landing_trace.length - line.length) < 1e-5
        )
    return round(across.length, 3)


def _hall_concourse(world, case):
    (hall,) = (
        f
        for f in world.architecture.hall_concourses
        if f.source_way == case["hall_outline"]
    )
    assert not any(
        item.source_id == hall.source_way and item.footprint.intersects(hall.outline)
        for item in world.unfitted_routes
    )
    # Check the occupied floor, including the former hollow island, and
    # both full-width routes across the seam between each stair and hall.
    interior = hall.footprint.buffer(-0.05)
    floor, _ = _paved_floor(world, interior, PAVED_WALK_MATERIALS)
    assert np.max(abs(floor[:, :, 2] - hall.elevation)) <= CONTACT_TOLERANCE_M
    _check_headroom(world, floor, interior.bounds, case)
    paths = [
        _level_walk(world, case, shapely.LineString([start, case["hall_end_enu_m"]]))
        for start in case["lower_landing_enu_m"]
    ]
    # Check the mapped bend and both interfaces with the adjoining buildings.
    branch = shapely.LineString([case["hall_end_enu_m"], *case["hall_link_enu_m"]])
    assert (
        hall.link and hall.link.route.hausdorff_distance(branch) < CONTACT_TOLERANCE_M
    )
    assert hall.link.corridor.covers(branch.buffer(case["width_m"] / 2))
    for leg in shapely.get_segments(branch):
        _level_walk(world, case, leg)
    link_length = _level_walk(
        world, case, shapely.LineString([branch.coords[0], branch.coords[-1]])
    )
    turns = []
    for start in case["lower_landing_enu_m"]:
        course = shapely.LineString([start, *branch.coords])
        window = course.buffer(case["width_m"] / 2 + 0.05)
        for path in (course, course.reverse()):
            trace = world.paved_walk_route(
                path.coords[0],
                path.coords[-1],
                window,
                width=case["width_m"],
                maximum_grade=case["maximum_grade"],
                maximum_crossfall=case["maximum_crossfall"],
                headroom=case["headroom_m"],
                maximum_traces=8,
            )
            assert trace is not None
            turns.append(round(trace.length, 3))
    lights = [
        point
        for point in world.architecture.entrance_luminaires
        if hall.footprint.contains(shapely.Point(point[:2]))
    ]
    assert lights
    xy = np.asarray(lights)
    radii = np.sqrt(ENTRANCE_LIGHT_REACH_M**2 - (xy[:, 2] - hall.elevation) ** 2)
    reach = shapely.union_all(shapely.buffer(shapely.points(xy[:, :2]), radii))
    assert reach.covers(interior)
    bound = perpendicular_floor_bound(
        world.ground_pavement_mesh(PAVED_WALK_MATERIALS),
        hall.footprint.exterior.coords,
        hall.elevation,
        np.asarray(_passage_path(world, case).route.coords),
        case["maximum_grade"],
        case["maximum_crossfall"],
    )
    assert bound and bound["minimum_run_mm"] > bound["maximum_normal_mm"], bound
    return {
        "perpendicular_bound": bound,
        "platform_approaches": hall_approaches(world, hall, case),
        "link_walk_m": link_length,
        "turns_m": turns,
        "walks_m": paths,
        "lights": len(lights),
        "area_m2": round(hall.footprint.area, 2),
    }


def _lower_landing(world, case):
    across = shapely.LineString(case["lower_landing_enu_m"])
    length = _level_walk(world, case, across)
    bound = transverse_run_bound(
        world.ground_pavement_mesh(PAVED_WALK_MATERIALS),
        np.asarray(across.coords),
        np.asarray(_passage_path(world, case).route.coords),
        case["maximum_grade"],
        case["maximum_crossfall"],
    )
    assert bound and bound["continuous_tread_endpoint_change_mm"] > 0, bound
    return {"length_m": length, "transverse_bound": bound}


def _hall_elbow_review(world, hall, surface, case):
    """Isolate the two-arm contact problem before fitting full stair edges."""
    first, joint = hall.route.coords[:2]
    (last,) = (
        end
        for line in hall.ground_branches
        if line != hall.route
        for end, neighbour in (line.coords[:2], line.coords[-2:][::-1])
        if neighbour == joint
        and end != first
        and any(
            other != line and end in (other.coords[0], other.coords[-1])
            for other in hall.ground_branches
        )
    )
    points = np.array([first, joint, last])
    levels = elbow_contact_levels(surface, points)
    width, grade, fall = (
        case["width_m"],
        case["maximum_grade"],
        case["maximum_crossfall"],
    )
    arms = [shapely.LineString([end, joint]) for end in (first, last)]
    strips = [arm.buffer(width / 2, cap_style="flat") for arm in arms]
    # Check the installed transitions across both apron seams, including
    # the first 40 cm of each stair head, before testing a replacement.
    sweep = shapely.LineString(points).buffer(width / 2, quad_segs=32)
    assert hall.corridor.covers(sweep)
    floor, slopes = _strip_floor(surface, sweep)
    _check_headroom(world, floor, sweep.bounds, case)
    index = surface_index(surface)
    hits = index.query(sweep, "intersects")
    overlap = shapely.intersection(index.geometries[hits], sweep)
    faces = hits[shapely.area(overlap) > CONTACT_TOLERANCE_M**2]
    assert _continuous_panels(surface, index, faces, sweep)
    report = {
        "installed_peak_slope": round(float(np.linalg.norm(slopes, axis=1).max()), 4)
    }
    for level in (False, True):
        fit = fit_walk_elbow(
            points, list(map(float, levels)), width, grade, fall, level_ends=level
        )
        assert fit is not None
        # Stay strictly inside both strips despite rounding the corner.
        q = fit.inner_corner + (points[1] - fit.inner_corner) * 1e-7
        lower = elbow_peak_lower_um(
            points, levels, q, width, grade, fall, level_ends=level
        )
        peak = np.max(abs(fit.contacts - np.array(levels, float))) * 1e6
        assert lower <= peak <= lower + 2
        # The mesh itself must realize each claimed contact level.
        for end, height, arm in zip(points[::2], fit.contacts, arms, strict=True):
            axis = np.subtract(*arm.coords) / arm.length
            offsets = fit.floor.vertices[:, :2] - end
            edge = fit.floor.vertices[abs(offsets @ axis) < 1e-9, 2]
            assert len(edge) == 2 and abs(edge.mean() - height) < 1e-9
            if level:
                assert np.ptp(edge) < 1e-9
        for arm, strip in zip(arms, strips, strict=True):
            _, slopes = _strip_floor(fit.floor, strip)
            axis = np.subtract(*arm.coords) / arm.length
            assert np.max(abs(slopes @ axis)) <= grade + 1e-9
            assert np.max(abs(slopes @ (axis[::-1] * [-1, 1]))) <= fall + 1e-9
        report["level_sections" if level else "centre_contacts"] = {
            "peak_lower_um": lower,
            "peak_fit_um": int(np.ceil(peak)),
        }
    return report


def _stair_hall_review(world, case, side):
    """Check the physical opening separately from the unfinished grade fit."""
    (hall,) = (
        item
        for item in world.architecture.covered_walks
        if item.ground_branches and item.route.dwithin(side, CONTACT_TOLERANCE_M)
    )
    path = hall.route
    strip = path.buffer(case["width_m"] / 2, quad_segs=32)
    surface = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    floor, slopes = _strip_floor(surface, strip)
    _check_headroom(world, floor, strip.bounds, case)
    lights = sum(
        hall.corridor.covers(shapely.Point(point[:2]))
        for point in world.architecture.entrance_luminaires
    )
    assert lights >= 2
    return {
        "length_m": round(path.length, 3),
        "branches": len(hall.ground_branches),
        "isolated_elbow": _hall_elbow_review(world, hall, surface, case),
        "lights": lights,
        "checked_headroom_m": case["headroom_m"],
        "peak_surface_slope": round(float(np.linalg.norm(slopes, axis=1).max()), 4),
    }


def _side_return_review(world, case, plan, side):
    (option,) = (item for item in plan.side_returns if item.link == side)
    patch, main = option.floor, plan.floor
    step = pavement_seam_step(main, patch, option.seam)
    assert step is not None and step <= CONTACT_TOLERANCE_M, step
    joined = Mesh(
        np.vstack((main.vertices, patch.vertices)),
        np.vstack((main.triangles, patch.triangles + len(main.vertices))),
    )
    path = option.course
    for direction in (path, path.reverse()):
        trace = find_paved_walk(
            joined,
            path.buffer(case["pavement_width_m"]),
            direction.coords[0],
            direction.coords[-1],
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_sites=65536,
            maximum_traces=len(path.coords),
            verified_guides=(direction,),
        )
        assert trace is not None and abs(trace.length - path.length) < 1e-5
    # Distinguish new conflicts away from the original walk from the
    # existing facade crossing that still needs an opening.
    outside = option.footprint.difference(
        side.buffer(
            case["pavement_width_m"] / 2 + CONTACT_TOLERANCE_M, cap_style="square"
        )
    )
    floor, _ = _strip_floor(patch, outside)

    def conflicts(triangles):
        finish = WALK_FINISH_ALLOWANCE_M
        body = ClearanceCut(triangles + [0, 0, finish], case["headroom_m"] - finish)
        return sorted(
            name
            for name, (points, faces) in world.items()
            if len(faces)
            and body.intersects_surface(
                points, faces[scan_window_faces(points, faces, option.footprint.bounds)]
            )
        )

    extra = conflicts(floor)
    assert set(extra) <= {"ground"}, extra
    existing = conflicts(patch.vertices[patch.triangles])
    assert set(existing) <= {"ground", *PAVED_WALK_MATERIALS}, existing
    return {
        "width_m": round(option.width_m, 3),
        "trace_m": round(path.length, 3),
        "off_axis_conflicts": extra,
        "existing_conflicts": existing,
        "stair_hall": _stair_hall_review(world, case, side),
    }


def _passage_side_trial(world, case, plan, pavement, side):
    """Keep both gate profiles for the bound. Test a flight between reserved landings."""
    start, end = np.asarray(side.coords)
    along = (end - start) / side.length
    across = along[::-1] * [-1, 1]
    width = case["pavement_width_m"]
    offsets = width * np.array([[-0.5], [0.5]]) * across
    gates = start + offsets, end + offsets
    assert plan.footprint.covers(shapely.LineString(gates[0]))
    bound = walk_run_bound(
        plan.floor,
        *gates,
        case["maximum_grade"],
        case["maximum_crossfall"],
        last_mesh=pavement,
    )
    assert bound and bound["continuous_tread_endpoint_change_mm"] > 0, bound

    extra = strip_expansion_mm2(side, width, case["width_m"], bound["minimum_run_mm"])
    assert extra > 0

    # Reserve the entire oblique mouth and a landing beyond its farthest corner.
    lip = []
    for offset in offsets:
        edge = shapely.LineString([start + offset, end + offset])
        point = edge.intersection(plan.footprint.boundary)
        assert point.geom_type == "Point" and not point.is_empty
        lip.append(point.coords[0])
    profile = pavement_edge_profile(
        plan.floor, surface_index(plan.floor), shapely.LineString(lip)
    )
    assert profile is not None
    z = np.asarray(profile.coords)[:, 2]
    bottom = float((z.min() + z.max()) / 2)
    top = WallGround.from_triangles(pavement.vertices[pavement.triangles]).heights(
        end[None]
    )[0]
    toe = ((np.asarray(lip) - start) @ along).max() + GROUND_LANDING_M
    assert toe < side.length - GROUND_LANDING_M
    axis = shapely.LineString([start + toe * along, end - GROUND_LANDING_M * along])
    trial = fit_stairway_with_rest(
        axis,
        width,
        bottom,
        top,
        "trial stair",
        rest_depth=GROUND_LANDING_M,
        max_risers=GROUND_FLIGHT_LIMIT,
    )
    assert trial is not None
    buffers = MeshBuffers()
    draw_suspended_stair(buffers, trial, 0.22)
    buffers.pack()
    # Test the tread and riser skin against every existing material, including
    # the old footway. No terrain or building cuts are assumed here.
    scene = dict(world.items())
    scene[trial.material] = buffers[trial.material]
    report = stair_profile(scene, axis, {trial.material})
    assert report["status"] == "treads and risers verified", report
    return {
        "fixed_gates": bound,
        "step_free_return": _side_return_review(world, case, plan, side),
        "regular_strip_extra_mm2": extra,
        "unconnected_flight": report,
    }


def _passage_discharge(world, plan, pavement, terrain, width):
    """Check the drainage surface with piers below the plate deck."""
    area = plan.footprint.union(plan.side_returns[0].footprint)
    support = _walk_ground(
        pavement, terrain, area.buffer(DRAINAGE_MARGIN_M + DRAINAGE_SAMPLE_M)
    )
    clearance = 0.05
    deck = passage_deck(plan, support, thickness_m=0.025, clearance_m=clearance)
    assert deck is not None
    edges = passage_edges(plan, deck, support)
    assert edges is not None
    trim, bottom = edges.fascia
    wall, toe = edges.abutments
    assert np.allclose(trim[:, :, 2] - bottom, deck.thickness_m)
    assert (wall[:, :, 2] - toe).min() >= clearance - CONTACT_TOLERANCE_M
    perimeter = np.concatenate((trim, wall))[:, :, :2]
    length = np.linalg.norm(perimeter[:, 1] - perimeter[:, 0], axis=1).sum()
    assert abs(length - deck.opening.length) <= CONTACT_TOLERANCE_M * len(perimeter), (
        length,
        deck.opening.length,
    )
    xy, top, bottom = surface_overlay(deck.soffit, support, area.envelope)
    gap = face_height(deck.soffit, top, xy) - face_height(support, bottom, xy)
    assert gap.min() >= clearance - CONTACT_TOLERANCE_M
    slab = deck.soffit.vertices[deck.soffit.triangles]
    assert (
        abs(shapely.area(shapely.polygons(slab[:, :, :2])).sum() - deck.opening.area)
        < 1e-4
    )

    def sampler(mesh):
        return WallGround.from_triangles(mesh.vertices[mesh.triangles]).heights

    before = sampler(support)
    after = sampler(deck.drainage_floor)
    blocked = shapely.union_all(world.architecture.building_footprints)
    # A roof over the existing side walk is not a ground obstruction.
    blocked = blocked.difference(plan.links[0].buffer(width / 2))
    piers = passage_deck_piers(
        deck,
        area,
        support,
        radius_m=0.06,
        spacing_m=1.5,
        inset_m=0.16,
        footing_m=0.2,
        reach_m=1.25,
        reserved=blocked,
    )
    assert piers
    structures = [
        (v, f[scan_window_faces(v, f, area.bounds)])
        for name, (v, f) in world.items()
        if len(f) and name.startswith(("foundation", "wall", "frame", "roof"))
    ]
    for pier in piers:
        base = pier.contact.lower_contact
        low = pier.foundation.vertices[:, 2].min()
        high = pier.contact.upper_contact.vertices[:, 2].max()
        bounds = base.vertices[base.triangles].copy()
        bounds[:, :, 2] = low
        volume = ClearanceCut(bounds, high - low)
        for v, f in structures:
            local = f[scan_window_faces(v, f, pier.footprint.bounds)]
            assert not volume.intersects_surface(v, local), pier.footprint.bounds
    barriers = shapely.union_all([pier.footprint for pier in piers])
    peaks = []
    for refinement in (2, 4):
        added = added_ponding_depth(
            before,
            after,
            area,
            blocked,
            pitch_m=DRAINAGE_SAMPLE_M / refinement,
            margin_m=DRAINAGE_MARGIN_M,
            max_samples=DRAINAGE_SAMPLE_LIMIT * refinement**2,
            added_barriers=barriers,
        )
        assert added is not None and added <= DRAINAGE_DEPTH_RESOLUTION_M, added
        peaks.append(round(1000 * added, 2))
    return {
        "piers": len(piers),
        "opening_perimeter_m": round(float(length), 3),
        "open_m2": round(deck.opening.area, 3),
        "added_ponding_mm": peaks,
    }


def _passage_approach(world, case, passage):
    """Test the option on a copy of the pavement, including both real seams."""
    (plan,) = world.architecture.passage_approach_options
    (side,) = plan.links
    path = plan.course
    start = np.asarray(case["branch_ends_enu_m"][0])
    finish = max(
        passage.route.coords,
        key=lambda p: np.linalg.norm(np.subtract(p, path.coords[-1])),
    )
    guide = shapely.LineString([start, *path.coords[1:-1], finish])
    pavement = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    width = case["pavement_width_m"]
    ports = []
    for leg, end in ((path.coords[:2], 0), (path.coords[-2:], 1)):
        axis = np.subtract(*leg)
        across = axis[::-1] * [-1, 1] / np.linalg.norm(axis)
        seam = shapely.LineString(leg[end] + width * np.array([[-0.5], [0.5]]) * across)
        ports.append(seam)
        step = pavement_seam_step(plan.floor, pavement, seam)
        assert step is not None and step <= CONTACT_TOLERANCE_M, step

    bounds = guide.buffer(width).bounds
    vertices, faces = cut_terrain(
        *crop_triangles(pavement.vertices, pavement.triangles, bounds), plan.footprint
    )
    v, f = plan.floor.vertices, plan.floor.triangles
    gates = shapely.multilinestrings(ports)
    outlets = np.flatnonzero(
        shapely.dwithin(shapely.points(v[:, :2]), gates, 2 * CONTACT_TOLERANCE_M)
    )
    flow = floor_drainage(v, f, outlets)
    assert not flow.sinks, flow.depth.max()
    combined = Mesh(np.vstack((vertices, v)), np.vstack((faces, f + len(vertices))))
    for direction in (guide, guide.reverse()):
        trace = find_paved_walk(
            combined,
            guide.buffer(width),
            direction.coords[0],
            direction.coords[-1],
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_sites=65536,
            maximum_traces=len(guide.coords),
            verified_guides=(direction,),
        )
        assert trace is not None and abs(trace.length - guide.length) < 1e-5

    anchor = np.asarray(side.coords[:1])
    old = WallGround.from_triangles(pavement.vertices[pavement.triangles]).heights(
        anchor
    )
    proposed = WallGround.from_triangles(v[f]).heights(anchor)
    assert np.isfinite(old).all() and abs(old[0] - proposed[0]) <= CONTACT_TOLERANCE_M
    direct = shapely.LineString([*plan.direct.coords[:2], anchor[0]])
    assert plan.direct.buffer(case["width_m"] / 2).covers(direct)
    required = endpoint_change_mm(
        pavement, direct, case["maximum_grade"], case["maximum_crossfall"]
    )
    assert required > 0
    finish = WALK_FINISH_ALLOWANCE_M
    body = ClearanceCut(v[f] + [0, 0, finish], case["headroom_m"] - finish)
    conflicts = [
        name
        for name, (points, triangles) in world.items()
        if len(triangles)
        and body.intersects_surface(
            points,
            triangles[scan_window_faces(points, triangles, plan.footprint.bounds)],
        )
    ]
    assert set(conflicts) <= {"ground", "retaining wall", *PAVED_WALK_MATERIALS}, (
        conflicts
    )
    terrain = Mesh(*world["ground"])
    (branch,) = plan.side_returns
    support = _walk_ground(pavement, terrain, plan.footprint.union(branch.footprint))
    walls = passage_retaining_contacts(plan, support)
    assert walls is not None
    rim, seat = walls
    runs = shapely.linestrings(rim[:, :, :2])
    length = shapely.length(runs).sum()
    expected = plan.footprint.length + branch.footprint.length - 2 * branch.seam.length
    assert abs(length - expected) < 1e-4
    assert not shapely.intersects(runs, branch.seam).any()
    for end in (path.coords[0], path.coords[-1]):
        gate = shapely.dwithin(
            runs, shapely.Point(end), width / 2 - CONTACT_TOLERANCE_M
        )
        assert gate.any() and np.array_equal(rim[gate, :, 2], seat[gate])
    changes = []
    for surface in (terrain, pavement):
        xy, a, b = surface_overlay(plan.floor, surface, plan.footprint)
        changes.append(face_height(plan.floor, a, xy) - face_height(surface, b, xy))
    change = np.concatenate(changes)
    return {
        "side_access": _passage_side_trial(world, case, plan, pavement, side),
        "deck_trial": _passage_discharge(world, plan, pavement, terrain, width),
        "floor_sinks": len(flow.sinks),
        "seated_rim_m": round(float(length), 3),
        "proposal_m": round(path.length, 3),
        "joined_trace_m": round(guide.length, 3),
        "direct_endpoint_change_mm": required,
        "peak_cut_m": round(float(-change.min()), 3),
        "peak_fill_m": round(float(change.max()), 3),
        "existing_conflicts": sorted(conflicts),
    }


def _ground_passage(world, case):
    passage = _passage_path(world, case)
    path = passage.route
    report = _pavement_slopes(world, path, case)
    assert report["maximum_crossfall"] <= case["maximum_crossfall"], report
    mesh = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    _branch_sweep(world, case, path, path, (mesh,))
    report["approach"] = _passage_approach(world, case, passage)
    return report


def _fork_run_bound(features, world, case):
    """Follow the unfinished exit to its next mapped vertex."""
    start = np.asarray(case["branch_ends_enu_m"][0])
    port = np.asarray(case["fork_ends_enu_m"][1])
    guide = shapely.LineString([start, port])
    exits = [
        segment
        for layer, line, tags in features
        if layer == "transportation" and tags.get("id") == case["walk"]
        for segment in shapely.get_segments(shapely.get_parts(line))
        if segment.buffer(1e-4).covers(guide)
        and segment.boundary.dwithin(shapely.Point(start), 1e-4)
    ]
    (axis,) = exits
    along = np.diff(np.asarray(axis.coords), axis=0)[0] / axis.length
    across = along[::-1] * [-1, 1]
    offsets = case["pavement_width_m"] * np.array([[-0.5], [0.5]]) * across
    mesh = world.ground_pavement_mesh(PAVED_WALK_MATERIALS)
    bound = walk_run_bound(
        mesh,
        *(point + offsets for point in axis.coords),
        case["maximum_grade"],
        case["maximum_crossfall"],
    )
    assert bound is not None
    options = [
        plan
        for plan in world.architecture.return_walk_options
        if plan.course.boundary.hausdorff_distance(axis.boundary) < 1e-4
    ]
    if "passage_walk" in case:
        passage = _passage_path(world, case)
        turn, fork = sorted(
            axis.coords, key=lambda pt: passage.ground_axis.distance(shapely.Point(pt))
        )
        assert passage.ground_axis.boundary.dwithin(shapely.Point(turn), 1e-4)
        portal = min(
            passage.route.coords, key=lambda pt: np.linalg.norm(np.subtract(pt, turn))
        )
        for name, points in (("fork", [fork, turn, portal]), ("turn", [turn, portal])):
            cut = pinned_cut_bound(mesh, points, case["maximum_grade"])
            assert cut is not None
            bound[f"minimum_cut_from_{name}_mm"] = cut
    assert options or not bound["straight_endpoint_change_mm"]
    bound["return_options"] = [
        _review_return_walk(world, plan, case) for plan in options
    ]
    return bound


def _check_retained_bends(features, world, bent, case):
    first, middle, last = shapely.get_segments(bent)
    report = _pavement_slopes(world, middle, case)
    assert report["maximum_crossfall"] <= case["maximum_crossfall"]
    outer = []
    for line, extra in zip((first, last.reverse()), case["outer_ties_m"], strict=True):
        start, end = np.asarray(line.coords)
        leg = shapely.LineString([start + (start - end) * extra / line.length, end])
        walking = _pavement_slopes(world, line, case)
        assert walking["maximum_crossfall"] <= case["maximum_crossfall"], walking
        outer.append(
            (_pavement_slopes(world, leg, case, transition=True) if extra else {})
            | {"walk": walking}
        )
    rim = shapely.LineString(case["crest_guard_enu_m"])
    vertices, faces = world["ground"]
    ground = WallGround.from_triangles(
        vertices[faces[scan_window_faces(vertices, faces, rim.buffer(1).bounds)]]
    )
    result = {"middle": report, "outer": outer}
    if "branch_ends_enu_m" in case:
        exposed = _exposed_rim(world, rim)
        if exposed is None:
            assert _grip_surface(world, ground.heights, rim).disjoint(rim)
        rim = exposed
        ends = case["branch_ends_enu_m"]
        if "branch_road" in case:
            # Trace the sidewalk to the actual near landing. The complete
            # sweep crosses the remaining pavement and both road seams.
            near, result["road_walk"] = _road_branch_walk(features, world, case, bent)
            ends = (ends[0], near)
        result.update(
            _check_side_arms(world, first, case, ends, case["branch_ports_m"])
        )
        if "fork_ends_enu_m" in case:
            assert case["branch_ports_m"][0] is None
            linked = shapely.LineString([ends[0], *bent.coords])
            _check_paved_strip(world, linked, case)
            result["linked_walk_m"] = round(linked.length, 3)
            result["fork"] = _check_side_arms(
                world, linked, case, case["fork_ends_enu_m"], case["fork_ports_m"]
            )
            result["fork"]["side_exit_bound"] = _fork_run_bound(features, world, case)
            if "passage_walk" in case:
                result["ground_passage"] = _ground_passage(world, case)
            if "tram_walk_m" in case:
                result["tram_walk"] = _tram_walk(world, case, linked)
    result["guard_m"] = (
        _guarded_length(world, ground.heights, rim) if rim is not None else 0.0
    )
    return result


def _direct_strip(world, axis, case, materials=PAVED_WALK_MATERIALS):
    route = world.paved_walk_route(
        *axis.coords,
        axis.buffer(2),
        width=case["width_m"],
        maximum_grade=case["maximum_grade"],
        maximum_crossfall=case["maximum_crossfall"],
        headroom=case["headroom_m"],
        maximum_traces=1,
    )
    assert route is not None and abs(route.length - axis.length) < 1e-5, case["id"]
    _check_paved_strip(world, route, case, materials)
    return round(route.length, 3)


def _check_paved_strip(world, trace, case, materials=PAVED_WALK_MATERIALS):
    """Reconstruct the complete strip on the emitted pavement after routing."""
    strip = trace.buffer(case["width_m"] / 2, quad_segs=32)
    floor, _ = _paved_floor(world, strip, materials)
    _check_headroom(world, floor, strip.bounds, case)


def _paved_floor(world, strip, materials):
    return _strip_floor(world.ground_pavement_mesh(materials), strip)


def _strip_floor(surface, strip):
    points, faces = surface.vertices, surface.triangles
    faces = faces[scan_window_faces(points, faces, strip.bounds)]
    triangles = points[faces]
    panels = shapely.polygons(triangles[:, :, :2])
    candidates = np.flatnonzero(shapely.intersects(panels, strip))
    parts, owner = shapely.get_parts(
        shapely.intersection(panels[candidates], strip), return_index=True
    )
    # Keep slivers at crossing seams down to the squared contact tolerance.
    keep = shapely.area(parts) > CONTACT_TOLERANCE_M**2
    assert shapely.union_all(parts[keep]).buffer(CONTACT_TOLERANCE_M).covers(strip)
    ids = candidates[owner[keep]]
    vertices, projected = project_triangles(parts[keep], triangles[ids])
    gradients = _face_gradients(points[:, :2], faces[ids], points[:, 2])
    return vertices[projected], gradients


def _check_headroom(world, floor, bounds, case):
    finish = WALK_FINISH_ALLOWANCE_M
    body = ClearanceCut(floor + [0, 0, finish], case["headroom_m"] - finish)
    for name, (vertices, faces) in world.items():
        if len(faces):
            nearby = scan_window_faces(vertices, faces, bounds)
            assert not body.intersects_surface(vertices, faces[nearby]), name


def _platform_plaza(source, world, case):
    junction = shapely.Point(case["junction_enu_m"])
    incident = {
        tags.get("id")
        for layer, line, tags in source.features
        if layer == "transportation"
        and tags.get("subclass") == "footway"
        and line.dwithin(junction, 0.02)
    }
    assert set(case["platform_footways"]) <= incident, incident
    stairs = world.architecture.platform_side_stairs
    assert len(stairs) == 2
    lights = world.architecture.rail_station_luminaires
    assert lights, "Missing illuminated station enclosure"
    ports = []
    profiles = []
    for access in stairs:
        report = platform_stair_profile(
            world, access, ("paving", "sidewalk", "station terrazzo")
        )
        assert report["status"] == "treads and risers verified", report
        assert not report["obstructions"], report
        assert report["port_offsets_m"] == [0.0, 0.0], report
        profiles.append(report)
        bottom, top = access.flight.ports
        direction = np.subtract(bottom.point, top.point)
        ports.append(bottom.point + 0.85 * direction / np.linalg.norm(direction))

    window = shapely.LineString(ports).buffer(14)
    lengths = []
    for start, end in ((ports[0], ports[1]), *((p, junction.coords[0]) for p in ports)):
        trace = world.paved_walk_route(
            start,
            end,
            window,
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            headroom=case["headroom_m"],
        )
        assert trace is not None, (start, end)
        _check_paved_strip(world, trace, case)
        lengths.append(round(trace.length, 3))
    return {
        "case": case["id"],
        "stairs": profiles,
        "rail_station_lights": len(lights),
        "boarding": _boarding_contacts(world, case),
        "between_aprons_m": lengths[0],
        "to_footway_junction_m": lengths[1:],
    }


def _station_leg(world, case, path, surfaces):
    """Keep underground walks separate from pavement passing above them."""
    pieces = []
    for name, course in surfaces:
        bounds = course.buffer(case["width_m"]).bounds
        vertices, faces = crop_triangles(*world[name], bounds)
        pieces.append(vertices[faces])
    points = np.concatenate(pieces).reshape(-1, 3)
    mesh = Mesh(points, np.arange(len(points)).reshape(-1, 3))
    # Trace each leg of the specified course. A shortest path between
    # endpoints can skip a turn even when both legs are usable.
    corridor = path.buffer(case["width_m"])
    sections = []
    for edge in shapely.get_segments(path):
        section = find_paved_walk(
            mesh,
            corridor,
            *edge.coords,
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
            maximum_sites=2,
            maximum_traces=1,
        )
        assert section is not None, edge
        xyz = shapely.get_coordinates(section, include_z=True)
        if sections:
            assert abs(sections[-1][-1, 2] - xyz[0, 2]) <= CONTACT_TOLERANCE_M
        sections.append(xyz[1:] if sections else xyz)
    trace = shapely.LineString(np.vstack(sections))
    assert trace.hausdorff_distance(path) < 0.001, path
    strip = path.buffer(case["width_m"] / 2, quad_segs=32)
    floor, _ = _strip_floor(mesh, strip)
    _check_headroom(world, floor, strip.bounds, case)
    return trace


def _boarding_contacts(world, case):
    """Trace the full lip on emitted paving and check each reference car doorway."""
    platforms = world.architecture.surface_platforms
    assert sorted(len(p.stops) for p in platforms) == case["boarding_stops"]
    mesh = Mesh(*world["paving"])
    index = surface_index(mesh)
    runs, gaps, rises, crossfalls = [], [], [], []
    transitions = []
    for platform in platforms:
        for fitted in platform.boarding_pads:
            _, gradients = _strip_floor(mesh, fitted.extent)
            transitions.append(np.linalg.norm(gradients, axis=1).max())
        rim = platform.footprint.boundary.buffer(CONTACT_TOLERANCE_M)
        for edge in platform.boarding_edges:
            assert rim.covers(edge)
            profile = pavement_route_profile(mesh, index, edge)
            assert profile is not None, edge.bounds
            xyz = shapely.get_coordinates(profile, include_z=True)
            assert np.max(abs(xyz[:, 2] - platform.heights(xyz))) <= CONTACT_TOLERANCE_M
            runs.append(edge.length)
        lips = shapely.union_all(platform.boarding_edges)
        for stop in platform.stops:
            assert len(stop.doors) == 2
            for door, landing in zip(stop.doors, stop.landings, strict=True):
                origin, end = door[:2], landing[:2]
                direction = (end - origin) / np.linalg.norm(end - origin)
                side = direction[::-1] * [1, -1]
                opening = shapely.LineString([origin, end]).buffer(
                    0.6, cap_style="flat"
                )
                # Project one connected contact onto the full 1.20 m opening.
                (lip,) = (
                    part
                    for part in shapely.get_parts(
                        shapely.line_merge(lips.intersection(opening))
                    )
                    if np.ptp(shapely.get_coordinates(part) @ side)
                    >= 1.2 - CONTACT_TOLERANCE_M
                )
                profile = pavement_route_profile(mesh, index, lip)
                assert profile is not None
                xyz = shapely.get_coordinates(profile, include_z=True)
                gaps.append(((xyz[:, :2] - origin) @ direction).max())
                rises.append(abs(xyz[:, 2] - door[2]).max())
                pad = shapely.LineString([end, end + 1.2 * direction]).buffer(
                    0.6, cap_style="flat"
                )
                floor, grades = _strip_floor(mesh, pad)
                faces = index.query(pad, "intersects")
                overlap = shapely.intersection(index.geometries[faces], pad)
                inside = faces[shapely.area(overlap) > CONTACT_TOLERANCE_M**2]
                assert _continuous_panels(mesh, index, inside, pad)
                _check_headroom(world, floor, pad.bounds, case)
                height = WallGround.from_triangles(floor).heights(end[None])[0]
                assert abs(height - landing[2]) <= CONTACT_TOLERANCE_M
                assert abs(grades @ direction).max() <= case["maximum_grade"]
                crossfalls.append(abs(grades @ side).max())
    assert max(crossfalls) <= case["maximum_crossfall"], crossfalls
    assert max(transitions, default=0) <= case["maximum_grade"], transitions
    assert len(runs) == case["boarding_runs"]
    deployed = []
    if "boarding_bridge_lengths_m" in case:
        limits = case | {"width_m": 0.8, "maximum_crossfall": 0.02}
        deployed = [
            _door_bridge(world, limits, stop, slot)
            for platform in platforms
            for stop in platform.stops
            for slot in range(len(stop.doors))
        ]
        counts = {str(length): deployed.count(length) for length in set(deployed)}
        assert counts == case["boarding_bridge_lengths_m"], counts
    assert max(gaps) <= 0.4 + CONTACT_TOLERANCE_M
    assert max(rises) <= MAXIMUM_BOARDING_ERROR_M
    return {
        "boarding_runs": len(runs),
        **({"bridge_lengths_m": counts} if deployed else {}),
        "boarding_length_m": round(sum(runs), 3),
        "doors": len(gaps),
        "max_gap_m": round(float(max(gaps)), 4),
        "max_lip_step_m": round(float(max(rises)), 4),
        "adjusted_pads": len(transitions),
        "max_pad_transition": round(float(max(transitions, default=0)), 5),
        "pad_crossfall": round(float(max(crossfalls)), 5),
        "pads_over_crossfall": sum(
            int(x > case["maximum_crossfall"]) for x in crossfalls
        ),
    }


def _boarding_walk(world, case, head, material, *, expected=None):
    """Start on the rectangular door landing before turning onto the walk."""
    guides = [
        (platform, guide)
        for platform in world.architecture.surface_platforms
        for guide in platform.boarding_walks
        if np.linalg.norm(np.subtract(guide.coords[-1], head.point))
        <= CONTACT_TOLERANCE_M
    ]
    assert len(guides) == (case["connected_doors"] if expected is None else expected)
    platform = guides[0][0]
    doors = [
        (door, landing, stop, slot)
        for stop in platform.stops
        for slot, (door, landing) in enumerate(
            zip(stop.doors, stop.landings, strict=True)
        )
    ]
    doors.sort(key=lambda pair: np.linalg.norm(pair[1][:2] - head.point))
    reports = []
    previous = previous_stop = None
    for owner, guide in guides:
        assert owner is platform and guide.is_simple
        index = next(
            i
            for i, (_, point, _, _) in enumerate(doors)
            if np.linalg.norm(point[:2] - guide.coords[0]) <= CONTACT_TOLERANCE_M
        )
        door, landing, stop, slot = doors.pop(index)
        if previous is None:
            assert index == 0
        else:
            # A new car can continue at the last pad or branch at the
            # first. Both doors on the same car must share the full tail.
            parents = [previous]
            if stop is not previous_stop:
                parents.append(guides[0][1])
            assert any(
                len(guide.coords) >= len(parent.coords) + 1
                and np.allclose(
                    np.asarray(parent.coords)[1:],
                    np.asarray(guide.coords)[1 - len(parent.coords) :],
                    atol=CONTACT_TOLERANCE_M,
                    rtol=0,
                )
                for parent in parents
            )
        _door_bridge(world, case, stop, slot)
        # The pad walk includes any overlap with the extended leaf.
        reach = np.linalg.norm(door[:2] - landing[:2])
        run, peak = _door_walk(world, case, head, material, guide, door, landing)
        reports.append((run, peak, reach))
        previous, previous_stop = guide, stop
    assert not doors, "unconnected door on a boarding platform"
    return reports


def _door_bridge(world, case, stop, slot):
    """Check both seams, the swept gap and the full deployed width."""
    deployed = world.boarding_bridge(stop, slot, headroom=case["headroom_m"])
    assert deployed is not None, (stop.track_point, slot)
    bridge = deployed.surface
    door, landing = stop.doors[slot], deployed.end
    axis = shapely.LineString([door[:2], landing[:2]])
    direction = (landing[:2] - door[:2]) / axis.length
    transverse = direction[::-1] * [-1, 1]
    offsets = np.outer([-0.5, 0.5], transverse) * case["width_m"]
    index = surface_index(bridge)
    sill = pavement_route_profile(bridge, index, shapely.LineString(door[:2] + offsets))
    assert sill is not None
    assert np.max(abs(np.asarray(sill.coords)[:, 2] - door[2])) <= CONTACT_TOLERANCE_M
    seam = shapely.LineString(landing[:2] + offsets)
    paving = Mesh(*crop_triangles(*world["paving"], seam.buffer(1).bounds))
    step = pavement_seam_step(bridge, paving, seam)
    assert step is not None and step <= CONTACT_TOLERANCE_M
    strip = axis.buffer(case["width_m"] / 2, cap_style="flat")
    floor, gradients = _strip_floor(bridge, strip)
    assert np.max(abs(gradients @ direction)) <= case["maximum_grade"]
    assert np.max(abs(gradients @ transverse)) <= case["maximum_crossfall"]
    _check_headroom(world, floor, strip.bounds, case)
    for line in (axis, axis.reverse()):
        trace = pavement_route_profile(bridge, index, line)
        assert trace is not None
        ends = np.asarray(trace.coords)[[0, -1]]
        expected = [door, landing] if line is axis else [landing, door]
        np.testing.assert_allclose(ends, expected, atol=CONTACT_TOLERANCE_M, rtol=0)
    centre = stop.landings[slot, :2] + 0.6 * direction
    approach = shapely.LineString([landing[:2], centre])
    profile = pavement_route_profile(paving, surface_index(paving), approach)
    assert (
        profile is not None
        and abs(profile.coords[0][2] - landing[2]) <= CONTACT_TOLERANCE_M
    )
    assert approach.length >= case["width_m"] / 2 - CONTACT_TOLERANCE_M
    return round(axis.length, 6)


def _door_walk(world, case, head, material, guide, door, landing):
    start, centre, *turns, end = np.asarray(guide.coords)
    assert np.linalg.norm(landing[:2] - start) <= CONTACT_TOLERANCE_M
    direction = start - door[:2]
    direction /= np.linalg.norm(direction)
    assert np.linalg.norm(centre - start - 0.6 * direction) <= CONTACT_TOLERANCE_M
    # The full doorway rectangle is checked in _boarding_contacts. The
    # circular sweep starts on it, clear of the open edge towards the car.
    walk = shapely.LineString([centre, *turns, end])
    surfaces = (("paving", walk), (material, shapely.Point(end)))
    mesh = Mesh(*world["paving"])
    approach = pavement_route_profile(
        mesh, surface_index(mesh), shapely.LineString([start, centre])
    )
    assert approach is not None
    assert abs(approach.coords[0][2] - landing[2]) <= CONTACT_TOLERANCE_M
    for course, stair, pad in ((walk, -1, 0), (walk.reverse(), 0, -1)):
        trace = _station_leg(world, case, course, surfaces)
        assert abs(trace.coords[stair][2] - head.elevation) <= CONTACT_TOLERANCE_M
        assert abs(trace.coords[pad][2] - approach.coords[-1][2]) <= CONTACT_TOLERANCE_M
    peak = 0.0
    for point in (centre, *turns):
        disk = shapely.Point(point).buffer(case["width_m"] / 2 + 0.001, quad_segs=32)
        _, gradients = _strip_floor(mesh, disk)
        peak = max(peak, float(np.linalg.norm(gradients, axis=1).max()))
    assert peak <= case["maximum_crossfall"]
    return guide.length, peak


def _branch_walks(world, case):
    (concourse,) = world.architecture.station_concourses
    assert [len(b.platform.boarding_walks) for b in concourse.branches] == case[
        "branch_doors"
    ]
    results = []
    for branch, flights in zip(concourse.branches, case["branch_flights"], strict=True):
        stair = branch.stair
        low, high = stair.ports
        axis = shapely.LineString([low.point, high.point])
        # The upper platform spans the lower apron in plan. Sample each
        # port on its own receiving surface, then sweep all tread volumes.
        lower = stair_profile(world, axis, (stair.material,))
        upper = stair_profile(world, axis, (stair.material, "paving"))
        for report, index in ((lower, 0), (upper, 1)):
            assert report["status"] == "treads and risers verified", report
            assert report["flights"] == flights and not report["obstructions"], report
            assert report["port_offsets_m"][index] == 0, report
            slope = report["port_grades"][index]
            assert slope["along"] <= case["maximum_grade"]
            assert slope["across"] <= case["maximum_crossfall"]
        walks = _boarding_walk(
            world,
            case,
            high,
            stair.material,
            expected=len(branch.platform.boarding_walks),
        )
        results.append((walks, axis, branch))
    return results


def _station_journey(world, case):
    start, pivot, *arms = case["exit_enu_m"]
    (plan,) = (
        p
        for p in world.architecture.platform_passages
        if p.tunnel
        and any(
            line.dwithin(shapely.Point(start), 0.001) for line in p.tunnel.exit_walks
        )
    )
    (descent,) = (
        stair
        for stair in world.architecture.platform_descents
        if np.linalg.norm(np.subtract(stair.ports[0].point, plan.axis.coords[0]))
        <= CONTACT_TOLERANCE_M
    )
    tunnel = plan.tunnel
    foot, head = descent.ports
    upper, lower = tunnel.flight.ports
    approach = shapely.LineString([case["platform_enu_m"], head.point])
    entry = _station_leg(
        world, case, approach, (("paving", approach), (descent.material, approach))
    )
    assert abs(entry.coords[-1][2] - head.elevation) <= CONTACT_TOLERANCE_M
    walks = _boarding_walk(world, case, head, descent.material)
    (boarding, turn, _), (_, far_turn, _) = walks[:2]
    stairs = shapely.LineString([head.point, foot.point, upper.point, lower.point])
    profile = stair_profile(world, stairs, (descent.material, tunnel.flight.material))
    assert profile["status"] == "treads and risers verified", profile
    assert not profile["obstructions"], profile
    assert profile["flights"] == case["flights"], profile
    lengths = []
    branches = _branch_walks(world, case)
    from_doors = [[] for _ in walks]
    extra = [[] for group, _, _ in branches for _ in group]
    for arm in arms:
        exit_walk = shapely.LineString([start, pivot, arm])
        course = shapely.LineString(
            [lower.point, plan.axis.coords[1], *tunnel.axis.coords[:-1], pivot, arm]
        )
        trace = _station_leg(
            world, case, course, (("station terrazzo", course), ("sidewalk", exit_walk))
        )
        assert abs(trace.coords[0][2] - lower.elevation) <= CONTACT_TOLERANCE_M
        lengths.append(round(entry.length + stairs.length + trace.length, 3))
        for distances, (run, _, _) in zip(from_doors, walks, strict=True):
            distances.append(round(run + stairs.length + trace.length, 3))
        # Follow each branch to the same street end, including the open
        # turn through the former end wall and the entire sloping outlet.
        distances = iter(extra)
        for group, axis, branch in branches:
            path = shapely.LineString(
                [
                    axis.coords[0],
                    branch.junction,
                    plan.axis.coords[1],
                    *tunnel.axis.coords[1:-1],
                    pivot,
                    arm,
                ]
            )
            for direction, toe in ((path, 0), (path.reverse(), -1)):
                walk = _station_leg(
                    world,
                    case,
                    direction,
                    (("station terrazzo", path), ("sidewalk", exit_walk)),
                )
                assert (
                    abs(walk.coords[toe][2] - branch.stair.ports[0].elevation)
                    <= CONTACT_TOLERANCE_M
                )
            for run, _, _ in group:
                next(distances).append(round(run + axis.length + walk.length, 3))
    return {
        "platform_to_street_m": lengths,
        "doors_to_street_m": from_doors + extra,
        "door_offsets_m": [reach for _, _, reach in walks]
        + [reach for group, _, _ in branches for _, _, reach in group],
        "branch_flights": case["branch_flights"],
        "landing_to_street_m": from_doors[0],
        "far_door_to_street_m": from_doors[1],
        "far_door_turn_slope": round(far_turn, 6),
        "landing_to_stair_m": round(boarding, 3),
        "boarding_turn_slope": round(turn, 6),
        "flights": profile["flights"],
        "max_rise_m": profile["max_rise_m"],
    }


def _platform_opening(world, case):
    """Require a connected grip around the opening on the departure platform."""
    (platform,) = (
        p
        for p in world.architecture.surface_platforms
        if len(p.boarding_walks) == case["connected_doors"]
    )
    (rim,) = platform.footprint.interiors
    slot = shapely.LineString(case["slot_enu_m"])
    assert platform.footprint.exterior.buffer(0.001).covers(slot)
    return [_guarded_length(world, platform.heights, line) for line in (rim, slot)]


def _grip_surface(world, heights, rim):
    if "painted iron" not in world:
        return shapely.Polygon()
    vertices, faces = world["painted iron"]
    xyz = vertices[faces[scan_window_faces(vertices, faces, rim.buffer(0.25).bounds)]]
    if not len(xyz):
        return shapely.Polygon()
    level = heights(xyz.reshape(-1, 3)[:, :2]).reshape(-1, 3)
    grip = (abs(xyz[:, :, 2] - level - HANDRAIL_HEIGHT_M) < 0.045).all(axis=1)
    panels = shapely.polygons(xyz[grip, :, :2])
    return shapely.union_all(panels[shapely.area(panels) > CONTACT_TOLERANCE_M**2])


def _guarded_length(world, heights, rim):
    rail = _grip_surface(world, heights, rim)
    assert rail.buffer(0.02).covers(rim)
    parts = shapely.get_parts(rail.buffer(CONTACT_TOLERANCE_M))
    assert any(part.buffer(0.02).covers(rim) for part in parts)
    return round(rim.length, 3)


def _station_exit(world, case):
    """Replay both turns and inspect the emitted floor at the common pivot."""
    start, centre, *arms = case["exit_enu_m"]
    lengths = []
    for end in arms:
        guide = shapely.LineString([start, centre, end])
        for path in (guide, guide.reverse()):
            trace = world.paved_walk_route(
                path.coords[0],
                path.coords[-1],
                path.buffer(case["width_m"]),
                width=case["width_m"],
                headroom=case["headroom_m"],
                maximum_grade=case["maximum_grade"],
                maximum_crossfall=case["maximum_crossfall"],
                maximum_traces=3,
            )
            assert trace is not None and trace.hausdorff_distance(path) < 0.001
            lengths.append(round(trace.length, 3))
    radius = case["width_m"] / 2
    disk = shapely.Point(centre).buffer(radius + 0.001, quad_segs=32)
    vertices, faces = world.ground_pavement("sidewalk")
    faces = faces[scan_window_faces(vertices, faces, disk.bounds)]
    panels = shapely.polygons(vertices[faces, :2])
    hit = shapely.intersects(panels, disk)
    assert shapely.union_all(panels[hit]).buffer(CONTACT_TOLERANCE_M).covers(disk)
    gradients = _face_gradients(vertices[:, :2], faces[hit], vertices[:, 2])
    peak = float(np.linalg.norm(gradients, axis=1).max())
    assert peak <= case["maximum_crossfall"]
    return {
        "case": case["id"],
        "exit_walks_m": lengths,
        "guarded_edges_m": _platform_opening(world, case),
        "turn_slope": peak,
        **_station_journey(world, case),
        "boarding": _boarding_contacts(world, case),
    }


def replay(case, snapshot, pins, cache, *, diagnose_approaches=False):
    if "exit_enu_m" in case:
        _, world = _assemble(case, snapshot, pins, cache, automatic_overpasses=True)
        return _station_exit(world, case)
    source, world = _assemble(case, snapshot, pins, cache)
    if "landing_walks_enu_m" in case:
        report = {
            "case": case["id"],
            "landing_walks_m": [
                _direct_strip(world, shapely.LineString(ports), case)
                for ports in case["landing_walks_enu_m"]
            ],
        }
        if "landing_turn_enu_m" in case:
            turn = shapely.LineString(case["landing_turn_enu_m"])
            strip = turn.buffer(case["turn_width_m"] / 2, quad_segs=32)
            floor, gradients = _paved_floor(world, strip, PAVED_WALK_MATERIALS)
            _check_headroom(world, floor, strip.bounds, case)
            grade = float(np.linalg.norm(gradients, axis=1).max())
            assert grade <= case["maximum_grade"], (case["id"], grade)
            report["turn_peak_grade"] = round(grade, 4)
        return report
    if "platform_footways" in case:
        return _platform_plaza(source, world, case)
    if "sidewalk_enu_m" in case:
        report = {"case": case["id"], "stairs": _entrance_steps(world, case)}
        for name in ("entrance", "sidewalk", "control"):
            ports = case[f"{name}_enu_m"]
            line = shapely.LineString(ports)
            traces = _route_traces(
                world, ports, line.buffer(2), case, to_entrance=name == "entrance"
            )
            report[name] = traces
            assert traces["swept_trace_m"] is not None, report
        return report
    architecture = world.architecture
    approaches = tuple(
        approach
        for approach in architecture.relative_walk_approaches
        if approach.source == case["walk"]
    )
    ports = case["ports_enu_m"]
    trace = shapely.LineString(ports)
    crossing = min(
        (
            item
            for item in architecture.ground_crosswalks
            if item.source == case["walk"] and item.road == case.get("road")
        ),
        key=lambda item: item.course.hausdorff_distance(trace),
        default=None,
    )
    report = {
        "case": case["id"],
        "approaches": [round(approach.course.length, 3) for approach in approaches],
        "crossing": None,
    }
    if "paired_stair_enu_m" in case:
        report["paired_stairs"] = _paired_stairs(source.features, world, case)
    if "lower_landing_enu_m" in case:
        report["lower_landing"] = _lower_landing(world, case)
    if "hall_end_enu_m" in case:
        report["hall_concourse"] = _hall_concourse(world, case)
    if "boarding_runs" in case:
        report["boarding"] = _boarding_contacts(world, case)
    if "landing_walk_enu_m" in case:
        landing = shapely.LineString(case["landing_walk_enu_m"])
        report["landing_walk_m"] = _direct_strip(
            world, landing, case | {"width_m": case["landing_width_m"]}
        )
    through = case.get("through_walk_enu_m", ports if case.get("direct") else None)
    if through is not None:
        axis = shapely.LineString(through)
        materials = PAVED_WALK_MATERIALS
        if case.get("direct"):
            assert crossing is not None and crossing.marked, report
            materials = (*materials, "road")
        report["through_walk_m"] = _direct_strip(world, axis, case, materials)
        if "end_ties_m" in case:
            report["including_end_ties"] = _check_end_ties(world, axis, case)
        if "bend_enu_m" in case:
            bent = shapely.LineString(case["bend_enu_m"])
            for leg in shapely.get_segments(bent):
                route = world.paved_walk_route(
                    *leg.coords,
                    leg.buffer(2),
                    width=case["width_m"],
                    maximum_grade=case["maximum_grade"],
                    maximum_crossfall=case["maximum_crossfall"],
                    headroom=case["headroom_m"],
                    maximum_traces=1,
                )
                assert route is not None and abs(route.length - leg.length) < 1e-5
            _check_paved_strip(world, bent, case)
            report["bent_walk_m"] = round(bent.length, 3)
            if "outer_ties_m" in case:
                report["retained_pavement"] = _check_retained_bends(
                    source.features, world, bent, case
                )
    guides = [trace]
    if "minimum_overhead_m" in case:
        matches = [
            item
            for item in architecture.covered_footways
            if item.source == case["walk"]
            and item.course.buffer(case["width_m"] / 2).covers(trace)
        ]
        assert matches, report
        clearance = min(item.minimum_clearance_m for item in matches)
        report["minimum_overhead_m"] = round(clearance, 3)
        assert clearance >= case["minimum_overhead_m"], report
        if "approach_enu_m" in case:
            journey = shapely.LineString([*case["approach_enu_m"], *ports])
            assert any(
                item.course.buffer(case["width_m"] / 2).covers(journey)
                for item in matches
            ), report
            through = _route_traces(
                world,
                (journey.coords[0], journey.coords[-1]),
                journey.buffer(5 * case["width_m"]),
                case,
            )["swept_trace_m"]
            report["approach_to_exit_m"] = through
            assert (
                through is not None and through >= case["minimum_approach_to_exit_m"]
            ), report
            if "far_landing_enu_m" in case:
                assert crossing is not None and crossing.connected_course is not None, (
                    report
                )
                landing = case["far_landing_enu_m"]
                path = shapely.LineString([landing, *journey.coords])
                assert crossing.connected_course.buffer(case["width_m"] / 2).covers(
                    path
                ), report
                sweep = _route_traces(
                    world, (landing, ports[-1]), path.buffer(5 * case["width_m"]), case
                )["swept_trace_m"]
                report["landing_to_exit_m"] = sweep
                assert (
                    sweep is not None and sweep >= case["minimum_landing_to_exit_m"]
                ), report
    if "junction_enu_m" in case:
        sweeps = _junction_sweeps(world, case, ports[-1])
        report["junction_sweeps_m"] = sweeps
        assert all(
            length is not None and length >= minimum
            for length, minimum in zip(
                sweeps, case["minimum_junction_sweeps_m"], strict=True
            )
        ), report
    if "link_road" in case:
        links = [
            x for x in architecture.ground_crosswalks if x.road == case["link_road"]
        ]
        assert links and all(x.connected_course is not None for x in links), report
        report["link_length_m"] = round(links[0].connected_course.length, 3)
        assert report["link_length_m"] >= 20.8 and all(
            x.connected_course.equals(links[0].connected_course)
            and np.isclose(x.centreline_grade, links[0].centreline_grade)
            and np.isclose(x.profile_change_m, links[0].profile_change_m)
            for x in links
        ), report
    if "refuge_roads" in case:
        pair = [
            x for x in architecture.ground_crosswalks if x.road in case["refuge_roads"]
        ]
        assert len(pair) == 2 and all(
            x.marked and x.connected_course is not None for x in pair
        ), report
        assert pair[0].connected_course.equals(pair[1].connected_course), report
        report["refuge_grades"] = [round(x.centreline_grade, 5) for x in pair]
        assert max(x.centreline_grade for x in pair) <= case["maximum_grade"], report
    if "joint_roads" in case:
        (joint,) = (
            x
            for x in architecture.ground_crosswalks
            if [x.road, *x.additional_roads] == case["joint_roads"]
        )
        assert (
            joint.connected_course is not None
            and joint.centreline_grade <= case["maximum_grade"]
        ), report
        report["joint_span_m"] = round(joint.span.length, 3)
        if "entrance_enu_m" in case:
            report["entrance"] = _entrance_steps(world, case)
    if approaches:
        for port in shapely.points(ports):
            nearest = min(approaches, key=lambda item: item.course.distance(port))
            guides.append(nearest.course)
            guides.extend(
                floor.route.line
                for floor in architecture.relative_walk_ramps
                if shapely.dwithin(
                    shapely.get_point(floor.route.line, [0, -1]), port, case["width_m"]
                ).any()
            )
    if crossing is not None:
        local = world.paved_walk_route(
            crossing.course.coords[0],
            crossing.course.coords[-1],
            crossing.course.buffer(5 * case["width_m"]),
            width=case["width_m"],
            maximum_grade=case["maximum_grade"],
            maximum_crossfall=case["maximum_crossfall"],
        )
        report["crossing"] = {
            "span_m": round(crossing.span.length, 3),
            "centreline_grade": round(crossing.centreline_grade, 5),
            "marking": crossing.marking_evidence,
            "linked_approaches": sum(
                _crossing_serves_approach(crossing, item) for item in approaches
            ),
            "swept_trace_m": None if local is None else round(local.length, 3),
        }
        if crossing.connected_course is not None:
            joined = crossing.connected_course
            guides.append(joined)
            connected = _route_traces(
                world,
                (joined.coords[0], joined.coords[-1]),
                joined.buffer(5 * case["width_m"]),
                case,
            )["swept_trace_m"]
            report["crossing"]["connected_trace_m"] = connected
        guides.append(crossing.course)
    if (minimum := case.get("minimum_connected_walk_m")) is not None:
        connected = (report["crossing"] or {}).get("connected_trace_m")
        assert connected is not None and connected >= minimum, report
    window = shapely.union_all(guides).buffer(5 * case["width_m"])
    retained = case.get("retained_port_enu_m")
    report.update(_route_traces(world, ports, window, case, retained=retained))
    if retained is not None:
        for key, pair in (
            ("retained_trace_m", (ports[0], retained)),
            ("extension_trace_m", (retained, ports[1])),
        ):
            route = world.paved_walk_route(
                *pair,
                window,
                width=case["width_m"],
                maximum_grade=case["maximum_grade"],
                maximum_crossfall=case["maximum_crossfall"],
            )
            report[key] = None if route is None else round(route.length, 3)
            assert route is not None and route.is_simple, report
    if (minimum := case.get("minimum_swept_trace_m")) is not None:
        trace_length = report["swept_trace_m"]
        assert trace_length is not None and trace_length >= minimum, report
    if diagnose_approaches:
        report["approach_traces"] = (
            _approach_traces(world, crossing, guides, ports, case) if crossing else None
        )
    return report


def rehearse_hall(case, snapshot, pins, cache):
    """Replay one pinned route without publishing the revised platform."""
    (expected,) = case["hall_shared_rests"]

    def select(plans):
        matches = [
            route
            for plan in plans
            for route in plan.routes
            if abs(route.axis.length - expected["axis_m"]) < 0.01
            and route.transfers
            and list(route.transfers[-1].extensions_mm) == expected["extensions_mm"]
        ]
        if len(matches) != 1:
            raise ValueError(
                f"Expected one matching station route, found {len(matches)}"
            )
        return matches[0]

    _, result = _assemble(case, snapshot, pins, cache, hall_selector=select)
    assert result is not None
    assert not result.obstructions, result.obstructions
    transfer = result.route.transfers[-1].transfer
    assert len(result.luminaires) == expected["luminaires"]
    return {
        "case": case["id"],
        "status": "private",
        "axis_m": round(result.route.axis.length, 3),
        "risers": int(np.count_nonzero(np.diff(transfer.stair.heights))),
        "luminaires": len(result.luminaires),
        "obstructions": result.obstructions,
    }


def main():
    cases = json.loads((HERE / "pedestrian-crossings.json").read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--case", choices=[case["id"] for case in cases])
    parser.add_argument("--offset-m", nargs=2, type=float, metavar=("EAST", "NORTH"))
    parser.add_argument(
        "--diagnose-approaches", action="store_true", help="Check both sides separately"
    )
    parser.add_argument(
        "--certify-ties",
        action="store_true",
        help="Check rejected retained-walk meshes for exact contradictions",
    )
    parser.add_argument(
        "--rehearse-hall", action="store_true", help="Check a private station draft"
    )
    args = parser.parse_args()
    if args.rehearse_hall and (
        args.certify_ties
        or args.diagnose_approaches
        or not any(
            c["id"] == args.case and len(c.get("hall_shared_rests", ())) == 1
            for c in cases
        )
    ):
        parser.error(
            "--rehearse-hall requires one shared-rest case and no live diagnostics"
        )
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        source["url"]: source["sha256"]
        for group in catalog["sources"].values()
        for source in group
    }
    for case in cases:
        if args.case is None or case["id"] == args.case:
            if args.offset_m is not None:
                case = _offset_window(case, np.asarray(args.offset_m))
            inputs = case, catalog["source_snapshot"], pins, args.cache
            if args.rehearse_hall:
                report = rehearse_hall(*inputs)
            else:
                with audit_ties() if args.certify_ties else nullcontext() as attempts:
                    report = replay(
                        *inputs, diagnose_approaches=args.diagnose_approaches
                    )
                if attempts is not None:
                    report["tie_attempts"] = attempts
            if args.offset_m is not None:
                report["offset_m"] = args.offset_m
            print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
