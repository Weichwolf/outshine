"""Fit the static envelope of a straight escalator between two landings."""

from dataclasses import dataclass
from itertools import pairwise
from math import cos, isfinite, radians, sin, tan

import numpy as np

from outshine.geometry.mesh_members import rectangular_member
from outshine.architecture.transport.stairs import draw_suspended_stair, stairway_from_treads


@dataclass(frozen=True, slots=True)
class EscalatorProfile:
    inclination_deg: float = 30.0
    lower_radius_m: float = 1.0
    upper_radius_m: float = 1.5
    tread_pitch_m: float = 0.40
    horizontal_steps: int = 3
    comb_plate_m: float = 0.75

    def __post_init__(self):
        if not (
            0 < self.inclination_deg <= 35
            and all(
                isfinite(v) and v > 0
                for v in (
                    self.lower_radius_m,
                    self.upper_radius_m,
                    self.tread_pitch_m,
                )
            )
            and type(self.horizontal_steps) is int
            and self.horizontal_steps >= 2
            and isfinite(self.comb_plate_m)
            and self.comb_plate_m > 0
        ):
            raise ValueError("invalid escalator profile")

    @property
    def minimum_flat_run(self):
        return self.horizontal_steps * self.tread_pitch_m + self.comb_plate_m

    def maximum_rise(self, run):
        if not isfinite(run):
            return None
        angle = radians(self.inclination_deg)
        radius = self.lower_radius_m + self.upper_radius_m
        straight = run - 2 * self.minimum_flat_run - radius * sin(angle)
        if straight < 0:
            return None
        return radius * (1 - cos(angle)) + straight * tan(angle)


DEFAULT_ESCALATOR_PROFILE = EscalatorProfile()


def fit_escalator(line, width, elevations, profile=DEFAULT_ESCALATOR_PROFILE):
    points = np.asarray(line.coords)
    if not isfinite(width) or width <= 0 or len(points) != 2:
        return None
    direction = points[1] - points[0]
    run = np.linalg.norm(direction)
    rise = abs(elevations[1] - elevations[0])
    maximum = profile.maximum_rise(run)
    if maximum is None or not isfinite(rise) or rise > maximum + 1e-9:
        return None
    angle = radians(profile.inclination_deg)
    sin_angle, cos_angle = sin(angle), cos(angle)
    r0, r1 = profile.lower_radius_m, profile.upper_radius_m
    incline = (rise - (r0 + r1) * (1 - cos_angle)) / sin_angle
    if incline <= 0:
        return None
    flat = (run - (r0 + r1) * sin_angle - incline * cos_angle) / 2
    lengths = np.array([r0 * angle, incline, r1 * angle])
    start, turn, end = np.cumsum(lengths)
    count = int(np.ceil(end / profile.tread_pitch_m))
    arc = np.linspace(0, end, count + 1)
    lower = np.minimum(arc / r0, angle)
    upper = np.minimum((end - arc) / r1, angle)
    middle = np.clip(arc - start, 0, turn - start)
    x = (
        flat
        + r0 * np.sin(lower)
        + middle * cos_angle
        + r1 * (sin_angle - np.sin(upper))
    )
    z = r0 * (1 - np.cos(lower)) + middle * sin_angle + r1 * (np.cos(upper) - cos_angle)
    stations = np.r_[0, x, run]
    heights = np.r_[0, (z[:-1] + z[1:]) / 2, rise]
    if elevations[0] > elevations[1]:
        stations, heights = run - stations[::-1], heights[::-1]
    direction /= run
    side = direction[[1, 0]] * [1, -1] * (width / 2)
    centers = points[0] + stations[:, None] * direction
    left, right = centers + side, centers - side
    corners = np.stack((left[:-1], right[:-1], right[1:], left[1:]), axis=1)
    heights += min(elevations)
    heights[[0, -1]] = elevations
    return stairway_from_treads(points, corners, heights, "bridge metal")


def draw_escalator(meshes, flight):
    draw_suspended_stair(meshes, flight, 0.36)
    z = np.r_[
        flight.heights[0],
        (flight.heights[:-1] + flight.heights[1:]) / 2,
        flight.heights[-1],
    ]
    for index, sign in ((0, -1), (1, 1)):
        side = flight.sections[:, index]
        across = flight.sections[0, 1] - flight.sections[0, 0]
        transverse = np.r_[across / np.linalg.norm(across), 0.0] * sign
        edge = np.c_[side, z]
        edge += 0.035 * transverse
        wall = np.stack((edge, edge + [0, 0, 0.89]), axis=1).reshape(-1, 3)
        faces = (2 * np.arange(len(edge) - 1)[:, None] + [0, 2, 3, 0, 3, 1]).reshape(
            -1, 3
        )
        meshes.add("bridge metal", wall, faces if index else faces[:, ::-1])
        for a, b in pairwise(edge):
            rectangular_member(
                meshes,
                a + [0, 0, 0.9],
                b + [0, 0, 0.9],
                transverse,
                0.085,
                0.045,
                "painted iron",
            )
