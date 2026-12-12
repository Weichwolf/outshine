"""Join the open sides of a shared rail portal to neighbouring formations."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.terrain.ground_surface import clip_route_areas, terrain_triangles

from .passage_pavement import GroundSections
from .rail_bore_junctions import PORT_TOLERANCE_M
from .rail_parameters import (
    BALLAST_DEPTH,
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    RAIL_BORE_CLEARANCE_M,
    RAIL_BORE_WIDTH_M,
)
from .rail_through_cut import rail_profile_terrain
from .rail_tunnels import RailTunnel, _track_hardware
from .road_tunnels import fit_floor, prepare_tunnel, tunnel_surface


def fit_rail_portal_approach(
    port, elevation, tie, extent, occupied, ground_height, design
):
    axis = tie.approach
    width = RAIL_BORE_WIDTH_M
    if axis.length < width:
        return None
    domain = axis.buffer(width, cap_style="square", join_style="mitre")
    ground, quads, height = rail_profile_terrain(domain, axis.coords[0], ground_height)
    if not np.isfinite(ground).all():
        return None
    faces = terrain_triangles(quads)
    section = prepare_tunnel(
        axis,
        width,
        (0, axis.length),
        domain.envelope,
        shapely.Polygon(),
        occupied,
        shapely.STRtree(shapely.polygons(ground[faces, :2])),
        GroundSections(ground, quads, height, ()),
        height,
        (ground, faces),
        rail_floor=True,
        width_profile=([0, width, axis.length], [width, BALLAST_WIDTH, BALLAST_WIDTH]),
        allow_open=True,
    )
    if section is None or any(
        expected is not None
        and expected.hausdorff_distance(shapely.LineString(edge)) > PORT_TOLERANCE_M
        for expected, edge in zip(
            (port, tie.section), section.sections[[0, -1]], strict=True
        )
    ):
        return None
    prior = section.pavement.prior.copy() + BALLAST_DEPTH
    prior[[0, -1]] = elevation, tie.elevation
    section = replace(section, pavement=replace(section.pavement, prior=prior))
    native = section.overlap
    fit = fit_floor(
        section,
        (0.0, tie.grade),
        (ground, faces),
        None,
        (RAIL_BORE_CLEARANCE_M, RAIL_BORE_CLEARANCE_M),
        grade=design.maximum_bore_grade,
        grade_change=MAXIMUM_GRADE_CHANGE,
        floor_maxima=zip(
            native.sections,
            native.road_weights,
            native.height + BALLAST_DEPTH,
            strict=True,
        ),
    )
    if fit is None:
        return None
    bore = tunnel_surface(section, *fit[:2], preserve_openings=True)
    if bore is None or (hardware := _track_hardware(bore, design.track)) is None:
        return None
    replaces = (
        () if tie.formation is None or tie.section is not None else (tie.formation,)
    )
    retains = (
        ()
        if tie.formation is None or tie.section is None
        else ((tie.formation, tie.section),)
    )
    return RailTunnel(
        replace(
            bore,
            footprint=clip_route_areas((bore.footprint,), extent),
            openings=clip_route_areas((bore.openings,), extent),
        ),
        hardware,
        frozenset(replaces),
        retains,
        extent.bounds,
        gauge_m=design.track.gauge_m,
    ), bore.footprint
