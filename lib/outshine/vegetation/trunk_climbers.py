"""Small rooted climbers on the solved bole of a host tree."""

import numpy as np
import shapely

from outshine.geometry.mesh_members import circular_sweep
from outshine.vegetation.blade_surface import Blade

HEAD_CLEARANCE_M = 2.3
VINE_RADIUS_M = 0.010


def bole_contact(rings, level, bearing):
    """Interpolate the same triangles used by the stem surface."""
    stations, sides, _ = rings.shape
    lower = np.minimum(np.floor(level).astype(int), stations - 2)
    column = (bearing % (2 * np.pi)) * (sides / (2 * np.pi))
    left = np.floor(column).astype(int)
    right = (left + 1) % sides
    rise, around = (level - lower)[:, None], (column - left)[:, None]
    a, d = rings[lower, left % sides], rings[lower + 1, left % sides]
    b, c = rings[lower, right], rings[lower + 1, right]
    point = (
        a
        + np.minimum(rise, around) * (c - a)
        + np.maximum(rise - around, 0) * (d - a)
        + np.maximum(around - rise, 0) * (b - a)
    )
    centre = rings.mean(axis=1)
    radial = point - (centre[lower] * (1 - rise) + centre[lower + 1] * rise)
    radial[:, 2] = 0
    radial /= np.linalg.norm(radial, axis=1, keepdims=True)
    return point, radial


def _leaves(meshes, centres, radial, height, phase, rng, domain, detail):
    height_from_root = height - height[0]
    for index in range(4, len(centres) - 3, 2):
        if rng.random() > 0.66 + 0.24 * np.sin(phase + 2.6 * height_from_root[index]):
            continue
        outward = radial[index]
        side = np.cross([0, 0, 1], outward)
        handed = -1.0 if (index // 2) % 2 else 1.0
        tip = 0.65 * outward + handed * rng.uniform(0.45, 1.25) * side
        tip[2] = rng.uniform(-0.48, 0.23)
        tip /= np.linalg.norm(tip)
        across = np.cross(tip, [0, 0, 1])
        across /= np.linalg.norm(across)
        frame = np.stack((across, tip, np.cross(across, tip)))
        blade = Blade(
            length=rng.uniform(0.082, 0.173),
            width=rng.uniform(0.041, 0.083),
            widest=0.40,
            lobes=0,
            lobe_depth=0,
            bend=-0.23,
            fold=0.27,
            petiole=rng.uniform(0.022, 0.047),
        ).mesh(4)
        offsets = blade["vertices"] @ frame
        points = offsets + centres[index]
        low = points[:, 2] < height[0] + HEAD_CLEARANCE_M
        if not low.any() or shapely.covers(domain, shapely.MultiPoint(points[low, :2])):
            meshes.add(
                "woodland low leaves", offsets * detail + centres[index], blade["faces"]
            )


def climbing_bole(meshes, rings, domain, seed, *, detail=1.0):
    """Lay a clinging stem across bark and keep low leaves out of clearways."""
    rng = np.random.default_rng(seed ^ 0x34AA)
    height = np.maximum.accumulate(rings[..., 2].mean(axis=1))
    reach = min(rng.uniform(2.1, 6.8), 0.66 * (height[-1] - height[0]))
    stations = height[0] + np.linspace(0, reach, int(np.ceil(reach / 0.075)) + 1)
    level = np.interp(stations, height, np.arange(len(rings)))
    level[0] = 0
    phase = rng.uniform(0, 2 * np.pi)
    along = (stations - stations[0]) / reach
    bearing = phase + rng.uniform(-1.4, 1.4) * along
    bearing += 0.28 * np.sin(7.8 * along + phase) + 0.08 * np.sin(20 * along)
    contact, outward = bole_contact(rings, level, bearing)
    radius = VINE_RADIUS_M * detail
    centres = contact + 0.35 * radius * outward
    low = stations < height[0] + HEAD_CLEARANCE_M
    base = shapely.LineString(centres[low, :2]).buffer(VINE_RADIUS_M, quad_segs=2)
    if not shapely.covers(domain, base):
        return
    tangent = np.gradient(centres, axis=0)
    lateral = np.cross(tangent, outward)
    lateral /= np.linalg.norm(lateral, axis=1, keepdims=True)
    circular_sweep(meshes, centres, lateral, radius, "shrub wood", sides=5)
    _leaves(meshes, centres, outward, stations, phase, rng, domain, detail)
