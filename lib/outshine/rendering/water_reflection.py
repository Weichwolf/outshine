"""Select planar captures from water coverage in the reference camera."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.water.geodetic import curvature_radii
from outshine.water.waves import REFLECTION_WARP

REFLECTION_RANGE_M = 650
MAX_LEVEL_REFLECTION_RANGE_M = 6000
MIN_RECEIVER_DEPRESSION = 0.005
LEVEL_TOLERANCE_M = 0.10
MAX_REFLECTIONS = 2


@dataclass(frozen=True)
class ReflectionPlane:
    height: float
    normal: np.ndarray
    offset: float
    reach_m: float = REFLECTION_RANGE_M
    curvature: tuple[float, float] = (0.0, 0.0)

    @classmethod
    def through(
        cls,
        eye_xy,
        height,
        gradient,
        *,
        facing=1,
        reach_m=REFLECTION_RANGE_M,
        curvature=(0.0, 0.0),
    ):
        normal = facing * np.array([-gradient[0], -gradient[1], 1.0])
        normal /= np.linalg.norm(normal)
        return cls(
            height, normal, -float(normal @ [*eye_xy, height]), reach_m, curvature
        )

    def coefficients(self):
        return (*self.normal, self.offset)

    def mirror(self):
        transform = np.eye(4)
        transform[:3, :3] -= 2 * np.outer(self.normal, self.normal)
        transform[:3, 3] = -2 * self.offset * self.normal
        return transform


def camera_axes(look):
    right = np.cross(look, [0, 0, 1])
    right /= np.linalg.norm(right)
    return right, np.cross(right, look)


def reflection_axes(look, focal):
    right, up = camera_axes(look)
    return REFLECTION_WARP * np.array((right * focal / 1280, up * focal / 720))


def reflection_range(world):
    water = getattr(world, "submerged", None)
    if water is None:
        return REFLECTION_RANGE_M
    extinction = max(min(water.optics.extinction), 1e-6)
    return min(REFLECTION_RANGE_M, -np.log(0.02) / extinction)


def fit_plane(world, body, xy, level):
    gradient = np.zeros(2)
    if getattr(body, "profile", None) is not None and len(xy) >= 3:
        design = np.column_stack((xy - world.eye[:2], np.ones(len(xy))))
        heights = body.heights(world.frame, xy)
        fit, _, rank, _ = np.linalg.lstsq(design, heights, rcond=None)
        if rank == 3 and np.linalg.norm(fit[:2]) < 0.002:
            gradient, level = fit[:2], float(fit[2])
        else:
            level = float(np.median(heights))
    return ReflectionPlane.through(world.eye[:2], level, gradient)


def _level_reach(altitude, height):
    return np.clip(
        (altitude - height) / MIN_RECEIVER_DEPRESSION,
        REFLECTION_RANGE_M,
        MAX_LEVEL_REFLECTION_RANGE_M,
    )


def _curvature(world):
    # Match the receiver against the ellipsoidal stage in the local XY frame.
    latitude = getattr(world.frame, "lat", None)
    return (
        (0.0, 0.0)
        if latitude is None
        else tuple(0.5 / radius for radius in curvature_radii(latitude))
    )


def receiver_distances(eye, rays, plane):
    """Intersect rays with the local parabolic water receiver."""
    curvature = np.asarray(plane.curvature)
    height = float(eye @ plane.normal + plane.offset + eye[:2] ** 2 @ curvature)
    slope = rays @ plane.normal + 2 * (rays[:, :2] @ (eye[:2] * curvature))
    bend = rays[:, :2] ** 2 @ curvature
    discriminant = slope**2 - 4 * bend * height
    valid = (height > 0) & (slope < 0) & (discriminant >= 0)
    root = np.sqrt(np.maximum(discriminant, 0))
    # The conjugate form preserves the nearer root as curvature tends to zero.
    return np.divide(
        2 * height, -slope + root, out=np.full(len(rays), np.inf), where=valid
    )


class ReflectionReceivers:
    """Keep shoreline distances and still-water heights in one fitted frame."""

    def __init__(self, world):
        self.bodies = tuple(world.water_plan) if not getattr(world, "submerged", None) else ()
        self.curvature = _curvature(world) if self.bodies else (0., 0.)
        self.origin = world.eye[:2].copy()
        point = shapely.Point(self.origin)
        self.distance = shapely.distance([body.footprint for body in self.bodies], point)
        self.profiled = np.array([getattr(body, "profile", None) is not None for body in self.bodies], dtype=bool)
        self.heights = np.full(len(self.bodies), np.nan)

    def at(self, world, *, min_slope=0.):
        # Distance to a footprint changes by at most the horizontal step.
        # Recheck only shorelines that can cross the current reach boundary.
        step = np.linalg.norm(world.eye[:2] - self.origin) + 1e-7
        lower = self.distance - step
        missing = np.isnan(self.heights) & ~self.profiled & (lower <= MAX_LEVEL_REFLECTION_RANGE_M)
        for i in np.flatnonzero(missing):
            self.heights[i] = self.bodies[i].heights(world.frame, np.zeros((1, 2)))[0]
        reach = _level_reach(world.eye[2], self.heights)
        reach[self.profiled] = REFLECTION_RANGE_M
        candidates = lower <= reach
        if min_slope > 0:
            # Even the shallowest sampled ray drops at least this far by the
            # nearest possible shore. Bound ellipsoid sag over the full reach.
            sag = max(self.curvature) * (np.linalg.norm(world.eye[:2]) + reach) ** 2
            drop = world.eye[2] - self.heights + sag
            candidates &= self.profiled | (lower * min_slope <= drop + 1e-7)
        point = shapely.Point(world.eye[:2])
        for i in np.flatnonzero(candidates):
            body = self.bodies[i]
            if self.distance[i] + step >= reach[i] and body.footprint.distance(point) >= reach[i]:
                continue
            if self.profiled[i]:
                if np.array_equal(world.eye[:2], self.origin):
                    if np.isnan(self.heights[i]):
                        self.heights[i] = body.heights(world.frame, world.eye[None, :2])[0]
                    level = float(self.heights[i])
                else:
                    level = float(body.heights(world.frame, world.eye[None, :2])[0])
                if min_slope > 0 and lower[i] * min_slope > world.eye[2] - level + 1e-7:
                    continue
                plane = ReflectionPlane.through(world.eye[:2], level, (0, 0))
            else:
                plane = ReflectionPlane.through(
                    (0, 0), float(self.heights[i]), (0, 0), reach_m=float(reach[i]), curvature=self.curvature
                )
            yield body, plane, bool(self.profiled[i])


def reflection_receivers(world):
    return ReflectionReceivers(world).at(world)


def reflection_planes(world, *, receivers=None):
    right, up = camera_axes(world.look)
    if water := getattr(world, "submerged", None):
        reach = reflection_range(world)
        plane = ReflectionPlane.through(
            world.eye[:2],
            world.eye[2] + water.depth,
            water.surface_slope,
            facing=-1,
            reach_m=reach,
        )
        half_tangent = 360 / world.focal
        cosine = -world.look @ plane.normal + half_tangent * (
            abs(up @ plane.normal) + (1280 / 720) * abs(right @ plane.normal)
        )
        distance = world.eye @ plane.normal + plane.offset
        return (plane,) if cosine * reach > distance else ()
    x, y = np.meshgrid(np.arange(-20, 20) + 0.5, np.arange(-11, 11) + 0.5)
    rays = world.look + (x.ravel()[:, None] * right + y.ravel()[:, None] * up) * (
        360 / world.focal / 11
    )
    rays /= np.linalg.norm(rays, axis=1, keepdims=True)
    rays = rays[rays[:, 2] < -1e-6]
    if not len(rays):
        return ()
    distances = np.full(len(rays), np.inf)
    horizontal = np.maximum(np.linalg.norm(rays[:, :2], axis=1), 1e-12)
    owners = np.full(len(rays), -1, dtype=int)
    planes = []
    if receivers is None:
        receivers = ReflectionReceivers(world)
    if isinstance(receivers, ReflectionReceivers):
        min_slope = np.min(-rays[:, 2] / horizontal)
        receivers = receivers.at(world, min_slope=min_slope)
    for body, plane, profiled in receivers:
        distance = receiver_distances(world.eye, rays, plane)
        # Convert the horizontal fade range to ray distances for the sampled rays.
        reach = plane.reach_m / horizontal
        hit = (distance < distances) & (distance < reach)
        xy = world.eye[:2] + distance[hit, None] * rays[hit, :2]
        inside = shapely.contains_xy(body.footprint, *xy.T)
        index = np.flatnonzero(hit)[inside]
        if len(index):
            owners[index] = len(planes)
            planes.append(
                fit_plane(world, body, xy[inside], plane.height) if profiled else plane
            )
            distances[index] = distance[index]
    if not planes:
        return ()
    coverage = np.bincount(owners[owners >= 0], minlength=len(planes))
    selected = []
    for i in np.argsort(-coverage, kind="stable"):
        plane = planes[i]
        if coverage[i] >= 3 and all(
            abs(other.height - plane.height) > LEVEL_TOLERANCE_M
            or np.linalg.norm(other.normal - plane.normal) > 0.0001
            for other in selected
        ):
            selected.append(plane)
        if len(selected) == MAX_REFLECTIONS:
            break
    return tuple(selected)
