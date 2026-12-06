"""Joint deck profiles and terrain for bridges with adjacent approaches."""

from dataclasses import dataclass
from time import monotonic

import clarabel
import numpy as np
import shapely
from scipy.sparse import block_diag, coo_matrix, csc_matrix, diags, vstack

from outshine.contracts import Mesh

from .bridge_junctions import BridgeJunction, patch_mesh
from .heights import (
    _face_gradients,
    _gradient_matrix,
    _gradient_weights,
    solve_profile_heights,
)
from .road_bridge_terrain import (
    BRIDGEHEAD_CROSSFALL,
    BRIDGEHEAD_GRADE_M,
    BRIDGEHEAD_SOIL_GRADE,
    CONTACT_TOLERANCE_M,
)

TERRAIN_BLEND_M = 2 * BRIDGEHEAD_GRADE_M
BACK_BLEND_M = TERRAIN_BLEND_M / 3
BRIDGEHEAD_TIME_LIMIT_S = 10.0


@dataclass(frozen=True, slots=True)
class Bridgehead:
    deck: int
    edge: shapely.Geometry
    footprint: shapely.Geometry
    road: shapely.Geometry
    breakline: shapely.Geometry
    frame: np.ndarray
    center: np.ndarray
    across: np.ndarray
    stations: np.ndarray
    deck_nodes: np.ndarray


def _bridgehead(index, surface, edge, extension, grade):
    ends = shapely.get_coordinates(edge)
    center = ends.mean(axis=0)
    width = edge.length
    across = (ends[1] - ends[0]) / width
    forward = np.diff(shapely.get_coordinates(extension)[-2:], axis=0)[0]
    forward /= np.linalg.norm(forward)
    frame = np.stack((forward, across))
    shoulder = 1.5 * width

    def region(start, half_width, stop):
        rectangle = shapely.box(start, -half_width, stop, half_width)
        return shapely.Polygon(center + shapely.get_coordinates(rectangle) @ frame)

    xy = surface.vertices[:, :2] - center
    lateral = xy @ across
    normal = across[::-1] * [-1, 1]
    nodes = np.flatnonzero(abs(xy @ normal) <= 3e-6)
    nodes = nodes[np.argsort(lateral[nodes])]
    stations = lateral[nodes]
    half = width / 2
    start = np.searchsorted(stations, -half + 3e-6, side="right") - 1
    end = np.searchsorted(stations, half - 3e-6)
    nodes, stations = nodes[start : end + 1], stations[start : end + 1]
    if start < 0 or len(stations) < 2 or stations[-1] < half - 3e-6:
        raise ValueError("deck bridgehead tie outside its surface")
    if np.any(np.diff(stations) <= 1e-9):
        raise ValueError("invalid deck bridgehead tie")
    interior = stations[(stations > -half + 3e-6) & (stations < half - 3e-6)]
    line = shapely.LineString(
        center + np.r_[-shoulder, -half, interior, half, shoulder][:, None] * across
    )
    return Bridgehead(
        index,
        edge,
        region(-BACK_BLEND_M, shoulder, TERRAIN_BLEND_M),
        region(-0.001, width / 2, BRIDGEHEAD_GRADE_M),
        line,
        frame / np.array([grade, BRIDGEHEAD_CROSSFALL])[:, None],
        center,
        across,
        stations,
        nodes,
    )


def _groups(heads):
    tree = shapely.STRtree([head.footprint for head in heads])
    pending = set(range(len(heads)))
    for seed in range(len(heads)):
        if seed not in pending:
            continue
        pending.remove(seed)
        remaining, group = [seed], []
        while remaining:
            head = heads[remaining.pop()]
            group.append(head)
            for index in tree.query(head.footprint, "intersects"):
                if index in pending:
                    pending.remove(index)
                    remaining.append(index)
        yield group


@dataclass(frozen=True, slots=True)
class _TerrainProblem:
    footprint: shapely.Geometry
    mesh: Mesh
    boundary: np.ndarray
    faces: np.ndarray
    frames: np.ndarray
    weights: np.ndarray

    def constraints(self):
        xy, count = self.mesh.vertices[:, :2], len(self.mesh.vertices)
        gradients = _gradient_weights(xy, self.faces)
        oriented = np.einsum("fki,fij->fkj", self.frames, gradients)
        coeff = np.concatenate((np.zeros((len(self.faces), 1, 3)), -oriented), axis=1)
        grades = _gradient_matrix(self.faces, coeff, count)[:, :count]
        bounds = np.c_[np.ones(len(self.faces)), np.zeros((len(self.faces), 2))].ravel()
        pins = csc_matrix(
            (
                np.ones(len(self.boundary)),
                (np.arange(len(self.boundary)), self.boundary),
            ),
            shape=(len(self.boundary), count),
        )
        cones = [clarabel.SecondOrderConeT(3) for _ in self.faces]
        cones.append(clarabel.ZeroConeT(len(self.boundary)))
        return (
            vstack((grades, pins), format="csc"),
            np.r_[bounds, self.mesh.vertices[self.boundary, 2]],
            cones,
        )

    def validate(self, heights):
        gradient = _face_gradients(self.mesh.vertices[:, :2], self.faces, heights)
        oriented = np.einsum("fki,fi->fk", self.frames, gradient)
        original = self.mesh.vertices[self.boundary, 2]
        return (
            np.linalg.norm(oriented, axis=1).max() <= 1.0 + 1e-7
            and abs(heights[self.boundary] - original).max() <= 1e-7
        )


def _terrain_problem(group, ground, protected):
    footprint = shapely.union_all([head.footprint for head in group])
    if footprint.intersection(protected).area > 1e-7:
        return None
    lattice_origin = min(
        (head.center for head in group), key=lambda point: tuple(point)
    )
    mesh = patch_mesh(
        footprint,
        ground.height,
        lattice_origin,
        1.25,
        breaks=tuple(head.breakline for head in group),
    )
    xy, triangles = mesh.vertices[:, :2], mesh.triangles
    points = shapely.points(xy)
    panels = shapely.polygons(xy[triangles])
    lanes = np.array([shapely.intersects(panels, head.road) for head in group])
    owners, lane_faces = np.nonzero(lanes)
    soil_faces = np.flatnonzero(~lanes.any(axis=0))
    soil_frame = np.eye(2) / BRIDGEHEAD_SOIL_GRADE
    frames = np.concatenate(
        (
            np.repeat(soil_frame[None], len(soil_faces), axis=0),
            np.asarray([head.frame for head in group])[owners],
        )
    )
    boundary = np.flatnonzero(
        shapely.dwithin(points, footprint.boundary, CONTACT_TOLERANCE_M)
    )
    weights = np.bincount(
        triangles.ravel(), np.repeat(shapely.area(panels) / 3, 3), minlength=len(xy)
    )
    return _TerrainProblem(
        footprint,
        mesh,
        boundary,
        triangles[np.r_[soil_faces, lane_faces]],
        frames,
        weights,
    )


def _contacts(group, terrain, deck_offsets, terrain_offset):
    xy = terrain.mesh.vertices[:, :2]
    points = shapely.points(xy)
    for head in group:
        ties = np.flatnonzero(shapely.dwithin(points, head.edge, CONTACT_TOLERANCE_M))
        if len(ties) < 2:
            raise ValueError("missing terrain bridgehead tie")
        stations = (xy[ties] - head.center) @ head.across
        s = head.stations
        interval = np.clip(np.searchsorted(s, stations) - 1, 0, len(s) - 2)
        mix = np.clip((stations - s[interval]) / (s[interval + 1] - s[interval]), 0, 1)
        deck = deck_offsets[head.deck] + head.deck_nodes
        yield np.column_stack(
            (terrain_offset + ties, deck[interval], deck[interval + 1], mix)
        )


def _solve(blocks, links, validation, seed, deadline, optimize):
    terrain, left, right, mix = links.T
    count = len(links)
    columns = np.r_[terrain, left, right].astype(int)
    matrix = block_diag([block[2] for block in blocks], format="csc")
    joins = coo_matrix(
        (np.r_[np.ones(count), mix - 1, -mix], (np.tile(np.arange(count), 3), columns)),
        shape=(count, matrix.shape[1]),
    ).tocsc()
    bounds = np.r_[np.concatenate([block[3] for block in blocks]), np.zeros(count)]
    cones = [cone for block in blocks for cone in block[4]]
    cones.append(clarabel.ZeroConeT(count))
    offsets = np.cumsum([len(block[1]) for block in blocks[:-1]])

    def valid(heights):
        return abs(joins @ heights).max() <= 1e-7 and all(
            check(z)
            for check, z in zip(validation, np.split(heights, offsets), strict=True)
        )

    objective = None
    if optimize:
        cost = block_diag([block[0] for block in blocks], format="csc")
        linear = np.concatenate([block[1] for block in blocks])
        objective = (cost, linear)
    heights = solve_profile_heights(
        vstack((matrix, joins), format="csc"),
        bounds,
        cones,
        np.concatenate(seed),
        valid,
        deadline,
        objective,
    )
    return None if heights is None else np.split(heights, offsets)


def _at_heights(surface, heights):
    return Mesh(np.c_[surface.vertices[:, :2], heights], surface.triangles)


def fit_coupled_bridgeheads(bridges, ground, protected):
    deadline = monotonic() + BRIDGEHEAD_TIME_LIMIT_S
    heads, blocks, validation, seed = [], [], [], []
    for index, (problem, anchors, extensions, grade) in enumerate(bridges):
        for edge, extension in zip(anchors, extensions, strict=True):
            heads.append(_bridgehead(index, problem.surface, edge, extension, grade))
        adjustment = grade * TERRAIN_BLEND_M
        blocks.append(
            (problem.objective, problem.linear, *problem.constraints(adjustment))
        )
        seed.append(problem.surface.vertices[:, 2])
        validation.append(lambda z, p=problem, delta=adjustment: p.validate(z, delta))
    groups = tuple(_groups(heads))
    if not groups or (
        len(bridges) > 1
        and not any(len({head.deck for head in group}) > 1 for group in groups)
    ):
        return None
    offsets = np.r_[0, np.cumsum([len(block[1]) for block in blocks])]
    end = offsets[-1]
    ground_problems, links = [], []
    for group in groups:
        terrain = _terrain_problem(group, ground, protected)
        if terrain is None:
            return None
        z = terrain.mesh.vertices[:, 2]
        links.extend(_contacts(group, terrain, offsets, end))
        end += len(z)
        ground_problems.append(terrain)
        blocks.append(
            (diags(terrain.weights), -terrain.weights * z, *terrain.constraints())
        )
        seed.append(z)
        validation.append(terrain.validate)
    heights = _solve(
        blocks,
        np.concatenate(links),
        validation,
        seed,
        deadline,
        getattr(ground.source, "optimize_bridge_surfaces", True),
    )
    if heights is None:
        return None
    decks = tuple(
        _at_heights(bridge[0].surface, z) for bridge, z in zip(bridges, heights)
    )
    aprons = tuple(
        BridgeJunction(problem.footprint, _at_heights(problem.mesh, z))
        for problem, z in zip(ground_problems, heights[len(bridges) :], strict=True)
    )
    return decks, aprons
