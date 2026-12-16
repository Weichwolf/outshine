"""Screen an entire observed stair axis on emitted horizontal and vertical faces."""

import numpy as np
import shapely
from outshine.architecture.transport.bank_cycleways import RIDER_WIDTH_M
from outshine.architecture.transport.bridge_passages import CLEARANCE_M
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.paved_walk_routes import _continuous_panels
from outshine.architecture.transport.road_grade_contacts import surface_index
from outshine.architecture.transport.stairs import GROUND_FLIGHT_LIMIT, GROUND_LANDING_M
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.wall_ground import WallGround
from shapely.ops import substring

from .bridge_review import walk_grades
from .drain_review import bank_drainage

_TOL = CONTACT_TOLERANCE_M


def _faces(world, materials, strip):
    for name in materials:
        if name not in world:
            continue
        v, t = map(np.asarray, world[name])
        if not len(t):
            continue
        yield v[t[scan_window_faces(v, t, strip.bounds)]]


def _closed_riser(walls, axis, station, low, high, *, width=PASSAGE_WIDTH_M):
    # Project coplanar vertical panels into distance across the stair and
    # elevation. The union must close the whole width between the treads.
    start, point, stop = shapely.get_coordinates(
        shapely.line_interpolate_point(
            axis, [max(0, station - 0.001), station, station + 0.001]
        )
    )
    forward = stop - start
    length = np.linalg.norm(forward)
    if length < _TOL:
        return False
    forward /= length
    xy = walls[:, :, :2] - point
    use = np.max(abs(xy @ forward), axis=1) <= _TOL
    transverse = forward[::-1] * [-1, 1]
    panels = shapely.polygons(
        np.stack((xy[use] @ transverse, walls[use, :, 2]), axis=2)
    )
    half = width / 2
    return (
        shapely.union_all(panels)
        .buffer(_TOL)
        .covers(shapely.box(-half, low, half, high))
    )


def _port_profiles(faces, axis, levels):
    # Measure the receiving pavement separately. Even a complete flight may
    # meet a tilted surface that matches only the centre of its bottom edge.
    ground = WallGround.from_triangles(faces)
    points = shapely.get_coordinates(axis)
    offsets, grades = [], []
    for end, level in zip((points, points[::-1]), levels, strict=True):
        outward = end[0] - end[1]
        outward /= np.linalg.norm(outward)
        across = outward[::-1] * [-1, 1]
        edge = end[0] + np.outer(np.linspace(-0.5, 0.5, 81) * PASSAGE_WIDTH_M, across)
        contact = ground.heights(edge + 0.0001 * outward)
        offsets.append(
            round(float(abs(contact - level).max()), 4)
            if np.isfinite(contact).all()
            else None
        )
        # Continue one passage width beyond the seam. Sample a square in
        # the stair frame so a sharp crossfall cannot hide in a centre trace.
        station = np.linspace(0.0001, PASSAGE_WIDTH_M, 17)
        grid = edge[None, ::5] + station[:, None, None] * outward
        z = ground.heights(grid.reshape(-1, 2)).reshape(grid.shape[:2])
        if not np.isfinite(z).all():
            grades.append(None)
            continue
        along = np.abs(np.diff(z, axis=0)) / np.diff(station)[:, None]
        across_grade = np.abs(np.diff(z, axis=1)) / (PASSAGE_WIDTH_M / 16)
        grades.append(
            {
                "along": round(float(along.max()), 4),
                "across": round(float(across_grade.max()), 4),
            }
        )
    return {"port_offsets_m": offsets, "port_grades": grades}


def _obstructions(world, materials, strip, panels, heights):
    # Sweep each clipped tread separately so a beam spanning two steps is
    # tested against both support heights. Leave 2 mm for floor contact.
    clipped = shapely.intersection(panels, strip)
    triangles, owner = shapely.get_parts(
        shapely.constrained_delaunay_triangles(clipped), return_index=True
    )
    keep = shapely.area(triangles) > 1e-10
    xy = shapely.get_coordinates(triangles[keep]).reshape(-1, 4, 2)[:, :3]
    z = np.repeat(heights[owner[keep], None] + 0.002, 3, axis=1)
    sweep = ClearanceCut(np.dstack((xy, z)), 2.10 - 0.002)
    hits = []
    for name in sorted(world.keys() - set(materials)):
        vertices, faces = world[name]
        if not len(faces):
            continue
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        nearby = scan_window_faces(vertices, faces, strip.bounds)
        if sweep.intersects_surface(vertices, faces[nearby]):
            hits.append(name)
    return hits


def stair_profile(world, axis, materials):
    report = _profile(world, axis, materials)
    plan = getattr(world, "architecture", None)
    extensions = {
        line.coords[0]: line for line in getattr(plan, "stair_extensions", ())
    }
    coords = list(axis.coords)
    if start := extensions.get(coords[0]):
        coords = start.coords[:0:-1] + coords
    if end := extensions.get(coords[-1]):
        coords.extend(end.coords[1:])
    if start or end:
        # Sweep the entire connection, including both sides of the join.
        # Preserve the original observed axis for comparable corpus results.
        whole = shapely.LineString(coords)
        report["extended_axis"] = {"length_m": round(whole.length, 3)} | _profile(
            world, whole, materials
        )
    return report


def _bank_link(
    world, axis, materials, foot, *, width=PASSAGE_WIDTH_M, height=2.1, ride=None
):
    """Check the paved connection at the stair's level, including the turning area."""
    strip = axis.buffer(width / 2, cap_style="flat")
    if foot is None:
        # A sidewalk on the crossing above must not fill a hole in the ramp.
        pavement = {
            name: (
                world[name][0],
                np.concatenate([world[name][1][section] for section in slices]),
            )
            for name, slices in world.support.ground_pavement_faces.items()
            if name in materials and slices
        }
        surfaces = list(_faces(pavement, materials, strip))
    else:
        surfaces = list(_faces(world, materials, strip))
    result = {"length_m": round(axis.length, 4), "uncovered_m2": round(strip.area, 7)}
    if not surfaces:
        return result
    triangles = np.concatenate(surfaces)
    panels = shapely.polygons(triangles[:, :, :2])
    if ride is not None and ride.bore is not None:
        # Keep the upper sidewalk in the obstruction sweep. Only the
        # emitted lower faces can supply support inside the bore.
        ground = strip.difference(ride.bore.footprint)
        vertices, faces = map(np.asarray, world[ride.material])
        lower = vertices[faces[ride.bore_faces]]
        triangles = np.concatenate([triangles, lower])
        clipped = np.concatenate(
            [
                shapely.intersection(panels, ground),
                shapely.intersection(shapely.polygons(lower[:, :, :2]), strip),
            ]
        )
    else:
        clipped = shapely.intersection(panels, strip)
    cells, owner = shapely.get_parts(clipped, return_index=True)
    keep = shapely.area(cells) > 1e-10
    if not keep.any():
        return result
    v, f = project_triangles(cells[keep], triangles[owner[keep]])
    pieces = v[f]
    # A lower flight can share the same projection. Bound the possible
    # elevation change from the toe over the whole approach.
    reach = (axis.length + PASSAGE_WIDTH_M) * MAXIMUM_GRADE
    floor = pieces
    if foot is not None:
        floor = pieces[np.max(abs(pieces[:, :, 2] - foot), axis=1) <= reach]
    else:
        mesh = Mesh(v, f)
        result["matching_contacts"] = _continuous_panels(
            mesh, surface_index(mesh), np.arange(len(f)), strip
        )
    if not len(floor):
        return result
    area = shapely.union_all(shapely.polygons(floor[:, :, :2]))
    sweep = ClearanceCut(floor + [0, 0, 0.05], height - 0.05)
    return (
        result
        | walk_grades(axis, floor, width=width)
        | {
            "uncovered_m2": round(strip.difference(area).area, 7),
            "obstructions": sorted(
                name for name, mesh in world.items() if sweep.intersects_surface(*mesh)
            ),
        }
    )


def bank_head_review(world, stair, features, materials):
    """Sweep both adjoining mapped walks and the adjusted flight separately."""
    axis = shapely.LineString([port.point for port in stair.ports])
    walks = []
    for port in stair.ports:
        point = shapely.Point(port.point)
        walks.append(
            [
                _bank_link(world, path, materials, None)
                for layer, geometry, tags in features
                if layer == "transportation" and tags.get("subclass") == "footway"
                for path in shapely.get_parts(geometry)
                if path.geom_type == "LineString" and path.boundary.dwithin(point, 1e-6)
            ]
        )
    return stair_profile(world, axis, materials) | {"port_walks": walks}


def bank_cycleway_review(world, ride, materials):
    """Check the two connections to the stair node and the direct riding line."""
    fork = (
        {}
        if ride.walk is None
        else {"walk": _bank_link(world, ride.walk, materials, None)}
    )
    report = (
        {"width_m": RIDER_WIDTH_M, "height_m": CLEARANCE_M}
        | fork
        | {
            name: _bank_link(
                world,
                getattr(ride, name),
                materials,
                None,
                width=RIDER_WIDTH_M,
                height=CLEARANCE_M,
            )
            for name in ("approach", "bypass", "through")
        }
    )
    if ride.bore is not None and ride.bore_faces is not None:
        report["drainage"] = bank_drainage(world, ride)
    if ride.continuations:
        # Sweep each join as part of a single strip, including its outer bend.
        extended = {}
        for name, line in ride.extended_routes():
            limits = (
                {}
                if name == "walk"
                else {"width": RIDER_WIDTH_M, "height": CLEARANCE_M}
            )
            extended[name] = _bank_link(
                world,
                line,
                materials,
                None,
                ride=ride if name in ("bypass", "through") else None,
                **limits,
            )
        report["extended_routes"] = extended
        if ride.side_walks:
            report["side_walks"] = [
                _bank_link(world, line, materials, None) for line in ride.side_walks
            ]
    return report


def bank_turn_review(world, turn, flight, materials):
    """Follow the fitted run and both approaches on the emitted bank."""
    return {
        "run_m": round(turn.run.length, 4),
        "stairs": _profile(world, turn.run, materials),
        "approaches": [
            _bank_link(world, axis, materials, port.elevation)
            for axis, port in zip((turn.link, turn.exit), flight.ports, strict=True)
        ],
    }


def river_walk_review(world, deck, materials):
    """Include the two oblique top treads where they complete the deck strip."""
    strip = deck.source.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat")
    groups = list(_faces(world, materials, strip))
    level = np.concatenate(groups) if groups else np.empty((0, 3, 3))
    level = level[np.max(abs(level[:, :, 2] - deck.elevation), axis=1) <= _TOL]
    panels = shapely.polygons(level[:, :, :2])
    keep = shapely.area(shapely.intersection(panels, strip)) > 1e-10
    panels = panels[keep]
    heights = level[keep, 0, 2]
    return {
        "length_m": round(deck.source.length, 4),
        "uncovered_m2": round(strip.difference(shapely.union_all(panels)).area, 7),
        "obstructions": _obstructions(world, (), strip, panels, heights)
        if len(panels)
        else None,
        "approaches": [
            _bank_link(world, axis, materials, stair.ports[0].elevation)
            for axis, stair in zip(deck.river_approaches, deck.stairs, strict=True)
        ],
        "stairs": [
            _profile(
                world,
                shapely.LineString([port.point for port in stair.ports]),
                materials,
                suspended_floor=stair.ports[0].elevation,
            )
            for stair in deck.stairs
        ],
    }


def platform_stair_profile(world, access, materials):
    """Include the receiving walk and the first riser of a suspended stair."""
    bottom, top = access.flight.ports
    direction = np.subtract(top.point, bottom.point)
    direction /= np.linalg.norm(direction)
    start = bottom.point - direction * GROUND_LANDING_M
    axis = shapely.LineString([start, top.point])
    apron = shapely.LineString([start, bottom.point]).buffer(
        PASSAGE_WIDTH_M, cap_style="flat"
    )
    return _profile(world, axis, materials, lower=(bottom.elevation, apron))


def _profile(world, axis, materials, *, lower=None, suspended_floor=None):
    strip = axis.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat")
    groups = list(_faces(world, materials, strip.buffer(PASSAGE_WIDTH_M)))
    if not groups:
        return {"status": "no stair surface"}
    faces = np.concatenate(groups)
    flat = np.ptp(faces[:, :, 2], axis=1) < _TOL
    tops = faces[flat]
    if suspended_floor is not None:
        # A separate level may run beneath a suspended flight. Keep all
        # approach faces for the independent port and riser measurements.
        tops = tops[tops[:, 0, 2] >= suspended_floor - _TOL]
    panels = shapely.polygons(tops[:, :, :2])
    if lower is not None:
        # Ground pavement may continue underneath a suspended flight. Only
        # its approach to the toe belongs to the climbing route. Check the
        # actual wall at that seam, and keep every higher panel in the test.
        level, apron = lower
        base = np.abs(tops[:, 0, 2] - level) <= _TOL
        panels[base] = shapely.intersection(panels[base], apron)
    active = shapely.area(shapely.intersection(panels, strip)) > 1e-10
    tops, panels = tops[active], panels[active]
    if not shapely.union_all(panels).buffer(_TOL).covers(strip):
        return {"status": "missing level tread coverage"}
    heights = np.round(tops[:, 0, 2], 6)
    levels = np.unique(heights)
    if len(levels) < 2:
        return {"status": "no risers"}
    intervals = []
    for z in levels:
        tread = shapely.union_all(panels[heights == z])
        section = tread.intersection(axis)
        if section.length < _TOL:
            return {"status": "ambiguous tread coverage"}
        distances = shapely.line_locate_point(
            axis, shapely.points(shapely.get_coordinates(section))
        )
        start, stop = distances.min(), distances.max()
        band = substring(axis, start, stop).buffer(
            PASSAGE_WIDTH_M / 2, cap_style="flat"
        )
        if not tread.buffer(_TOL).covers(band):
            return {"status": "incomplete tread width"}
        intervals.append((start, stop, z))
    starts, ends, z = np.array(sorted(intervals)).T
    if np.any(abs(ends[:-1] - starts[1:]) > _TOL) or not (
        np.all(np.diff(z) > 0) or np.all(np.diff(z) < 0)
    ):
        return {"status": "overlapping or reversing treads"}
    rises = abs(np.diff(z))
    going = ends[1:-1] - starts[1:-1]
    rest = np.flatnonzero(going >= GROUND_LANDING_M - _TOL) + 1
    flights = np.diff(np.r_[0, rest, len(rises)])
    report = {
        **_port_profiles(faces, axis, z[[0, -1]]),
        "risers": len(rises),
        "flights": flights.tolist(),
        "max_rise_m": round(float(rises.max()), 4),
    }
    walls = faces[~flat]
    for i, distance in enumerate(ends[:-1]):
        if not _closed_riser(walls, axis, distance, *sorted(z[i : i + 2])):
            return report | {
                "status": "open riser",
                "station_m": round(float(distance), 3),
            }
    if (
        rises.max() > 0.20 + _TOL
        or rises.min() < 0.10 - _TOL
        or np.any(going < 0.27 - _TOL)
    ):
        return report | {"status": "invalid step dimensions"}
    if flights.max() > GROUND_FLIGHT_LIMIT:
        return report | {"status": "missing rest landing"}
    report["obstructions"] = _obstructions(world, materials, strip, panels, heights)
    return report | {"status": "treads and risers verified"}
