"""Fitted terrain and water contacts available to scene consumers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from shapely.geometry.base import BaseGeometry

    from outshine.architecture.transport.stair_landings import LandingPiece
    from outshine.contracts import Mesh
    from outshine.terrain.bank_cover import GrassBank
    from outshine.water.shore_grade import ShoreGrade


@dataclass(frozen=True, slots=True)
class SuspendedRouteDeck:
    material: str
    faces: slice
    footprint: BaseGeometry
    soffit_m: float
    ground_contacts: tuple[BaseGeometry, ...]


@dataclass(slots=True)
class SupportProducts:
    shore: ShoreGrade | None = None
    terrain_lattice: np.ndarray | None = None
    transport_openings: BaseGeometry | None = None
    suspended_route_decks: tuple[SuspendedRouteDeck, ...] = ()
    raised_pavement_faces: dict[str, slice] = field(default_factory=dict)
    ground_pavement_faces: dict[str, tuple[slice, ...]] = field(default_factory=dict)
    rail_walk_contacts: tuple[Mesh, ...] = ()
    rail_walk_guides: tuple[BaseGeometry, ...] = ()
    bank_boundary: tuple = ()
    trail_litter_edges: BaseGeometry | None = None
    trail_shoulders: object | None = None
    # Exposed path area for continuous shoulder material sampling.
    trail_footprint: BaseGeometry | None = None
    paired_trails: tuple = ()
    forest_road_contacts: object | None = None
    open_shoulder_edges: BaseGeometry | None = None
    natural_pavement_edges: BaseGeometry | None = None
    concrete_panels: list[LandingPiece] = field(default_factory=list)
    walk_terrain_edges: BaseGeometry | None = None
    mineral_trail_edges: BaseGeometry | None = None
    dirt_road_edges: BaseGeometry | None = None
    road_footprint: BaseGeometry | None = None
    native_tracks: object | None = None
    sandy_tracks: object | None = None
    salt_tracks: object | None = None
    native_footpaths: object | None = None
    meadow_woodland_edges: BaseGeometry | None = None
    grass_bank: GrassBank | None = None
