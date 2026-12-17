"""Seat closed sides and keep the mouths of a raised walk open."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import vertical_faces
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.wall_ground import WallGround

from .passage_approaches import passage_retaining_contacts
from .retaining_contacts import retaining_ground_contacts, split_retaining_edges

Profile = tuple[np.ndarray, np.ndarray]


@dataclass(frozen=True, slots=True)
class PassageEdges:
    fascia: Profile
    retaining: Profile
    abutments: Profile


def draw_passage_edges(meshes, edges):
    vertical_faces(meshes, "bridge metal", *edges.fascia)
    vertical_faces(meshes, "retaining wall", *edges.retaining)
    vertical_faces(meshes, "retaining wall", *edges.abutments)


def passage_edges(plan, deck, ground):
    walls = passage_retaining_contacts(plan, ground)
    if walls is None:
        return None
    rim, seat = walls
    # Split both linear profiles at the same stations.
    mouths = deck.opening.buffer(CONTACT_TOLERANCE_M)
    strips = split_retaining_edges(
        np.dstack((rim, seat)), shapely.STRtree([mouths.boundary])
    )
    opened = shapely.contains_xy(mouths, *strips[:, :, :2].mean(axis=1).T)
    trim = strips[opened, :, :3]
    fascia = trim, trim[:, :, 2] - deck.thickness_m
    solid = strips[~opened]
    retaining = solid[:, :, :3], solid[:, :, 3]

    walks = (plan, *plan.side_returns)
    area = shapely.union_all([walk.footprint for walk in walks], grid_size=1e-7)
    # The exposed face points inward into the opening, including around islands.
    ring = shapely.orient_polygons(deck.opening, exterior_cw=True).boundary
    inside = ring.difference(area.boundary.buffer(CONTACT_TOLERANCE_M))
    segments = shapely.get_segments(shapely.get_parts(inside))
    xy = shapely.get_coordinates(segments).reshape(-1, 2, 2)
    edges = np.zeros((*xy.shape[:2], 3))
    edges[:, :, :2] = xy
    surface = WallGround.from_triangles(
        np.concatenate([walk.floor.vertices[walk.floor.triangles] for walk in walks])
    )
    edges = split_retaining_edges(edges, surface.index)
    edges[:, :, 2] = (
        surface.heights(edges[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
        - deck.thickness_m
    )
    if not np.isfinite(edges).all():
        return None
    index = shapely.STRtree(shapely.polygons(ground.vertices[ground.triangles, :2]))
    contacts = retaining_ground_contacts(edges, ground, index)
    if contacts is None:
        return None
    return PassageEdges(fascia, retaining, contacts)
