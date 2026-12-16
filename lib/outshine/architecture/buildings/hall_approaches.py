"""Screen mapped continuations of a covered hall against fitted boarding surfaces."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.grade_bounds import ContactBound, contact_bound
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.stairs import draw_suspended_stair
from outshine.architecture.transport.walk_clearance import (
    WALK_HEADROOM_M,
    HeadroomConflict,
    headroom_conflicts,
)
from outshine.geometry.face_windows import scan_window_faces
from outshine.geometry.mesh_buffers import MeshBuffers, add_polygon_cap
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M

from .boarding_pads import MAXIMUM_CROSSFALL
from .hall_concourses import HallConcourse
from .hall_routes import HallRoute
from .platform_underpass import MARGIN_M
from .station_contacts import verified_flight_contacts
from .station_landings import landing_patch, platform_faces, seat_stair
from .surface_platforms import SurfacePlatform


@dataclass(frozen=True, slots=True, eq=False)
class HallApproach:
    route: HallRoute
    contact: tuple[float, float, float] | None
    bound: ContactBound | None
    obstructions: tuple[HeadroomConflict, ...] = ()
    platform_obstructions: tuple[HeadroomConflict, ...] = ()
    seated_platform: SurfacePlatform | None = None

    @property
    def platform(self):
        return self.route.platform

    @property
    def axis(self):
        return self.route.axis

    @property
    def status(self):
        if self.bound is not None and self.bound.deficit_mm > 0:
            return "fixed strip excluded"
        if self.obstructions or self.platform_obstructions:
            return "retained surface obstructs strip"
        return "unresolved"


@dataclass(frozen=True, slots=True, eq=False)
class HallSearch:
    hall: HallConcourse
    approaches: tuple[HallApproach, ...]
    reason: str | None = None
    width: float = PASSAGE_WIDTH_M
    maximum_grade: float = MAXIMUM_GRADE
    maximum_crossfall: float = MAXIMUM_CROSSFALL
    headroom: float = WALK_HEADROOM_M


def _screen(hall, route, vertices):
    axis, platform = route.axis, route.platform
    # A corner can enter the strip long before its centreline reaches the lip.
    candidates = vertices[
        shapely.intersects_xy(
            axis.buffer(PASSAGE_WIDTH_M / 2, cap_style="flat"), *vertices[:, :2].T
        )
    ]
    # The terrain partition rounds a shared rim independently of the plan.
    candidates = candidates[
        shapely.dwithin(
            platform.footprint, shapely.points(candidates[:, :2]), CONTACT_TOLERANCE_M
        )
    ]
    if len(candidates):
        levels = platform.heights(candidates[:, :2])
        candidates = candidates[abs(levels - candidates[:, 2]) <= CONTACT_TOLERANCE_M]
    best = None
    for point in candidates:
        contact = tuple(map(float, point))
        bound = contact_bound(
            axis,
            hall.elevation,
            contact,
            PASSAGE_WIDTH_M,
            MAXIMUM_GRADE,
            MAXIMUM_CROSSFALL,
        )
        if bound is None:
            continue
        key = (-bound.deficit_mm, bound.run_upper_mm, contact)
        if best is None or key < best[0]:
            best = key, HallApproach(route, contact, bound)
    return best[1] if best else HallApproach(route, None, None)


def _paving_vertices(paving):
    if paving is None or not len(paving[1]):
        return np.empty((0, 3))
    vertices, faces = paving
    xy = vertices[faces, :2]
    a, b = xy[:, 1] - xy[:, 0], xy[:, 2] - xy[:, 0]
    area = abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    return vertices[np.unique(faces[area > CONTACT_TOLERANCE_M**2])]


def _seat_transfer(route, paving):
    """Test the proposed step contacts in isolation without cutting the site."""
    transfer = route.transfers[-1].transfer
    if transfer is None or paving is None or not len(paving[1]):
        return None
    stair = transfer.stair
    patch = landing_patch(stair).footprint
    v, f = paving
    ids = scan_window_faces(v, f, patch.union(stair.footprint).bounds)
    ids = platform_faces(v, f, ids, (route.platform,))
    if not len(ids):
        return None
    cells = v[f[ids]]
    seat = seat_stair(
        route.platform,
        stair,
        (cells.reshape(-1, 3), np.arange(cells.size // 3).reshape(-1, 3)),
    )
    if seat is None:
        return None
    revised, pavement = seat
    draft = MeshBuffers()
    add_polygon_cap(
        draft, "station terrazzo", transfer.floor, lambda xy: stair.ports[0].elevation
    )
    draw_suspended_stair(draft, stair, MARGIN_M)
    draft.pack()
    draft["paving"] = pavement
    return revised if verified_flight_contacts(draft, stair) else None


def _check_ends(meshes, hall, trials):
    limits = PASSAGE_WIDTH_M, MAXIMUM_GRADE, MAXIMUM_CROSSFALL
    conflicts = headroom_conflicts(
        meshes, [trial.axis for trial in trials], hall.elevation, *limits
    )
    for trial, hits in zip(trials, conflicts, strict=True):
        # The target is a proposed level on the fitted platform. It need
        # not be an emitted paving corner or even have a supporting face.
        target = np.asarray([trial.axis.coords[-1]])
        level = trial.platform.heights(target)[0]
        (reverse,) = headroom_conflicts(meshes, [trial.axis.reverse()], level, *limits)
        yield replace(
            trial,
            obstructions=hits,
            platform_obstructions=reverse,
            seated_platform=_seat_transfer(trial.route, meshes.get("paving")),
        )


def screen_hall_approaches(plans, meshes):
    """Check proposed strips on final surfaces without selecting a new route."""
    vertices = None
    for plan in plans:
        if plan.routes and vertices is None:
            vertices = _paving_vertices(meshes.get("paving"))
        trials = [_screen(plan.hall, route, vertices) for route in plan.routes]
        approaches = tuple(_check_ends(meshes, plan.hall, trials))
        yield HallSearch(plan.hall, approaches, plan.reason)
