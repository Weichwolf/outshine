"""Fit piers and transverse support frames below an elevated rail deck."""

import numpy as np
import shapely

from .rail_arch import arch_bearings, plan_rail_arch

SUPPORT_SPACING = 36.0
END_SUPPORT_REACH_M = SUPPORT_SPACING / 3
SUPPORT_RADIUS = 0.75
FRAME_SPAN_M = 20.0


def support_rows(stations, candidates):
    available = stations[candidates]
    selected = [candidates[0]]
    while selected[-1] < candidates[-1]:
        limit = stations[selected[-1]] + SUPPORT_SPACING
        following = candidates[np.searchsorted(available, limit, side="right") - 1]
        if following <= selected[-1]:
            return []
        selected.append(following)
    return selected


def _portal_frames(xy, across, candidates, occupied, domain):
    allowed = domain.buffer(-SUPPORT_RADIUS).difference(
        occupied.buffer(SUPPORT_RADIUS + 1e-6)
    )
    valid = shapely.intersects_xy(allowed, xy[candidates, :, 0], xy[candidates, :, 1])
    frames = {}
    for row, possible in zip(candidates, valid, strict=True):
        left = np.flatnonzero(possible & (across < -SUPPORT_RADIUS))
        right = np.flatnonzero(possible & (across > SUPPORT_RADIUS))
        if (
            not len(left)
            or not len(right)
            or across[right[0]] - across[left[-1]] > FRAME_SPAN_M
        ):
            continue
        feet = xy[row, [left[-1], right[0]]]
        beam = shapely.LineString(feet).buffer(SUPPORT_RADIUS, cap_style="square")
        if domain.covers(beam):
            frames[row] = feet, beam
    return frames


def _support_endpoints(stations, candidates, length):
    return (
        len(candidates) >= 2
        and stations[candidates[0]] <= END_SUPPORT_REACH_M
        and length - stations[candidates[-1]] <= END_SUPPORT_REACH_M
    )


def support_footprints(footprint, spine, occupied, water, tracks, *, frame_domain=None):
    rows = int(np.ceil((spine.length - 2) / 1.5)) + 1
    stations = np.linspace(1, spine.length - 1, rows)
    centres, before, after = (
        shapely.get_coordinates(shapely.line_interpolate_point(spine, at))
        for at in (stations, stations - 0.5, stations + 0.5)
    )
    lateral = (after - before)[:, ::-1] * [-1, 1]
    lateral /= np.linalg.norm(lateral, axis=1)[:, None]
    across = np.arange(-FRAME_SPAN_M / 2, FRAME_SPAN_M / 2 + 0.5, 0.5)
    xy = centres[:, None, :] + across[None, :, None] * lateral[:, None, :]
    allowed = footprint.buffer(-SUPPORT_RADIUS).difference(
        occupied.buffer(SUPPORT_RADIUS)
    )
    shapely.prepare(allowed)
    clear = shapely.intersects_xy(allowed, xy[:, :, 0], xy[:, :, 1])
    candidates = np.flatnonzero(clear.any(axis=1))
    arch = None
    bearing_rows = ()
    frames = {}
    if not water.is_empty:
        if not _support_endpoints(stations, candidates, spine.length):
            return None
        bearings = arch_bearings(spine, water, stations[candidates])
        if bearings is None:
            return None
        start, stop = bearings
        bearing_rows = tuple(candidates[[start, stop]])
        arch = plan_rail_arch(footprint, tracks, centres[list(bearing_rows)])
        left = support_rows(stations, candidates[: start + 1])
        right = support_rows(stations, candidates[stop:])
        if arch is None or not left or not right:
            return None
        selected = left + right
    else:
        selected = (
            support_rows(stations, candidates)
            if _support_endpoints(stations, candidates, spine.length)
            else []
        )
        if not selected and frame_domain is not None:
            frame_across = np.arange(-FRAME_SPAN_M, FRAME_SPAN_M + 0.5, 0.5)
            frame_xy = (
                centres[:, None, :] + frame_across[None, :, None] * lateral[:, None, :]
            )
            frames = _portal_frames(
                frame_xy,
                frame_across,
                np.flatnonzero(~clear.any(axis=1)),
                occupied,
                frame_domain,
            )
            merged = np.union1d(candidates, np.fromiter(frames, dtype=int))
            if _support_endpoints(stations, merged, spine.length):
                selected = support_rows(stations, merged)
        if not selected:
            return None
    supports = []
    headers = []
    for row in selected:
        if row in frames:
            feet, beam = frames[row]
            supports.extend(feet)
            headers.append(beam)
            continue
        section = np.flatnonzero(clear[row])
        low, high = section[[0, -1]]
        if row in bearing_rows and across[high] - across[low] < 3:
            return None
        if row in bearing_rows or across[high] - across[low] > 8:
            supports.extend(xy[row, [low, high]])
        else:
            centre = 0.5 * (low + high)
            supports.append(xy[row, section[np.argmin(abs(section - centre))]])
    piers = shapely.buffer(shapely.points(supports), SUPPORT_RADIUS, quad_segs=3)
    support_area = shapely.union_all([footprint, *headers])
    if (
        not shapely.covers(support_area, piers).all()
        or shapely.intersects(occupied, piers).any()
    ):
        return None
    return tuple(piers), arch, tuple(headers)
