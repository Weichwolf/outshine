"""Rehearse one hall extension on a separate building and terrain revision."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.bridges import cap_mesh
from outshine.architecture.transport.stairs import draw_suspended_stair
from outshine.architecture.transport.tunnel_lighting import TunnelLuminaire
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.terrain.ground_surface import project_triangles

from .building_passages import BuildingPassage
from .enclosure_contacts import retained_walk_clearance, verified_enclosure
from .hall_concourses import HallConcourse
from .hall_enclosure import draw_enclosure, passage_lights, shaft_sides
from .hall_routes import HallRoute
from .platform_underpass import HEADROOM_M, MARGIN_M
from .station_contacts import (
    transfer_obstructions,
    verified_flight_contacts,
    verified_walk_finish,
)
from .station_earthworks import EarthworkFaces, excavate
from .station_landings import replace_paving, seat_transfer
from .surface_platforms import SurfacePlatform


@dataclass(frozen=True, slots=True, eq=False)
class Rehearsal:
    meshes: MeshBuffers
    platform: SurfacePlatform
    obstructions: tuple[str, ...]
    hall: HallConcourse
    route: HallRoute
    luminaires: tuple[TunnelLuminaire, ...]


def draw_transfer(transfer, floor):
    stair = transfer.stair
    draft = MeshBuffers()
    add_polygon_cap(
        draft, "station terrazzo", floor, lambda xy: stair.ports[0].elevation
    )
    draw_suspended_stair(draft, stair, MARGIN_M)
    draft.pack()
    return draft


@dataclass(frozen=True, slots=True, eq=False)
class HallDraft:
    hall: HallConcourse
    route: HallRoute
    forms: tuple
    earthworks: tuple[EarthworkFaces, ...]

    @classmethod
    def prepare(cls, hall, route, forms, earthworks):
        """Rebuild every affected envelope before frontages or walls are drawn."""
        transfer = route.transfers[-1].transfer
        if transfer is None:
            raise ValueError("No proposed transfer")
        edits = {id(item.owner): item for item in transfer.openings}
        corridor = shapely.union_all(
            [transfer.floor, transfer.stair.footprint, transfer.landing], grid_size=1e-6
        )
        revised = []
        for form in forms:
            opening = edits.pop(id(form), None)
            if opening is not None:
                foundation = form.foundation
                if foundation is not None:
                    foundation = replace(foundation, sole_m=opening.sole)
                passage = BuildingPassage(
                    transfer.approach,
                    corridor,
                    {},
                    transfer.stair.ports[0].elevation,
                    opening.soffit,
                    vault=False,
                )
                form = replace(
                    form,
                    foundation=foundation,
                    passages=(*form.passages, passage),
                    corridor=opening.corridor,
                    piers=opening.piers,
                    soffit=opening.soffit,
                )
            revised.append(form)
        if edits:
            raise ValueError("Opening belongs to a different building revision")
        return cls(hall, route, tuple(revised), earthworks)

    def rehearse(self, meshes, ground_faces):
        """Use a packed replay drawn with these forms. Never publish its indices."""
        if any(not isinstance(v, np.ndarray) for v, _ in meshes.values()):
            raise ValueError("The station replay must be packed")
        if "paving" in meshes.surface_blends:
            return None
        hall = self.hall
        transfer = self.route.transfers[-1].transfer
        stair = transfer.stair
        seat = seat_transfer(
            self.route, meshes.get("paving"), ground_faces.get("paving", ())
        )
        if seat is None:
            return None
        platform, ids, pavement = seat
        paving = replace_paving(meshes["paving"][1], ids, pavement)
        if paving is None:
            return None
        cuts = []
        for area, height in (
            (transfer.floor, HEADROOM_M),
            (stair.footprint, HEADROOM_M + stair.ports[-1].elevation - hall.elevation),
        ):
            v, f = cap_mesh(
                area, lambda xy: np.full(len(xy), hall.elevation - MARGIN_M)
            )
            cuts.append(ClearanceCut(v[f], height + MARGIN_M))
        records = [
            item
            for item in self.earthworks
            if item.rim is None
            or item.rim is hall.footprint
            or item.rim is self.route.platform.footprint
        ]
        candidate = excavate(meshes, records, cuts)
        candidate["paving"] = paving
        floor = transfer.floor.difference(hall.footprint)
        draft = draw_transfer(transfer, floor)
        v, f = draft["station terrazzo"]
        panels = v[f]
        flat = panels[np.ptp(panels[:, :, 2], axis=1) == 0]
        trial = self.route.transfers[-1]
        if (
            trial.extensions_mm
            and not trial.profile_failure
            and not verified_walk_finish(candidate, ground_faces, stair, flat)
        ):
            return None
        sides = shaft_sides(stair, self.route.platform, pavement)
        if sides is None:
            return None
        lights = passage_lights(transfer.approach, floor, hall.elevation + HEADROOM_M)
        enclosure = draw_enclosure(transfer, floor, hall, sides, pavement, lights)
        if enclosure is None or not verified_enclosure(
            enclosure,
            floor,
            hall.elevation + HEADROOM_M,
            stair,
            sides,
            self.route.platform,
            lights,
        ):
            return None
        if not retained_walk_clearance(enclosure, meshes, ground_faces):
            return None
        for name, (v, f) in enclosure.items():
            candidate.add(name, v, f)
        candidate.pack()
        blocked = transfer_obstructions(
            candidate, flat, HEADROOM_M, footprint=transfer.floor.union(stair.footprint)
        )
        v, f = pavement
        cells = v[f]
        parts, owners = shapely.get_parts(
            shapely.intersection(shapely.polygons(cells[:, :, :2]), transfer.landing),
            return_index=True,
        )
        if not shapely.union_all(parts).buffer(1e-6).covers(transfer.landing):
            return None
        v, f = project_triangles(parts, cells[owners])
        upper = transfer_obstructions(
            candidate, v[f], HEADROOM_M, footprint=transfer.landing
        )
        for name, (v, f) in draft.items():
            candidate.add(name, v, f)
        candidate.pack()
        if not verified_flight_contacts(candidate, stair):
            return None
        return Rehearsal(
            candidate,
            platform,
            tuple(sorted(set(blocked + upper))),
            hall,
            self.route,
            lights,
        )
