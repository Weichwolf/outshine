"""Sample metric centerlines and build consistently wound cross-section strips."""

import numpy as np
import shapely

PROFILE_SPACING_M = 1.75


def profile_vertices(sections, fractions=(0.0, 0.5, 1.0)):
    cross = sections[:, 1] - sections[:, 0]
    return sections[:, :1] + cross[:, None, :] * np.asarray(fractions)[None, :, None]


def profile_triangles(count, width=3):
    cells = (np.arange(count - 1)[:, None] * width + np.arange(width - 1)).ravel()
    return (cells[:, None] + [0, 1, width + 1, 0, width + 1, width]).reshape(-1, 3)


def section_strip(sections, lateral, height):
    delta = sections[:, 1:] - sections[:, :1]
    xy = sections[:, :1] + delta * np.asarray(lateral)[..., None]
    z = np.broadcast_to(height, xy.shape[:2])
    return np.dstack((xy, z)).reshape(-1, 3), profile_triangles(len(xy), xy.shape[1])


def route_sections(
    line,
    width,
    *,
    keep_knots=True,
    spread_miters=False,
    width_profile=None,
    linear_edges=(),
    fixed_stations=(),
    maximum_step_m=PROFILE_SPACING_M,
):
    source_edges = np.diff(np.asarray(line.coords), axis=0)
    source_lengths = np.linalg.norm(source_edges, axis=1)
    knots = np.r_[0, source_lengths.cumsum()]
    regular = np.linspace(0, knots[-1], 1 + int(np.ceil(knots[-1] / maximum_step_m)))[
        1:-1
    ]
    if keep_knots:
        fixed = np.union1d(knots, fixed_stations) if fixed_stations else knots
        slot = np.searchsorted(knots, regular)
        inside = np.searchsorted(fixed, regular)
        nearest = np.minimum(regular - fixed[inside - 1], fixed[inside] - regular)
        keep = nearest > 0.025
        if linear_edges:
            keep &= ~np.isin(slot - 1, linear_edges)
        if spread_miters and (source_lengths > 0).all():
            direction = source_edges / source_lengths[:, None]
            turn = np.clip((direction[:-1] * direction[1:]).sum(axis=1), -0.999, 1)
            reach = np.r_[0, 0.5 * width * np.sqrt((1 - turn) / (1 + turn)), 0]
            keep &= (regular - knots[slot - 1]) > reach[slot - 1]
            keep &= (knots[slot] - regular) > reach[slot]
        station = np.sort(np.r_[fixed, regular[keep]])
    else:
        fixed = np.r_[0, fixed_stations, knots[-1]]
        if fixed_stations:
            regular = regular[np.min(abs(regular[:, None] - fixed), axis=1) > 0.025]
        station = np.sort(np.r_[fixed, regular])
    xy = shapely.get_coordinates(shapely.line_interpolate_point(line, station))
    delta = np.diff(xy, axis=0)
    distances = np.linalg.norm(delta, axis=1)
    if not len(distances) or distances.min() < 0.01:
        return None
    direction = delta / distances[:, None]
    lateral = direction[:, [1, 0]] * [1, -1]
    cosine = 1 + (direction[1:] * direction[:-1]).sum(axis=1)
    if np.any(cosine < 0.5):
        return None
    side = np.vstack(
        (lateral[0], (lateral[:-1] + lateral[1:]) / cosine[:, None], lateral[-1])
    )
    span = width
    if width_profile is not None:
        span = np.interp(station, *width_profile)[:, None, None]
    sections = np.round(
        xy[:, None, :]
        + (span / 2) * np.array([1, -1])[None, :, None] * side[:, None, :],
        6,
    )
    corners = profile_vertices(sections).reshape(-1, 2)[
        profile_triangles(len(sections))
    ]
    a, b = (corners[:, 1:] - corners[:, :1]).transpose(1, 0, 2)
    if np.any(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0] >= -1e-8):
        return None
    cells = shapely.polygons(
        np.concatenate((sections[:-1], sections[1:, ::-1]), axis=1)
    )
    if not shapely.is_valid(cells).all():
        return None
    footprint = shapely.union_all(cells, grid_size=1e-6)
    if (
        footprint.geom_type != "Polygon"
        or footprint.area + 1e-5 < shapely.area(cells).sum()
    ):
        return None
    return station, sections, cells, footprint
