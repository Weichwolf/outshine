"""Fitted terrain and water contacts available to scene consumers."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from shapely.geometry.base import BaseGeometry

    from outshine.architecture.transport.ground_lane_markings import TrafficCourse
    from outshine.architecture.transport.rail_finish import EmbeddedRailHeads
    from outshine.architecture.transport.stair_landings import LandingPiece
    from outshine.contracts import Mesh
    from outshine.terrain.bank_cover import GrassBank
    from outshine.water.shore_grade import ShoreGrade


@dataclass(frozen=True, slots=True)
class DeckFaces:
    """Ranges of emitted travel surfaces belonging to one fitted deck."""

    layer: int
    footprint: BaseGeometry
    faces: dict[str, slice]

    @staticmethod
    def starts(meshes):
        from .ground_surface import ROUTE_MATERIALS

        return {
            name: len(meshes.get(name, ((), ()))[1])
            for name in (
                *ROUTE_MATERIALS,
                "station terrazzo",
                "rail head",
                "rail ballast",
                "tram slab",
                "tram flangeway",
            )
        }

    @classmethod
    def record(cls, records, meshes, starts, layer, footprint):
        faces = {
            name: slice(start, stop)
            for name, start in starts.items()
            if (stop := len(meshes.get(name, ((), ()))[1])) > start
        }
        if faces:
            records.append(cls(layer, footprint, faces))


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
    tram_road_panels: tuple[BaseGeometry, ...] = ()
    embedded_rails: EmbeddedRailHeads | None = None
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
    traffic_courses: list[TrafficCourse] = field(default_factory=list)
    native_tracks: object | None = None
    sandy_tracks: object | None = None
    salt_tracks: object | None = None
    native_footpaths: object | None = None
    meadow_woodland_edges: BaseGeometry | None = None
    grass_bank: GrassBank | None = None
    deck_faces: list[DeckFaces] = field(default_factory=list)

    def move_raised_faces_first(self, material):
        """Match the stable partition used when publishing edited ground grades."""
        ground = self.ground_pavement_faces[material]

        def moved(section):
            count = sum(
                part.stop - part.start for part in ground if part.stop <= section.start
            )
            return slice(section.start - count, section.stop - count)

        for deck in self.deck_faces:
            if material in deck.faces:
                deck.faces[material] = moved(deck.faces[material])
        self.suspended_route_decks = tuple(
            replace(deck, faces=moved(deck.faces))
            if deck.material == material
            else deck
            for deck in self.suspended_route_decks
        )
