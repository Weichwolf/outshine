"""Generate a single bed and switch assembly for overlapping ground tracks."""

import numpy as np
import shapely

from outshine.geometry.sampling import SurfaceSampler

from .elevated_rail import BALLAST_WIDTH
from .rail_approaches import RailFormation
from .rail_ballast import fit_shared_ballast
from .rail_switch_hardware import plan_switch_hardware, switch_meshes
from .rail_turnouts import track_layout

ALIGNMENT_ALLOWANCE_M = 0.20


def _clip_axes(axes, domain):
    parts = shapely.get_parts(shapely.intersection(axes, domain))
    return parts[
        (shapely.get_type_id(parts) == 1) & (shapely.length(parts) >= BALLAST_WIDTH)
    ]


def shared_tunnel_rails(candidates, courses, allowed, blocked, tunnels, height):
    beds = shapely.buffer(
        candidates, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
    )
    target = shapely.union_all([tunnel.footprint for tunnel in tunnels])
    components = shapely.get_parts(shapely.union_all(beds, grid_size=1e-6))
    near_cover = components[shapely.intersects(components, target)]
    if not len(near_cover):
        return ()
    layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M)
    if not layout.turnouts:
        return ()
    axes = _clip_axes(layout.axes, allowed)
    result = []
    for outline in near_cover:
        if outline.intersection(blocked).area > 1e-6:
            continue
        boundary = outline.buffer(1e-6)
        source = shapely.covered_by(candidates, boundary)
        if np.count_nonzero(source) < 2:
            continue
        local_axes = axes[shapely.covered_by(axes, boundary)]
        if len(local_axes) < 2:
            continue
        hardware = plan_switch_hardware(layout, local_axes, outline)
        if hardware is None:
            continue
        try:
            mesh, _ = fit_shared_ballast(outline, local_axes, height, tunnels)
            surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
        except ValueError:
            continue
        centre = np.asarray(max(local_axes, key=shapely.length).coords)
        result.append(
            (
                RailFormation(outline, centre, surface),
                switch_meshes(hardware, layout, outline, mesh),
            )
        )
    return result
