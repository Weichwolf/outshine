"""Dry-bearing steel arches for mapped rail routes over water."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.mesh_members import rectangular_member

MINIMUM_ARCH_M = 20.0
MAXIMUM_ARCH_M = 180.0
MAXIMUM_BANK_REACH_M = 18.0
RIB_WIDTH_M = 0.40
RIB_INSET_M = 0.30
TRACK_SIDE_CLEARANCE_M = 1.60


@dataclass(frozen=True)
class RailArch:
    ribs: np.ndarray
    length: float
    lateral: np.ndarray

    @property
    def rib_depth(self):
        return float(np.clip(self.length / 100, 0.45, 1.4))

    @property
    def height(self):
        return float(self.ribs[..., 2].max()) + self.rib_depth / 2


def arch_bearings(spine, water, stations):
    contact = spine.intersection(water)
    if contact.geom_type != "LineString" or contact.length <= 0:
        return None
    banks = shapely.line_locate_point(
        spine, shapely.points(shapely.get_coordinates(contact))
    )
    start, end = banks.min(), banks.max()
    near = int(np.searchsorted(stations, start, side="left") - 1)
    far = int(np.searchsorted(stations, end, side="right"))
    if (
        near < 0
        or far == len(stations)
        or start - stations[near] > MAXIMUM_BANK_REACH_M
        or stations[far] - end > MAXIMUM_BANK_REACH_M
        or not MINIMUM_ARCH_M <= stations[far] - stations[near] <= MAXIMUM_ARCH_M
    ):
        return None
    return near, far


def plan_rail_arch(footprint, tracks, ends):
    length = float(np.linalg.norm(ends[1] - ends[0]))
    if not MINIMUM_ARCH_M <= length <= MAXIMUM_ARCH_M:
        return None
    along = (ends[1] - ends[0]) / length
    lateral = along[::-1] * [-1, 1]
    stations = np.linspace(0.0, 1.0, int(np.ceil(length / 4)) + 1)
    centres = ends[0] + stations[:, None] * (ends[1] - ends[0])
    cuts = shapely.linestrings(
        centres[:, None, :] + lateral * np.array([-16, 16])[None, :, None]
    )
    sections = shapely.intersection(footprint, cuts)
    if np.any(shapely.get_type_id(sections) != 1):
        return None
    left = shapely.get_coordinates(shapely.get_point(sections, 0))
    right = shapely.get_coordinates(shapely.get_point(sections, -1))
    if len(left) != len(stations) or np.any((right - left) @ lateral < 4.8):
        return None
    sides = np.stack((left + RIB_INSET_M * lateral, right - RIB_INSET_M * lateral))
    rail = shapely.union_all(tracks)
    if shapely.dwithin(
        shapely.linestrings(sides), rail, TRACK_SIDE_CLEARANCE_M + RIB_WIDTH_M / 2
    ).any():
        return None
    rise = length / 6.0
    z = 4.0 * rise * stations * (1.0 - stations)
    return RailArch(
        np.concatenate(
            (sides, np.broadcast_to(z[None, :, None], (*sides.shape[:2], 1))), axis=2
        ),
        length,
        lateral,
    )


def draw_rail_arch(meshes, arch, elevation, overhead):
    ribs = arch.ribs + [0, 0, elevation]
    lateral = np.r_[arch.lateral, 0.0]
    vertical = np.array([0.0, 0.0, 1.0])
    for rib in ribs:
        for a, b in pairwise(rib):
            rectangular_member(
                meshes, a, b, lateral, RIB_WIDTH_M, arch.rib_depth, "bridge metal"
            )
        for anchor in rib[1:-1]:
            foot = np.r_[anchor[:2], elevation]
            rectangular_member(
                meshes, foot, anchor, lateral, 0.16, 0.16, "bridge metal"
            )
    high = np.flatnonzero(arch.ribs[0, :, 2] >= overhead + 0.35)
    for row in high[::2]:
        rectangular_member(
            meshes, ribs[0, row], ribs[1, row], vertical, 0.34, 0.34, "bridge metal"
        )
