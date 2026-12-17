"""Directed travel over observed edges and verified ground ramp exits."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import indexed_surface_elevations

from .grade_constraints import ROAD_CROSSFALL_LIMIT
from .ground_turn_clearance import lane_turns
from .road_grades import GRADE_LIMITS, GRADE_TOLERANCE
from .route_tiles import geography
from .service_maneuver import (
    HALF_TRACK_M,
    WHEELBASE_M,
    ServiceManeuver,
)


@dataclass(frozen=True, slots=True)
class MotorTurn:
    path: ServiceManeuver
    wheel_heights: np.ndarray


def _supported(path, ground, grade, clear):
    vertices, faces = ground
    swept = shapely.union_all(path.envelope())
    local = faces[scan_window_faces(vertices, faces, swept.bounds)]
    triangles = shapely.polygons(vertices[local, :2])
    if not shapely.union_all(triangles).covers(swept):
        return None
    wheels = path.wheels()
    height = indexed_surface_elevations((vertices, local))
    z = height(wheels.reshape(-1, 2)).reshape(len(wheels), 2, 2)
    if not np.isfinite(z).all():
        return None
    if np.any(abs(z[:, 1] - z[:, 0]) > WHEELBASE_M * (grade + GRADE_TOLERANCE)):
        return None
    if np.any(
        abs(z[:, :, 1] - z[:, :, 0])
        > 2 * HALF_TRACK_M * (ROAD_CROSSFALL_LIMIT + GRADE_TOLERANCE)
    ):
        return None
    run = np.linalg.norm(np.diff(wheels, axis=0), axis=-1)
    if np.any(abs(np.diff(z, axis=0)) > run * (grade + GRADE_TOLERANCE)):
        return None
    if not clear(vertices[local], swept):
        return None
    return MotorTurn(path, z)


def _fit(start, pivot, end, offsets, ground, grade, clear):
    approach = np.linalg.norm(pivot - start)
    departure = np.linalg.norm(end - pivot)
    if min(approach, departure) <= CONTACT_TOLERANCE_M:
        return None
    forward = (pivot - start) / approach
    outward = (end - pivot) / departure
    if forward @ outward <= 0:
        return None
    # A forward merge uses the adjoining side of both carriageways.
    side = np.sign(forward[0] * outward[1] - forward[1] * outward[0])
    for turn in lane_turns(
        pivot, (-forward, approach), (outward, departure), side * np.asarray(offsets)
    ):
        arc = ServiceManeuver(turn.centres[:-1], turn.directions[:-1], turn.radius_m)
        if len(arc.centres) < 2:
            continue
        if result := _supported(arc, ground, grade, clear):
            return result
    return None


class MotorRoutes:
    """Keep observed incidence intact. A fitted turn enters a directed edge mid-way."""

    def __init__(self, graph, project, courses, ground, clear):
        self.outgoing = defaultdict(list)
        self.turns = {}
        for edge in graph.connections("motor"):
            self.outgoing[edge[0]].append(edge)
        exits = [c.exit_contact for c in courses if c.exit_contact is not None]
        if not exits:
            return
        self._connect(graph, project, exits, ground, clear)

    def successors(self, edge):
        if edge not in self.outgoing.get(edge[0], ()):
            return ()
        if edge in self.turns:
            return (self.turns[edge][0],)
        return tuple(self.outgoing.get(edge[1], ()))

    def _connect(self, graph, project, exits, ground, clear):
        index = shapely.STRtree([exit.tip for exit in exits])
        targets = shapely.STRtree([exit.junction for exit in exits])
        entries, streets = defaultdict(list), defaultdict(list)
        for path in graph.bridge_road_paths:
            attrs = path.attributes
            if "motor" not in attrs.public_modes or attrs.kind not in GRADE_LIMITS:
                continue
            ramp = dict(attrs.tags).get("ramp") in (1, "1", "yes", "true")
            xy = project(*np.array([geography(n.point) for n in path.nodes]).T)
            for sign in attrs.directions:
                nodes = path.nodes[::sign]
                points = xy[::sign]
                if ramp:
                    tip = nodes[-1]
                    if (
                        tip.cut is not None
                        or self.outgoing.get(tip)
                        or nodes[-2:] not in self.outgoing.get(nodes[-2], ())
                    ):
                        continue
                    for i in index.query(
                        shapely.Point(points[-1]), "dwithin", CONTACT_TOLERANCE_M
                    ):
                        if tip.domain == exits[i].domain:
                            entries[i].append(
                                (nodes[-2:], points[-2], GRADE_LIMITS[attrs.kind])
                            )
                    continue
                segments = shapely.linestrings(
                    np.stack((points[:-1], points[1:]), axis=1)
                )
                rows, ids = targets.query(segments, "dwithin", CONTACT_TOLERANCE_M)
                for row, i in zip(rows, ids):
                    if attrs.domain != exits[i].domain or nodes[
                        row : row + 2
                    ] not in self.outgoing.get(nodes[row], ()):
                        continue
                    overlap = segments[row].intersection(
                        exits[i].street.buffer(CONTACT_TOLERANCE_M)
                    )
                    if overlap.length > WHEELBASE_M:
                        streets[i].append(
                            (
                                nodes[row : row + 2],
                                points[row + 1],
                                GRADE_LIMITS[attrs.kind],
                            )
                        )
        for i, incoming in entries.items():
            if len(incoming) != 1:
                continue
            entry, start, grade = incoming[0]
            pivot = np.array(exits[i].junction.coords[0])
            turns = {}
            for edge, end, limit in streets[i]:
                if turn := _fit(
                    start,
                    pivot,
                    end,
                    exits[i].lane_offsets,
                    ground,
                    min(grade, limit),
                    clear,
                ):
                    turns[edge] = turn
            if len(turns) == 1:
                self.turns[entry] = turns.popitem()
