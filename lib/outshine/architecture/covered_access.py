"""Fit covered routes and the building volumes sharing their openings."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import shapely

from .buildings.covered_bridge_walks import (
    ROOF_DEPTH_M,
    CoveredBridgeWalk,
    seat_bridge_walks,
)
from .buildings.hall_concourses import HallConcourse, connect_hall, hall_concourse
from .site_plan import HallRejection

if TYPE_CHECKING:
    from .building_sites import BuildingSites
    from .buildings.building_envelope import BuildingVolume
    from .buildings.building_form import BuildingForm
    from .buildings.building_passages import BuildingPassage


@dataclass(frozen=True, slots=True, eq=False)
class PassagePlan:
    """One revision of the openings, walks and occupied space at a site."""

    forms: tuple[BuildingForm, ...] = ()
    walks: tuple[BuildingPassage, ...] = ()
    bridges: tuple[CoveredBridgeWalk, ...] = ()
    towers: tuple[BuildingVolume, ...] = ()
    halls: tuple[HallConcourse, ...] = ()
    rejections: tuple[HallRejection, ...] = ()
    volumes: tuple[BuildingVolume, ...] = field(init=False)

    def __post_init__(self):
        # A new opening can split a pier. Rebuild from owners, preserving
        # even independent volumes that happen to have identical geometry.
        occupied = tuple(v for f in self.forms for v in f.volumes(f.top))
        object.__setattr__(self, "volumes", occupied + self.towers)

    @classmethod
    def from_sites(cls, sites: BuildingSites) -> PassagePlan:
        return cls(
            sites.forms,
            tuple(sites.covered_walks),
            tuple(sites.bridge_walks),
            tuple(v for tower in sites.towers.values() for v in tower.volumes()),
        )

    @property
    def has_paired_walks(self):
        return any(len(w.ground_branches) == 2 for w in self.walks)

    def hall_rims(self):
        """Let the fitted building walls retain the ground along covered edges."""
        rims = {}
        for hall in self.halls:
            opening = self.walks[hall.walk_index] if hall.walk_index is not None else None
            for form in self.forms:
                if not any(p is opening or p is hall.link for p in form.passages):
                    continue
                sole = form.foundation.sole_m if form.foundation else form.bottom
                if sole > hall.elevation or form.soffit < hall.ceiling:
                    continue
                for pier in form.piers:
                    rims.setdefault(id(hall), []).append((pier.boundary, hall.heights))
        return rims

    def reject_hall(self, failure: HallRejection) -> PassagePlan:
        """Remove one alternative from the original plan before replay."""
        index = failure.walk_index
        if not 0 <= index < len(self.walks) or len(self.walks[index].ground_branches) != 2:
            raise ValueError("Hall rejection requires an original paired walk")
        # Each attempted corridor is finite and a bare hall is the last choice.
        if any(
            r.walk_index == index and (r.corridor is None or r.corridor == failure.corridor)
            for r in self.rejections
        ):
            raise RuntimeError("Repeated a rejected hall fit")
        return replace(self, rejections=(*self.rejections, failure))

    def fit_halls(self, pairs, transport, stairs, obstacles, extent) -> PassagePlan:
        """Keep prior fits reserved while trying each paired stair landing."""
        plan = self
        for hall, pair in pairs:
            index = next((i for i, walk in enumerate(plan.walks) if walk is hall), None)
            if index is None:
                continue
            prior = [r for r in self.rejections if r.walk_index == index]
            if any(trial.corridor is None for trial in prior):
                continue
            host = next(
                (f for f in plan.forms if any(p is hall for p in f.passages)), None
            )
            if host is None or not all(
                any(s is flight for s in stairs) for flight in pair
            ):
                continue
            reserved = shapely.union_all(
                [
                    *obstacles,
                    *(floor.footprint for floor in plan.halls),
                    *(
                        s.footprint
                        for s in stairs
                        if all(s is not flight for flight in pair)
                    ),
                ]
            )
            neighbours = [f for f in plan.forms if f is not host]
            blocked = shapely.union_all([reserved, *(f.polygon for f in neighbours)])
            candidate = hall_concourse(transport, host, hall, pair, blocked)
            if candidate is None:
                continue
            floor, opening, changes = connect_hall(
                transport, *candidate, neighbours, reserved, extent,
                rejected={r.corridor for r in prior},
            )
            floor = replace(floor, walk_index=index)
            walks = tuple(opening if p is hall else p for p in plan.walks)
            if floor.link:
                walks += (floor.link,)
            plan = replace(
                plan,
                walks=walks,
                forms=tuple(changes.get(f.polygon, f) for f in plan.forms),
                halls=(*plan.halls, floor),
            )
        return plan

    def seat_bridges(self, ground, junctions, adjustable_roofs) -> PassagePlan:
        """Move each revised bank crossing together with all of its openings."""
        bridges, replacements = seat_bridge_walks(
            self.bridges,
            ground,
            self.forms,
            junctions,
            adjustable_roofs=adjustable_roofs,
        )
        if not replacements:
            return self

        def revise(walks):
            return tuple(replacements.get(id(item), item) for item in walks)

        forms = []
        for form in self.forms:
            # Retain the slab depth allowed for the first fit if the bank
            # pushes a replacement opening into the reserved roof slab.
            raised = [
                replacements[id(p)].crown_m + ROOF_DEPTH_M
                for p in form.passages
                if id(p) in replacements
            ]
            if raised:
                passages = revise(form.passages)
                form = replace(
                    form,
                    top=max(form.top, *raised),
                    passages=passages,
                    soffit=max(p.crown_m for p in passages),
                )
            forms.append(form)
        return replace(
            self, forms=tuple(forms), walks=revise(self.walks), bridges=bridges
        )
