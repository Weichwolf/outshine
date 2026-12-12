"""Recover boarding surfaces beside the exposed ends of station tunnels."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.architecture.transport.platform_sources import platform_outlines
from outshine.architecture.transport.rail_network import station_approaches
from outshine.architecture.transport.rail_parameters import PLATFORM_REACH_M

from .surface_platforms import fit_platform_layout, plan_surface_platforms


def _open_front(outline, approaches):
    corners = shapely.get_coordinates(outline.minimum_rotated_rectangle)
    width = np.linalg.norm(np.diff(corners, axis=0), axis=1).min()
    sides = [
        shapely.LineString(bed.centreline).buffer(
            width + PLATFORM_REACH_M, cap_style="flat"
        )
        for bed in approaches
        if bed.footprint.dwithin(outline, PLATFORM_REACH_M)
    ]
    return outline.intersection(shapely.union_all(sides))


def station_platforms(
    transport, mapped, halls, occupied, rails, extent, *, excluded, tunnels
):
    candidates = [
        (outline, tags)
        for geometry, tags in (transport if tunnels else ())
        if tags.get("subclass") == "platform"
        and tags.get("brunnel") == "tunnel"
        for outline in platform_outlines(geometry)
        if outline.intersects(extent)
    ]
    search = (
        shapely.union_all([mapped, *(outline for outline, _ in candidates)])
        if candidates
        else mapped
    )
    approaches = (
        tuple(station_approaches(tunnels, search)) if not search.is_empty else ()
    )
    formations = (*rails, *approaches)
    platforms = fit_platform_layout(
        transport, mapped, halls, occupied, formations, extent, excluded=excluded
    )
    if not approaches or not candidates:
        return platforms, formations
    reserved = [
        *occupied,
        *excluded,
        *(bed.footprint for bed in rails),
        *(t.covered_footprint for t in tunnels if t.covered_footprint is not None),
        *(platform.footprint for platform in platforms),
    ]
    result = list(platforms)
    for outline, tags in sorted(candidates, key=lambda pair: pair[0].wkb):
        front = _open_front(outline, approaches)
        fitted = plan_surface_platforms(front, halls, reserved, approaches, extent)
        for platform in fitted:
            result.append(
                replace(
                    platform,
                    source_way=tags.get("id"),
                    source_layer=tags.get("layer", 0),
                    on_tunnel_approach=True,
                )
            )
            reserved.append(platform.footprint)
    return tuple(result), formations
