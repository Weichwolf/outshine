"""Check a compact delivery vehicle's swept width from street to the bay."""

from dataclasses import dataclass
from math import atan2, ceil, radians, tan

import numpy as np
import shapely

from outshine.terrain.ground_surface import route_area

WHEELBASE_M = 2.0
HALF_TRACK_M = 0.78
FIRST_TURN_RADIUS_M = WHEELBASE_M / tan(radians(32))
VEHICLE_LENGTH_OFFSETS_M = np.array([-0.75, 2.65, 2.65, -0.75])
VEHICLE_WIDTH_OFFSETS_M = np.array([-0.95, -0.95, 0.95, 0.95])
ARC_STEP_RAD = 0.05
SWEEP_MARGIN_M = 0.01


@dataclass(frozen=True, slots=True)
class ServiceManeuver:
    centres: np.ndarray
    directions: np.ndarray
    radius_m: float

    def wheels(self):
        normal = self.directions[:, ::-1] * [-1, 1]
        axles = self.centres[:, None] + self.directions[:, None] * np.array(
            [[0], [WHEELBASE_M]]
        )
        return axles[:, :, None] + normal[:, None, None] * np.array(
            [[-HALF_TRACK_M], [HALF_TRACK_M]]
        )

    def corners(self):
        normals = self.directions[:, ::-1] * [-1, 1]
        return (
            self.centres[:, None]
            + self.directions[:, None] * VEHICLE_LENGTH_OFFSETS_M[None, :, None]
            + normals[:, None] * VEHICLE_WIDTH_OFFSETS_M[None, :, None]
        )

    def envelope(self):
        corners = self.corners()
        pairs = np.concatenate([corners[:-1], corners[1:]], axis=1)
        # Every corner's arc stays within the chord sagitta, under 4 mm here.
        hulls = shapely.convex_hull(shapely.multipoints(pairs))
        return shapely.buffer(hulls, SWEEP_MARGIN_M)


def vehicle_sweep(axis, directions, radius):
    points = shapely.get_coordinates(shapely.segmentize(axis, 0.22))
    middle = points[2:] - points[:-2]
    if axis.is_ring:
        first = last = points[1] - points[-2]
    else:
        first, last = points[1] - points[0], points[-1] - points[-2]
    vectors = np.vstack([first, middle, last])
    headings = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    return np.concatenate(
        [
            ServiceManeuver(points, headings * sign, radius).envelope()
            for sign in directions
        ]
    )


def fit_service_turn(direction, drive, pivot, parked, radius):
    normal = direction[::-1] * [-1, 1]
    angle = atan2(normal @ drive, direction @ drive)
    trim = radius * tan(abs(angle) / 2)
    tangent = pivot - trim * direction
    if (parked - pivot) @ drive < trim:
        return None
    centre = tangent + radius * np.sign(angle) * normal
    angles = np.linspace(0, angle, ceil(abs(angle) / ARC_STEP_RAD) + 1)
    headings = np.c_[np.cos(angles), np.sin(angles)] @ [direction, normal]
    arc = centre - radius * np.sign(angle) * headings[:, ::-1] * [-1, 1]
    return ServiceManeuver(
        np.vstack([arc, parked]), np.vstack([headings, drive]), radius
    )


def service_maneuver(axis, width, port, mouth, street, approach, bay, parking):
    start, end = np.asarray(axis.coords)
    direction = (end - start) / axis.length
    target = port.mean(axis=0)
    diagonal = target - mouth
    diagonal /= np.linalg.norm(diagonal)
    frontage = port[1] - port[0]
    bay_depth = bay.area / np.linalg.norm(frontage)
    inward = 2 * (np.asarray(bay.centroid.coords[0]) - target) / bay_depth
    lane = route_area(axis, width)
    area = shapely.union_all([lane.intersection(street), approach, bay], grid_size=1e-7)
    shapely.prepare(area)
    for drive in (inward, diagonal):
        for lateral in (0.0, -0.15, 0.15):
            portal = target + lateral * frontage
            parked = (
                portal + (bay_depth - VEHICLE_LENGTH_OFFSETS_M.max() - 0.25) * drive
            )
            for forward in (direction, -direction):
                normal = forward[::-1] * [-1, 1]
                transform = np.c_[forward, drive]
                if abs(np.linalg.det(transform)) < 0.2:
                    continue
                for offset in (0, -width / 4, width / 4):
                    entry = start + normal * offset
                    station, _ = np.linalg.solve(transform, portal - entry)
                    pivot = entry + station * forward
                    for radius in FIRST_TURN_RADIUS_M + np.arange(3):
                        path = fit_service_turn(forward, drive, pivot, parked, radius)
                        if (
                            path is not None
                            and parking.covers(shapely.Polygon(path.corners()[-1]))
                            and shapely.covers(area, path.envelope()).all()
                        ):
                            return path
    return None
