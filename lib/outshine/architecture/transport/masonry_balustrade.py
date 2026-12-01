"""Fit panelled masonry piers and turned balusters along a vault's parapet."""

from dataclasses import dataclass

import numpy as np

from outshine.contracts import Mesh

PLINTH_TOP_M = 0.17
RAIL_BOTTOM_M = 0.74
RAIL_TOP_M = 0.87
RAIL_DEPTH_M = 0.28
PIER_DEPTH_M = 0.38
PIER_TOP_M = 1.02
_SQUARE = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]], dtype=float)
_ANGLES = np.arange(8) * (2 * np.pi / 8)
_CIRCLE = np.column_stack((np.cos(_ANGLES), np.sin(_ANGLES)))
_BALUSTER_PROFILE = (
    (PLINTH_TOP_M, 0.066),
    (0.20, 0.066),
    (0.23, 0.048),
    (0.30, 0.078),
    (0.35, 0.081),
    (0.41, 0.065),
    (0.48, 0.041),
    (0.53, 0.038),
    (0.61, 0.047),
    (0.67, 0.060),
    (RAIL_BOTTOM_M, 0.064),
)
_PIER_PROFILE = (
    (-0.02, 1.0),
    (0.14, 1.0),
    (0.17, 0.86),
    (0.80, 0.86),
    (0.86, 0.98),
    (0.91, 0.98),
    (0.97, 0.84),
    (PIER_TOP_M, 0.82),
)


@dataclass(frozen=True, slots=True)
class MasonryBalustrade:
    clear_bay_m: float
    pier_width_m: float
    balusters_per_bay: int

    def __post_init__(self):
        dims = (self.clear_bay_m, self.pier_width_m)
        if (
            not np.isfinite(dims).all()
            or min(dims) <= 0
            or type(self.balusters_per_bay) is not int
            or not 1 <= self.balusters_per_bay <= 30
        ):
            raise ValueError(
                "masonry balustrades require positive bay and pier dimensions"
            )

    def layout(self, start, end):
        length = end - start
        width = min(self.pier_width_m, length / 4)
        pitch = max(0.20, self.clear_bay_m + width)
        count = max(1, int(np.floor((length - width) / pitch + 0.5)))
        piers = np.linspace(start + width / 2, end - width / 2, count + 1)
        offsets = (np.arange(self.balusters_per_bay) + 0.5) / self.balusters_per_bay
        clear = np.diff(piers) - width
        stations = piers[:-1, None] + width / 2 + clear[:, None] * offsets
        spacing = clear.min() / self.balusters_per_bay
        return piers, width, stations.ravel(), spacing


def _lofts(centres, y, rings, heights, xs, top):
    xy = (
        rings[None]
        + np.column_stack((centres, np.full(len(centres), y)))[:, None, None]
    )
    z = np.interp(xy[..., 0], xs, top) + heights[:, None]
    sections, corners = rings.shape[:2]
    lower = np.arange((sections - 1) * corners).reshape(-1, corners)
    following = np.roll(lower, -1, axis=1)
    sides = np.stack(
        (
            lower,
            following,
            following + corners,
            lower,
            following + corners,
            lower + corners,
        ),
        axis=-1,
    ).reshape(-1, 3)
    fan = np.column_stack(
        (
            np.zeros(corners - 2, dtype=int),
            np.arange(1, corners - 1),
            np.arange(2, corners),
        )
    )
    faces = np.concatenate((sides, fan[:, ::-1], fan + (sections - 1) * corners))
    indices = faces[None] + sections * corners * np.arange(len(centres))[:, None, None]
    return Mesh(
        np.concatenate((xy, z[..., None]), axis=-1).reshape(-1, 3),
        indices.reshape(-1, 3),
    )


def _panel_frames(centres, width, y, outward, xs, top):
    # On each vertical face, carry a shallow bevel around the inset field.
    profiles = np.array(((0.0, 0.71, 0.29), (0.018, 0.65, 0.24), (0.0, 0.61, 0.21)))
    x = centres[:, None, None] + profiles[:, 1, None] * (width / 2) * _SQUARE[:, 0]
    z = np.interp(x, xs, top) + 0.49 + profiles[:, 2, None] * _SQUARE[:, 1]
    face_y = y + outward * profiles[:, 0, None]
    points = np.stack((x, np.broadcast_to(face_y, x.shape), z), axis=-1)
    a = np.arange(8).reshape(2, 4)
    b = np.roll(a, -1, axis=1)
    panels = np.stack((a, b, b + 4, a, b + 4, a + 4), axis=-1).reshape(-1, 3)
    if outward > 0:
        panels = panels[:, ::-1]
    triangles = panels[None] + 12 * np.arange(len(centres))[:, None, None]
    return Mesh(points.reshape(-1, 3), triangles.reshape(-1, 3))


def masonry_balustrade(layout, xs, top, portal, outward):
    piers, width, positions, spacing = layout.layout(xs[0], xs[-1])
    heights, widths = np.asarray(_PIER_PROFILE).T
    ring = (_SQUARE * [width, PIER_DEPTH_M]) / 2
    axis = portal - outward * RAIL_DEPTH_M / 2
    yield "parapet", _lofts(piers, axis, widths[:, None, None] * ring, heights, xs, top)
    faces = axis + np.array([-1, 1]) * (0.86 * PIER_DEPTH_M / 2)
    for y, side in zip(faces, (-1, 1), strict=True):
        yield "parapet", _panel_frames(piers, width, y, side, xs, top)
    height, radius = np.asarray(_BALUSTER_PROFILE).T
    radii = radius * min(1.0, 0.4 * spacing / radius.max())
    rings = radii[:, None, None] * _CIRCLE
    yield "baluster", _lofts(positions, axis, rings, height, xs, top)
