"""Fit a junction pavement shared by approaching and receiving carriageways."""

from dataclasses import dataclass
from time import monotonic

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M

from .bridge_junctions import patch_mesh
from .road_bridge_networks import (
    BRIDGE_SURFACE_TIME_LIMIT_S,
    _solve_bridge_surface,
    _with_join_curvature,
    fit_bridge_surface,
)
from .road_grade_contacts import (
    fixed_join_curvature,
    pavement_contact_profiles,
    pavement_seam_step,
    surface_index,
)


@dataclass(frozen=True, slots=True)
class RoadMergeContact:
    """Retained pavement outside the patch and its road axis directed into the join."""

    edge: shapely.LineString
    pavement: Mesh
    footprint: shapely.Geometry
    approach: shapely.LineString
    width_m: float


def fit_road_merge_patch(
    footprint,
    axes,
    grade_limits,
    contacts,
    ground,
    *,
    occupied,
    lower=(),
    upper=(),
    spacing=2.0,
    deadline=None,
):
    """Keep the entire height and transition grade at each retained pavement contact."""
    if deadline is None:
        deadline = monotonic() + BRIDGE_SURFACE_TIME_LIMIT_S
    if (
        footprint.geom_type != "Polygon"
        or footprint.is_empty
        or not axes
        or len(contacts) < 2
        or not np.isfinite(spacing)
        or spacing <= 0
        or footprint.intersection(occupied).area > CONTACT_TOLERANCE_M**2
    ):
        return None

    indices, samplers = {}, {}
    breaks, entries = [], []
    boundary = footprint.boundary.buffer(CONTACT_TOLERANCE_M)
    for contact in contacts:
        edge, pavement = contact.edge, contact.pavement
        arrival = contact.approach.intersection(edge)
        if (
            arrival.geom_type != "Point"
            or arrival.is_empty
            or edge.length < contact.width_m - CONTACT_TOLERANCE_M
            or not boundary.covers(edge)
            or footprint.intersection(contact.footprint).area
            > footprint.length * CONTACT_TOLERANCE_M
        ):
            return None
        key = id(pavement)
        if key not in indices:
            indices[key] = surface_index(pavement)
            samplers[key] = SurfaceSampler(
                pavement, xy_tolerance_m=3e-6, height_tolerance_m=4e-6
            )
        profiles = pavement_contact_profiles(pavement, indices[key], edge)
        if not profiles or monotonic() >= deadline:
            return None
        breaks.extend(shapely.force_2d(profile) for profile in profiles)
        entries.append(arrival.coords[0])

    def height(xy):
        z = ground.height(xy)
        for sampler in samplers.values():
            known = sampler.sample(xy).points_enu_m[:, 2]
            z = np.where(np.isfinite(known), known, z)
        points = shapely.points(xy)
        for contact in contacts:
            on_edge = shapely.dwithin(points, contact.edge, 3e-6)
            z[on_edge] = (
                samplers[id(contact.pavement)].sample(xy[on_edge]).points_enu_m[:, 2]
            )
        return z

    patch = patch_mesh(
        footprint, height, np.asarray(entries[0]), spacing, breaks=breaks
    )
    if not np.isfinite(patch.vertices).all():
        return None
    index = surface_index(patch)
    covered = shapely.union_all(index.geometries).buffer(CONTACT_TOLERANCE_M)
    if any(not covered.covers(axis) for axis in axes):
        return None
    tracks = []
    for contact, endpoint in zip(contacts, entries, strict=True):
        sampler = samplers[id(contact.pavement)]
        matching = [
            (rows, bias)
            for rows, bias in fixed_join_curvature(
                contact.approach,
                contact.edge,
                endpoint,
                contact.width_m,
                patch,
                lambda xy, sampler=sampler: sampler.sample(xy).points_enu_m[:, 2],
                contact.footprint.buffer(CONTACT_TOLERANCE_M).covers,
                index=index,
            )
            if np.isfinite(bias).all()
        ]
        if not matching:
            return None
        tracks.extend(matching)

    def solve(problem, deadline):
        bounded, _, _ = _with_join_curvature(problem, tracks)
        return _solve_bridge_surface(bounded, 0.0, time_limit_s=deadline - monotonic())

    fitted = fit_bridge_surface(
        patch,
        axes,
        np.asarray(grade_limits),
        tuple(contact.edge for contact in contacts),
        (),
        (),
        ground,
        ground.source,
        clearance_floors=lower,
        clearance_ceilings=upper,
        limit_grade_change=True,
        baseline_solver=solve,
        deadline=deadline,
    )
    if fitted is None:
        return None
    for contact in contacts:
        step = pavement_seam_step(
            fitted,
            contact.pavement,
            contact.edge,
            indices=(index, indices[id(contact.pavement)]),
        )
        if step is None or step > CONTACT_TOLERANCE_M:
            return None
    return fitted
