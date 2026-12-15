"""Fixed external solar control for windows and outdoor rooms."""

import numpy as np
import shapely

from outshine.architecture.transport.bus_platforms import PEDESTRIAN_HEADROOM_M

from .facade_site import solar_exposure


def draw_sunshades(meshes, site, openings, a, axis, normal, bottom, clear, *, upper):
    from .entrance_canopies import CANOPY_WIDTH_M
    from .facade import members, placed

    if site is None or site.latitude is None:
        return
    incidence = solar_exposure(site.latitude, normal)
    if incidence < 0.3:
        return
    for left, sill, right, head in openings:
        if not upper:
            if head + 0.1 < PEDESTRIAN_HEADROOM_M:
                continue
            head = max(head, PEDESTRIAN_HEADROOM_M)
        gap = CANOPY_WIDTH_M / 2 + 0.06
        if site.entrance is not None and left - gap < site.entrance < right + gap:
            continue
        low = sill + 0.04 if upper and abs(normal[0]) > abs(normal[1]) else head
        if clear is not None and not clear.covers(
            shapely.box(
                left - 0.06,
                min(sill, max(0, low - PEDESTRIAN_HEADROOM_M)),
                right + 0.06,
                head + 0.18,
            )
        ):
            continue
        # Keep the support rails on the solid jambs beside the opening.
        depth = min(0.85, (head - sill) * (0.22 + 0.23 * incidence))
        if depth < 0.4:
            continue
        ends = a + np.outer([left - depth, right + depth], axis)
        if not site.clear_projection(ends, normal, depth):
            continue
        sides = [[left - 0.06, left], [right, right + 0.06]]
        rails = members(sides, [[low, head + 0.17]], -0.01, depth)
        placed(meshes, "painted iron", *rails, a, axis, normal, bottom)
        # Start beyond the header and cant the blades down towards the street.
        count = max(2, round((depth - 0.25) / 0.16))
        pitch = (depth - 0.25) / count
        for rear in 0.25 + pitch * np.arange(count):
            points, faces = members(
                [[left, right]], [[head + 0.10, head + 0.14]], rear, rear + 0.8 * pitch
            )
            points[:, 1] -= 0.45 * (points[:, 2] - rear)
            placed(meshes, "timber louvre", points, faces, a, axis, normal, bottom)


BLADE_PITCH_M = 0.15


def timber_pergola(half, depth, bearing, supports):
    """Run spaced timber blades across cantilevered steel arms."""
    from .facade import members

    arms = members(supports, [[bearing - 0.12, bearing]], 0, depth)
    centres = np.linspace(0.10, depth - 0.08, round(depth / BLADE_PITCH_M))
    spans = centres[:, None] + [-0.045, 0.045]
    boards, faces = members(spans, [[bearing, bearing + 0.085]], -half, half)
    return (
        ("painted iron", *arms),
        ("timber louvre", boards[:, [2, 1, 0]], faces[:, ::-1]),
    )
